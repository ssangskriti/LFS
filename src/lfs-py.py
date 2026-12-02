# We use the Python ctypes module to define the binary formats of
# the data that goes into the log. As they're defined with python fields,
# after they're initialized, you can just use the fields and python handles
# the interpretation to C binary format.
#
# To use these for I/O, you'll use python binary files.
# For writing them, open a file for writing in binary mode 
# and use the write method of the structure, e.g.:
#
# f = open(filename, "wb")
# f.write(checkpoint)
#
# For reading them, open the file for reading in binary mode
# and use the readinto method of a file, e.g.:
# f = open(filename "rb")
# inode = LFS_Inode()
# f.readinto(inode)

from ctypes import *
import os

class LFS_Checkpoint(Structure):
    _fields_ = [ ("loglen", c_int), ("imapents", c_int * 256) ]

LFS_InodeMapEntry = c_int * 16

class LFS_DirEnt(Structure):
    _fields_ = [ ("name", c_char * 28), ("inum", c_int) ]

class LFS_DirBlock(Structure):
    _fields_ = [ ("entries", LFS_DirEnt * 128) ]

class LFS_Inode(Structure):
    _fields_ = [ ("len", c_int), ("type", c_int), ("blockaddr", c_int * 14) ]

LFS_REGULAR_FILE = 1
LFS_DIRECTORY = 0

BLOCK_SIZE = 4096
MAX_INODES = 4096
IMAP_PIECE = 16                  

NUM_PIECES = MAX_INODES // IMAP_PIECE    # 4096/16 = 256

CHECKPOINT_SIZE = sizeof(LFS_Checkpoint)  

# Every method below reports failure by raising this and nothing else. The
# tests check for it by name, so raising some other exception type where a
# failure is expected does not count as detecting the error.
class LFSError(Exception):
    pass

# ---------------------------------------------------------------------------
# Buffer cache (final project).
#
# Cached entries are keyed by their byte offset in the log. LFS never
# overwrites data in place and this LFS has no cleaner, so the bytes at an
# offset below the end of the log never change and an entry can never go
# stale. The checkpoint at offset 0 is the one thing rewritten in place; it is
# read only when the log is opened and is never cached.
# Capacity is in bytes, because log objects differ in size (64-byte inodes,
# 4096-byte blocks).
# ---------------------------------------------------------------------------
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.used = 0
        self.items = OrderedDict()          # offset -> bytes, oldest first

    def get(self, key):
        data = self.items.get(key)
        if data is not None:
            self.items.move_to_end(key)     # now the most recently used
        return data

    def put(self, key, data):
        self.items[key] = data
        self.used += len(data)
        while self.used > self.capacity and self.items:
            _, old = self.items.popitem(last=False)
            self.used -= len(old)

class TwoQCache:
    # Full 2Q (Johnson and Shasha, VLDB 1994). New entries go into a FIFO
    # probation queue (a1in). Entries evicted from it are remembered by key
    # only (a1out). An entry requested again while remembered is promoted to
    # the main LRU queue (am). A scan that touches each block once only cycles
    # through a1in and cannot evict the hot entries in am.
    def __init__(self, capacity, kin=0.25, kout=0.5):
        self.capacity = capacity
        self.kin = int(capacity * kin)      # byte limit for a1in
        self.kout = int(capacity * kout)    # byte limit for the a1out ghosts
        self.a1in = OrderedDict(); self.a1in_used = 0
        self.a1out = OrderedDict(); self.a1out_used = 0
        self.am = OrderedDict(); self.am_used = 0

    def get(self, key):
        data = self.am.get(key)
        if data is not None:
            self.am.move_to_end(key)
            return data
        return self.a1in.get(key)           # a1in is FIFO: a hit does not move it

    def put(self, key, data):
        size = len(data)
        if key in self.a1out:               # seen recently: promote to am
            self.a1out_used -= self.a1out.pop(key)
            self.am[key] = data; self.am_used += size
        else:
            self.a1in[key] = data; self.a1in_used += size
        while self.a1in_used + self.am_used > self.capacity:
            if self.a1in_used > self.kin or not self.am:
                old, odata = self.a1in.popitem(last=False)
                self.a1in_used -= len(odata)
                self.a1out[old] = len(odata); self.a1out_used += len(odata)
                while self.a1out_used > self.kout and self.a1out:
                    self.a1out_used -= self.a1out.popitem(last=False)[1]
            else:
                _, odata = self.am.popitem(last=False)
                self.am_used -= len(odata)

