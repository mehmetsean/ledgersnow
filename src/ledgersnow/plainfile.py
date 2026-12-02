import errno
import os
import secrets
import stat
from collections.abc import Callable
from functools import partial
from pathlib import Path


def read_plain(path: Path, limit: int) -> bytes | None:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as err:
        if err.errno == errno.ELOOP:
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(limit + 1)
    finally:
        os.close(fd)


def replace_into(target: Path, write: Callable[[Path], None]) -> None:
    temp = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    try:
        write(temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def fill(data: bytes, temp: Path) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temp, flags, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def write_plain(path: Path, data: bytes) -> None:
    replace_into(path, partial(fill, data))
