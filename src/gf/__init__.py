"""Package version, resolved from the installed distribution metadata."""

__all__ = ["__version__"]

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version

try:
    __version__ = _pkg_version("gf-cli")
except PackageNotFoundError:
    __version__ = "0.0.0+dev"
