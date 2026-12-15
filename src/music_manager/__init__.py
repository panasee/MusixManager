"""Local music library and playlist management."""

from .errors import LibraryError
from .library import Library

__all__ = ["Library", "LibraryError"]
