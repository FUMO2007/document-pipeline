# -*- coding: utf-8 -*-
"""Input adapters: turn PDF/PPTX/DOCX/Markdown into Markdown units."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import ocr
from markdown_utils import (
    chunk_by_size,
    normalize_markdown,
    plain_text,
    read_text,
    split_sections,
    top_heading_level,
)


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
SUPPORTED_EXTS = {".pdf", ".pptx", ".docx", ".md", ".markdown"} | IMAGE_EXTS
OCR_AUTO_MIN_CHARS = 20
CHAPTER_RE = re.compile(
    r"^(?:第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*章"
    r"|(?:Chapter|CHAPTER)\s+(?:\d+|[IVXLCDM]+))"
)
TOC_LEADER_RE = re.compile(r"(?:\.{2,}|…{2,}|·{2,})\s*\d+\s*$")


class ExtractionError(RuntimeError):
    pass


def _clean_pdf_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "").replace("\x0c", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf_top_outline(reader: Any) -> list[tuple[int, str]]:
    entries: dict[int, str] = {}
    try:
        outline = reader.outline
    except Exception:
        return []
    if not isinstance(outline, list):
        return []
    for item in outline:
        if isinstance(item, list):
            continue
        title = ""
        try:
            title = (item.title or "").strip()
        except Exception:
            pass
        try:
            page = reader.get_destination_page_number(item)
        except Exception:
            continue
        if page is None or page < 0:
            continue
        if page in entries and title:
            entries[page] = f"{entries[page]} / {title}"
        else:
            entries[page] = title or entries.get(page, "")
    return sorted(entries.items())


def _pdf_page_has_text(text: str) -> bool:
    return len(re.sub(r"\s+", "", text or "")) >= OCR_AUTO_MIN_CHARS


def _chapter_heading(line: str) -> str | None:
    """Return a normalized chapter heading when a line looks like one."""
    line = re.sub(r"\s+", " ", (line or "").replace("\u3000", " ")).strip()
    if not line or len(line) > 100:
        return None
    if not CHAPTER_RE.match(line):
        return None
    if TOC_LEADER_RE.search(line):
        return None
    return line


def _pdf_heading_starts(pages: list[str]) -> list[tuple[int, str]]:
    """Detect chapter starts from the top lines of each page.

    Running headers repeat the chapter title on many pages, so only the first
    occurrence of each title is treated as a chapter start.  TOC pages are
    skipped when the page heading or multiple chapter-looking lines reveal them.
    """
    starts: list[tuple[int, str]] = []
    seen: set[str] = set()
    for page_index, text in enumerate(pages):
        lines = [line.strip() for line in text.splitlines() if line.strip()][:8]
        if not lines:
            continue
        if re.search(r"(?:目录|contents)", "\n".join(lines[:2]), re.I):
            continue
        candidates = [
            title
            for title in (_chapter_heading(line) for line in lines[:6])
            if title
        ]
        if len(candidates) != 1:
            continue
        title = candidates[0]
        if title in seen:
            continue
        seen.add(title)
        starts.append((page_index, title))
    return starts


def _pdf_chapters(pages: list[str], reader: Any, path: Path) -> list[dict]:
    """Build logical chapter ranges using outline, page headings, or file stem."""
    outline = _pdf_top_outline(reader)
    detection = "outline"
    starts: list[tuple[int, str]] = []
    if outline:
        for index, (page, title) in enumerate(outline):
            starts.append((page, title or f"{path.stem} 第{index + 1}部分"))
    else:
        starts = _pdf_heading_starts(pages)
        detection = "heading" if starts else "file"
    if not starts:
        starts = [(0, path.stem)]

    cleaned: list[tuple[int, str]] = []
    for page, title in starts:
        page = max(0, min(int(page), len(pages) - 1))
        if cleaned and page <= cleaned[-1][0]:
            continue
        cleaned.append((page, plain_text(title) or path.stem))
    if not cleaned:
        cleaned = [(0, path.stem)]
        detection = "file"

    chapters: list[dict] = []
    if cleaned[0][0] > 0 and any(page.strip() for page in pages[: cleaned[0][0]]):
        chapters.append(
            {
                "title": "前言",
                "start": 0,
                "end": cleaned[0][0] - 1,
                "detection": "front_matter",
            }
        )
    for index, (start, title) in enumerate(cleaned):
        end = (
            cleaned[index + 1][0] - 1
            if index + 1 < len(cleaned)
            else len(pages) - 1
        )
        if end < start:
            end = start
        chapters.append(
            {"title": title, "start": start, "end": end, "detection": detection}
        )
    return chapters


def _section_units(
    chapter_title: str,
    body: str,
    profile: dict,
    source: str,
    chapter_index: int,
    detection: str,
) -> list[dict]:
    """Split one chapter body into size-bounded units, keeping chapter metadata."""
    if not body.strip():
        return []
    limit = max(2000, int(profile.get("chunk_chars", 6000)) * 2)
    parts = (
        chunk_by_size(body, profile.get("chunk_chars", 6000))
        if len(body) > limit
        else [body]
    )
    units = []
    for index, part in enumerate(parts, 1):
        title = (
            chapter_title
            if len(parts) == 1
            else f"{chapter_title}（{index}/{len(parts)}）"
        )
        units.append(
            {
                "title": plain_text(title),
                "body": part,
                "source": source,
                "chapter_title": chapter_title,
                "chapter_index": chapter_index,
                "chapter_detection": detection,
            }
        )
    return units


def _extract_pdf_pages(path: Path, ocr_mode: str = "auto") -> tuple[list[str], Any]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment guard
        raise ExtractionError("缺少 pypdf，无法读取 PDF") from exc

    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ExtractionError(f"PDF 已加密，无法读取：{path.name}") from exc
    pages: list[str] = []
    for page in reader.pages:
        try:
            text = page.extract_text(extraction_mode="layout")
        except TypeError:
            text = page.extract_text()
        except Exception as exc:
            raise ExtractionError(f"读取 PDF 第 {len(pages) + 1} 页失败：{exc}") from exc
        pages.append(_clean_pdf_text(text or ""))
    if ocr_mode != "never" and path is not None:
        needed = [
            index + 1
            for index, text in enumerate(pages)
            if ocr_mode == "always" or not _pdf_page_has_text(text)
        ]
        if needed:
            available, reason = ocr.ocr_available()
            if not available:
                raise ExtractionError(f"PDF 需要 OCR，但 Windows OCR 不可用：{reason}")
            try:
                ocr_pages = ocr.ocr_pdf(path, pages=needed)
            except ocr.OCRError as exc:
                raise ExtractionError(str(exc)) from exc
            for page_number in needed:
                ocr_text = _clean_pdf_text(ocr_pages.get(page_number, ""))
                if ocr_text:
                    pages[page_number - 1] = ocr_text
    return pages, reader


def extract_pdf(path: Path, profile: dict, ocr_mode: str = "auto") -> list[dict]:
    pages, reader = _extract_pdf_pages(path, ocr_mode=ocr_mode)
    if not pages:
        raise ExtractionError(f"PDF 没有页面：{path.name}")
    total_text = sum(len(p.strip()) for p in pages)
    if total_text == 0:
        if ocr_mode != "never":
            raise ExtractionError(f"OCR 未识别出文本：{path.name}")
        raise ExtractionError(
            f"PDF 没有可用文本层（{path.name}，{len(pages)} 页）；"
            "可改用 --ocr auto/always，或提供文本版 PDF/原始文档。"
        )
    if ocr_mode == "never" and total_text < max(40, len(pages) * 4):
        raise ExtractionError(
            f"PDF 没有可用文本层（{path.name}，{len(pages)} 页）；"
            "可改用 --ocr auto/always，或提供文本版 PDF/原始文档。"
        )

    units: list[dict] = []
    step = max(1, int(profile.get("pdf_pages_per_chunk", 5)))
    for chapter_index, chapter in enumerate(_pdf_chapters(pages, reader, path)):
        subchunks: list[tuple[int, int, str]] = []
        for start in range(chapter["start"], chapter["end"] + 1, step):
            end = min(chapter["end"], start + step - 1)
            body = "\n\n".join(pages[start:end + 1])
            if body.strip():
                subchunks.append((start, end, body))
        for start, end, body in subchunks:
            if len(subchunks) == 1:
                title = chapter["title"]
            else:
                title = f"{chapter['title']}（第 {start + 1}–{end + 1} 页）"
            units.append(
                {
                    "title": plain_text(title),
                    "body": body,
                    "source": path.name,
                    "pages": [start + 1, end + 1],
                    "chapter_title": plain_text(chapter["title"]),
                    "chapter_index": chapter_index,
                    "chapter_detection": chapter["detection"],
                }
            )

    if not units:
        raise ExtractionError(f"PDF 未提取到有效文本：{path.name}")
    return units


def _md_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[(c or "").replace("|", "\\|").replace("\n", " ").strip() for c in row] + [""] * (width - len(row)) for row in rows]
    header = norm[0]
    sep = ["---"] * width
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join(sep) + " |"]
    out.extend("| " + " | ".join(row) + " |" for row in norm[1:])
    return "\n".join(out)


def extract_pptx(path: Path, profile: dict) -> list[dict]:
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("缺少 python-pptx，无法读取 PPTX") from exc

    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ExtractionError(f"读取 PPTX 失败：{path.name}：{exc}") from exc

    slides: list[tuple[int, str, str]] = []
    for number, slide in enumerate(prs.slides, 1):
        title = ""
        try:
            if slide.shapes.title is not None:
                title = plain_text(slide.shapes.title.text or "")
        except Exception:
            title = ""
        parts: list[str] = []
        for shape in slide.shapes:
            try:
                is_title = slide.shapes.title is not None and shape.shape_id == slide.shapes.title.shape_id
            except Exception:
                is_title = False
            if is_title:
                continue
            if getattr(shape, "has_table", False):
                rows = []
                for row in shape.table.rows:
                    rows.append([cell.text for cell in row.cells])
                table = _md_table(rows)
                if table:
                    parts.append(table)
            elif getattr(shape, "has_text_frame", False):
                for paragraph in shape.text_frame.paragraphs:
                    text = (paragraph.text or "").strip()
                    if text:
                        parts.append(text)
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            notes = ""
        if notes:
            parts.append(f"备注：{notes}")
        if not parts and not title:
            continue
        fragment = [f"### {title or f'幻灯片 {number}'}"]
        fragment.extend(parts)
        slides.append((number, title, "\n\n".join(fragment)))

    if not slides:
        raise ExtractionError(f"PPTX 未提取到文本（可能是纯图片幻灯片）：{path.name}")

    starts: list[tuple[int, str]] = []
    seen_titles: set[str] = set()
    for index, (_, title, _) in enumerate(slides):
        heading = _chapter_heading(title)
        if heading and heading not in seen_titles:
            seen_titles.add(heading)
            starts.append((index, heading))
    if starts:
        chapters: list[dict] = []
        if starts[0][0] > 0:
            chapters.append(
                {
                    "title": "前言",
                    "start": 0,
                    "end": starts[0][0] - 1,
                    "detection": "front_matter",
                }
            )
        for index, (position, title) in enumerate(starts):
            end = (
                starts[index + 1][0] - 1
                if index + 1 < len(starts)
                else len(slides) - 1
            )
            chapters.append(
                {
                    "title": title,
                    "start": position,
                    "end": end,
                    "detection": "slide_title",
                }
            )
    else:
        chapters = [
            {
                "title": path.stem,
                "start": 0,
                "end": len(slides) - 1,
                "detection": "file",
            }
        ]

    step = max(1, int(profile.get("pptx_slides_per_chunk", 8)))
    chunks: list[dict] = []
    for chapter_index, chapter in enumerate(chapters):
        chapter_slides = slides[chapter["start"]: chapter["end"] + 1]
        if not chapter_slides:
            continue
        for start in range(0, len(chapter_slides), step):
            group = chapter_slides[start:start + step]
            first_title = next((t for _, t, _ in group if t), "")
            if len(chapter_slides) == 1:
                title = chapter["title"]
            else:
                title = f"{chapter['title']}（幻灯片 {group[0][0]}–{group[-1][0]}）"
            chunks.append(
                {
                    "title": plain_text(title) or chapter["title"],
                    "body": "\n\n".join(fragment for _, _, fragment in group),
                    "source": path.name,
                    "slides": [group[0][0], group[-1][0]],
                    "chapter_title": plain_text(chapter["title"]),
                    "chapter_index": chapter_index,
                    "chapter_detection": chapter["detection"],
                }
            )
    return chunks


def _docx_heading_level(paragraph: Any) -> int | None:
    try:
        style = (paragraph.style.name or "").strip()
    except Exception:
        return None
    if style.lower().startswith("heading"):
        m = re.search(r"(\d+)", style)
        return min(6, max(1, int(m.group(1)))) if m else 1
    m = re.match(r"标题\s*(\d+)", style)
    if m:
        return min(6, max(1, int(m.group(1))))
    if style.lower() in ("title", "标题"):
        return 1
    return None


def extract_docx(path: Path, profile: dict) -> list[dict]:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("缺少 python-docx，无法读取 DOCX") from exc

    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ExtractionError(f"读取 DOCX 失败：{path.name}：{exc}") from exc

    pieces: list[tuple[str, int | None, str]] = []
    for child in doc.element.body.iterchildren():
        tag = getattr(child, "tag", "")
        if tag.endswith("}p"):
            p = Paragraph(child, doc)
            text = (p.text or "").strip()
            if not text:
                continue
            level = _docx_heading_level(p)
            if level:
                pieces.append(("heading", level, text))
            else:
                pieces.append(("paragraph", None, text))
        elif tag.endswith("}tbl"):
            table = Table(child, doc)
            rows: list[list[str]] = []
            for row in table.rows:
                rows.append([cell.text for cell in row.cells])
            md = _md_table(rows)
            if md:
                pieces.append(("table", None, md))

    if not pieces:
        raise ExtractionError(f"DOCX 未提取到文本：{path.name}")

    sections: list[tuple[str, str]] = []
    title: str | None = None
    body: list[str] = []

    def flush() -> None:
        nonlocal title, body
        if title is not None or body:
            sections.append((title or path.stem, "\n\n".join(body).strip()))
        title = None
        body = []

    for kind, level, text in pieces:
        if kind == "heading" and level == 1:
            flush()
            title = plain_text(text)
        elif kind == "heading":
            body.append("#" * int(level) + " " + text)
        else:
            body.append(text)
    flush()

    has_h1 = any(kind == "heading" and level == 1 for kind, level, _ in pieces)
    detection = "heading" if has_h1 else "file"
    chunks: list[dict] = []
    for chapter_index, (sec_title, sec_body) in enumerate(sections):
        chunks.extend(
            _section_units(
                sec_title, sec_body, profile, path.name, chapter_index, detection
            )
        )
    if not chunks:
        raise ExtractionError(f"DOCX 未提取到有效正文：{path.name}")
    return chunks


def extract_markdown(path: Path, profile: dict) -> list[dict]:
    text = normalize_markdown(read_text(path))
    level = top_heading_level(text)
    if level == 1:
        sections = split_sections(text, level)
        chapters = [(title, body, "heading") for title, body in sections]
    else:
        chapters = [(path.stem, text, "file")]
    chunks: list[dict] = []
    for chapter_index, (title, body, detection) in enumerate(chapters):
        chunks.extend(
            _section_units(
                title, body, profile, path.name, chapter_index, detection
            )
        )
    if not chunks:
        raise ExtractionError(f"Markdown 文件为空：{path.name}")
    return chunks


def extract_image(path: Path, profile: dict, ocr_mode: str = "auto") -> list[dict]:
    if ocr_mode == "never":
        raise ExtractionError(f"图片需要 OCR（{path.name}），当前 --ocr never")
    available, reason = ocr.ocr_available()
    if not available:
        raise ExtractionError(f"图片需要 OCR，但 Windows OCR 不可用：{reason}")
    try:
        text = ocr.ocr_image(path)
    except ocr.OCRError as exc:
        raise ExtractionError(str(exc)) from exc
    text = _clean_pdf_text(text)
    if not text:
        raise ExtractionError(f"OCR 未识别出文本：{path.name}")
    return [
        {
            "title": path.stem,
            "body": text,
            "source": path.name,
            "ocr": True,
            "chapter_title": path.stem,
            "chapter_index": 0,
            "chapter_detection": "file",
        }
    ]


def extract_file(path: Path, profile: dict, ocr_mode: str = "auto") -> list[dict]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf(path, profile, ocr_mode=ocr_mode)
    if ext == ".pptx":
        return extract_pptx(path, profile)
    if ext == ".docx":
        return extract_docx(path, profile)
    if ext in (".md", ".markdown"):
        return extract_markdown(path, profile)
    if ext in IMAGE_EXTS:
        return extract_image(path, profile, ocr_mode=ocr_mode)
    raise ExtractionError(f"不支持的输入类型：{path.name}")


def preview_file(path: Path, max_chars: int = 5000, ocr_mode: str = "auto") -> str:
    """Cheap text preview used only for profile detection."""
    ext = path.suffix.lower()
    try:
        if ext in (".md", ".markdown"):
            return read_text(path)[:max_chars]
        if ext in IMAGE_EXTS:
            if ocr_mode == "never":
                return ""
            try:
                return ocr.ocr_image(path)[:max_chars]
            except ocr.OCRError:
                return ""
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            text = []
            for page in reader.pages[:3]:
                try:
                    text.append(page.extract_text() or "")
                except Exception:
                    pass
            preview = "\n".join(text).strip()
            if not preview and ocr_mode != "never":
                try:
                    ocr_pages = ocr.ocr_pdf(path, pages=list(range(1, min(3, len(reader.pages)) + 1)))
                    preview = "\n".join(ocr_pages[key] for key in sorted(ocr_pages))
                except Exception:
                    preview = ""
            return preview[:max_chars]
        if ext == ".docx":
            from docx import Document
            doc = Document(str(path))
            buf = []
            for p in doc.paragraphs[:80]:
                if p.text.strip():
                    buf.append(p.text.strip())
                if sum(len(x) for x in buf) >= max_chars:
                    break
            return "\n".join(buf)[:max_chars]
        if ext == ".pptx":
            from pptx import Presentation
            prs = Presentation(str(path))
            buf = []
            for slide in list(prs.slides)[:6]:
                for shape in slide.shapes:
                    if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                        buf.append(shape.text_frame.text.strip())
                    if sum(len(x) for x in buf) >= max_chars:
                        break
                if sum(len(x) for x in buf) >= max_chars:
                    break
            return "\n".join(buf)[:max_chars]
    except Exception:
        return ""
    return ""
