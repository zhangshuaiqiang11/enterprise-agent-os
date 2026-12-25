import hashlib
import io
import struct
import wave

import pytest

from packages.sandbox.opensandbox_runtime import (
    SandboxAttachment,
    _safe_staged_path,
    run_attachment_audit,
)
from packages.security.policy import authorize
from packages.storage.file_security import (
    FileValidationError,
    build_object_key,
    safe_content_disposition,
    sanitize_filename,
    sniff_and_validate,
    validate_project_id,
)
from packages.storage.object_store import MemoryObjectStore


def _make_png(width: int = 4, height: int = 3) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    return sig + ihdr


def _make_wav(sample_rate: int = 16000, frames: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


@pytest.mark.unit
def test_sanitize_filename_blocks_path_traversal_and_control_chars():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\secret\\ep03:board?.txt") == "ep03_board_.txt"
    with pytest.raises(FileValidationError):
        sanitize_filename("   ..  ")


@pytest.mark.unit
def test_validate_project_id():
    assert validate_project_id("drama-ep03") == "drama-ep03"
    with pytest.raises(FileValidationError):
        validate_project_id("../escape")


@pytest.mark.unit
def test_sniff_multimodal_metadata_text_pdf_png_wav():
    board = "镜头01 雨夜街道\n镜头02 门铃响\n\n镜头03 灯灭\n".encode("utf-8")
    t = sniff_and_validate("ep03-board.txt", board, "text/plain")
    assert t.media_kind == "text"
    assert t.metadata["shot_count"] == 3
    assert t.metadata["line_count"] == 4

    pdf_bytes = b"%PDF-1.7\n1 0 obj << /Type /Pages /Count 2 >> endobj\n2 0 obj << /Type /Page >> endobj\n3 0 obj << /Type /Page >> endobj\n%%EOF"
    p = sniff_and_validate("ep03-script.pdf", pdf_bytes, "application/pdf")
    assert p.media_kind == "document"
    assert p.metadata["pdf_version"] == "1.7"
    assert p.metadata["estimated_pages"] == 2

    png_bytes = _make_png(128, 64)
    img = sniff_and_validate("hero.png", png_bytes, "image/png")
    assert img.media_kind == "image"
    assert img.metadata["width"] == 128
    assert img.metadata["height"] == 64

    wav_bytes = _make_wav(16000, 16000)
    aud = sniff_and_validate("voice.wav", wav_bytes, "audio/wav")
    assert aud.media_kind == "audio"
    assert aud.metadata["sample_rate"] == 16000
    assert aud.metadata["duration_seconds"] == 1.0


@pytest.mark.security
def test_sniff_blocks_spoofed_and_dangerous_files():
    with pytest.raises(FileValidationError) as exc1:
        sniff_and_validate("evil.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")
    assert exc1.value.code == "BLOCKED_FILE_TYPE"

    # 伪造扩展名：内容是文本却命名为 .pdf
    with pytest.raises(FileValidationError) as exc2:
        sniff_and_validate("fake.pdf", b"not a real pdf file", "application/pdf")
    assert exc2.value.code == "CONTENT_TYPE_MISMATCH"

    # 伪造危险 MIME 头
    with pytest.raises(FileValidationError) as exc3:
        sniff_and_validate("note.txt", b"hello", "text/html")
    assert exc3.value.code == "BLOCKED_DECLARED_MIME"


@pytest.mark.security
def test_object_key_isolation_and_content_disposition():
    key = build_object_key("shenzhen", "drama-ep03", "f-001", 2, "abcdef1234567890", ".png")
    assert key == "tenants/shenzhen/projects/drama-ep03/f-001/v2-abcdef123456.png"
    hdr = safe_content_disposition("第三集 分镜.pdf")
    assert hdr.startswith('attachment; filename="')
    assert "filename*=UTF-8''" in hdr


@pytest.mark.security
def test_delegation_policy_narrows_file_actions():
    perms = ("agent:invoke", "file:read", "file:bind", "file:sandbox")
    # producer -> file-agent 仅允许 file:read，不能越权执行 file:sandbox
    assert authorize(perms, ("producer-agent", "file-agent"), "file:read", "published", True).allowed
    d = authorize(perms, ("producer-agent", "file-agent"), "file:sandbox", "published", True)
    assert not d.allowed
    assert d.reason == "AGENT_SCOPE_DENIED"
    # 反向委派必须拒绝
    rev = authorize(perms, ("sandbox-agent", "producer-agent"), "file:read", "published", True)
    assert not rev.allowed
    assert rev.reason == "AGENT_SCOPE_DENIED"


@pytest.mark.security
def test_file_binding_and_sandbox_use_the_appropriate_agent_chains():
    from packages.services.file_service import DEFAULT_BIND_CHAIN, DEFAULT_SANDBOX_CHAIN

    perms = ("agent:invoke", "file:read", "file:bind", "file:sandbox")
    assert authorize(perms, DEFAULT_BIND_CHAIN, "file:bind", "published", True).allowed
    assert authorize(perms, DEFAULT_SANDBOX_CHAIN, "file:sandbox", "published", True).allowed
    assert not authorize(perms, DEFAULT_SANDBOX_CHAIN, "file:bind", "published", True).allowed


@pytest.mark.unit
def test_memory_object_store_streaming_roundtrip():
    store = MemoryObjectStore()
    payload = b"0123456789" * 20
    obj = store.put_bytes("tenants/a/test.txt", payload, "text/plain")
    assert obj.size_bytes == len(payload)
    chunks = list(store.iter_bytes("tenants/a/test.txt", chunk_size=32))
    assert len(chunks) > 1
    assert b"".join(chunks) == payload
    store.delete("tenants/a/test.txt")
    assert store.keys() == []


@pytest.mark.fault
async def test_sandbox_attachment_audit_rejects_tampered_sha256():
    events = []

    async def emit(kind, **fields):
        events.append((kind, fields))

    att = SandboxAttachment(
        file_id="f-01",
        version=1,
        filename="../../ep03.txt",
        media_kind="text",
        mime_type="text/plain",
        sha256=hashlib.sha256(b"original").hexdigest(),
        data=b"tampered",
    )
    assert ".." not in _safe_staged_path(1, att)
    with pytest.raises(ValueError, match="INTEGRITY_MISMATCH"):
        await run_attachment_audit([att], "run-1", emit)
    # 校验失败在创建沙箱前拦截，零沙箱启动
    assert events == []
