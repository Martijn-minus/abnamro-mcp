"""Local ABN AMRO statement tools."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("abnamro-mcp")
except PackageNotFoundError:
    __version__ = "0+unknown"
