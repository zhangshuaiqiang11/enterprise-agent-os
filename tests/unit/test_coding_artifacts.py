import hashlib
import io
from zipfile import ZipFile

import pytest

from packages.storage.coding_artifacts import HTML_KIND, HTML_PROJECT, ZIP_KIND, ZIP_PROJECT, generated_artifact
from packages.storage.file_security import FileValidationError, sniff_and_validate


def test_html_artifact_saves_as_native_html_and_normal_upload_stays_blocked():
    data = b"<!doctype html><html></html>"
    artifact = generated_artifact(HTML_KIND, HTML_PROJECT, data)
    assert artifact.filename == "index.html"
    assert artifact.mime_type == "text/html"
    assert artifact.sha256 == hashlib.sha256(data).hexdigest()
    assert artifact.metadata["object_backend"] == "coding_minio"
    with pytest.raises(FileValidationError):
        sniff_and_validate("index.html", data, "text/html")


def test_zip_artifact_keeps_exact_archive_and_reserved_project():
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("README.md", "# Source")
    data = buf.getvalue()
    assert generated_artifact(ZIP_KIND, ZIP_PROJECT, data).filename == "source.zip"
    with pytest.raises(FileValidationError):
        generated_artifact(ZIP_KIND, HTML_PROJECT, data)