CACHE_POLICIES = {"lru": LRUCache, "2q": TwoQCache}

class LFS_Log:
    # Open the log file and define any internal state
    # cache_bytes=0 (the default) turns the cache off, which is the baseline:
    # the log is read exactly as in the original assignment code.
    def __init__(self, filename, cache_bytes=0, policy="lru"):
        self.f = None
        self.cache = CACHE_POLICIES[policy](cache_bytes) if cache_bytes > 0 else None
        self.reset_stats()
        try:
            if os.path.exists(filename):
                self.f = open(filename, 'r+b')
                self._load()
            else:
                self.f = open(filename, "w+b")
                self._format()
        except LFSError:
            raise 
        except Exception as e:
            raise LFSError("can not open file %s: %s" % (filename, e))
        # return

    # Flush and close the log file and any other internal state
    def __del__(self):
        try:
            if self.f is not None:
                self.f.flush()
                os.fsync(self.f.fileno())
                self.f.close()
                self.f = None
        except Exception:
            pass

        # return

    def _load(self):

        #  read the checkpoint and the whole inode map from an existing log

        filesize = os.fstat(self.f.fileno()).st_size
        if filesize < CHECKPOINT_SIZE:
            raise LFSError("file too small to be a log")
        self.cp = LFS_Checkpoint()
        self.f.seek(0)
        self.f.readinto(self.cp)
        if not (CHECKPOINT_SIZE <= self.cp.loglen <= filesize):
            raise LFSError("bad log length in checkpoint")

        self.imap = [-1] * MAX_INODES
        for p in range(NUM_PIECES):
            addr = self.cp.imapents[p]
            if addr == -1:
                continue
            if not (CHECKPOINT_SIZE <= addr <= self.cp.loglen - sizeof(LFS_InodeMapEntry)):
                raise LFSError("bad inode-map pointer in checkpoint")
            piece = self._read_into(addr, LFS_InodeMapEntry(), "imap")
            self.imap[p * IMAP_PIECE:(p + 1) * IMAP_PIECE] = list(piece)
        if self.imap[0] == -1:
            raise LFSError("log has no root directory")

    def _format(self):

        # build a  new, empty file system

        # checkpoint - log starts right after this, no imap pieces yet 

        self.cp = LFS_Checkpoint()
        self.cp.loglen = CHECKPOINT_SIZE
        for i in range(NUM_PIECES):
            self.cp.imapents[i] = -1
        self.imap = [-1] * MAX_INODES

        #   root directory block with "." and ".."

        d = LFS_DirBlock()
        for e in d.entries:
            e.inum = -1
        d.entries[0].name = b"."
        d.entries[0].inum = 0
        d.entries[1].name = b".."
        d.entries[1].inum = 0
        dir_addr = self.append(d)

        #  root inode

        inode_root = LFS_Inode()
        inode_root.len = BLOCK_SIZE
        inode_root.type = LFS_DIRECTORY

        for i in range(14):
            inode_root.blockaddr[i] = -1
        inode_root.blockaddr[0] = dir_addr
        inode_addr = self.append(inode_root)

        #  inode-map piece 0 - pointing at the root inode

        self.imap[0] = inode_addr
        piece = LFS_InodeMapEntry(*self.imap[0:IMAP_PIECE])
        self.cp.imapents[0] = self.append(piece)
 
        self.write_checkpoint()
        os.fsync(self.f.fileno())

    


    # lookup a name in a directory given by inode number returning an inode

    def lookup(self, pinum, name):

        # pinum   valid inode number  in use

        if not isinstance(pinum, int) or isinstance(pinum, bool):
            raise LFSError("inode number must be an int")
        if pinum < 0 or pinum >= MAX_INODES:
            raise LFSError("inode number %d out of range" % pinum)
        if self.imap[pinum] == -1:
            raise LFSError("inode %d is not in use" % pinum)
 
        #  read the parent's inode and check if it's directory

        parent = self._read_into(self.imap[pinum], LFS_Inode(), "inode")
        if parent.type != LFS_DIRECTORY:
            raise LFSError("inode %d is not a directory" % pinum)
 
        #  names  stored on disk as bytes -> compare as bytes

        if isinstance(name, str):
            find = name.encode()
        elif isinstance(name, bytes):
            find = name
        else:
            raise LFSError("name must be a str or bytes")
 
        # search the directory's entries for that name
        inum = self.find_entry(parent, find)

        if inum == -1:
            raise LFSError("%r not found in directory %d" % (name, pinum))
        return inum
    
        # Lookup a name in a parent inode, returning the inode number

        # raise NotImplementedError()

    # stat an inode.. returning a tuple of the type and size
    def stat(self, inum):

        # inum must be a valid inode number   in use

        if not isinstance(inum, int) or isinstance(inum, bool):

            raise LFSError("inode number must be integer")
        
        if inum < 0 or inum >= MAX_INODES:

            raise LFSError("inode %d out of range" % inum)
        
        if self.imap[inum] == -1:

            raise LFSError("inode %d is not in use" % inum)
 
        # read the inode and report its type and size

        inode = self._read_into(self.imap[inum], LFS_Inode(), "inode")
        return (inode.type, inode.len)


    # Write to an inode - throwing an exception on failure - (buffer is a bytes object of length 4096 not a string)
    
    def write(self, inum, buffer, block):

        # inum  a valid inode number that is in use
 
        if not isinstance(inum, int) or isinstance(inum, bool):
            raise LFSError("inode number must be an int")
        if inum < 0 or inum >= MAX_INODES:
            raise LFSError("inode number %d out of range" % inum)
        if self.imap[inum] == -1:
            raise LFSError("inode %d is not in use" % inum)
 
        # block must be one of the 14 direct pointers (0 through 13)
 
        if not isinstance(block, int) or isinstance(block, bool):
            raise LFSError("block number must be an int")
        if block < 0 or block >= 14:
            raise LFSError("block %d is outside 0 through 13" % block)
 
        # buffer == one block of bytes
 
        if not isinstance(buffer, (bytes, bytearray)):
            raise LFSError("buffer must be bytes")
        if len(buffer) != BLOCK_SIZE:
            raise LFSError("buffer must be %d bytes, not %d" % (BLOCK_SIZE, len(buffer)))
 
        # read the inode.. (directories are only changed through creat and unlink)
 
        inode = self._read_into(self.imap[inum], LFS_Inode(), "inode")
        if inode.type != LFS_REGULAR_FILE:
            raise LFSError("inode %d is not a regular file" % inum)
 
        # nothing   written yet  here
 
        data = (c_char * BLOCK_SIZE).from_buffer_copy(buffer) # the data block itself
        inode.blockaddr[block] = self.append(data)
 
        #  the inode  pointing at the new block.. size only grows 
 
        if inode.len < (block + 1) * BLOCK_SIZE:
            inode.len = (block + 1) * BLOCK_SIZE
        self.imap[inum] = self.append(inode)
 
        #   the inode map piece holding this inode
 
        p = inum // IMAP_PIECE
        piece = LFS_InodeMapEntry(*self.imap[p * IMAP_PIECE:(p + 1) * IMAP_PIECE])
        self.cp.imapents[p] = self.append(piece)
 
        # checkpoint  
 
        self.write_checkpoint()
 

        # raise NotImplementedError()

    # Read from an inode, returning a bytes object of length 4096
    def read(self, inum, block):

        # check inum  valid inode number is in use
 
        if not isinstance(inum, int) or isinstance(inum, bool):
            raise LFSError("inode number must be an int")
        if inum < 0 or inum >= MAX_INODES:
            raise LFSError("inode number %d out of range" % inum)
        if self.imap[inum] == -1:
            raise LFSError("inode %d is not in use" % inum)
 
        # block -- one of the 14 direct pointers (0 through 13)
 
        if not isinstance(block, int) or isinstance(block, bool):
            raise LFSError("block number must be an int")
        if block < 0 or block >= 14:
            raise LFSError("block %d is outside 0 through 13" % block)
 
        # read  inode ...   works for files and directories alike
 
        inode = self._read_into(self.imap[inum], LFS_Inode(), "inode")
 
        # check if the block is  inside the file
 
        if block * BLOCK_SIZE >= inode.len:
            raise LFSError("block %d is at or past the end of inode %d" % (block, inum))
 
        # block inside the file that was never written (a hole) .. reads as zeros
 
        if inode.blockaddr[block] == -1:
            return bytes(BLOCK_SIZE)
 
        # otherwise read the 4096 bytes the inode points at
 
        data = self._read_log(inode.blockaddr[block], BLOCK_SIZE, "block")
        if len(data) != BLOCK_SIZE:
            raise LFSError("block %d of inode %d is cut short in the log" % (block, inum))
        return data

        # raise NotImplementedError()

    # Create a file or directory with a given name in a directory
    def creat(self, pinum, type, name):

        # check pinum   valid inode number  in use

        if not isinstance(pinum, int) or isinstance(pinum, bool):
            raise LFSError("inode number must be an int")
        if pinum < 0 or pinum >= MAX_INODES:
            raise LFSError("inode number %d out of range" % pinum)
        if self.imap[pinum] == -1:
            raise LFSError("inode %d is not in use" % pinum)

        # read the parent's inode and make sure it is a directory

        parent = self._read_into(self.imap[pinum], LFS_Inode(), "inode")
        if parent.type != LFS_DIRECTORY:
            raise LFSError("inode %d is not a directory" % pinum)

        # type must be one of the two kinds we know about

        if type != LFS_REGULAR_FILE and type != LFS_DIRECTORY:
            raise LFSError("unknown type %r" % type)

        # name: bytes, not empty, at most 27 bytes (28 with the null at the end)

        if isinstance(name, str):
            find = name.encode()
        elif isinstance(name, bytes):
            find = name
        else:
            raise LFSError("name must be a str or bytes")
        if len(find) == 0:
            raise LFSError("name is empty")
        if len(find) > 27:
            raise LFSError("name %r is longer than 27 bytes" % name)
        if b"\x00" in find:
            raise LFSError("name contains a null byte")

        # name already there -> success, change nothing (idempotent)

        if self.find_entry(parent, find) != -1:
            return

        # pick a free inode number. 0 is the root, so start at 1

        new_inum = -1
        for i in range(1, MAX_INODES):
            if self.imap[i] == -1:
                new_inum = i
                break
        if new_inum == -1:
            raise LFSError("no free inode")

        # find an empty slot in the parent directory

        nblocks = parent.len // BLOCK_SIZE
        slot_block = -1
        slot_index = -1
        dirblock = None

        for b in range(nblocks):
            d = self._read_into(parent.blockaddr[b], LFS_DirBlock(), "dir")
            for i in range(len(d.entries)):
                if d.entries[i].inum == -1:
                    slot_block = b
                    slot_index = i
                    dirblock = d
                    break
            if dirblock is not None:
                break

        # every block is full -> the directory needs one more block

        if dirblock is None:
            if nblocks >= 14:
                raise LFSError("directory %d is full" % pinum)
            dirblock = LFS_DirBlock()
            for e in dirblock.entries:
                e.inum = -1
            slot_block = nblocks
            slot_index = 0
            parent.len = parent.len + BLOCK_SIZE

        # nothing written yet - a failure above leaves the log alone - now append the new pieces to the end of the log, in this order

        #  check if it  directory  with "." and ".."

        new_inode = LFS_Inode()
        new_inode.type = type
        for i in range(14):
            new_inode.blockaddr[i] = -1

        if type == LFS_DIRECTORY:
            newdir = LFS_DirBlock()
            for e in newdir.entries:
                e.inum = -1
            newdir.entries[0].name = b"."
            newdir.entries[0].inum = new_inum
            newdir.entries[1].name = b".."
            newdir.entries[1].inum = pinum
            new_inode.blockaddr[0] = self.append(newdir)
            new_inode.len = BLOCK_SIZE
        else:
            new_inode.len = 0

        

        self.imap[new_inum] = self.append(new_inode) #  new inode

        #  the parent's directory block with the new entry filled in

        dirblock.entries[slot_index].name = find
        dirblock.entries[slot_index].inum = new_inum
        parent.blockaddr[slot_block] = self.append(dirblock)

        #  parent's inode now pointing at  new directory block

        self.imap[pinum] = self.append(parent)

        #  the inode map pieces that changed  .. each piece is 16 entries- the checkpoint remembers where it went

        changed = [new_inum // IMAP_PIECE]
        if pinum // IMAP_PIECE != new_inum // IMAP_PIECE:
            changed.append(pinum // IMAP_PIECE)

        for p in changed:
            piece = LFS_InodeMapEntry(*self.imap[p * IMAP_PIECE:(p + 1) * IMAP_PIECE])
            self.cp.imapents[p] = self.append(piece)

        #  checkpoint last -  points already written data

        self.write_checkpoint()

        # raise NotImplementedError()
        

    # Remove a file or directory with a given name in a directory

    # remove name from pinum dir
    def unlink(self, pinum, name):

         # check pinum is valid inode number in use
 
        if not isinstance(pinum, int) or isinstance(pinum, bool):
            raise LFSError("invalid inode (must be integer)")
        if pinum < 0 or pinum >= MAX_INODES:
            raise LFSError("inode number %d out of range" % pinum)
        if self.imap[pinum] == -1:
            raise LFSError("inode %d is not in use" % pinum)
            
 
        # check parent's inode and if it's a directory
 
        parent = self._read_into(self.imap[pinum], LFS_Inode(), "inode")
        if parent.type != LFS_DIRECTORY:
            raise LFSError("inode %d is not a directory" % pinum)
 
        # check if names  stored on disk as bytes -> compare as bytes
 
        if isinstance(name, str):
            find = name.encode()
        elif isinstance(name, bytes):
            find = name
        else:
            raise LFSError("name must be str or bytes")
  
 
        # if find == b"." or find == b"..":
        #     raise LFSError("can not unlink %r" % name)
 
        # check  block and  slot of the parent holding the name
 
        nblocks = parent.len // BLOCK_SIZE
        slot_block = -1
        slot_index = -1
        dirblock = None
 
        for b in range(nblocks):
            if parent.blockaddr[b] == -1:
                continue
            d = self._read_into(parent.blockaddr[b], LFS_DirBlock(), "dir")
            for i in range(len(d.entries)):
                if d.entries[i].inum != -1 and d.entries[i].name == find:
                    slot_block = b
                    slot_index = i
                    dirblock = d
                    break
            if dirblock is not None:
                break
 
        # name not there -> success, change nothing (idempotent)
 
        if dirblock is None:
            return
 
        target_inum = dirblock.entries[slot_index].inum
 
        # a directory can only be removed when it is empty,
        # i.e. it holds nothing except "." and ".."
 
        target = self._read_into(self.imap[target_inum], LFS_Inode(), "inode")
 
        if target.type == LFS_DIRECTORY:
            for b in range(target.len // BLOCK_SIZE):
                if target.blockaddr[b] == -1:
                    continue
                d = self._read_into(target.blockaddr[b], LFS_DirBlock(), "dir")
                for e in d.entries:
                    if e.inum != -1 and e.name != b"." and e.name != b"..":
                        raise LFSError("directory %r is not empty" % name)
 
        # nothing written yet -  a failure above leaves the log alone - now append new pieces to end of the log
 
        # the parent's directory block with clean entry
 
        dirblock.entries[slot_index].name = b""
        dirblock.entries[slot_index].inum = -1
        parent.blockaddr[slot_block] = self.append(dirblock)
 
        #  the parent's inode pointing at  new directory block
 
        self.imap[pinum] = self.append(parent)
 
        # free the inode itself-  stat on it fails and creat can reuse it 
 
        self.imap[target_inum] = -1 # old inode and blocks stay in the log but nothing points at them
 
        # the inode map pieces that changed (one  or two piece)
 
        changed = [pinum // IMAP_PIECE]
        if target_inum // IMAP_PIECE != pinum // IMAP_PIECE:
            changed.append(target_inum // IMAP_PIECE)
 
        for p in changed:
            piece = LFS_InodeMapEntry(*self.imap[p * IMAP_PIECE:(p + 1) * IMAP_PIECE])
            self.cp.imapents[p] = self.append(piece)
 
        # last checkpoint -> only points at  already written data
 
        self.write_checkpoint()

        # raise NotImplementedError()

# --------------------------------

    # ---- cache helpers (final project) ------------------------------------

    def reset_stats(self):
        # lookups/hits per kind of object, plus reads that reached the file
        self.stats = {k: [0, 0] for k in ("inode", "block", "dir", "imap")}
        self.log_reads = 0

    def _read_log(self, addr, nbytes, kind):
        # Every read of the log except the checkpoint goes through here.
        st = self.stats[kind]
        st[0] += 1
        if self.cache is not None:
            data = self.cache.get(addr)
            if data is not None:
                st[1] += 1
                return data
        self.f.seek(addr)
        data = self.f.read(nbytes)
        self.log_reads += 1
        # Cache only complete objects that lie inside the log. Bytes past the
        # end of the log could later be overwritten by an append.
        if (self.cache is not None and len(data) == nbytes
                and CHECKPOINT_SIZE <= addr and addr + nbytes <= self.cp.loglen):
            self.cache.put(addr, data)
        return data

    def _read_into(self, addr, obj, kind):
        # Same as f.seek(addr); f.readinto(obj), including on a short read,
        # but through the cache. obj is always a fresh copy, so callers that
        # modify it never change the cached bytes.
        data = self._read_log(addr, sizeof(obj), kind)
        memmove(addressof(obj), data, len(data))
        return obj

    def append(self, obj):

        #  write obj at the end of the log and return the offset it goes to 

        addr = self.cp.loglen
        self.f.seek(addr)
        self.f.write(obj)
        self.cp.loglen = addr + sizeof(obj)
        return addr

    def write_checkpoint(self):
        
        self.f.seek(0)
        self.f.write(self.cp)
        self.f.flush()

    def find_entry(self, parent, find):
        
        # scan each  entry of every block of the directory inode `parent`
        # return  inode number stored under the name `find` (bytes)
        # or -1 if no entry has  name

        nblocks = parent.len // BLOCK_SIZE

        for b in range(nblocks):

            if parent.blockaddr[b] == -1:
                continue

            d = self._read_into(parent.blockaddr[b], LFS_DirBlock(), "dir")

            for e in d.entries:
                if e.inum != -1 and e.name == find:
                    return e.inum
        return -1