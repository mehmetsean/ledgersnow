import errno
import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow.plainfile import missing_or_plain, read_plain, write_plain


def test_read_plain_reads_at_most_one_byte_over_the_limit(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    path.write_bytes(b"abcdef")
    assert read_plain(path, 10) == b"abcdef"
    assert read_plain(path, 6) == b"abcdef"
    assert read_plain(path, 5) == b"abcdef"
    assert read_plain(path, 4) == b"abcde"


def test_read_plain_refuses_a_link_a_folder_and_a_pipe(tmp_path: Path) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(b"x")
    (tmp_path / "link.txt").symlink_to(real)
    os.mkfifo(tmp_path / "pipe")
    assert read_plain(tmp_path / "link.txt", 10) is None
    assert read_plain(tmp_path, 10) is None
    assert read_plain(tmp_path / "pipe", 10) is None


def test_read_plain_passes_other_errors_on(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_plain(tmp_path / "none.txt", 10)


def test_write_plain_leaves_a_link_target_alone(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"keep")
    (tmp_path / "link.csv").symlink_to(victim)
    assert write_plain(tmp_path / "link.csv", b"new") is False
    assert victim.read_bytes() == b"keep"
    (tmp_path / "dangling.csv").symlink_to(tmp_path / "nowhere.txt")
    assert write_plain(tmp_path / "dangling.csv", b"new") is False
    assert not (tmp_path / "nowhere.txt").exists()


def test_write_plain_refuses_a_folder_and_a_pipe(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    assert write_plain(tmp_path / "d", b"new") is False
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(OSError) as caught:
        write_plain(tmp_path / "pipe", b"new")
    assert caught.value.errno == errno.ENXIO
    reader = os.open(tmp_path / "pipe", os.O_RDONLY | os.O_NONBLOCK)
    try:
        assert write_plain(tmp_path / "pipe", b"new") is False
    finally:
        os.close(reader)


def test_write_plain_creates_and_replaces(tmp_path: Path) -> None:
    path = tmp_path / "a.csv"
    assert write_plain(path, b"long text") is True
    assert write_plain(path, b"short") is True
    assert path.read_bytes() == b"short"
    with pytest.raises(FileNotFoundError):
        write_plain(tmp_path / "none" / "a.csv", b"x")


def test_missing_or_plain(tmp_path: Path) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(b"x")
    (tmp_path / "link.txt").symlink_to(real)
    assert missing_or_plain(tmp_path / "none.txt") is True
    assert missing_or_plain(real) is True
    assert missing_or_plain(tmp_path / "link.txt") is False
    assert missing_or_plain(tmp_path) is False
    assert missing_or_plain(tmp_path / ("n" * 300)) is False


@settings(max_examples=50, deadline=None)
@given(st.binary(max_size=64), st.integers(min_value=0, max_value=80))
def test_write_then_read_gives_the_data_cut_at_the_limit(
    tmp_path_factory: pytest.TempPathFactory, data: bytes, limit: int
) -> None:
    path = tmp_path_factory.mktemp("plain") / "a.bin"
    path.write_bytes(b"old content that is longer than most examples" * 2)
    assert write_plain(path, data) is True
    assert read_plain(path, limit) == data[: limit + 1]
