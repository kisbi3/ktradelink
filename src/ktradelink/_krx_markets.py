"""The two Korean markets, and both combined, as each broker names them (ADR 0052, 0053)."""

from ktradelink._account import _rows

# A suffix of the code at Kiwoom, a parameter at Meritz.
KRX_MARKETS = {
    "KRX": {"kiwoom": "", "meritz": "J"},
    "NXT": {"kiwoom": "_NX", "meritz": "NJ"},
    "BROKER_COMPOSITE": {"kiwoom": "_AL", "meritz": "TJ"},
}


def sent_code(broker: str, code: str, venue: str) -> str:
    """The code as the broker receives it. Kiwoom repeats it in its answer."""
    return code + KRX_MARKETS[venue]["kiwoom"] if broker == "kiwoom" else code


def kiwoom_rows(root: dict, field: str) -> list[dict]:
    """The rows of a page. One row of blanks is Kiwoom's answer when it has none."""
    rows = _rows(root, field)
    if len(rows) == 1 and rows[0] and all(value == "" for value in rows[0].values()):
        return []
    return rows
