#!/usr/bin/env python3
"""Invoice Totals Check - Lite.

A single-file, read-only reconciliation check for invoice / receipt rows that
were already extracted to CSV, TSV or JSON.

What it looks for
-----------------
1. Rounding drift       subtotal + tax is off from the stated total by exactly 0.01
2. Total mismatch       subtotal + tax is off by more than 0.01
3. Duplicate invoice    the same invoice number appears twice with the same total
                        (same number, different total -> conflicting_invoice_id)
4. Currency leak        a non-USD row, or an amount whose symbol (EUR/GBP/JPY)
                        contradicts the currency column
5. Formula injection    a text cell starting with =  +  -  @  TAB  or  CR
6. Missing total        a blank total (subtotal + tax is shown as a suggestion)

Money is parsed with decimal.Decimal (never float), so 0.1 + 0.2 stays 0.30.
The input file is only read; nothing is modified and nothing leaves this machine.

Usage
-----
    python3 invoice_totals_check_lite.py invoices.csv
    python3 invoice_totals_check_lite.py invoices.csv --json
    python3 invoice_totals_check_lite.py invoices.csv --json --out report.json

Exit codes
----------
    0   no issues found
    1   at least one issue found
    2   the input could not be read, or the arguments were invalid

Requires: Python 3.9+ (standard library only).
License: MIT (see LICENSE).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOL_NAME = "invoice-totals-check-lite"
TOOL_VERSION = "1.0.0"

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

# Column synonyms accepted from CSV headers / JSON keys (lower-cased).
FIELD_ALIASES: Dict[str, Tuple[str, ...]] = {
    "date": ("date", "invoice_date", "receipt_date", "transaction_date"),
    "vendor": ("vendor", "merchant", "supplier", "payee", "company"),
    "invoice_no": ("invoice_no", "invoice_no.", "invoice_number", "invoice_id",
                   "invoice", "receipt_no", "receipt_number", "ref", "reference"),
    "description": ("description", "memo", "details", "item", "note"),
    "currency": ("currency", "curr", "ccy"),
    "subtotal": ("subtotal", "sub_total", "sub-total", "net", "net_amount", "amount_ex_tax"),
    "tax": ("tax", "sales_tax", "vat", "gst", "tax_amount"),
    "total": ("total", "total_amount", "amount", "gross", "amount_due", "paid"),
}

MONEY_FIELDS = ("subtotal", "tax", "total")
TEXT_FIELDS = ("date", "vendor", "invoice_no", "description", "currency")

# Leading characters that make a spreadsheet treat a text cell as a formula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
NON_USD_SYMBOLS = {"€": "EUR", "£": "GBP", "¥": "JPY"}
SYMBOL_TO_CODE = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}

_TRAILING_CODE_RE = re.compile(r"^(.*?)\s*([A-Za-z]{3})$")
_LEADING_CODE_RE = re.compile(r"^([A-Za-z]{3})\s+(.*)$")


class CheckError(Exception):
    """Raised when an input file cannot be read or has no usable rows."""


class Row:
    """One invoice / receipt row in canonical form."""

    def __init__(self, row_no: int, source: str, raw: Dict[str, Any]):
        self.row_no = row_no
        self.source = source
        self.raw = raw
        self.values: Dict[str, Any] = {}
        for canonical, aliases in FIELD_ALIASES.items():
            value = None
            for key, candidate in raw.items():
                if key is None:
                    continue
                if str(key).strip().lower() in aliases:
                    value = candidate
                    break
            self.values[canonical] = value

        self.invoice_no = _text(self.values["invoice_no"])
        self.vendor = _text(self.values["vendor"])
        self.currency = (_text(self.values["currency"]) or "USD").upper()
        self.money: Dict[str, Optional[Decimal]] = {}
        self.symbols: Dict[str, Optional[str]] = {}
        self.invalid_money: List[str] = []
        for field in MONEY_FIELDS:
            amount, symbol = parse_money(self.values[field])
            self.money[field] = amount
            self.symbols[field] = symbol
            raw_value = self.values[field]
            if amount is None and _text(raw_value) not in ("", None):
                self.invalid_money.append(field)

        self.flags: List[str] = []
        self.details: List[str] = []
        self.included = True
        self.is_credit_note = False

    def add_flag(self, flag: str, detail: str) -> None:
        self.flags.append(flag)
        self.details.append(detail)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "row": self.row_no,
            "source": self.source,
            "date": self.values["date"],
            "vendor": self.values["vendor"],
            "invoice_no": self.values["invoice_no"],
            "currency": self.currency,
            "subtotal": _dec_str(self.money["subtotal"]),
            "tax": _dec_str(self.money["tax"]),
            "total": _dec_str(self.money["total"]),
            "included_in_total": self.included,
            "flags": list(self.flags),
            "details": list(self.details),
        }


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _dec_str(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else str(value)


def parse_money(value: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """Parse a money cell into (Decimal quantised to cents, currency symbol | None).

    Handles:  1234.56   1,234.56   $1,234.56   USD 250.00   250.00 USD
              €480.00   (24.00)   -24.00      24.00-        blank -> (None, None)
    Anything that cannot be parsed as a Decimal returns (None, None); the caller
    decides whether that is an "invalid_amount" (non-blank) or just a blank.
    """
    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float, Decimal)):
        try:
            dec = Decimal(str(value))
        except InvalidOperation:
            return None, None
        return dec.quantize(CENT, rounding=ROUND_HALF_UP), None

    text = str(value).strip()
    if text == "":
        return None, None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    symbol: Optional[str] = None
    match = re.match(r"^([€£¥$])\s*(.*)$", text)
    if match:
        symbol = match.group(1)
        text = match.group(2).strip()
    else:
        match = re.match(r"^(.*?)\s*([€£¥$])$", text)
        if match:
            symbol = match.group(2)
            text = match.group(1).strip()

    match = _LEADING_CODE_RE.match(text)
    if match and match.group(1).upper() in ("USD", "EUR", "GBP", "JPY"):
        text = match.group(2).strip()
    else:
        match = _TRAILING_CODE_RE.match(text)
        if match and match.group(2).upper() in ("USD", "EUR", "GBP", "JPY"):
            text = match.group(1).strip()

    if text.endswith("-"):
        negative = True
        text = text[:-1].strip()
    if text.startswith("-"):
        negative = True
        text = text[1:].strip()
    elif text.startswith("+"):
        text = text[1:].strip()

    text = text.replace(",", "").replace(" ", "")
    if text == "":
        return None, None
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None, None
    if negative:
        dec = -dec
    return dec.quantize(CENT, rounding=ROUND_HALF_UP), symbol


def read_rows(path: Path) -> List[Row]:
    """Read a .csv / .tsv / .json file into canonical Row objects."""
    if not path.exists():
        raise CheckError(f"File not found: {path}")
    if not path.is_file():
        raise CheckError(f"Not a file: {path}")
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv", ".json"):
        raise CheckError(f"Only .csv, .tsv and .json are supported (got {path.suffix or 'no extension'}): {path}")

    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CheckError(f"Could not read {path}: {exc}") from exc

    records: List[Dict[str, Any]] = []
    if suffix == ".json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CheckError(f"Could not parse {path.name} as JSON: {exc}") from exc
        if isinstance(payload, dict):
            for key in ("invoices", "rows", "records", "items", "data"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if not isinstance(payload, list):
            raise CheckError(f"{path.name}: expected a JSON array of invoice objects")
        for item in payload:
            if isinstance(item, dict):
                records.append(item)
    else:
        delimiter = "\t" if suffix == ".tsv" else ","
        try:
            reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
            for item in reader:
                records.append(dict(item))
        except csv.Error as exc:
            raise CheckError(f"Could not parse {path.name} as CSV: {exc}") from exc

    if not records:
        raise CheckError(f"{path.name}: no invoice rows found")
    return [Row(i + 1, path.name, record) for i, record in enumerate(records)]


def _norm_invoice(no: str) -> str:
    return re.sub(r"\s+", "", no).upper()


def _is_formula_text(value: Any) -> bool:
    if value is None:
        return False
    text = str(value)
    stripped = text.lstrip(" ")
    if stripped == "":
        return False
    return stripped.startswith(FORMULA_PREFIXES)


def check_rows(rows: Sequence[Row]) -> Dict[str, Any]:
    """Run every Lite check over the rows (in file order) and build the report."""
    injection_cells: List[Dict[str, Any]] = []
    credit_notes: List[Dict[str, Any]] = []

    # --- Pass 1: per-row checks -------------------------------------------
    for row in rows:
        # Formula-injection scan over raw text cells.  Numeric cells such as a
        # "-24.00" credit note are numbers, not text, so they are skipped.
        for field in TEXT_FIELDS:
            raw_value = row.values[field]
            if _is_formula_text(raw_value):
                row.add_flag(
                    "csv_injection",
                    f"text cell '{field}' starts with {str(raw_value).lstrip(' ')[:1]!r}: {str(raw_value)[:40]!r}",
                )
                injection_cells.append(
                    {"row": row.row_no, "column": field, "value": str(raw_value)}
                )
        # Money columns: only flag a cell that is NOT a parseable number.
        for field in MONEY_FIELDS:
            raw_value = row.values[field]
            if field in row.invalid_money:
                row.add_flag("invalid_amount", f"'{field}' is not a number: {str(raw_value)[:40]!r}")

        subtotal, tax, total = row.money["subtotal"], row.money["tax"], row.money["total"]

        if total is None:
            if "total" not in row.invalid_money:
                suggestion = ""
                if subtotal is not None and tax is not None:
                    suggestion = f" (subtotal + tax = {subtotal + tax})"
                row.add_flag("missing_total", f"total is blank{suggestion}")
            row.included = False

        if row.invalid_money:
            row.included = False

        if subtotal is not None and tax is not None and total is not None:
            diff = (subtotal + tax) - total
            if abs(diff) == CENT:
                row.add_flag(
                    "rounding_drift",
                    f"subtotal + tax = {subtotal + tax} but total is {total} (off {diff:+})",
                )
            elif abs(diff) > CENT:
                row.add_flag(
                    "total_mismatch",
                    f"subtotal + tax = {subtotal + tax} but total is {total} (off {diff:+})",
                )

        # Currency checks -------------------------------------------------
        if row.currency != "USD":
            row.add_flag("foreign_currency", f"currency is {row.currency} - kept out of the USD total")
            row.included = False
        for field in MONEY_FIELDS:
            symbol = row.symbols[field]
            if symbol and symbol in NON_USD_SYMBOLS:
                implied = NON_USD_SYMBOLS[symbol]
                if implied != row.currency:
                    row.add_flag(
                        "currency_symbol_mismatch",
                        f"'{field}' has a {implied} symbol ({symbol}) but currency column says {row.currency}",
                    )
                    row.included = False
                    break
                # else: symbol agrees with the currency column (already flagged
                # foreign_currency when not USD).

        if total is not None and total < ZERO:
            row.is_credit_note = True
            credit_notes.append(
                {"row": row.row_no, "invoice_no": row.invoice_no, "total": str(total)}
            )

    # --- Pass 2: duplicate / conflicting invoice numbers -------------------
    seen: Dict[str, Row] = {}
    for row in rows:
        key = _norm_invoice(row.invoice_no)
        if not key:
            continue
        first = seen.get(key)
        if first is None:
            seen[key] = row
            continue
        first_total, row_total = first.money["total"], row.money["total"]
        if first_total is not None and row_total is not None and first_total == row_total:
            row.add_flag(
                "duplicate_invoice",
                f"same invoice number and total as row {first.row_no} ({row_total}) - excluded",
            )
        elif first_total is not None and row_total is not None:
            row.add_flag(
                "conflicting_invoice_id",
                f"row {first.row_no} has the same invoice number with total {first_total} - excluded",
            )
        else:
            row.add_flag(
                "duplicate_invoice",
                f"same invoice number as row {first.row_no} - excluded",
            )
        row.included = False

    # --- Summaries ----------------------------------------------------------
    included = [r for r in rows if r.included and r.money["total"] is not None]
    usd_total = sum((r.money["total"] for r in included), ZERO).quantize(CENT)

    issue_events: List[Dict[str, Any]] = []
    by_flag: Dict[str, int] = {}
    for row in rows:
        for flag, detail in zip(row.flags, row.details):
            by_flag[flag] = by_flag.get(flag, 0) + 1
            issue_events.append(
                {
                    "row": row.row_no,
                    "flag": flag,
                    "invoice_no": row.invoice_no,
                    "vendor": row.vendor,
                    "detail": detail,
                }
            )

    excluded_reasons: Dict[str, int] = {}
    excluded_rows = [r for r in rows if not r.included]
    for row in excluded_rows:
        reasons = [f for f in row.flags if f in (
            "duplicate_invoice", "conflicting_invoice_id", "missing_total",
            "invalid_amount", "foreign_currency", "currency_symbol_mismatch",
        )]
        for reason in reasons:
            excluded_reasons[reason] = excluded_reasons.get(reason, 0) + 1

    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "files": sorted({r.source for r in rows}),
        "rows_scanned": len(rows),
        "usd_included_rows": len(included),
        "usd_total": str(usd_total),
        "excluded_rows": len(excluded_rows),
        "excluded_by_reason": excluded_reasons,
        "issue_count": len(issue_events),
        "issues_by_flag": by_flag,
        "issues": issue_events,
        "injection_cells": injection_cells,
        "credit_notes": credit_notes,
        "rows": [r.as_dict() for r in rows],
    }


def _render_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> List[str]:
    widths = [len(str(h)) for h in header]
    for row in rows:
        for i, value in enumerate(row):
            widths[i] = max(widths[i], len(str(value)))

    def render(values: Sequence[str]) -> str:
        parts = [str(v).ljust(widths[i]) for i, v in enumerate(values)]
        return ("  " + "  ".join(parts)).rstrip()

    lines = [render(header), "  " + "  ".join("-" * w for w in widths)]
    lines.extend(render(row) for row in rows)
    return lines


FLAG_ORDER = (
    "total_mismatch",
    "conflicting_invoice_id",
    "duplicate_invoice",
    "csv_injection",
    "missing_total",
    "invalid_amount",
    "rounding_drift",
    "foreign_currency",
    "currency_symbol_mismatch",
)


def format_text(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"Invoice Totals Check - Lite v{report['version']}  (read-only, stdlib only)")
    lines.append("Files: " + ", ".join(report["files"]))
    lines.append("")
    lines.append(
        f"Rows scanned: {report['rows_scanned']}    "
        f"USD rows included: {report['usd_included_rows']}    "
        f"Excluded rows: {report['excluded_rows']}"
    )
    lines.append(f"USD TOTAL (stated totals of included rows): {report['usd_total']}")
    if report["excluded_by_reason"]:
        parts = [f"{k} {v}" for k, v in report["excluded_by_reason"].items()]
        lines.append("  excluded: " + " · ".join(parts))
    lines.append("")

    lines.append(f"ISSUES: {report['issue_count']}")
    if report["issue_count"]:
        counts = report["issues_by_flag"]
        for flag in FLAG_ORDER:
            if counts.get(flag):
                lines.append(f"  {flag:<26} {counts[flag]}")
        for flag, count in counts.items():
            if flag not in FLAG_ORDER:
                lines.append(f"  {flag:<26} {count}")
        lines.append("")
        header = ["Row", "Invoice", "Flag", "Detail"]
        table_rows = []
        for item in report["issues"]:
            table_rows.append(
                [
                    str(item["row"]),
                    item["invoice_no"] or "(blank)",
                    item["flag"],
                    item["detail"],
                ]
            )
        lines.extend(_render_table(header, table_rows))
    else:
        lines.append("  (none)")

    if report["credit_notes"]:
        lines.append("")
        notes = ", ".join(
            f"row {n['row']} {n['invoice_no']} {n['total']}" for n in report["credit_notes"]
        )
        lines.append(f"CREDIT NOTES (negative totals kept numeric, included): {notes}")

    lines.append("")
    if report["issue_count"]:
        lines.append(f"Result: {report['issue_count']} issue(s) across {report['rows_scanned']} row(s).")
    else:
        lines.append(f"Result: 0 issues across {report['rows_scanned']} row(s). USD total {report['usd_total']}.")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="invoice_totals_check_lite.py",
        description=(
            "Read-only reconciliation check for extracted invoice rows "
            "(CSV / TSV / JSON): subtotal + tax vs total, duplicate invoice "
            "numbers, currency leaks and spreadsheet formula-injection cells."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="FILE",
        help="one or more .csv / .tsv / .json invoice files",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="print the report as JSON instead of text",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        help="also write the report to PATH (same format as the printed report)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {TOOL_VERSION}",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    rows: List[Row] = []
    try:
        for name in args.inputs:
            rows.extend(read_rows(Path(name)))
    except CheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = check_rows(rows)

    if args.as_json:
        output = json.dumps(report, indent=2, ensure_ascii=False)
    else:
        output = format_text(report)

    print(output)

    if args.out:
        out_path = Path(args.out)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"error: could not write {out_path}: {exc}", file=sys.stderr)
            return 2

    return 1 if report["issue_count"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
