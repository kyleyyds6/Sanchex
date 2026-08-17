import sys as _sys

from sanchex.agents.main import loop as _implementation

_sys.modules[__name__] = _implementation
