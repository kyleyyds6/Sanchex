import sys as _sys

from sanchex.tools import registry as _implementation

_sys.modules[__name__] = _implementation
