"""Day 05 · 03/10　多模态附件校验、流式存储与沙箱完整性核验离线自测。

运行命令：
    uv run python -m scripts.labs.day05_03
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import wave

from packages.sandbox.opensandbox_runtime import (
    SandboxAttachment,
    run_attachment_audit,
)
from packages.security.policy import authorize
from packages.storage.file_security import (
    FileValidationError,
    build_object_key,
    sniff_and_validate,
)
from packages.storage.object_store import MemoryObjectStore


def _make_png(width: int = 32, height: int = 16) -> bytes:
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


async def main() -> None:
    store = MemoryObjectStore()

    samples = [
        ("ep03-board.txt", "镜头01 雨夜街道\n镜头02 门铃响\n\n镜头03 灯灭\n".encode("utf-8"), "text/plain"),
        ("ep03-script.pdf", b"%PDF-1.7\n1 0 obj << /Type /Pages /Count 2 >> endobj\n%%EOF", "application/pdf"),
        ("role-hero.png", _make_png(128, 64), "image/png"),
        ("voice-ep03.wav", _make_wav(16000, 16000), "audio/wav"),
    ]

    for idx, (name, raw, mime) in enumerate(samples, start=1):
        info = sniff_and_validate(name, raw, mime)
        digest = hashlib.sha256(raw).hexdigest()
        key = build_object_key("shenzhen", "drama-ep03", f"f-{idx:03d}", 1, digest, info.extension)
        store.put_bytes(key, raw, info.mime_type)
        streamed = b"".join(store.iter_bytes(key, chunk_size=32))
        assert streamed == raw
        print(f"OK | {name} | kind={info.media_kind} | key={key} | meta={info.metadata}")

    # 伪造扩展名必须拦截
    try:
        sniff_and_validate("fake.pdf", b"plain text", "application/pdf")
    except FileValidationError as exc:
        assert exc.code == "CONTENT_TYPE_MISMATCH"
        print(f"BLOCK | fake.pdf -> {exc.code}")
    else:
        raise AssertionError("伪造扩展名应当被拦截")

    # 委派链收窄：producer -> file-agent 不得执行 file:sandbox
    d = authorize(
        ("agent:invoke", "file:read", "file:sandbox"),
        ("producer-agent", "file-agent"),
        "file:sandbox",
        "published",
        True,
    )
    assert not d.allowed and d.reason == "AGENT_SCOPE_DENIED"
    print(f"BLOCK | producer->file-agent file:sandbox -> {d.reason}")

    # 沙箱前 SHA-256 篡改拦截（零沙箱启动）
    events = []

    async def emit(kind: str, **fields):
        events.append((kind, fields))

    tampered = SandboxAttachment(
        file_id="f-001",
        version=1,
        filename="ep03-board.txt",
        media_kind="text",
        mime_type="text/plain",
        sha256=hashlib.sha256(b"original").hexdigest(),
        data=b"tampered",
    )
    try:
        await run_attachment_audit([tampered], "run-day05-03", emit)
    except ValueError as exc:
        assert "INTEGRITY_MISMATCH" in str(exc)
        assert events == []
        print("BLOCK | SHA-256 篡改在沙箱创建前拦截 | sandbox_events=0")
    else:
        raise AssertionError("篡改文件应当被拦截")

    print("PASS | Day 05-03 离线自测全部通过")


if __name__ == "__main__":
    asyncio.run(main())
