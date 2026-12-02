import errno
import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow.plainfile import read_plain, replace_into, write_plain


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


def test_write_plain_replaces_a_link_and_leaves_its_target_alone(
    tmp_path: Path,
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"keep")
    (tmp_path / "link.csv").symlink_to(victim)
    write_plain(tmp_path / "link.csv", b"new")
    assert victim.read_bytes() == b"keep"
    assert not (tmp_path / "link.csv").is_symlink()
    assert (tmp_path / "link.csv").read_bytes() == b"new"
    (tmp_path / "dangling.csv").symlink_to(tmp_path / "nowhere.txt")
    write_plain(tmp_path / "dangling.csv", b"new")
    assert not (tmp_path / "nowhere.txt").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "dangling.csv",
        "link.csv",
        "victim.txt",
    ]


def test_write_plain_replaces_a_hard_link_and_leaves_the_other_name_alone(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep")
    os.link(outside, tmp_path / "a.csv")
    write_plain(tmp_path / "a.csv", b"new")
    assert outside.read_bytes() == b"keep"
    assert (tmp_path / "a.csv").read_bytes() == b"new"


def test_write_plain_replaces_a_pipe_and_refuses_a_folder(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    write_plain(tmp_path / "pipe", b"new")
    assert (tmp_path / "pipe").read_bytes() == b"new"
    (tmp_path / "d").mkdir()
    with pytest.raises(IsADirectoryError):
        write_plain(tmp_path / "d", b"new")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["d", "pipe"]


def test_failed_write_keeps_the_old_file_and_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.csv"
    path.write_bytes(b"old")

    def broken(src: object, dst: object) -> None:
        raise OSError(errno.EIO, "boom")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError, match="boom"):
        write_plain(path, b"new")
    assert path.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.csv"]


def test_failed_fill_keeps_the_old_file_and_leaves_no_temp_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.csv"
    path.write_bytes(b"old")

    def fill(temp: Path) -> None:
        temp.write_bytes(b"half")
        raise RuntimeError("stopped")

    with pytest.raises(RuntimeError, match="stopped"):
        replace_into(path, fill)
    assert path.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.csv"]


def test_write_plain_creates_and_replaces(tmp_path: Path) -> None:
    path = tmp_path / "a.csv"
    write_plain(path, b"long text")
    write_plain(path, b"short")
    assert path.read_bytes() == b"short"
    with pytest.raises(FileNotFoundError):
        write_plain(tmp_path / "none" / "a.csv", b"x")


@settings(max_examples=50, deadline=None)
@given(st.binary(max_size=64), st.integers(min_value=0, max_value=80))
def test_write_then_read_gives_the_data_cut_at_the_limit(
    tmp_path_factory: pytest.TempPathFactory, data: bytes, limit: int
) -> None:
    path = tmp_path_factory.mktemp("plain") / "a.bin"
    path.write_bytes(b"old content that is longer than most examples" * 2)
    write_plain(path, data)
    assert read_plain(path, limit) == data[: limit + 1]
