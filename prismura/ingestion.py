"""目标素材解析层：把常见文件格式转成 LLM 可消费的文本和图片块。"""

from __future__ import annotations

import base64
import csv
import html
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
TEXT_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".log",
    ".html",
    ".htm",
}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx"}
PDF_EXTS = {".pdf"}
MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

MAX_TEXT_CHARS = 80_000
MAX_IMAGES = 24
MAX_PDF_RENDER_PAGES = 8
MAX_SHEET_ROWS = 200
MAX_SHEET_COLS = 30
PDF_RENDER_SCALE = 1.5


@dataclass
class ImageAsset:
    name: str
    media_type: str
    data: str

    def to_block(self) -> dict:
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": self.media_type,
                "data": self.data,
            },
        }


@dataclass
class ExtractedFile:
    name: str
    text: str = ""
    images: list[ImageAsset] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def load_target_blocks(target_path: Path) -> list[dict]:
    """加载目标素材，返回 OpenAI/Anthropic 兼容的 content blocks。"""
    files = _collect_files(target_path)

    text_parts: list[str] = []
    images: list[ImageAsset] = []
    warnings: list[str] = []

    for item in files:
        extracted = extract_file(item)
        if extracted.text.strip():
            text_parts.append(f"[文件: {extracted.name}]\n{extracted.text.strip()}")
        for image in extracted.images:
            if len(images) < MAX_IMAGES:
                images.append(image)
            else:
                warnings.append(f"{extracted.name}: 图片超过 {MAX_IMAGES} 张，已截断")
                break
        warnings.extend(extracted.warnings)

    prompt_intro = _build_intro(text_parts, images, warnings)
    return [{"type": "text", "text": prompt_intro}] + [image.to_block() for image in images]


def extract_file(path: Path) -> ExtractedFile:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        image = _image_from_bytes(path.read_bytes(), path.name)
        return ExtractedFile(name=path.name, images=[image] if image else [])
    if ext in TEXT_EXTS:
        return ExtractedFile(name=path.name, text=_read_text_file(path))
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext == ".xlsx":
        return _extract_xlsx(path)
    if ext in PDF_EXTS:
        return _extract_pdf(path)

    text = _try_read_plain_text(path)
    if text:
        return ExtractedFile(name=path.name, text=text)
    return ExtractedFile(name=path.name, warnings=[f"{path.name}: 暂不支持的文件格式，已跳过"])


def _collect_files(target_path: Path) -> list[Path]:
    if not target_path.exists():
        raise FileNotFoundError(f"找不到 {target_path}")
    if target_path.is_file():
        return [target_path]
    files = [item for item in sorted(target_path.iterdir()) if item.is_file() and not item.name.startswith(".")]
    if not files:
        raise FileNotFoundError(f"文件夹 {target_path} 是空的")
    return files


def _build_intro(text_parts: list[str], images: list[ImageAsset], warnings: list[str]) -> str:
    intro = "以下是目标对象的公开信息，请分析并给出完整建议。\n\n"
    summary = []
    if images:
        summary.append(f"{len(images)} 张图片/页面快照")
    if text_parts:
        summary.append(f"{len(text_parts)} 段文字")
    if summary:
        intro += f"（包含 {' + '.join(summary)}）\n\n"

    if images:
        intro += "图片顺序：\n" + "\n".join(
            f"{idx}. {image.name}" for idx, image in enumerate(images, start=1)
        ) + "\n\n"

    if warnings:
        intro += "解析提示：\n" + "\n".join(f"- {item}" for item in warnings) + "\n\n"

    if text_parts:
        text = "\n\n".join(text_parts)
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + f"\n\n[文本超过 {MAX_TEXT_CHARS} 字符，已截断]"
        intro += "---\n" + text + "\n---"
    return intro


def _read_text_file(path: Path) -> str:
    ext = path.suffix.lower()
    text = path.read_text(encoding="utf-8", errors="replace")
    if ext in {".html", ".htm"}:
        return _html_to_text(text)
    if ext == ".csv":
        return _csv_to_text(text)
    if ext in {".json", ".jsonl"}:
        return _json_to_text(text)
    return text


