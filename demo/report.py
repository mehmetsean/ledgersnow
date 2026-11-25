from dataclasses import dataclass
from html import escape

RAN = "ran locally"
TEXT = "checked as text"
NOT_RUN = "written, linted, not run yet"
LABELS = (RAN, TEXT, NOT_RUN)
SYMBOLS = {RAN: "[ok]", TEXT: "[text]", NOT_RUN: "[not run]"}
NOTICE = (
    "Synthetic data only. All rights reserved. You may view the code and run it "
    "to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: "
    "https://www.linkedin.com/in/mstuzunkan"
)
DISCLAIMER = (
    "Decision support only. Not legal, tax, accounting or assurance advice. "
    "No guarantee of compliance."
)
FIRST_LINE = "Nothing here ran on Snowflake. Not affiliated with Snowflake Inc."

CSS = """
:root {
  color-scheme: light dark;
  --color-bg: #f5f7fa;
  --color-surface: #ffffff;
  --color-text: #1a1d23;
  --color-muted: #4a5160;
  --color-border: #767e8c;
  --color-accent: #0b5cad;
  --color-accent-soft: #e6f0fb;
  --color-pass: #14663a;
  --color-fail: #a61b1b;
  --color-focus: #0b5cad;
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
  --space-5: 1.5rem;
  --radius: 0.5rem;
  --text-sm: 0.875rem;
  --text-lg: 1.25rem;
  --text-xl: 1.75rem;
  --font-sans: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  --font-mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --focus-ring: 0 0 0 3px var(--color-bg), 0 0 0 5px var(--color-focus);
}
@media (prefers-color-scheme: dark) {
  :root {
    --color-bg: #12151b;
    --color-surface: #1b1f27;
    --color-text: #e8eaee;
    --color-muted: #aab1bf;
    --color-border: #7d8594;
    --color-accent: #7db4f0;
    --color-accent-soft: #1d2a3b;
    --color-pass: #6fd49a;
    --color-fail: #ff9b9b;
    --color-focus: #9cc8f5;
  }
}
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0;
  font-family: var(--font-sans);
  line-height: 1.5;
  color: var(--color-text);
  background: var(--color-bg);
}
main, header, footer { max-width: 60rem; margin: 0 auto; padding: var(--space-4); }
h1 { font-size: var(--text-xl); margin: 0 0 var(--space-2); }
h2 { font-size: var(--text-lg); margin: var(--space-5) 0 var(--space-2); }
p { margin: var(--space-2) 0; overflow-wrap: anywhere; }
.muted { color: var(--color-muted); font-size: var(--text-sm); }
.scroll {
  overflow-x: auto;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
}
.scroll:focus-visible, a:focus-visible { outline: none; box-shadow: var(--focus-ring); }
table { border-collapse: collapse; width: 100%; font-size: var(--text-sm); }
caption { text-align: left; padding: var(--space-3); font-weight: 600; }
th, td { text-align: left; padding: var(--space-2) var(--space-3); border-top: 1px solid var(--color-border); vertical-align: top; }
td.num, th.num { text-align: right; font-family: var(--font-mono); }
.tag { font-family: var(--font-mono); white-space: nowrap; }
.tag.ran { color: var(--color-pass); }
.tag.not-run { color: var(--color-fail); }
.bad { color: var(--color-fail); font-weight: 600; }
a { color: var(--color-accent); }
"""


@dataclass(frozen=True)
class Feature:
    name: str
    label: str
    evidence: str


@dataclass(frozen=True)
class BatchRow:
    name: str
    files_loaded: int
    rows_loaded: int


@dataclass(frozen=True)
class PeriodRow:
    period: str
    lines: int
    debit_cents: int
    credit_cents: int


@dataclass(frozen=True)
class RoleRow:
    role: str
    rows_seen: int
    masked_rows: int
    sample: tuple[str, ...]


@dataclass(frozen=True)
class Facts:
    planted: bool
    batches: tuple[BatchRow, ...]
    reload_files_loaded: int
    forced_raw_rows: int
    core_rows: int
    periods: tuple[PeriodRow, ...]
    roles: tuple[RoleRow, ...]
    aging: tuple[tuple[str, str], ...]
    reconcile: str | None
    features: tuple[Feature, ...]


def cents(value: int) -> str:
    sign = "-" if value < 0 else ""
    whole, part = divmod(abs(value), 100)
    return f"{sign}{whole:,}.{part:02d}"


