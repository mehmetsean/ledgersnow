import tomllib
from pathlib import Path

from ledgersnow.resources import data_dir

DEFAULT_PATH = data_dir() / "credits.toml"


SYNONYMS = {
    "X-SMALL": "XSMALL",
    "X-LARGE": "XLARGE",
    "X2LARGE": "XXLARGE",
    "2X-LARGE": "XXLARGE",
    "X3LARGE": "XXXLARGE",
    "3X-LARGE": "XXXLARGE",
    "4X-LARGE": "X4LARGE",
    "5X-LARGE": "X5LARGE",
    "6X-LARGE": "X6LARGE",
}


class CreditsError(ValueError):
    pass


def _positive(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CreditsError(f"{label} must be a positive whole number")
    return value


def load_rates(path: Path = DEFAULT_PATH) -> tuple[dict[str, int], int]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise CreditsError(f"cannot read {path.name}: {err.strerror}") from err
    except UnicodeDecodeError as err:
        raise CreditsError(f"{path.name} is not valid UTF-8") from err
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise CreditsError(f"{path.name} is not valid TOML: {err}") from err
    table = data.get("credits_per_hour")
    source = data.get("source")
    if not isinstance(table, dict) or not table:
        raise CreditsError("credits.toml has no credits_per_hour table")
    if not isinstance(source, dict):
        raise CreditsError("credits.toml has no source table")
    rates = {str(k): _positive(v, f"rate {k}") for k, v in table.items()}
    minimum = _positive(source.get("min_billed_seconds"), "min_billed_seconds")
    return rates, minimum


def warehouse_credits(
    size: str, seconds: int, rates: dict[str, int], min_billed_seconds: int
) -> float:
    if size not in rates:
        raise CreditsError(f"unknown warehouse size {size[:30]!r}")
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 0:
        raise CreditsError("seconds must be a whole number of 0 or more")
    if seconds == 0:
        return 0.0
    return rates[size] * max(seconds, min_billed_seconds) / 3600


def canonical_size(text: str) -> str:
    word = text.strip("'").upper()
    return SYNONYMS.get(word, word)
