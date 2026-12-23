"""HRIS identity validation, manager resolution, and reporting-cycle analysis.

Pipeline overview (all passes run in O(N) time and O(N) space for N rows):
1. Parse & normalize CSV rows (`parse_hris_csv`).
2. Validate employee identity rules (required & globally unique employee_id and
   email). Invalid identity rows are excluded from manager lookup and hierarchy.
3. Resolve manager references across all accepted employees (supporting manager
   rows appearing before or after their reports). Employees with manager errors
   remain accepted but create no reporting edge and are not roots.
4. Detect reporting cycles via an iterative 3-state traversal of the functional
   graph (out-degree <= 1), marking only true cycle members and never employees
   that merely report into a cycle.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import BinaryIO, TextIO

from .models import (
    Employee,
    ImportPreviewResult,
    ManagerSummary,
    ParsedRow,
    ReportingCycle,
    RowValidationError,
)
from .parser import parse_hris_csv

_UNVISITED = 0
_VISITING = 1
_DONE = 2
_MAX_CONFLICT_ROWS_SHOWN = 5


def analyze_csv(file_stream: BinaryIO | TextIO) -> ImportPreviewResult:
    """Parse an HRIS CSV stream and return the complete import preview result."""
    parsed = parse_hris_csv(file_stream)

    (
        valid_rows,
        by_id,
        by_email,
        id_rows,
        email_rows,
        identity_errors,
        rejected_identity_count,
    ) = _validate_identities(parsed.rows)

    (
        manager_of,
        direct_report_counts,
        root_ids,
        manager_error_ids,
        manager_errors,
    ) = _resolve_managers(valid_rows, by_id, by_email, id_rows, email_rows)

    raw_cycles, cyclic_ids = _detect_cycles(manager_of)

    accepted_employees: list[Employee] = []
    emp_by_id: dict[str, Employee] = {}

    for row in valid_rows:
        mgr_id = manager_of.get(row.employee_id)
        mgr_name = by_id[mgr_id].employee_name if mgr_id is not None else None
        employee = Employee(
            row_number=row.row_number,
            employee_id=row.employee_id,
            employee_name=row.employee_name,
            email=row.email,
            department=row.department,
            manager_id=mgr_id,
            manager_name=mgr_name,
            is_root=row.employee_id in root_ids,
            has_manager_error=row.employee_id in manager_error_ids,
            in_cycle=row.employee_id in cyclic_ids,
        )
        accepted_employees.append(employee)
        emp_by_id[employee.employee_id] = employee

    roots = [emp for emp in accepted_employees if emp.is_root]
    managers = sorted(
        (
            ManagerSummary(employee=emp_by_id[mgr_id], direct_report_count=count)
            for mgr_id, count in direct_report_counts.items()
        ),
        key=lambda item: (-item.direct_report_count, item.employee.employee_id),
    )
    cycles = [
        ReportingCycle(members=tuple(emp_by_id[eid] for eid in cycle_ids))
        for cycle_ids in raw_cycles
    ]
    cyclic_employees = [emp for emp in accepted_employees if emp.in_cycle]

    all_errors = sorted(
        parsed.structural_errors + identity_errors + manager_errors,
        key=lambda err: err.row_number,
    )

    return ImportPreviewResult(
        total_source_rows=parsed.total_source_rows,
        accepted_employees=accepted_employees,
        rejected_row_count=len(parsed.structural_errors) + rejected_identity_count,
        errors=all_errors,
        roots=roots,
        managers=managers,
        cycles=cycles,
        cyclic_employees=cyclic_employees,
        reporting_relationship_count=len(manager_of),
    )


def _validate_identities(
    rows: list[ParsedRow],
) -> tuple[
    list[ParsedRow],
    dict[str, ParsedRow],
    dict[str, ParsedRow],
    dict[str, list[int]],
    dict[str, list[int]],
    list[RowValidationError],
    int,
]:
    """Enforce required and unique employee_id and email across all parsed rows.

    Every row sharing a duplicated employee_id or email is rejected so invalid
    identity rows never enter manager lookup or hierarchy analysis.
    """
    id_rows: dict[str, list[int]] = defaultdict(list)
    email_rows: dict[str, list[int]] = defaultdict(list)

    for row in rows:
        if row.employee_id:
            id_rows[row.employee_id].append(row.row_number)
        if row.email:
            email_rows[row.email].append(row.row_number)

    valid_rows: list[ParsedRow] = []
    by_id: dict[str, ParsedRow] = {}
    by_email: dict[str, ParsedRow] = {}
    errors: list[RowValidationError] = []
    rejected_count = 0

    for row in rows:
        row_invalid = False

        if not row.employee_id:
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id="",
                    category="identity",
                    message="Missing required field 'employee_id'.",
                )
            )
            row_invalid = True
        elif len(id_rows[row.employee_id]) > 1:
            other = _format_other_rows(id_rows[row.employee_id], row.row_number)
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id=row.employee_id,
                    category="identity",
                    message=(
                        f"Duplicate employee_id '{row.employee_id}' "
                        f"(also appears on {other})."
                    ),
                )
            )
            row_invalid = True

        if not row.email:
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id=row.employee_id,
                    category="identity",
                    message="Missing required field 'email'.",
                )
            )
            row_invalid = True
        elif len(email_rows[row.email]) > 1:
            other = _format_other_rows(email_rows[row.email], row.row_number)
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id=row.employee_id,
                    category="identity",
                    message=(
                        f"Duplicate email '{row.email}' "
                        f"(also appears on {other})."
                    ),
                )
            )
            row_invalid = True

        if row_invalid:
            rejected_count += 1
        else:
            valid_rows.append(row)
            by_id[row.employee_id] = row
            by_email[row.email] = row

    return (
        valid_rows,
        by_id,
        by_email,
        id_rows,
        email_rows,
        errors,
        rejected_count,
    )


def _resolve_managers(
    valid_rows: list[ParsedRow],
    by_id: dict[str, ParsedRow],
    by_email: dict[str, ParsedRow],
    all_id_rows: dict[str, list[int]],
    all_email_rows: dict[str, list[int]],
) -> tuple[
    dict[str, str],
    Counter[str],
    set[str],
    set[str],
    list[RowValidationError],
]:
    """Resolve manager links for accepted employees via O(1) dictionary lookups."""
    manager_of: dict[str, str] = {}
    direct_report_counts: Counter[str] = Counter()
    root_ids: set[str] = set()
    manager_error_ids: set[str] = set()
    errors: list[RowValidationError] = []

    for row in valid_rows:
        has_id = bool(row.manager_id)
        has_email = bool(row.manager_email)

        if not has_id and not has_email:
            root_ids.add(row.employee_id)
            continue

        mgr_by_id = by_id.get(row.manager_id) if has_id else None
        mgr_by_email = by_email.get(row.manager_email) if has_email else None

        resolved: ParsedRow | None = None
        error_msg: str | None = None

        if has_id and not has_email:
            if mgr_by_id is None:
                error_msg = _missing_manager_message(
                    "manager_id", row.manager_id, all_id_rows
                )
            else:
                resolved = mgr_by_id
        elif has_email and not has_id:
            if mgr_by_email is None:
                error_msg = _missing_manager_message(
                    "manager_email", row.manager_email, all_email_rows
                )
            else:
                resolved = mgr_by_email
        else:
            # Both manager_id and manager_email supplied: both must resolve to
            # the exact same accepted employee.
            if mgr_by_id is None and mgr_by_email is None:
                error_msg = (
                    f"Neither manager_id '{row.manager_id}' nor manager_email "
                    f"'{row.manager_email}' matched an accepted employee."
                )
            elif mgr_by_id is None and mgr_by_email is not None:
                error_msg = (
                    f"manager_id '{row.manager_id}' was not found among accepted "
                    f"employees (while manager_email '{row.manager_email}' "
                    f"matched {_format_employee(mgr_by_email)})."
                )
            elif mgr_by_email is None and mgr_by_id is not None:
                error_msg = (
                    f"manager_email '{row.manager_email}' was not found among "
                    f"accepted employees (while manager_id '{row.manager_id}' "
                    f"matched {_format_employee(mgr_by_id)})."
                )
            elif mgr_by_id is not None and mgr_by_email is not None:
                if mgr_by_id.employee_id != mgr_by_email.employee_id:
                    error_msg = (
                        f"Conflicting manager references: manager_id "
                        f"'{row.manager_id}' ({_format_employee(mgr_by_id)}) and "
                        f"manager_email '{row.manager_email}' "
                        f"({_format_employee(mgr_by_email)}) refer to different "
                        f"employees."
                    )
                else:
                    resolved = mgr_by_id

        if error_msg is not None:
            manager_error_ids.add(row.employee_id)
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id=row.employee_id,
                    category="manager",
                    message=error_msg,
                )
            )
            continue

        assert resolved is not None
        if resolved.employee_id == row.employee_id:
            manager_error_ids.add(row.employee_id)
            errors.append(
                RowValidationError(
                    row_number=row.row_number,
                    employee_id=row.employee_id,
                    category="manager",
                    message="Employee cannot manage themselves.",
                )
            )
            continue

        manager_of[row.employee_id] = resolved.employee_id
        direct_report_counts[resolved.employee_id] += 1

    return manager_of, direct_report_counts, root_ids, manager_error_ids, errors


def _detect_cycles(manager_of: dict[str, str]) -> tuple[list[list[str]], set[str]]:
    """Detect all directed reporting cycles iteratively in O(N) time and space.

    Because every employee has at most one manager (out-degree <= 1), each
    unvisited walk follows a single deterministic chain until it either:
    - terminates at a node with no outgoing edge (root or manager error),
    - reaches an already-completed (`_DONE`) node, or
    - revisits a node currently on this walk (`_VISITING`), which pinpoints
      the exact cycle entry. Only nodes from that entry onward form the cycle;
      any prefix nodes feeding into the cycle are excluded.
    """
    state: dict[str, int] = {}
    raw_cycles: list[list[str]] = []
    cyclic_ids: set[str] = set()

    for start_id in manager_of:
        if state.get(start_id, _UNVISITED) != _UNVISITED:
            continue

        path: list[str] = []
        path_index: dict[str, int] = {}
        curr: str | None = start_id

        while curr is not None and state.get(curr, _UNVISITED) == _UNVISITED:
            state[curr] = _VISITING
            path_index[curr] = len(path)
            path.append(curr)
            curr = manager_of.get(curr)

        if curr is not None and state.get(curr) == _VISITING:
            cycle_slice = path[path_index[curr] :]
            # Rotate cycle so its lexicographically smallest employee_id comes
            # first, keeping output deterministic regardless of CSV row order.
            min_pos = min(range(len(cycle_slice)), key=lambda i: cycle_slice[i])
            canonical_cycle = cycle_slice[min_pos:] + cycle_slice[:min_pos]
            raw_cycles.append(canonical_cycle)
            cyclic_ids.update(canonical_cycle)

        for node in path:
            state[node] = _DONE

    raw_cycles.sort(key=lambda cycle: cycle[0])
    return raw_cycles, cyclic_ids


def _format_other_rows(row_numbers: list[int], current_row: int) -> str:
    """Format conflicting row numbers in O(1) time even for massive duplicates."""
    others: list[int] = []
    for num in row_numbers:
        if num != current_row:
            others.append(num)
            if len(others) == _MAX_CONFLICT_ROWS_SHOWN:
                break

    total_others = len(row_numbers) - 1
    formatted = ", ".join(str(n) for n in others)
    remaining = total_others - len(others)
    if remaining > 0:
        return f"rows {formatted} (and {remaining} more)"
    prefix = "row" if total_others == 1 else "rows"
    return f"{prefix} {formatted}"


def _missing_manager_message(
    field_name: str,
    value: str,
    seen_rows: dict[str, list[int]],
) -> str:
    """Build a clear error message when a referenced manager is not accepted."""
    if value in seen_rows:
        return (
            f"{field_name} '{value}' could not be resolved because matching "
            f"source row(s) failed identity validation."
        )
    return f"{field_name} '{value}' was not found among accepted employees."


def _format_employee(row: ParsedRow) -> str:
    if row.employee_name:
        return f"{row.employee_id} — {row.employee_name}"
    return row.employee_id
