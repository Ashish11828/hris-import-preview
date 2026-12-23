# HRIS Import Preview

A lightweight, stateless **Django** web application that lets Client Success upload an HRIS CSV export and inspect its data quality, organizational hierarchy, direct-report counts, and reporting cycles before any records are persisted to a database.

## Features

- Browser CSV upload with UTF-8 (with or without BOM) and RFC 4180 quoted-field support.
- Headers accepted in any order (`employee_id`, `employee_name`, `email`, `manager_id`, `manager_email`, `department`).
- Value normalization: trims surrounding whitespace on every field, lowercases `email` and `manager_email`, and preserves case sensitivity on `employee_id` and `manager_id`.
- Pre-import preview displaying:
  - Total source rows (excluding the header);
  - Accepted employees for hierarchy analysis;
  - Row-level validation errors with 1-indexed source row numbers (structural, identity, and manager errors);
  - Root employees (no manager specified);
  - Managers and their direct-report counts;
  - Reporting cycles and the exact employees participating in them (excluding employees that merely report *into* a cycle).
- Graceful handling of malformed uploads (empty files, non-UTF-8/binary files, NUL bytes, broken CSV quoting, missing or duplicate required headers, oversized files).
- Pure-Python domain layer (`importer/services/`) completely decoupled from Django for fast, browser-free testing.

## Project Structure

```text
hris-import-preview/
├── manage.py
├── requirements.txt
├── sample_data/
│   └── sample_hris.csv             # Supplied sample HRIS export
├── config/
│   ├── settings.py                 # Minimal stateless Django config (no DB required)
│   ├── urls.py
│   └── wsgi.py
└── importer/
    ├── urls.py
    ├── views.py                    # Thin HTTP layer (GET form / POST upload)
    ├── templates/importer/
    │   └── preview.html            # Plain semantic HTML + minimal CSS (no JS framework)
    ├── services/                   # Pure Python domain logic (zero Django imports)
    │   ├── models.py               # Slotted immutable dataclasses & CSVFormatError
    │   ├── parser.py               # Streaming UTF-8/BOM CSV parsing & normalization
    │   └── analyzer.py             # Identity checks, manager resolution, iterative cycle detection
    └── tests/
        ├── test_analyzer.py        # Pure unit tests (runnable with or without Django)
        └── test_views.py           # Django HTTP client tests for upload & error handling
```

## Setup and Run Instructions

Requires **Python 3.12+** (compatible with Python 3.10+).

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the development server (no database migrations needed)
python manage.py runserver
```

Open `http://127.0.0.1:8000/` in your browser and upload `sample_data/sample_hris.csv` (or any HRIS CSV matching the contract).

### Expected Output on `sample_data/sample_hris.csv`

- **Total source rows:** 25
- **Accepted employees:** 25 (0 rejected rows)
- **Row-level validation errors:** 2
  - Row 10 (`DIV-1600`, Casey Bell): `manager_id` `DIV-9999` not found among accepted employees.
  - Row 21 (`DIV-1601`, Riley Cooper): conflicting references (`manager_id` `DIV-1100` vs `manager_email` `demo.mateo.rivera@diversio.com` → `DIV-1200`).
- **Root employees:** 1 (`DIV-1001`, Avery Morgan)
- **Managers:** 13 managers across 22 valid reporting relationships (top: `DIV-1001` with 4 direct reports; `DIV-1110` and `DIV-1400` with 3 each)
- **Reporting cycles:** 1 cycle of 3 employees (`DIV-1701` → `DIV-1702` → `DIV-1703` → `DIV-1701`)

## Test Instructions

Run the entire test suite (unit + Django HTTP view tests):

```bash
python manage.py test -v 2
```

Run only the pure-Python parsing and hierarchy unit tests directly without Django:

```bash
python -m unittest importer.tests.test_analyzer -v
```

## Architecture & Pipeline

Data flows through four explicit stages in `importer/services/`:

1. **Streaming Parse & Normalization (`parser.py` → `parse_hris_csv`)**
   - Wraps binary uploads in `io.TextIOWrapper(..., encoding="utf-8-sig", newline="")` so both UTF-8 with BOM and plain UTF-8 decode cleanly without loading duplicate copies of the file into memory.
   - Validates headers in any order, rejects missing/duplicate required headers, NUL bytes, invalid UTF-8, and strict CSV syntax errors with `CSVFormatError`.
   - Emits normalized `ParsedRow` records with 1-indexed line numbers (and records column-count mismatches or blank lines as row-level `structure` errors).
2. **Pass 1 — Identity Validation (`analyzer.py` → `_validate_identities`)**
   - Counts occurrences of every non-empty `employee_id` and normalized `email` across all parsed rows.
   - Rejects rows with missing required fields or **every** row sharing a duplicated `employee_id` or `email`.
   - Builds O(1) lookup tables (`by_id`, `by_email`) exclusively from valid-identity rows so invalid rows never participate in manager lookup or hierarchy analysis.