def cell(value: object, css: str = "") -> str:
    attr = f' class="{css}"' if css else ""
    return f"<td{attr}>{escape(str(value))}</td>"


def tag(label: str) -> str:
    css = {RAN: "ran", TEXT: "text", NOT_RUN: "not-run"}[label]
    return f'<td><span class="tag {css}">{SYMBOLS[label]} {escape(label)}</span></td>'


def head_cell(text: str) -> str:
    if text.startswith("#"):
        return f'<th scope="col" class="num">{escape(text[1:])}</th>'
    return f'<th scope="col">{escape(text)}</th>'


def region(label: str, caption: str, head: list[str], rows: list[str]) -> str:
    cols = "".join(head_cell(h) for h in head)
    body = "".join(f"<tr>{r}</tr>" for r in rows)
    return (
        f'<div class="scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f"<table><caption>{escape(caption)}</caption>"
        f"<thead><tr>{cols}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def features_table(facts: Facts) -> str:
    rows = [cell(f.name) + tag(f.label) + cell(f.evidence) for f in facts.features]
    return region(
        "Features",
        "Each feature with the label it can carry",
        ["Feature", "Label", "Evidence in this run"],
        rows,
    )


def load_table(facts: Facts) -> str:
    rows = [
        cell(b.name) + cell(b.files_loaded, "num") + cell(b.rows_loaded, "num")
        for b in facts.batches
    ]
    return region(
        "Batches",
        "Batches loaded through the COPY model",
        ["Batch", "#Files loaded", "#Rows loaded"],
        rows,
    )


def balance_table(facts: Facts) -> str:
    rows = []
    for p in facts.periods:
        diff = p.debit_cents - p.credit_cents
        css = "num bad" if diff else "num"
        mark = f"{cents(diff)} (not balanced)" if diff else cents(diff)
        rows.append(
            cell(p.period)
            + cell(p.lines, "num")
            + cell(cents(p.debit_cents), "num")
            + cell(cents(p.credit_cents), "num")
            + cell(mark, css)
        )
    return region(
        "Trial balance",
        "Trial balance by period, amounts in currency units from integer cents",
        ["Period", "#Lines", "#Debit", "#Credit", "#Difference"],
        rows,
    )


def roles_table(facts: Facts) -> str:
    rows = [
        cell(r.role)
        + cell(r.rows_seen, "num")
        + cell(r.masked_rows, "num")
        + cell(", ".join(r.sample))
        for r in facts.roles
    ]
    return region(
        "Roles",
        "What each role sees in created_by (policy bodies run on DuckDB)",
        ["Role", "#Rows seen", "#Masked rows", "Sample of created_by"],
        rows,
    )


def render(facts: Facts) -> str:
    title = "ledgersnow local run report"
    if facts.planted:
        title += " with a planted unbalanced entry"
    aging = ", ".join(f"{days} gives {name}" for days, name in facts.aging)
    reconcile = (
        facts.reconcile or "not run: the Snowpark local testing extra is missing"
    )
    reload_text = (
        f"A second COPY loaded {facts.reload_files_loaded} files. A forced reload "
        f"made RAW hold {facts.forced_raw_rows} rows, and CORE still holds "
        f"{facts.core_rows} rows."
    )
    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escape(title)}</title>",
        f"<style>{CSS}</style></head><body>",
        f"<header><h1>{escape(title)}</h1>",
        f"<p>{escape(FIRST_LINE)}</p>",
        f'<p class="muted">{escape(NOTICE)}</p></header><main>',
        '<h2 id="features">Features and labels</h2>',
        features_table(facts),
        '<h2 id="load">Load and reload safety</h2>',
        load_table(facts),
        f"<p>{escape(reload_text)}</p>",
        '<h2 id="balance">Trial balance</h2>',
        balance_table(facts),
        '<h2 id="roles">Masked and clear values</h2>',
        roles_table(facts),
        '<h2 id="snowpark">Snowpark handlers</h2>',
        f"<p>{escape(reconcile)}</p>",
        f"<p>Aging buckets: {escape(aging)}.</p>",
        "</main><footer>",
        f'<p class="muted">{escape(DISCLAIMER)}</p>',
        f'<p class="muted">{escape(NOTICE)}</p>',
        "</footer></body></html>",
    ]
    return "\n".join(parts) + "\n"
