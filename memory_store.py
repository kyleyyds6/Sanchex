import sys as _sys

from sanchex.memory import store as _implementation

_sys.modules[__name__] = _implementation
