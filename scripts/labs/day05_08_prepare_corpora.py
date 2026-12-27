"""Fetch the approved Chinese study sources into ignored local_data and fingerprint them."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "docs/day05_08_corpus_manifest.json"
RAW_DIR = ROOT / "local_data/corpus/raw"
LOCK_FILE = ROOT / "local_data/corpus/manifest.lock.json"
OCR_DIR = ROOT / "local_data/ocr/tessdata"
ALLOWED_HOSTS = {
    "xzfg.moj.gov.cn",
    "gxt.hunan.gov.cn",
    "www.miit.gov.cn",
    "kjs.mof.gov.cn",
    "dl.djicdn.com",
    "cam.start.canon",
    "raw.githubusercontent.com",
}
OCR_URLS = {
    "chi_sim": "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/chi_sim.traineddata",
    "eng": "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata",
}
MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024


class PlainTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.hidden_depth += 1
        elif not self.hidden_depth and tag in {"td", "th"}:
            if self.parts and self.parts[-1] != "\n":
                self.parts.append(" | ")
        elif not self.hidden_depth and tag == "img" and dict(attrs).get("alt"):
            self.parts.append("【" + dict(attrs)["alt"] + "】")
        elif not self.hidden_depth and tag in {"p", "div", "h1", "h2", "h3", "li", "tr", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.hidden_depth:
            self.hidden_depth -= 1
        elif not self.hidden_depth and tag in {"p", "div", "h1", "h2", "h3", "li", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden_depth and data.strip():
            self.parts.append(data.strip())


def _allowed(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return urllib.parse.urlparse(url).scheme == "https" and host in ALLOWED_HOSTS


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise ValueError("重定向目标不在允许列表内")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> tuple[bytes, str, str]:
    if not _allowed(url):
        raise ValueError(f"source host is not allowlisted: {urllib.parse.urlparse(url).hostname}")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Enterprise-Agent-OS-course-corpus/1.0", "Accept": "*/*"},
    )
    with urllib.request.build_opener(SafeRedirect()).open(request, timeout=60) as response:
        final_url = response.geturl()
        if not _allowed(final_url):
            raise ValueError(f"redirect host is not allowlisted: {urllib.parse.urlparse(final_url).hostname}")
        data = response.read(MAX_DOWNLOAD_BYTES + 1)
        if len(data) > MAX_DOWNLOAD_BYTES:
            raise ValueError("source exceeds the 128 MiB local download limit")
        return data, response.headers.get_content_type(), final_url


def _extract_html_text(data: bytes) -> str:
    source = data.decode("utf-8", errors="replace")
    parser = PlainTextExtractor()
    parser.feed(source)
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def prepare_sources() -> list[dict]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    entries = []
    for source in manifest["downloadable_sources"]:
        original = RAW_DIR / source["filename"]
        if original.exists() and hashlib.sha256(original.read_bytes()).hexdigest() == source["sha256"]:
            data, content_type, final_url = original.read_bytes(), source["mime"], source["url"]
        else:
            data, content_type, final_url = _download(source["url"])
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ValueError(f"{source['id']} 原始文件已变化，请核对版本后再更新指纹")
        expected = source["mime"]
        if expected == "application/pdf" and not data.startswith(b"%PDF-"):
            raise ValueError(f"{source['id']} did not return a PDF")
        if expected == "text/html" and b"<" not in data[:2048]:
            raise ValueError(f"{source['id']} did not return HTML")
        if not original.exists() or original.read_bytes() != data:
            original.write_bytes(data)
        entry = {
            "id": source["id"],
            "manual_only": source.get("manual_only", False),
            "title": source["title"],
            "url": source["url"],
            "final_url": final_url,
            "declared_mime": expected,
            "response_mime": content_type,
            "path": str(original.relative_to(ROOT)),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "retrieved_at": datetime.now(UTC).isoformat(),
            "rights": source["rights"],
        }
        if expected == "text/html":
            extracted = _extract_html_text(data)
            text_path = original.with_suffix(".txt")
            text_path.write_text(extracted, encoding="utf-8")
            entry["normalized_text_path"] = str(text_path.relative_to(ROOT))
            entry["normalized_text_sha256"] = hashlib.sha256(extracted.encode()).hexdigest()
            entry["normalized_text_bytes"] = len(extracted.encode())
        entries.append(entry)
        print(f"{source['id']}: {len(data)} bytes sha256={entry['sha256']}")

    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOCK_FILE.write_text(
        json.dumps({"schema_version": 1, "sources": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return entries


def fetch_ocr_data() -> list[dict]:
    OCR_DIR.mkdir(parents=True, exist_ok=True)
    entries = []
    for language, url in OCR_URLS.items():
        data, _mime, final_url = _download(url)
        expected = {"chi_sim": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
                    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"}
        if hashlib.sha256(data).hexdigest() != expected[language]:
            raise ValueError("OCR 语言文件指纹不一致")
        target = OCR_DIR / f"{language}.traineddata"
        target.write_bytes(data)
        entry = {"language": language, "url": final_url, "path": str(target.relative_to(ROOT)),
                 "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        entries.append(entry)
        print(f"OCR {language}: {len(data)} bytes sha256={entry['sha256']}")
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="下载白名单内的中文官方语料")
    parser.add_argument("--ocr-language-data", action="store_true", help="下载 Apache-2.0 的 Tesseract 中文/英文数据")
    args = parser.parse_args()
    if not args.download and not args.ocr_language_data:
        parser.error("请至少指定 --download 或 --ocr-language-data")
    try:
        if args.download:
            prepare_sources()
        if args.ocr_language_data:
            fetch_ocr_data()
    except Exception as exc:
        print(f"准备失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("完成。原始资料与语言模型保存在被 Git 忽略的 local_data/ 中。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
