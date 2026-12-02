from importlib.resources import files
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    packaged = files("ledgersnow") / "data"
    if packaged.is_dir():
        return Path(str(packaged))
    # source checkout
    return CHECKOUT
