import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from synthbiz.generate import Dataset, Params, generate
from synthbiz.io import write_dataset


@pytest.fixture(scope="session")
def dataset() -> Dataset:
    return generate(Params(seed=42, months=3))


@pytest.fixture(scope="session")
def source_dir(tmp_path_factory: pytest.TempPathFactory, dataset: Dataset) -> Path:
    out = tmp_path_factory.mktemp("synthbiz")
    write_dataset(dataset, out)
    return out


@pytest.fixture(scope="session")
def parquet_dir(tmp_path_factory: pytest.TempPathFactory, dataset: Dataset) -> Path:
    out = tmp_path_factory.mktemp("synthbiz_parquet")
    write_dataset(dataset, out, "parquet")
    return out


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to open a connection")

    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        monkeypatch.setattr(socket.socket, name, refuse)
    yield
