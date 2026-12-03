"""Pre-allocated Zero-Merge Offset Disk Writer."""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path


class OffsetDiskWriter:
    """Thread-safe positioned random-access writer eliminating 100% file merge pauses."""

    def __init__(self, file_path: str | Path, total_size: int = 0) -> None:
        self.file_path = Path(file_path)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.total_size = max(0, int(total_size))
        self._lock = threading.Lock()
        self._closed = False

        mode = "r+b" if self.file_path.exists() else "w+b"
        self._fh = open(self.file_path, mode, buffering=0)
        if self.total_size > 0:
            self._preallocate(self.total_size)

    def _preallocate(self, size: int) -> None:
        with self._lock:
            current = self._fh.seek(0, os.SEEK_END)
            if current < size:
                # Sparse/zero-extend to target offset without copying buffers
                self._fh.seek(size - 1)
                self._fh.write(b"\x00")
                self._fh.flush()

    def write_at_sync(self, offset: int, data: bytes) -> int:
        if not data:
            return 0
        with self._lock:
            if self._closed:
                raise RuntimeError(f"Disk writer already closed for {self.file_path}")
            self._fh.seek(offset)
            written = self._fh.write(data)
            return written

    async def write_at(self, offset: int, data: bytes) -> int:
        return await asyncio.to_thread(self.write_at_sync, offset, data)

    def read_at_sync(self, offset: int, length: int) -> bytes:
        with self._lock:
            if self._closed:
                with open(self.file_path, "rb") as rf:
                    rf.seek(offset)
                    return rf.read(length)
            self._fh.seek(offset)
            return self._fh.read(length)

    async def read_at(self, offset: int, length: int) -> bytes:
        return await asyncio.to_thread(self.read_at_sync, offset, length)

    def truncate_sync(self, final_size: int) -> None:
        with self._lock:
            if not self._closed:
                self._fh.truncate(final_size)
                self._fh.flush()

    def flush_sync(self) -> None:
        with self._lock:
            if not self._closed:
                self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                try:
                    self._fh.flush()
                finally:
                    self._fh.close()
                    self._closed = True
