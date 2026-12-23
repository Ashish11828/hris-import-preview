"""HTTP view tests for the HRIS Import Preview Django view."""
from __future__ import annotations

from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

SAMPLE_CSV_PATH = (
    Path(__file__).resolve().parent.parent.parent / "sample_data" / "sample_hris.csv"
)


class ImportPreviewViewTests(SimpleTestCase):
    def test_get_renders_upload_form(self) -> None:
        response = self.client.get(reverse("importer:preview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "HRIS Import Preview")
        self.assertContains(response, 'name="csv_file"')

    def test_post_sample_hris_csv_displays_preview(self) -> None:
        with SAMPLE_CSV_PATH.open("rb") as fh:
            upload = SimpleUploadedFile("sample_hris.csv", fh.read(), content_type="text/csv")

        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "sample_hris.csv")
        # Root employee, quoted accented name, manager errors, and cycle members
        self.assertContains(response, "Avery Morgan")
        self.assertContains(response, "Alvarez, Renée")
        self.assertContains(response, "DIV-1600")
        self.assertContains(response, "DIV-1601")
        self.assertContains(response, "DIV-1701")
        self.assertContains(response, "DIV-1702")
        self.assertContains(response, "DIV-1703")

    def test_post_without_file_returns_400_with_message(self) -> None:
        response = self.client.post(reverse("importer:preview"), {})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Please select a CSV file", status_code=400)

    def test_post_malformed_binary_file_returns_400_cleanly(self) -> None:
        upload = SimpleUploadedFile(
            "corrupt.csv", b"\x89PNG\r\n\x1a\n\xff\xfe", content_type="application/octet-stream"
        )
        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "not valid UTF-8", status_code=400)

    def test_post_missing_headers_returns_400_with_details(self) -> None:
        upload = SimpleUploadedFile("bad_headers.csv", b"id,name\n1,Alice\n", content_type="text/csv")
        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Missing required CSV header", status_code=400)

    @override_settings(MAX_UPLOAD_SIZE_BYTES=1024)
    def test_post_file_over_limit_returns_400(self) -> None:
        upload = SimpleUploadedFile("huge.csv", b"a" * 2048, content_type="text/csv")
        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "1,024 bytes", status_code=400)

    @override_settings(FILE_UPLOAD_MAX_MEMORY_SIZE=100)
    def test_post_temporary_uploaded_file_spilled_to_disk(self) -> None:
        """Ensure disk-backed TemporaryUploadedFile streams cleanly through TextIOWrapper."""
        upload = SimpleUploadedFile(
            "spilled_sample.csv",
            SAMPLE_CSV_PATH.read_bytes(),
            content_type="text/csv",
        )
        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["result"].total_source_rows, 25)
        self.assertContains(response, "spilled_sample.csv")
        self.assertContains(response, "Avery Morgan")

    def test_post_escapes_html_in_csv_values_and_filename(self) -> None:
        csv_bytes = (
            b"employee_id,employee_name,email,manager_id,manager_email,department\n"
            b"E1,<script>alert(1)</script>,e1@example.com,,,<b>Exec</b>\n"
        )
        upload = SimpleUploadedFile(
            "<img src=x>.csv", csv_bytes, content_type="text/csv"
        )
        response = self.client.post(reverse("importer:preview"), {"csv_file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<img src=x>")

    def test_disallowed_http_method_returns_405(self) -> None:
        response = self.client.put(reverse("importer:preview"))
        self.assertEqual(response.status_code, 405)
