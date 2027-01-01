from dataclasses import dataclass
import hashlib
import os
from pathlib import PurePosixPath
import re
import struct
from urllib.parse import quote
from packages.storage import ooxml

# 按媒体类型分级限制单文件大小，防止上传炸弹占满 API 内存与存储
MAX_BYTES_BY_KIND: dict[str, int] = {
    "text": 2 * 1024 * 1024,       # 2 MiB
    "image": 10 * 1024 * 1024,     # 10 MiB
    "document": 20 * 1024 * 1024,  # 20 MiB
    "audio": 25 * 1024 * 1024,     # 25 MiB
}

ABSOLUTE_MAX_BYTES = max(MAX_BYTES_BY_KIND.values())

ALLOWED_EXTENSIONS: dict[str, tuple[str, str]] = {
    ".txt": ("text", "text/plain"),
    ".md": ("text", "text/markdown"),
    ".csv": ("text", "text/csv"),
    ".json": ("text", "application/json"),
    ".pdf": ("document", "application/pdf"),
    ".docx": ("document", ooxml.DOCX),
    ".xlsx": ("document", ooxml.XLSX),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".wav": ("audio", "audio/wav"),
    ".mp3": ("audio", "audio/mpeg"),
}

# 明确拒绝可能引起 XSS、命令执行或服务端解析漏洞的类型
BLOCKED_EXTENSIONS = frozenset(
    {
        ".html", ".htm", ".svg", ".xml", ".js", ".mjs", ".cjs",
        ".sh", ".bash", ".exe", ".dll", ".bat", ".cmd", ".py", ".php",
    }
)

PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
SAFE_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f<>:\"|?*]+")
SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")


class FileValidationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 415):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class SniffedFile:
    filename: str
    extension: str
    media_kind: str
    mime_type: str
    size_bytes: int
    sha256: str
    metadata: dict


def validate_project_id(project_id: str) -> str:
    value = project_id.strip()
    if not PROJECT_ID_RE.match(value):
        raise FileValidationError(
            "INVALID_PROJECT_ID",
            "项目标识只能包含字母、数字、下划线或短横线，且长度 1~64。",
            status_code=422,
        )
    return value


def sanitize_filename(raw_name: str) -> str:
    normalized = raw_name.replace("\\", "/").strip()
    base = PurePosixPath(normalized).name
    base = SAFE_CONTROL_RE.sub("_", base).strip(". ")
    if not base or base in (".", ".."):
        raise FileValidationError(
            "INVALID_FILENAME",
            "文件名不合法。",
            status_code=422,
        )
    if len(base) > 180:
        stem = PurePosixPath(base).stem[:140]
        suffix = PurePosixPath(base).suffix[:16]
        base = f"{stem}{suffix}"
    return base


def _is_valid_utf8_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _detect_magic(data: bytes, ext: str) -> tuple[str, str] | None:
    if ext in ooxml.TYPES and data.startswith(b"PK"):
        try:
            with ooxml.archive(data, ext):
                return ("document", ooxml.TYPES[ext][0])
        except ValueError:
            return None
    if data.startswith(b"%PDF-"):
        return ("document", "application/pdf")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image", "image/png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("image", "image/jpeg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image", "image/webp")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ("audio", "audio/wav")
    if data.startswith(b"ID3") or (
        len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
    ):
        return ("audio", "audio/mpeg")
    if ext in (".txt", ".md", ".csv", ".json") and _is_valid_utf8_text(data):
        return ALLOWED_EXTENSIONS[ext]
    return None


def _parse_png_size(data: bytes) -> dict:
    if len(data) >= 24 and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return {"width": width, "height": height, "format": "png"}
    return {"format": "png"}


def _parse_jpeg_size(data: bytes) -> dict:
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9):
            i += 2
            continue
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return {"width": width, "height": height, "format": "jpeg"}
        if i + 4 > n:
            break
        seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
        if seg_len < 2:
            break
        i += 2 + seg_len
    return {"format": "jpeg"}


def _parse_webp_size(data: bytes) -> dict:
    if len(data) < 30:
        return {"format": "webp"}
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return {"width": width, "height": height, "format": "webp"}
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        b0, b1, b2, b3 = data[21:25]
        width = 1 + (((b1 & 0x3F) << 8) | b0)
        height = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
        return {"width": width, "height": height, "format": "webp"}
    return {"format": "webp"}


def _parse_wav_metadata(data: bytes) -> dict:
    meta: dict = {"format": "wav"}
    offset = 12
    n = len(data)
    data_size = None
    byte_rate = None
    while offset + 8 <= n:
        chunk_id = data[offset : offset + 4]
        chunk_size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        body_start = offset + 8
        if chunk_id == b"fmt " and body_start + 16 <= n:
            audio_fmt, channels, sample_rate, byte_rate, _align, bits = struct.unpack(
                "<HHIIHH", data[body_start : body_start + 16]
            )
            meta.update(
                {
                    "audio_format": audio_fmt,
                    "channels": channels,
                    "sample_rate": sample_rate,
                    "bits_per_sample": bits,
                }
            )
        elif chunk_id == b"data":
            data_size = chunk_size
        offset = body_start + chunk_size + (chunk_size % 2)
    if data_size is not None and byte_rate:
        meta["duration_seconds"] = round(data_size / byte_rate, 3)
    return meta