3. **Pass 2 — Manager Resolution (`analyzer.py` → `_resolve_managers`)**
   - Iterates over accepted employees so manager rows may appear before or after their direct reports.
   - Classifies blank-manager rows as roots; resolves `manager_id`, `manager_email`, or both (requiring both to resolve to the exact same accepted employee); rejects missing, conflicting, and self-managing references.
   - Employees with manager errors remain accepted, do not create a reporting edge, and are not marked as roots (while still being eligible to manage other employees).
4. **Pass 3 — Iterative Cycle Detection (`analyzer.py` → `_detect_cycles`)**
   - Because each employee has at most one manager, the reporting graph is a **functional graph** (out-degree ≤ 1).
   - Uses an **iterative 3-state walk** (`UNVISITED` → `VISITING` → `DONE`) with a per-walk `path` list and `path_index` map.
   - If a walk reaches a node currently marked `VISITING`, slicing `path[path_index[entry]:]` isolates **only** the true cycle members and automatically excludes any prefix ("tail") employees that merely report into the cycle.
   - Because it is completely iterative (no recursion), deep chains of 100,000+ employees never hit Python's recursion limit.

## Time and Space Complexity (Approaching 100,000 Employees)

Let $N$ be the number of source rows, $M \le N$ the number of managers, $E$ the number of validation errors, and $C \le N/2$ the number of distinct reporting cycles:

| Stage | Time Complexity | Space Complexity | Notes |
|---|---|---|---|
| CSV parsing & normalization | $O(N)$ | $O(N)$ | Single streaming pass; slotted `ParsedRow` dataclasses |
| Identity validation | $O(N)$ | $O(N)$ | Two linear scans; duplicate conflict messages slice at most 5 row numbers ($O(1)$ per row) to avoid $O(N^2)$ worst-case formatting |
| Manager resolution | $O(N)$ | $O(N)$ | $O(1)$ average hash lookups in `by_id` and `by_email` |
| Reporting-cycle detection | $O(N + C \log C)$ | $O(N)$ | Every node transitions `UNVISITED → VISITING → DONE` once; zero recursion |
| Output assembly & sorting | $O(N + M \log M + E \log E)$ | $O(N)$ | Managers sorted by `(-direct_report_count, employee_id)`; errors sorted by `row_number` |

**Overall:** $O(N \log N)$ worst-case time (dominated only by sorting managers/errors; the core parsing, validation, and graph algorithms are strictly $O(N)$) and $O(N)$ space.

**Measured local benchmark (100,000 rows, 5.92 MB CSV, including a 1,000-node tail into a 10-node cycle):**
- Wall-clock runtime: **~1.19 seconds**
- Peak Python heap memory (`tracemalloc`): **~91 MB**

## Assumptions and Known Limitations

- **Source row numbering:** Row numbers are 1-indexed matching spreadsheet/editor line numbers (row 1 is the header row; row 2 is the first employee row). Starting line numbers are captured before advancing `csv.reader` so row numbers remain accurate even if an earlier row contains a quoted newline.
- **Email format validation:** Per the CSV contract, `email` is required, trimmed, lowercased, and checked for uniqueness, but no strict RFC 5322 syntax validation is imposed so unconventional internal/test email strings are not unexpectedly rejected.
- **Optional fields:** `employee_name` and `department` are allowed to be blank (rendered as `—` in the preview UI) because only `employee_id` and `email` are specified as required.
- **Extra columns:** If a CSV contains all 6 required headers plus extra columns, the extra columns are ignored; however, individual data rows whose column count does not match the header row are flagged as structural errors (e.g., catching unquoted commas that shift columns).
- **Self-management vs. cycles:** Self-management (`A → A`) is treated as a manager validation error per the manager rules; because it produces no reporting relationship, the employee is not also listed under reporting cycles.
- **Large-file HTML rendering:** While the backend analyzes 100,000 employees in ~1.2s, rendering 100,000 table rows into a single unpaginated HTML page would be slow in a browser. With more time, I would add server-side pagination (or capped preview tables with downloadable CSV error/cycle reports) and stream-backed temporary result caching.
- **Upload size cap:** Uploads are capped at 25 MB (`MAX_UPLOAD_SIZE_BYTES` in `config/settings.py`), which comfortably covers 100,000+ typical HRIS rows while guarding against accidental multi-gigabyte uploads.

## Approximate Time Spent

~45 minutes on implementation, edge-case hardening, automated testing, and 100k-row benchmarking (excluding the video walkthrough).

## AI Tools Used

- Built with assistance from an AI coding agent (Antigravity / Gemini) for scaffolding the Django project, drafting unit/view tests, and verifying edge cases against the CSV contract.
- Notable human review / design adjustments made during implementation:
  - Kept the domain layer (`importer/services/`) strictly free of Django imports and used `DATABASES = {}` so the app stays genuinely stateless with zero migration warnings.
  - Caught and prevented a subtle $O(N^2)$ worst-case bug when formatting duplicate-identity error messages if thousands of rows share the same duplicated ID/email (capped conflict previews to 5 rows in $O(1)$ per row).
  - Added an explicit NUL-byte line guard in `parser.py` because Python 3.11+ relaxed `csv.reader`'s historical NUL-byte error, ensuring binary/UTF-16 uploads still fail cleanly with `CSVFormatError`.
