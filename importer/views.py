"""Thin HTTP views for uploading an HRIS CSV and rendering the import preview."""
from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .services import CSVFormatError, REQUIRED_HEADERS, analyze_csv


@require_http_methods(["GET", "POST"])
def import_preview(request: HttpRequest) -> HttpResponse:
    """Render the CSV upload form and, on POST, analyze the uploaded file."""
    context: dict[str, object] = {
        "required_headers": REQUIRED_HEADERS,
        "result": None,
        "upload_error": None,
        "filename": None,
    }

    if request.method == "GET":
        return render(request, "importer/preview.html", context)

    uploaded_file = request.FILES.get("csv_file")
    if uploaded_file is None:
        context["upload_error"] = "Please select a CSV file before submitting."
        return render(request, "importer/preview.html", context, status=400)

    context["filename"] = uploaded_file.name

    max_size = getattr(settings, "MAX_UPLOAD_SIZE_BYTES", 25 * 1024 * 1024)
    if uploaded_file.size is not None and uploaded_file.size > max_size:
        context["upload_error"] = (
            f"The uploaded file exceeds the {_format_size_limit(max_size)} size limit."
        )
        return render(request, "importer/preview.html", context, status=400)

    try:
        uploaded_file.seek(0)
        result = analyze_csv(uploaded_file.file)
    except CSVFormatError as exc:
        context["upload_error"] = str(exc)
        return render(request, "importer/preview.html", context, status=400)
    except OSError:
        context["upload_error"] = (
            "The uploaded file could not be read. Please try uploading it again."
        )
        return render(request, "importer/preview.html", context, status=400)

    context["result"] = result
    return render(request, "importer/preview.html", context)


def _format_size_limit(size_bytes: int) -> str:
    megabyte = 1024 * 1024
    if size_bytes >= megabyte:
        if size_bytes % megabyte == 0:
            return f"{size_bytes // megabyte} MB"
        return f"{size_bytes / megabyte:.1f} MB"
    return f"{size_bytes:,} bytes"