def _try_read_plain_text(path: Path) -> str:
    data = path.read_bytes()
    if b"\x00" in data[:4096]:
        return ""
    text = data.decode("utf-8", errors="replace")
    if text.count("\ufffd") > max(4, len(text) // 100):
        return ""
    return text


def _html_to_text(value: str) -> str:
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup(value, "html.parser").get_text("\n")
    except Exception:
        return html.unescape(re.sub(r"<[^>]+>", " ", value))


def _csv_to_text(value: str) -> str:
    rows = []
    for idx, row in enumerate(csv.reader(io.StringIO(value))):
        if idx >= MAX_SHEET_ROWS:
            rows.append("[CSV 行数过多，已截断]")
            break
        rows.append("\t".join(row[:MAX_SHEET_COLS]))
    return "\n".join(rows)


def _json_to_text(value: str) -> str:
    try:
        parsed = json.loads(value)
        return json.dumps(parsed, ensure_ascii=False, indent=2)
    except json.JSONDecodeError:
        return value


def _extract_docx(path: Path) -> ExtractedFile:
    text = _docx_text_with_library(path) or _docx_text_from_xml(path)
    return ExtractedFile(
        name=path.name,
        text=text,
        images=_extract_zip_images(path, ("word/media/",)),
    )


def _docx_text_with_library(path: Path) -> str:
    try:
        from docx import Document

        doc = Document(path)
    except Exception:
        return ""

    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            values = [cell.text.strip() for cell in row.cells]
            if any(values):
                parts.append("\t".join(values))
    return "\n".join(parts)


def _docx_text_from_xml(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile):
        return ""
    return _wordprocessing_xml_to_text(xml)


def _extract_pptx(path: Path) -> ExtractedFile:
    text = _pptx_text_with_library(path) or _pptx_text_from_xml(path)
    return ExtractedFile(
        name=path.name,
        text=text,
        images=_extract_zip_images(path, ("ppt/media/",)),
    )


def _pptx_text_with_library(path: Path) -> str:
    try:
        from pptx import Presentation

        presentation = Presentation(path)
    except Exception:
        return ""

    slides = []
    for idx, slide in enumerate(presentation.slides, start=1):
        parts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = shape.text.strip()
                if text:
                    parts.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    values = [cell.text.strip() for cell in row.cells]
                    if any(values):
                        parts.append("\t".join(values))
        if parts:
            slides.append(f"[幻灯片 {idx}]\n" + "\n".join(parts))
    return "\n\n".join(slides)


def _pptx_text_from_xml(path: Path) -> str:
    texts = []
    try:
        with zipfile.ZipFile(path) as archive:
            slide_names = sorted(name for name in archive.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", name))
            for idx, name in enumerate(slide_names, start=1):
                slide_text = _drawing_xml_to_text(archive.read(name))
                if slide_text:
                    texts.append(f"[幻灯片 {idx}]\n{slide_text}")
    except zipfile.BadZipFile:
        return ""
    return "\n\n".join(texts)


def _extract_xlsx(path: Path) -> ExtractedFile:
    text = _xlsx_text_with_library(path) or _xlsx_text_from_xml(path)
    return ExtractedFile(
        name=path.name,
        text=text,
        images=_extract_zip_images(path, ("xl/media/",)),
    )


def _xlsx_text_with_library(path: Path) -> str:
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return ""

    sheets = []
    for sheet in workbook.worksheets:
        rows = []
        for row_idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if row_idx > MAX_SHEET_ROWS:
                rows.append("[行数过多，已截断]")
                break
            values = ["" if value is None else str(value) for value in row[:MAX_SHEET_COLS]]
            if any(value.strip() for value in values):
                rows.append("\t".join(values))
        if rows:
            sheets.append(f"[工作表: {sheet.title}]\n" + "\n".join(rows))
    return "\n\n".join(sheets)


def _xlsx_text_from_xml(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            shared = _xlsx_shared_strings(archive)
            sheets = sorted(name for name in archive.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", name))
            parts = []
            for idx, name in enumerate(sheets, start=1):
                text = _xlsx_sheet_xml_to_text(archive.read(name), shared)
                if text:
                    parts.append(f"[工作表 {idx}]\n{text}")
    except zipfile.BadZipFile:
        return ""
    return "\n\n".join(parts)


def _extract_pdf(path: Path) -> ExtractedFile:
    try:
        import fitz
    except Exception as exc:
        return ExtractedFile(
            name=path.name,
            warnings=[f"{path.name}: PDF 解析依赖 PyMuPDF 不可用：{exc}"],
        )

    doc = fitz.open(path)
    text_parts = []
    images = []
    for idx, page in enumerate(doc, start=1):
        page_text = page.get_text("text").strip()
        if page_text:
            text_parts.append(f"[PDF 第 {idx} 页]\n{page_text}")
        if idx <= MAX_PDF_RENDER_PAGES:
            pixmap = page.get_pixmap(matrix=fitz.Matrix(PDF_RENDER_SCALE, PDF_RENDER_SCALE), alpha=False)
            images.append(ImageAsset(
                name=f"{path.name} 第 {idx} 页",
                media_type="image/png",
                data=base64.standard_b64encode(pixmap.tobytes("png")).decode("utf-8"),
            ))

    warnings = []
    if doc.page_count > MAX_PDF_RENDER_PAGES:
        warnings.append(f"{path.name}: PDF 共 {doc.page_count} 页，仅渲染前 {MAX_PDF_RENDER_PAGES} 页为图片")
    return ExtractedFile(name=path.name, text="\n\n".join(text_parts), images=images, warnings=warnings)


def _extract_zip_images(path: Path, prefixes: Iterable[str]) -> list[ImageAsset]:
    images = []
    try:
        with zipfile.ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                if not any(name.startswith(prefix) for prefix in prefixes):
                    continue
                image = _image_from_bytes(archive.read(name), f"{path.name}:{Path(name).name}")
                if image:
                    images.append(image)
    except zipfile.BadZipFile:
        return []
    return images


def _image_from_bytes(data: bytes, name: str) -> ImageAsset | None:
    ext = Path(name).suffix.lower()
    media_type = MEDIA_TYPES.get(ext)
    if media_type:
        return ImageAsset(name=name, media_type=media_type, data=base64.standard_b64encode(data).decode("utf-8"))

    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        out = io.BytesIO()
        image.convert("RGB").save(out, format="PNG")
        return ImageAsset(name=f"{name}.png", media_type="image/png", data=base64.standard_b64encode(out.getvalue()).decode("utf-8"))
    except Exception:
        return None


def _wordprocessing_xml_to_text(xml: bytes) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = ElementTree.fromstring(xml)
    paragraphs = []
    for paragraph in root.iter(f"{ns}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{ns}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{ns}tab":
                parts.append("\t")
            elif node.tag in (f"{ns}br", f"{ns}cr"):
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _drawing_xml_to_text(xml: bytes) -> str:
    root = ElementTree.fromstring(xml)
    texts = [node.text for node in root.iter() if node.tag.endswith("}t") and node.text]
    return "\n".join(texts)


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return ["".join(node.text or "" for node in item.iter() if node.tag.endswith("}t")) for item in root]


def _xlsx_sheet_xml_to_text(xml: bytes, shared_strings: list[str]) -> str:
    root = ElementTree.fromstring(xml)
    rows = []
    for row_idx, row in enumerate((node for node in root.iter() if node.tag.endswith("}row")), start=1):
        if row_idx > MAX_SHEET_ROWS:
            rows.append("[行数过多，已截断]")
            break
        values = []
        for cell in list(row)[:MAX_SHEET_COLS]:
            cell_type = cell.attrib.get("t")
            value_node = next((node for node in cell.iter() if node.tag.endswith("}v")), None)
            value = value_node.text if value_node is not None and value_node.text else ""
            if cell_type == "s" and value.isdigit():
                index = int(value)
                value = shared_strings[index] if index < len(shared_strings) else ""
            values.append(value)
        if any(value.strip() for value in values):
            rows.append("\t".join(values))
    return "\n".join(rows)
