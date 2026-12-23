"""Data models for HRIS CSV parsing and hierarchy preview analysis.

Pure Python dataclasses with zero framework dependencies so the domain layer
can be unit-tested and reused independently of Django's HTTP stack.
"""
from __future__ import annotations

from dataclasses import dataclass


class CSVFormatError(Exception):
    """Raised when the uploaded file cannot be parsed as a valid HRIS CSV."""


@dataclass(frozen=True, slots=True)
class ParsedRow:
    """A structurally valid, normalized CSV data row prior to identity checks."""

    row_number: int
    employee_id: str
    employee_name: str
    email: str
    manager_id: str
    manager_email: str
    department: str


@dataclass(frozen=True, slots=True)
class RowValidationError:
    """A single row-level validation error referencing a 1-indexed CSV row."""

    row_number: int
    employee_id: str
    category: str  # "structure" | "identity" | "manager"
    message: str


@dataclass(frozen=True, slots=True)
class Employee:
    """An employee accepted for hierarchy analysis after identity validation."""

    row_number: int
    employee_id: str
    employee_name: str
    email: str
    department: str
    manager_id: str | None
    manager_name: str | None
    is_root: bool
    has_manager_error: bool
    in_cycle: bool


@dataclass(frozen=True, slots=True)
class ManagerSummary:
    """A manager and their count of accepted direct reports."""

    employee: Employee
    direct_report_count: int


@dataclass(frozen=True, slots=True)
class ReportingCycle:
    """A directed reporting cycle ordered along employee -> manager edges."""

    members: tuple[Employee, ...]


@dataclass(frozen=True, slots=True)
class ImportPreviewResult:
    """Complete pre-import preview summary produced from an HRIS CSV upload."""

    total_source_rows: int
    accepted_employees: list[Employee]
    rejected_row_count: int
    errors: list[RowValidationError]
    roots: list[Employee]
    managers: list[ManagerSummary]
    cycles: list[ReportingCycle]
    cyclic_employees: list[Employee]
    reporting_relationship_count: int
