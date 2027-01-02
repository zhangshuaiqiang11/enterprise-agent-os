"""Formats reserved for server-generated Coding Agent artifacts."""

import hashlib

from packages.storage.file_security import FileValidationError, SniffedFile

HTML_KIND = "studio-static-web-v2"
ZIP_KIND = "studio-coding-source-v2"
HTML_PROJECT = "studio-static-web"
ZIP_PROJECT = "studio-coding-source"
RUNTIME_KIND = "studio-coding-runtime-v1"
RUNTIME_PROJECT = "studio-coding-runtime"
HTML_LIMIT = 96 * 1024
ZIP_LIMIT = 384 * 1024
RUNTIME_LIMIT = 48 * 1024 * 1024

FORMATS = {
    HTML_KIND: (HTML_PROJECT, "index.html", ".html", "text", "text/html", HTML_LIMIT),
    ZIP_KIND: (ZIP_PROJECT, "source.zip", ".zip", "document", "application/zip", ZIP_LIMIT),
    RUNTIME_KIND: (RUNTIME_PROJECT, "runtime.tgz", ".tgz", "document", "application/gzip", RUNTIME_LIMIT),
}
CODING_PROJECTS = frozenset(settings[0] for settings in FORMATS.values())


def generated_artifact(kind: str, project: str, data: bytes) -> SniffedFile:
    expected_project, filename, extension, media, mime, limit = FORMATS[kind]
    if expected_project != project or not data or len(data) > limit:
        raise FileValidationError("INVALID_CODING_ARTIFACT", "制品类型或大小不符合要求。", 422)
    header = {
        HTML_KIND: b"<!doctype html>",
        ZIP_KIND: b"PK\x03\x04",
        RUNTIME_KIND: b"\x1f\x8b",
    }[kind]
    if not data.startswith(header):
        raise FileValidationError("INVALID_CODING_ARTIFACT", "制品文件头不符合要求。", 422)
    return SniffedFile(
        filename, extension, media, mime, len(data), hashlib.sha256(data).hexdigest(),
        {"artifact_kind": kind, "object_backend": "coding_minio"},
    )