def extract_multimodal_metadata(media_kind: str, mime_type: str, data: bytes) -> dict:
    """只做低风险的文件头检查。深度解析在 OpenSandbox 内执行。"""
    if media_kind == "text":
        text = data.decode("utf-8")
        lines = text.splitlines()
        shot_count = sum(1 for row in lines if row.lstrip().startswith("镜头"))
        return {
            "encoding": "utf-8",
            "line_count": len(lines),
            "char_count": len(text),
            "shot_count": shot_count,
        }
    if mime_type == "application/pdf":
        header_line = data.split(b"\n", 1)[0][:32].decode("ascii", errors="ignore").strip()
        # 粗略统计页数（排除 /Pages 容器对象），精确文本提取留给沙箱
        estimated_pages = len(re.findall(rb"/Type\s*/Page(?!s)\b", data))
        return {
            "pdf_version": header_line.removeprefix("%PDF-"),
            "estimated_pages": estimated_pages,
            "parser_mode": "header-only",
        }
    if mime_type == "image/png":
        return _parse_png_size(data)
    if mime_type == "image/jpeg":
        return _parse_jpeg_size(data)
    if mime_type == "image/webp":
        return _parse_webp_size(data)
    if mime_type == "audio/wav":
        return _parse_wav_metadata(data)
    if mime_type == "audio/mpeg":
        return {"format": "mp3", "has_id3": data.startswith(b"ID3")}
    return {}


def sniff_and_validate(raw_filename: str, data: bytes, declared_mime: str | None = None) -> SniffedFile:
    filename = sanitize_filename(raw_filename)
    ext = PurePosixPath(filename).suffix.lower()

    if ext in BLOCKED_EXTENSIONS:
        raise FileValidationError(
            "BLOCKED_FILE_TYPE",
            f"出于安全策略，禁止上传 {ext} 文件。",
            status_code=415,
        )

    if not data:
        raise FileValidationError(
            "EMPTY_FILE",
            "不能上传空文件。",
            status_code=422,
        )

    if len(data) > ABSOLUTE_MAX_BYTES:
        raise FileValidationError(
            "FILE_TOO_LARGE",
            f"文件超过平台最大限制（{ABSOLUTE_MAX_BYTES // (1024 * 1024)} MB）。",
            status_code=413,
        )

    if ext not in ALLOWED_EXTENSIONS:
        raise FileValidationError(
            "UNSUPPORTED_EXTENSION",
            f"不支持的文件扩展名：{ext or '无'}。允许：txt、md、csv、json、pdf、docx、xlsx、png、jpg、webp、wav、mp3。",
            status_code=415,
        )

    detected = _detect_magic(data, ext)
    if detected is None:
        raise FileValidationError(
            "CONTENT_TYPE_MISMATCH",
            "文件内容签名与扩展名不匹配，已拦截上传。",
            status_code=415,
        )

    media_kind, mime_type = detected
    expected_kind, expected_mime = ALLOWED_EXTENSIONS[ext]
    if media_kind != expected_kind or (media_kind != "text" and mime_type != expected_mime):
        raise FileValidationError(
            "CONTENT_TYPE_MISMATCH",
            "文件内容实际类型与扩展名不一致，已拦截上传。",
            status_code=415,
        )

    limit = MAX_BYTES_BY_KIND[media_kind]
    if len(data) > limit:
        raise FileValidationError(
            "FILE_TOO_LARGE",
            f"{media_kind} 类型文件大小不能超过 {limit // (1024 * 1024)} MB。",
            status_code=413,
        )

    # 仅在声明值明显伪装为危险类型时告警拒绝（浏览器有时会发 octet-stream）
    if declared_mime:
        low = declared_mime.split(";", 1)[0].strip().lower()
        if low in ("text/html", "image/svg+xml", "application/javascript", "text/javascript"):
            raise FileValidationError(
                "BLOCKED_DECLARED_MIME",
                "禁止上传脚本或 HTML 内容。",
                status_code=415,
            )

    digest = hashlib.sha256(data).hexdigest()
    metadata = extract_multimodal_metadata(media_kind, mime_type, data)
    return SniffedFile(
        filename=filename,
        extension=ext if SAFE_EXT_RE.match(ext) else "",
        media_kind=media_kind,
        mime_type=mime_type,
        size_bytes=len(data),
        sha256=digest,
        metadata=metadata,
    )


def build_object_key(
    tenant_id: str,
    project_id: str,
    file_id: str,
    version: int,
    sha256: str,
    extension: str,
) -> str:
    # Never collapse two distinct tenant/file IDs into one storage prefix.
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)
           for value in (tenant_id, file_id)):
        raise FileValidationError("INVALID_STORAGE_ID", "存储标识非法。", 422)
    if type(version) is not int or version < 1 or not re.fullmatch(r"[a-fA-F0-9]{12,64}", sha256):
        raise FileValidationError("INVALID_STORAGE_VERSION", "版本或哈希非法。", 422)
    if extension and not SAFE_EXT_RE.fullmatch(extension.lower()):
        raise FileValidationError("INVALID_STORAGE_EXTENSION", "文件扩展名非法。", 422)
    safe_tenant, safe_file = tenant_id, file_id
    safe_project = validate_project_id(project_id)
    ext = extension.lower()
    return f"tenants/{safe_tenant}/projects/{safe_project}/{safe_file}/v{version}-{sha256[:12]}{ext}"


def safe_content_disposition(filename: str) -> str:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "download"
    encoded = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def get_default_bucket() -> str:
    return os.getenv("MINIO_BUCKET", "enterprise-agent-os-files").strip() or "enterprise-agent-os-files"
