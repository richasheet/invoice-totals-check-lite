# Invoice Totals Check - Lite

A tiny, read-only reconciliation checker for invoice and receipt rows that are
already in CSV, TSV or JSON. One Python file, standard library only. Point it
at an export and it lists every row whose **subtotal + tax** does not match
the stated **total**, every **duplicate invoice number**, every **currency
leak**, and every text cell that would be read as a **spreadsheet formula**.

No uploads, no account, no telemetry. The input file is opened read-only and is
never modified.

---

## What it checks

| Flag | Meaning |
|---|---|
| `rounding_drift` | `subtotal + tax` is off from the stated total by exactly `0.01` (per-line tax rounding, ROUND_HALF_UP vs banker's rounding, float storage) |
| `total_mismatch` | `subtotal + tax` is off by more than `0.01` |
| `duplicate_invoice` | the same invoice number appears again with the same total (excluded from the total) |
| `conflicting_invoice_id` | the same invoice number appears with a different total (excluded until reviewed) |
| `foreign_currency` | currency is not USD — kept out of the USD total, never converted |
| `currency_symbol_mismatch` | an amount carries a `€`, `£` or `¥` symbol while the currency column says USD |
| `csv_injection` | a text cell starts with `=`, `+`, `-`, `@`, TAB or CR (also after leading spaces) |
| `missing_total` | the total is blank — `subtotal + tax` is shown as a suggestion, the row is excluded |
| `invalid_amount` | a money cell that is not a number (excluded) |

Negative totals (`-24.00`, `(24.00)`, `24.00-`) are treated as **numbers**
(credit notes). They are never counted as formula injection, and they reduce
the total like any other number.

- **Clean text report** by default, `--json` for a machine-readable report, `--out PATH` to write it to a file.
- **Script-friendly exit codes:** `0` = no issues, `1` = at least one issue, `2` = the input could not be read.
- **Exact cents.** All money is parsed with `decimal.Decimal`, never float — so `0.10 + 0.20 = 0.30` and `0.01` really means one cent.

## Quickstart

```bash
python3 invoice_totals_check_lite.py sample_invoices_demo.csv
```

Other ways to call it:

```bash
python3 invoice_totals_check_lite.py sample_invoices_demo.json --json
python3 invoice_totals_check_lite.py invoices.csv --json --out report.json
python3 invoice_totals_check_lite.py q1.csv q2.csv --out report.txt
```

## Sample output

Real output of the quickstart command above on the included
`sample_invoices_demo.csv` (a synthetic file whose seeded issues are
intentional):

```text
Invoice Totals Check - Lite v1.0.0  (read-only, stdlib only)
Files: sample_invoices_demo.csv

Rows scanned: 16    USD rows included: 11    Excluded rows: 5
USD TOTAL (stated totals of included rows): 967.26
  excluded: duplicate_invoice 1 · foreign_currency 1 · conflicting_invoice_id 1 · missing_total 1 · currency_symbol_mismatch 1

ISSUES: 9
  total_mismatch             1
  conflicting_invoice_id     1
  duplicate_invoice          1
  csv_injection              2
  missing_total              1
  rounding_drift             1
  foreign_currency           1
  currency_symbol_mismatch   1

  Row  Invoice       Flag                      Detail
  ---  ------------  ------------------------  -------------------------------------------------------------
  5    CC-0413       rounding_drift            subtotal + tax = 35.73 but total is 35.74 (off -0.01)
  6    BF-1180       total_mismatch            subtotal + tax = 259.20 but total is 269.20 (off -10.00)
  7    PH-2026-0117  duplicate_invoice         same invoice number and total as row 2 (250.00) - excluded
  9    FJ-2026-118   foreign_currency          currency is EUR - kept out of the USD total
  10   VT-2210       conflicting_invoice_id    row 8 has the same invoice number with total 74.52 - excluded
  11   DL-0207       missing_total             total is blank (subtotal + tax = 194.40)
  14   ADJ-0001      csv_injection             text cell 'vendor' starts with '=': '=SUM(A2:A9) Adjustment'
  15   QC-0099       csv_injection             text cell 'vendor' starts with '+': '+Quick Cash Couriers'
  16   AD-2214       currency_symbol_mismatch  'total' has a EUR symbol (€) but currency column says USD

CREDIT NOTES (negative totals kept numeric, included): row 12 CN-1002 -24.00

Result: 9 issue(s) across 16 row(s).
```

The JSON sample (`sample_invoices_demo.json`) gives the same result in JSON
form: 5 rows → 4 included → USD total **397.62** → 3 issues
(`rounding_drift` 1, `duplicate_invoice` 1, `total_mismatch` 1).

### JSON output (shape)

```json
{
  "tool": "invoice-totals-check-lite",
  "version": "1.0.0",
  "files": ["sample_invoices_demo.csv"],
  "rows_scanned": 16,
  "usd_included_rows": 11,
  "usd_total": "967.26",
  "excluded_rows": 5,
  "excluded_by_reason": {"duplicate_invoice": 1, "foreign_currency": 1, "conflicting_invoice_id": 1, "missing_total": 1, "currency_symbol_mismatch": 1},
  "issue_count": 9,
  "issues_by_flag": {"total_mismatch": 1, "conflicting_invoice_id": 1, "duplicate_invoice": 1, "csv_injection": 2, "missing_total": 1, "rounding_drift": 1, "foreign_currency": 1, "currency_symbol_mismatch": 1},
  "issues": [
    {"row": 5, "flag": "rounding_drift", "invoice_no": "CC-0413", "vendor": "Copperleaf Cafe", "detail": "subtotal + tax = 35.73 but total is 35.74 (off -0.01)"}
  ],
  "injection_cells": [
    {"row": 14, "column": "vendor", "value": "=SUM(A2:A9) Adjustment"}
  ],
  "credit_notes": [{"row": 12, "invoice_no": "CN-1002", "total": "-24.00"}],
  "rows": []
}
```

## Included files

| File | Purpose |
|---|---|
| `invoice_totals_check_lite.py` | The checker (single file, Python 3.9+, standard library only) |
| `sample_invoices_demo.csv` | Synthetic 16-row CSV with intentional issues (fictional vendors, amounts and dates) |
| `sample_invoices_demo.json` | Synthetic 5-row JSON export with a rounding drift, a duplicate and a mismatch |
| `README.md` | This file |
| `LICENSE` | MIT License |
| `.gitignore` | Ignores Python caches and OS clutter |

## Requirements

- Python 3.9 or newer — **no packages to install** (standard library only)
- Any operating system (Windows, macOS, Linux)
- Accepted inputs: `.csv`, `.tsv`, `.json` (a JSON array of objects, or `{"invoices": [...]}`)

Column names are matched case-insensitively, with common synonyms:
`vendor` / `merchant` / `supplier` / `payee`, `invoice_no` / `invoice_number` /
`invoice_id` / `receipt_no` / `ref`, `subtotal` / `sub_total` / `net`, `tax` /
`sales_tax` / `vat` / `gst`, `total` / `total_amount` / `amount` / `gross` /
`paid`, `currency` / `ccy`, `date`, `description` / `memo`.

## How it works (short version)

1. Each money cell is parsed to an exact `Decimal` rounded half-up to the cent.
   `$1,234.56`, `USD 250.00`, `250.00 USD`, `€480.00`, `(24.00)`, `24.00-` are
   all understood; a symbol is remembered separately from the number.
2. `subtotal + tax` is compared with `total`: an exact `0.01` difference is
   `rounding_drift`, anything larger is `total_mismatch`.
3. Invoice numbers are normalised (trimmed, spaces removed, upper-cased) and
   the second and later occurrences are matched against the first: same total →
   `duplicate_invoice`, different total → `conflicting_invoice_id`. Both are
   kept out of the total.
4. A row is left out of the USD total when its currency is not USD, when an
   amount symbol contradicts the currency column, when the total is blank or
   not a number, or when it is a duplicate / conflict. Drift and mismatch rows
   stay in at their stated total but are flagged for review.
5. Every text cell is checked for the six spreadsheet formula prefixes. A
   numeric cell such as `-24.00` is a number and is skipped.

This is a heuristic checker, not an accounting verdict. Treat each flag as a
prompt to look at the row.

## Limitations / What's NOT included

The Lite edition only checks rows that are **already extracted** to CSV/TSV/JSON.
It does not read PDFs, HTML invoices, Markdown or plain-text receipts, and it
does not repair anything. The full paid **Invoice & Receipt Batch Extractor
Kit ($24)** adds the rest of the pipeline:

- **Batch extraction** from a folder of CSV/TSV, TXT, MD, HTML, JSON and
  text-layer PDF receipts and invoices into one normalised record set.
- **Schedule C categorisation** (18 expense categories + 1099-NEC / 1099-INT
  income forms) with editable keyword rules and the 50% meals limit.
- **Fuzzy duplicate detection** across vendor-name variants (same vendor + date + amount),
  not only exact invoice numbers.
- **Report export** — ledger, income, category summary, other currencies,
  Review Needed list and a markdown report, with a CSV formula-injection guard
  on every exported text cell.
- **14-check verification report** that re-reads the exported files and proves
  the totals reconcile, plus an agent `SKILL.md` for Claude Code, Codex, Cursor
  and Claude Desktop.

Also not in the Lite checker:

- `.xlsx` / `.xls` workbooks (export to CSV first) and scanned PDFs (no text layer).
- Currency conversion — non-USD rows are kept separate, never converted.
- Tax advice of any kind.

## License

MIT - see [LICENSE](LICENSE).

---

If you want the complete extract-and-reconcile toolkit with batch parsing, Schedule C categories and the verification report, the paid kit ($24) is here: https://4622128285302.gumroad.com/l/invoice-receipt-batch-extractor-kit

More small local-first tools from the same maker are on Apify: https://apify.com/richasheet/listing-image-ai-auditor
