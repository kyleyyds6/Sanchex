import sys as _sys

from sanchex.agents.subagent import runtime as _implementation

_sys.modules[__name__] = _implementation
