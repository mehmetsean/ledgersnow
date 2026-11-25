from pathlib import Path

import pytest
from synthbiz.generate import Params, generate
from synthbiz.io import write_dataset


@pytest.fixture(scope="session")
def source_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthbiz")
    write_dataset(generate(Params(seed=42, months=3)), out)
    return out
