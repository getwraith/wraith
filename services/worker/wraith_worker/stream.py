"""Zero-copy seekable reader over an in-memory bytes buffer.

Python's ``io.BytesIO(data)`` copies the entire payload.  Archive readers open
the same response several times (sniffing, probing, parsing), so a lightweight
reader over ``bytes`` avoids several full-size copies and lowers peak memory.
"""
from __future__ import annotations

import io


class BytesReader(io.RawIOBase):
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._length = len(data)
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._pos + offset
        elif whence == io.SEEK_END:
            position = self._length + offset
        else:
            raise ValueError("Invalid whence")
        if position < 0:
            raise ValueError("Negative seek position")
        self._pos = position
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            end = self._length
        else:
            end = min(self._length, self._pos + size)
        if self._pos >= self._length:
            return b""
        chunk = self._data[self._pos : end]
        self._pos = end
        return chunk

    def readinto(self, buffer) -> int:
        chunk = self.read(len(buffer))
        buffer[: len(chunk)] = chunk
        return len(chunk)

    def readall(self) -> bytes:
        return self.read(-1)


def reader(data: bytes) -> BytesReader:
    return BytesReader(data)
