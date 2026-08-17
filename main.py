import sys as _sys

from sanchex import app as _implementation


if __name__ == "__main__":
    _implementation.run_cli()
else:
    _sys.modules[__name__] = _implementation
