"""Bounded, read-only access to non-macro Office Open XML files."""
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TYPES = {".docx": (DOCX, "word/document.xml"), ".xlsx": (XLSX, "xl/workbook.xml")}


def archive(data, extension):
    if extension not in TYPES:
        raise ValueError("不支持的 Office 文件")
    try:
        z = ZipFile(BytesIO(data))
        entries = z.infolist()
        names = {entry.filename for entry in entries}
        if (len(entries) > 2048 or len(names) != len(entries)
                or sum(entry.file_size for entry in entries) > 60 * 1024 * 1024
                or any(entry.flag_bits & 1 for entry in entries)
                or any("vbaProject" in name for name in names)
                or "[Content_Types].xml" not in names or TYPES[extension][1] not in names):
            raise ValueError("Office 文件结构不安全或超出限制")
        content = z.read("[Content_Types].xml")
        expected = (b"wordprocessingml.document.main+xml" if extension == ".docx"
                    else b"spreadsheetml.sheet.main+xml")
        if expected not in content or b"macroEnabled" in content:
            raise ValueError("Office 文件类型不匹配")
        return z
    except (BadZipFile, KeyError, OSError) as exc:
        raise ValueError("Office 文件损坏") from exc


def xml(z, name):
    data = z.read(name)
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("Office XML 包含禁止的声明")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("Office XML 损坏") from exc


def pages(data, mime):
    ext = ".docx" if mime == DOCX else ".xlsx"
    with archive(data, ext) as z:
        if ext == ".docx":
            w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            root = xml(z, "word/document.xml")
            yield "\n".join("".join(t.text or "" for t in p.iter(w + "t"))
                            for p in root.iter(w + "p"))
            return
        s = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        workbook = xml(z, "xl/workbook.xml")
        links = xml(z, "xl/_rels/workbook.xml.rels")
        targets = {r.get("Id"): r.get("Target", "") for r in links if r.get("TargetMode") != "External"}
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in item.iter(s + "t"))
                      for item in xml(z, "xl/sharedStrings.xml").iter(s + "si")]
        for sheet in workbook.iter(s + "sheet"):
            target = targets.get(sheet.get(rel + "id"), "")
            name = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if not name.startswith("xl/worksheets/") or ".." in name or name not in z.namelist():
                raise ValueError("工作表路径无效")
            lines = [f"工作表：{sheet.get('name', '')}"]
            for row in xml(z, name).iter(s + "row"):
                cells = []
                for cell in row.iter(s + "c"):
                    value = cell.findtext(s + "v", "")
                    if cell.get("t") == "s" and value:
                        try:
                            index = int(value)
                            if index < 0:
                                raise IndexError
                            value = shared[index]
                        except (ValueError, IndexError):
                            raise ValueError("工作表字符串索引无效") from None
                    elif cell.get("t") == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(s + "t"))
                    if value:
                        cells.append(f"{cell.get('r', '')}: {value}")
                if cells:
                    lines.append(" | ".join(cells))
            yield "\n".join(lines)


def images(data, mime):
    ext = ".docx" if mime == DOCX else ".xlsx"
    with archive(data, ext) as z:
        prefix = "word/media/" if ext == ".docx" else "xl/media/"
        for name in z.namelist():
            if name.startswith(prefix):
                kind = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                        "webp": "image/webp"}.get(name.rsplit(".", 1)[-1].lower())
                if kind:
                    yield z.read(name), kind


def has_images(data, mime):
    ext = ".docx" if mime == DOCX else ".xlsx"
    with archive(data, ext) as z:
        prefix = "word/media/" if ext == ".docx" else "xl/media/"
        return any(name.startswith(prefix) for name in z.namelist())
