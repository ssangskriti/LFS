

# load src/lfs-py.py as a module (its file name has a hyphen, so a plain
# "import" does not work).

import importlib.util, os

_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "lfs-py.py")

_spec = importlib.util.spec_from_file_location("lfs", _path)

lfs = importlib.util.module_from_spec(_spec)

_spec.loader.exec_module(lfs)
