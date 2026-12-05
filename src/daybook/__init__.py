"""Daybook: a local-first, tenant-scoped diary for day-to-day activity."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("daybook-diary")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0"
