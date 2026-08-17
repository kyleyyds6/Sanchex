import sys as _sys

from sanchex.mcp import runtime as _implementation

_sys.modules[__name__] = _implementation
