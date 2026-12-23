"""Unit tests for the pure-Python HRIS CSV parser and hierarchy analyzer."""
from __future__ import annotations

import io
import unittest
from pathlib import Path

from importer.services import CSVFormatError, analyze_csv

SAMPLE_CSV_PATH = (
    Path(__file__).resolve().parent.parent.parent / "sample_data" / "sample_hris.csv"
)


class AnalyzerTests(unittest.TestCase):
    def test_sample_hris_csv_end_to_end(self) -> None:
        """Verify all counts, errors, roots, managers, and cycles on sample_hris.csv."""
        with SAMPLE_CSV_PATH.open("rb") as fh:
            result = analyze_csv(fh)

        self.assertEqual(result.total_source_rows, 25)
        self.assertEqual(len(result.accepted_employees), 25)
        self.assertEqual(result.rejected_row_count, 0)
        self.assertEqual(result.reporting_relationship_count, 22)

        # Roots: only Avery Morgan (DIV-1001)
        self.assertEqual([emp.employee_id for emp in result.roots], ["DIV-1001"])

        # Row-level errors: Row 10 (missing DIV-9999) and Row 21 (conflicting manager)
        self.assertEqual(len(result.errors), 2)
        err_by_row = {err.row_number: err for err in result.errors}
        self.assertIn(10, err_by_row)
        self.assertEqual(err_by_row[10].employee_id, "DIV-1600")
        self.assertEqual(err_by_row[10].category, "manager")
        self.assertIn("DIV-9999", err_by_row[10].message)

        self.assertIn(21, err_by_row)
        self.assertEqual(err_by_row[21].employee_id, "DIV-1601")
        self.assertEqual(err_by_row[21].category, "manager")
        self.assertIn("Conflicting", err_by_row[21].message)

        # Employees with manager errors stay accepted, have no manager, and are not roots.
        emp_by_id = {emp.employee_id: emp for emp in result.accepted_employees}
        for bad_id in ("DIV-1600", "DIV-1601"):
            emp = emp_by_id[bad_id]
            self.assertTrue(emp.has_manager_error)
            self.assertFalse(emp.is_root)
            self.assertIsNone(emp.manager_id)

        # Quoted name with comma + UTF-8 accent & trimmed whitespace rows
        self.assertEqual(emp_by_id["DIV-1412"].employee_name, "Alvarez, Renée")
        self.assertEqual(emp_by_id["DIV-1412"].manager_id, "DIV-1400")
        self.assertEqual(emp_by_id["DIV-1113"].email, "demo.hana.patel@diversio.com")
        self.assertEqual(emp_by_id["DIV-1113"].manager_id, "DIV-1110")

        # Managers and direct-report counts
        counts = {m.employee.employee_id: m.direct_report_count for m in result.managers}
        self.assertEqual(
            counts,
            {
                "DIV-1001": 4,
                "DIV-1110": 3,
                "DIV-1400": 3,
                "DIV-1210": 2,
                "DIV-1310": 2,
                "DIV-1100": 1,
                "DIV-1200": 1,
                "DIV-1300": 1,
                "DIV-1410": 1,
                "DIV-1500": 1,
                "DIV-1701": 1,
                "DIV-1702": 1,
                "DIV-1703": 1,
            },
        )

        # Cycle: DIV-1701 -> DIV-1702 -> DIV-1703 -> DIV-1701
        self.assertEqual(len(result.cycles), 1)
        self.assertEqual(
            [emp.employee_id for emp in result.cycles[0].members],
            ["DIV-1701", "DIV-1702", "DIV-1703"],
        )
        self.assertEqual(
            {emp.employee_id for emp in result.cyclic_employees},
            {"DIV-1701", "DIV-1702", "DIV-1703"},
        )

    def test_utf8_with_bom_and_reordered_headers(self) -> None:
        csv_text = (
            "department,manager_email,email,employee_name,manager_id,employee_id,extra_col\n"
            'Engineering,,CEO@example.com,"Doe, Jane",,E-1,ignored\n'
            'Engineering,ceo@example.com,dev@example.com,"García, José",,E-2,ignored\n'
        )
        bom_bytes = b"\xef\xbb\xbf" + csv_text.encode("utf-8")
        result = analyze_csv(io.BytesIO(bom_bytes))

        self.assertEqual(result.total_source_rows, 2)
        self.assertEqual(len(result.errors), 0)
        self.assertEqual([e.employee_id for e in result.roots], ["E-1"])
        emp_by_id = {e.employee_id: e for e in result.accepted_employees}
        self.assertEqual(emp_by_id["E-1"].employee_name, "Doe, Jane")
        self.assertEqual(emp_by_id["E-1"].email, "ceo@example.com")
        self.assertEqual(emp_by_id["E-2"].employee_name, "García, José")
        self.assertEqual(emp_by_id["E-2"].manager_id, "E-1")

    def test_employee_ids_remain_case_sensitive_while_emails_lowercase(self) -> None:
        csv_text = (
            "employee_id,employee_name,email,manager_id,manager_email,department\n"
            "Emp-1,Alice,ALICE@Example.com,,,Exec\n"
            "emp-1,Bob,bob@example.com,Emp-1,,Eng\n"
            "Emp-2,Carol,carol@example.com,EMP-1,,Eng\n"
            "Emp-3,Dan,dan@example.com,,alice@EXAMPLE.com,Eng\n"
        )
        result = analyze_csv(io.StringIO(csv_text))

        # Emp-1 and emp-1 are distinct case-sensitive IDs, so all 4 are accepted.
        self.assertEqual(len(result.accepted_employees), 4)
        emp_by_id = {e.employee_id: e for e in result.accepted_employees}
        self.assertEqual(emp_by_id["emp-1"].manager_id, "Emp-1")
        self.assertEqual(emp_by_id["Emp-3"].manager_id, "Emp-1")

        # Emp-2 references EMP-1 (wrong case) -> manager error.
        self.assertTrue(emp_by_id["Emp-2"].has_manager_error)
        self.assertIsNone(emp_by_id["Emp-2"].manager_id)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].row_number, 4)

    def test_duplicate_and_missing_identities_are_excluded_from_lookup(self) -> None:
        csv_text = (
            "employee_id,employee_name,email,manager_id,manager_email,department\n"
            "E1,First Dup ID,first@example.com,,,Eng\n"
            " E1 ,Second Dup ID,second@example.com,,,Eng\n"
            "E3,First Dup Email,dup@example.com,,,Eng\n"
            "E4,Second Dup Email, DUP@EXAMPLE.COM ,,,Eng\n"
            ",Missing ID,noid@example.com,,,Eng\n"
            "E6,Missing Email,   ,,,Eng\n"
            "E7,Valid Root,root@example.com,,,Exec\n"
            "E8,Points To Dup ID,e8@example.com,E1,,Eng\n"
            "E9,Points To Dup Email,e9@example.com,,first@example.com,Eng\n"
            "E10,Valid Report,e10@example.com,E7,,Eng\n"
        )
        result = analyze_csv(io.StringIO(csv_text))

        self.assertEqual(result.total_source_rows, 10)
        self.assertEqual(result.rejected_row_count, 6)
        self.assertEqual(
            [e.employee_id for e in result.accepted_employees],
            ["E7", "E8", "E9", "E10"],
        )
        self.assertEqual([e.employee_id for e in result.roots], ["E7"])

        # E8 and E9 referenced invalid identity rows (E1 and first@example.com)
        # and must fail manager lookup because rejected rows do not participate.
        manager_errors = [e for e in result.errors if e.category == "manager"]
        self.assertEqual([e.row_number for e in manager_errors], [9, 10])
        self.assertEqual([e.employee_id for e in manager_errors], ["E8", "E9"])

        # Identity errors reported for rows 2, 3, 4, 5, 6, 7
        identity_error_rows = [e.row_number for e in result.errors if e.category == "identity"]
        self.assertEqual(identity_error_rows, [2, 3, 4, 5, 6, 7])

    def test_manager_error_rules_and_self_management(self) -> None:
        csv_text = (
            "employee_id,employee_name,email,manager_id,manager_email,department\n"
            "E1,Root,root@example.com,,,Exec\n"
            "E2,Self By ID,e2@example.com,E2,,Eng\n"
            "E3,Self By Email,e3@example.com,,E3@example.com,Eng\n"
            "E4,Self By Both,e4@example.com,E4,e4@example.com,Eng\n"
            "E5,Both Missing,e5@example.com,NOPE,nope@example.com,Eng\n"
            "E6,ID Missing Email Found,e6@example.com,NOPE,root@example.com,Eng\n"
            "E7,ID Found Email Missing,e7@example.com,E1,nope@example.com,Eng\n"
            "E8,Reports To Broken Manager,e8@example.com,E2,,Eng\n"
        )
        result = analyze_csv(io.StringIO(csv_text))

        # All 8 rows have valid identities and are accepted.
        self.assertEqual(len(result.accepted_employees), 8)
        # Only E1 is a root; E2..E7 have manager errors and are NOT roots.
        self.assertEqual([e.employee_id for e in result.roots], ["E1"])
        # E8 validly reports to E2 (who remains accepted despite E2's manager error).
        emp_by_id = {e.employee_id: e for e in result.accepted_employees}
        self.assertEqual(emp_by_id["E8"].manager_id, "E2")
        self.assertEqual(result.reporting_relationship_count, 1)
        self.assertEqual(
            [(m.employee.employee_id, m.direct_report_count) for m in result.managers],
            [("E2", 1)],
        )
        # Self-management is a manager error, NOT a reporting cycle.
        self.assertEqual(result.cycles, [])
        self.assertEqual(result.cyclic_employees, [])
        self.assertEqual([e.row_number for e in result.errors], [3, 4, 5, 6, 7, 8])

    def test_reporting_cycles_exclude_tails_reporting_into_cycle(self) -> None:
        """Employees reporting into a cycle must NOT be classified as cyclic."""
        csv_text = (
            "employee_id,employee_name,email,manager_id,manager_email,department\n"
            # Tail chain: T1 -> T2 -> C1
            "T1,Tail One,t1@example.com,T2,,Eng\n"
            "T2,Tail Two,t2@example.com,C1,,Eng\n"
            # Another tail feeding into C2: T3 -> C2
            "T3,Tail Three,t3@example.com,C2,,Eng\n"
            # Cycle 1: C1 -> C2 -> C3 -> C1
            "C1,Cycle One,c1@example.com,C2,,Eng\n"
            "C2,Cycle Two,c2@example.com,C3,,Eng\n"
            "C3,Cycle Three,c3@example.com,C1,,Eng\n"
            # Disjoint 2-node cycle: A <-> B
            "A,Cycle A,a@example.com,B,,Ops\n"
            "B,Cycle B,b@example.com,A,,Ops\n"
            # Normal acyclic tree: L1 -> R1
            "R1,Root One,r1@example.com,,,Exec\n"
            "L1,Leaf One,l1@example.com,R1,,Exec\n"
        )
        result = analyze_csv(io.StringIO(csv_text))

        self.assertEqual(len(result.errors), 0)
        self.assertEqual(len(result.cycles), 2)
        self.assertEqual(
            [[m.employee_id for m in c.members] for c in result.cycles],
            [["A", "B"], ["C1", "C2", "C3"]],
        )
        self.assertEqual(
            {e.employee_id for e in result.cyclic_employees},
            {"A", "B", "C1", "C2", "C3"},
        )

        # Verify tails T1, T2, T3 are explicitly NOT marked cyclic.
        emp_by_id = {e.employee_id: e for e in result.accepted_employees}
        for non_cyclic in ("T1", "T2", "T3", "R1", "L1"):
            self.assertFalse(emp_by_id[non_cyclic].in_cycle, non_cyclic)

    def test_malformed_uploads_and_structural_row_errors(self) -> None:
        # Empty file
        with self.assertRaises(CSVFormatError):
            analyze_csv(io.BytesIO(b""))

        # Invalid UTF-8 bytes
        with self.assertRaises(CSVFormatError):
            analyze_csv(io.BytesIO(b"\xff\xfe\x00\x01"))

        # NUL byte inside CSV (e.g. binary or UTF-16 file)
        with self.assertRaises(CSVFormatError):
            analyze_csv(
                io.BytesIO(
                    b"employee_id,employee_name,email,manager_id,manager_email,department\n"
                    b"E1,Bad\x00Name,e1@example.com,,,Eng\n"
                )
            )

        # Malformed quote syntax under strict CSV parsing
        with self.assertRaises(CSVFormatError):
            analyze_csv(
                io.StringIO(
                    'employee_id,employee_name,email,manager_id,manager_email,department\n'
                    'E1,"Broken"Quote,e1@example.com,,,Eng\n'
                )
            )

        # Missing required headers
        with self.assertRaises(CSVFormatError) as ctx:
            analyze_csv(io.StringIO("employee_id,email\nE1,a@b.com\n"))
        self.assertIn("Missing required CSV header", str(ctx.exception))

        # Duplicate required header
        with self.assertRaises(CSVFormatError) as ctx:
            analyze_csv(
                io.StringIO(
                    "employee_id,employee_id,employee_name,email,manager_id,manager_email,department\n"
                )
            )
        self.assertIn("Duplicate required CSV header", str(ctx.exception))

        # Header-only CSV is valid with 0 rows
        empty_result = analyze_csv(
            io.StringIO(
                "employee_id,employee_name,email,manager_id,manager_email,department\n"
            )
        )
        self.assertEqual(empty_result.total_source_rows, 0)
        self.assertEqual(empty_result.accepted_employees, [])
        self.assertEqual(empty_result.errors, [])

        # Wrong column count (unquoted comma) & blank line produce row-level errors
        bad_rows_csv = (
            "employee_id,employee_name,email,manager_id,manager_email,department\n"
            "E1,Root,root@example.com,,,Exec\n"
            "E2,Unquoted, Comma,e2@example.com,E1,,Eng\n"
            "\n"
            "E3,Valid,e3@example.com,E1,,Eng\n"
        )
        result = analyze_csv(io.StringIO(bad_rows_csv))
        self.assertEqual(result.total_source_rows, 4)
        self.assertEqual(result.rejected_row_count, 2)
        self.assertEqual([e.employee_id for e in result.accepted_employees], ["E1", "E3"])
        self.assertEqual(
            [(e.row_number, e.category) for e in result.errors],
            [(3, "structure"), (4, "structure")],
        )

    def test_deep_chain_and_large_cycle_avoid_recursion_error(self) -> None:
        """Iterative cycle detection must handle chains far deeper than Python's recursion limit."""
        lines = ["employee_id,employee_name,email,manager_id,manager_email,department"]
        # 2,000-node cycle: CYC-0 -> CYC-1 -> ... -> CYC-1999 -> CYC-0
        cycle_size = 2000
        for i in range(cycle_size):
            nxt = (i + 1) % cycle_size
            lines.append(f"CYC-{i},User {i},c{i}@example.com,CYC-{nxt},,Research")

        # 3,000-node tail feeding into CYC-0: TAIL-2999 -> ... -> TAIL-0 -> CYC-0
        tail_size = 3000
        for i in range(tail_size):
            mgr = "CYC-0" if i == 0 else f"TAIL-{i - 1}"
            lines.append(f"TAIL-{i},Tail {i},t{i}@example.com,{mgr},,Ops")

        result = analyze_csv(io.StringIO("\n".join(lines) + "\n"))

        self.assertEqual(result.total_source_rows, cycle_size + tail_size)
        self.assertEqual(len(result.errors), 0)
        self.assertEqual(len(result.cycles), 1)
        self.assertEqual(len(result.cyclic_employees), cycle_size)
        self.assertTrue(all(e.employee_id.startswith("CYC-") for e in result.cyclic_employees))
        self._assert_invariants(result)

    def test_crlf_bom_escaped_quotes_and_multiline_quoted_values(self) -> None:
        raw_bytes = (
            b"\xef\xbb\xbf"
            b"employee_id,employee_name,email,manager_id,manager_email,department\r\n"
            b'E1,"Line 1\r\nLine 2",e1@example.com,,,Exec\r\n'
            b'E2,"O""Brien, Pat",e2@example.com,E1,,Eng\r\n'
            b"E3,Broken Ref,e3@example.com,MISSING,,Eng"
        )
        result = analyze_csv(io.BytesIO(raw_bytes))

        self._assert_invariants(result)
        self.assertEqual(result.total_source_rows, 3)
        emp_by_id = {e.employee_id: e for e in result.accepted_employees}
        self.assertEqual(emp_by_id["E1"].row_number, 2)
        self.assertEqual(emp_by_id["E1"].employee_name, "Line 1\r\nLine 2")
        # Physical line 4 because E1's quoted name spanned lines 2 and 3.
        self.assertEqual(emp_by_id["E2"].row_number, 4)
        self.assertEqual(emp_by_id["E2"].employee_name, 'O"Brien, Pat')
        self.assertEqual(emp_by_id["E2"].manager_id, "E1")
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].row_number, 5)

    def test_bom_edge_cases_and_unclosed_quote_at_eof(self) -> None:
        # BOM-only file
        with self.assertRaises(CSVFormatError):
            analyze_csv(io.BytesIO(b"\xef\xbb\xbf"))

        # BOM + blank lines only
        with self.assertRaises(CSVFormatError):
            analyze_csv(io.BytesIO(b"\xef\xbb\xbf\r\n\r\n"))

        # Whitespace-only file
        with self.assertRaises(CSVFormatError):
            analyze_csv(io.BytesIO(b"   \n"))

        # Unclosed quote at EOF
        with self.assertRaises(CSVFormatError):
            analyze_csv(
                io.StringIO(
                    'employee_id,employee_name,email,manager_id,manager_email,department\n'
                    'E1,"Unclosed quote,e1@example.com,,,Eng\n'
                )
            )

        # BOM immediately preceding a quoted header on TextIO
        text_with_bom_and_quoted_header = (
            '\ufeff"employee_id",employee_name,email,manager_id,manager_email,department\n'
            "E1,Alice,alice@example.com,,,Exec\n"
        )
        result = analyze_csv(io.StringIO(text_with_bom_and_quoted_header))
        self._assert_invariants(result)
        self.assertEqual([e.employee_id for e in result.roots], ["E1"])

    def test_cycle_detection_is_independent_of_row_order(self) -> None:
        """Whether tails appear before or after cycle rows, results must be identical."""
        header = "employee_id,employee_name,email,manager_id,manager_email,department\n"
        cycle_rows = (
            "C1,Cycle 1,c1@example.com,C2,,Research\n"
            "C2,Cycle 2,c2@example.com,C3,,Research\n"
            "C3,Cycle 3,c3@example.com,C1,,Research\n"
        )
        tail_rows = (
            "T1,Tail 1,t1@example.com,C1,,Research\n"
            "T2,Tail 2,t2@example.com,C1,,Research\n"
            "T3,Tail 3,t3@example.com,T2,,Research\n"
        )

        res_tails_first = analyze_csv(io.StringIO(header + tail_rows + cycle_rows))
        res_cycle_first = analyze_csv(io.StringIO(header + cycle_rows + tail_rows))

        for res in (res_tails_first, res_cycle_first):
            self._assert_invariants(res)
            self.assertEqual(
                [[m.employee_id for m in c.members] for c in res.cycles],
                [["C1", "C2", "C3"]],
            )
            self.assertEqual(
                {e.employee_id for e in res.cyclic_employees},
                {"C1", "C2", "C3"},
            )
            counts = {m.employee.employee_id: m.direct_report_count for m in res.managers}
            # C1 receives reports from C3, T1, and T2 (3 direct reports total).
            self.assertEqual(counts, {"C1": 3, "C2": 1, "C3": 1, "T2": 1})

    def test_boundary_org_shapes_and_overlapping_duplicate_invariants(self) -> None:
        header = "employee_id,employee_name,email,manager_id,manager_email,department\n"

        # 1. Multiple roots (one with reports, one solo) + blank optional fields
        multi_root = analyze_csv(
            io.StringIO(
                header
                + "R1,,r1@example.com,,,\n"
                + "R2,Co-CEO,r2@example.com,,,Exec\n"
                + "E1,Report,e1@example.com,R1,,\n"
            )
        )
        self._assert_invariants(multi_root)
        self.assertEqual([e.employee_id for e in multi_root.roots], ["R1", "R2"])
        self.assertEqual(
            [(m.employee.employee_id, m.direct_report_count) for m in multi_root.managers],
            [("R1", 1)],
        )

        # 2. Overlapping duplicate ID and duplicate email on the same row counts as 1 rejected row
        overlap = analyze_csv(
            io.StringIO(
                header
                + "E1,One,dup@example.com,,,Eng\n"
                + "E1,Two,DUP@example.com,,,Eng\n"
                + "E2,Three,e2@example.com,E1,dup@example.com,Eng\n"
            )
        )
        self._assert_invariants(overlap)
        self.assertEqual(overlap.rejected_row_count, 2)
        self.assertEqual([e.employee_id for e in overlap.accepted_employees], ["E2"])
        self.assertEqual(len(overlap.errors), 5)  # 2 errors each for rows 2 & 3 + 1 manager error on row 4

    def _assert_invariants(self, result) -> None:
        """Verify structural invariants that must hold for every valid preview."""
        self.assertEqual(
            len(result.accepted_employees) + result.rejected_row_count,
            result.total_source_rows,
        )
        manager_error_count = sum(
            1 for emp in result.accepted_employees if emp.has_manager_error
        )
        self.assertEqual(
            len(result.roots) + manager_error_count + result.reporting_relationship_count,
            len(result.accepted_employees),
        )
        self.assertEqual(
            sum(m.direct_report_count for m in result.managers),
            result.reporting_relationship_count,
        )


if __name__ == "__main__":
    unittest.main()
