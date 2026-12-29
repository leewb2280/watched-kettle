"""Task queue protection contract and shared Windows implementation."""

from typing import Protocol

from watched_kettle.windows_protection import ProtectionError, WindowsDataProtector

__all__ = ["ProtectionError", "Protector", "WindowsDataProtector"]


class Protector(Protocol):
    def protect(self, value: bytes, context: bytes) -> bytes: ...

    def unprotect(self, value: bytes, context: bytes) -> bytes: ...
