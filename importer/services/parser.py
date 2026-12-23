"""CSV parsing and normalization for HRIS exports.

Handles UTF-8 files with or without a byte-order mark (BOM), headers in any
order, RFC 4180 quoted values (including embedded commas), and malformed inputs.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import BinaryIO, TextIO

from .models import CSVFormatError, ParsedRow, RowValidationError

REQUIRED_HEADERS: tuple[str, ...] = (
    "employee_id",
    "employee_name",
    "email",
    "manager_id",
    "manager_email",
    "department",
)


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Output of streaming and normalizing a CSV file."""

    total_source_rows: int
    rows: list[ParsedRow]
    structural_errors: list[RowValidationError]


def parse_hris_csv(file_stream: BinaryIO | TextIO) -> ParseResult:
    """Parse an HRIS CSV stream into normalized rows and structural errors.

    Source row numbers are 1-indexed to match spreadsheet and text-editor line
    numbers: row 1 is the header row and row 2 is the first data record.

    Raises:
        CSVFormatError: When the stream is not valid UTF-8, is empty, has
            malformed CSV quoting/NUL bytes, or is missing/duplicating required
            headers.
    """
    wrapper: io.TextIOWrapper | None = None
    if isinstance(file_stream, io.TextIOBase):
        text_stream: TextIO = file_stream
    else:
        # utf-8-sig transparently strips a UTF-8 BOM if present while also
        # decoding plain UTF-8 without a BOM.
        wrapper = io.TextIOWrapper(
            file_stream,
            encoding="utf-8-sig",
            newline="",
            errors="strict",
        )
        text_stream = wrapper

    try:
        return _parse_text_stream(text_stream)
    except UnicodeDecodeError as exc:
        raise CSVFormatError(
            "The uploaded file is not valid UTF-8 text. Please upload a UTF-8 encoded CSV file."
        ) from exc
    except csv.Error as exc:
        raise CSVFormatError(f"Malformed CSV syntax: {exc}") from exc
    finally:
        if wrapper is not None:
            # Detach instead of closing so the caller retains ownership of the
            # underlying stream (e.g., Django's UploadedFile).
            wrapper.detach()


def _iter_validated_lines(text_stream: TextIO):
    """Yield lines from text_stream while rejecting NUL bytes and stripping any BOM."""
    for idx, line in enumerate(text_stream):
        if "\x00" in line:
            raise CSVFormatError(
                "The uploaded file contains NUL bytes and does not appear to be a valid UTF-8 CSV."
            )
        if idx == 0 and line.startswith("\ufeff"):
            line = line.lstrip("\ufeff")
        yield line


def _parse_text_stream(text_stream: TextIO) -> ParseResult:
    reader = csv.reader(_iter_validated_lines(text_stream), strict=True)

    raw_header = next(reader, None)
    if raw_header is None:
        raise CSVFormatError("The uploaded CSV file is empty.")

    headers = [cell.strip() for cell in raw_header]
    if not any(headers):
        raise CSVFormatError("The uploaded CSV file has an empty header row.")

    col_index = _validate_headers(headers)
    expected_columns = len(headers)

    emp_id_idx = col_index["employee_id"]
    name_idx = col_index["employee_name"]
    email_idx = col_index["email"]
    mgr_id_idx = col_index["manager_id"]
    mgr_email_idx = col_index["manager_email"]
    dept_idx = col_index["department"]

    total_source_rows = 0
    rows: list[ParsedRow] = []
    structural_errors: list[RowValidationError] = []

    while True:
        # Capture the 1-indexed starting line before advancing the reader so
        # row numbers stay accurate even if an earlier row had a quoted newline.
        row_start_line = reader.line_num + 1
        raw_row = next(reader, None)
        if raw_row is None:
            break

        total_source_rows += 1

        if len(raw_row) != expected_columns:
            if len(raw_row) == 0:
                message = "Row is blank."
            else:
                message = (
                    f"Expected {expected_columns} column(s) to match the header, "
                    f"but found {len(raw_row)}."
                )
            structural_errors.append(
                RowValidationError(
                    row_number=row_start_line,
                    employee_id="",
                    category="structure",
                    message=message,
                )
            )
            continue

        rows.append(
            ParsedRow(
                row_number=row_start_line,
                # Keep employee IDs case-sensitive; trim whitespace on all values.
                employee_id=raw_row[emp_id_idx].strip(),
                employee_name=raw_row[name_idx].strip(),
                # Lowercase email fields per CSV contract.
                email=raw_row[email_idx].strip().lower(),
                manager_id=raw_row[mgr_id_idx].strip(),
                manager_email=raw_row[mgr_email_idx].strip().lower(),
                department=raw_row[dept_idx].strip(),
            )
        )

    return ParseResult(
        total_source_rows=total_source_rows,
        rows=rows,
        structural_errors=structural_errors,
    )


def _validate_headers(headers: list[str]) -> dict[str, int]:
    """Validate required HRIS headers (in any order) and return column indices."""
    seen: dict[str, int] = {}
    duplicates: list[str] = []

    for idx, name in enumerate(headers):
        if name in seen:
            if name in REQUIRED_HEADERS and name not in duplicates:
                duplicates.append(name)
        else:
            seen[name] = idx

    if duplicates:
        raise CSVFormatError(
            f"Duplicate required CSV header(s): {', '.join(duplicates)}."
        )

    missing = [required for required in REQUIRED_HEADERS if required not in seen]
    if missing:
        raise CSVFormatError(
            f"Missing required CSV header(s): {', '.join(missing)}. "
            f"Expected headers: {', '.join(REQUIRED_HEADERS)}."
        )

    return {required: seen[required] for required in REQUIRED_HEADERS}
