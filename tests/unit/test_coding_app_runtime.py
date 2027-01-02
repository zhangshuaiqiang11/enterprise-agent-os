import io
import json
import tarfile
import zipfile

import pytest

from opensandbox.models import WriteEntry

from packages.sandbox.coding_app_runtime import (
    CodingRuntimeError,
    _source_entries,
    _stage_files,
    _validate_runtime_bundle,
)


def source_zip(*, api_source='fetch("/api/items")', extra=()):
    entries = {
        "frontend/index.html": "<!doctype html>",
        "frontend/package.json": json.dumps({"scripts": {"build": "vite build", "preview": "vite preview"}}),
        "frontend/src/api.ts": api_source,
        "backend/app/main.py": "app = None\n",
        "backend/requirements.txt": "fastapi==1\nuvicorn==1\n",
        "contracts/openapi.json": json.dumps({"paths": {"/api/items": {"get": {}}}}),
        "frontend/vite.config.ts": "export default {}\n",
        "backend/tests/test_api.py": "def test_api(): assert True\n",
    }
    entries.update(dict(extra))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return output.getvalue()


def tar_bundle(*members):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, content, kind in members:
            entry = tarfile.TarInfo(name)
            if kind == "symlink":
                entry.type = tarfile.SYMTYPE
                entry.linkname = content
                archive.addfile(entry)
            else:
                data = content.encode()
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


def test_source_archive_is_checked_before_it_is_staged():
    entries = _source_entries(source_zip())
    staged = _stage_files(entries, "/api/v1/coding-apps/" + "a" * 32 + "/preview/api")
    api = next(item for item in staged if item.path.endswith("frontend/src/api.ts"))
    assert api.data == 'fetch("/api/v1/coding-apps/' + "a" * 32 + '/preview/api/items")'
    assert api.mode == 600  # OpenSandbox expects octal digits in its wire format.
    assert all(isinstance(item, WriteEntry) and item.mode == 600 for item in staged)


@pytest.mark.parametrize("name", ["../escape.py", "/absolute.py", "backend\\escape.py"])
def test_source_archive_rejects_path_escape(name):
    with pytest.raises(CodingRuntimeError, match="SOURCE_BUNDLE_PATH_INVALID"):
        _source_entries(source_zip(extra=[(name, "print(1)")]))


def test_source_archive_requires_vue_fastapi_contract_and_relative_api_client():
    payload = source_zip(api_source='fetch("https://example.test/api/items")')
    with pytest.raises(CodingRuntimeError, match="FRONTEND_API_CLIENT_MISSING"):
        _source_entries(payload)


def test_runtime_bundle_rejects_path_traversal_and_external_symlink():
    with pytest.raises(CodingRuntimeError, match="RUNTIME_BUNDLE_PATH_INVALID"):
        _validate_runtime_bundle(tar_bundle(("../outside", "x", "file")))
    with pytest.raises(CodingRuntimeError, match="RUNTIME_BUNDLE_LINK_INVALID"):
        _validate_runtime_bundle(tar_bundle(("frontend/node_modules/.bin/tool", "../../../../tmp/evil", "symlink")))


def test_runtime_bundle_accepts_private_files_and_in_tree_tool_links():
    _validate_runtime_bundle(tar_bundle(
        ("frontend/dist/index.html", "<html></html>", "file"),
        ("frontend/node_modules/.bin/vite", "../vite/bin/vite.js", "symlink"),
    ))
