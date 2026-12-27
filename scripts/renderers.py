# -*- coding: utf-8 -*-
"""Render the final Markdown to Markdown, DOCX and PDF."""
from __future__ import annotations

import html
import re
import shutil
import subprocess
from pathlib import Path

from markdown_utils import html_inline, inline_runs, parse_text, plain_text


CPP_TOKEN_RE = re.compile(
    r"(?P<com>//[^\n]*|/\*.*?\*/)"
    r"|(?P<pre>#[ \t]*include\b[^\n]*)"
    r"|(?P<str>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    r"|(?P<kw>\b(?:class|struct|union|enum|public|private|protected|virtual|"
    r"friend|inline|static|const|constexpr|typedef|using|namespace|template|"
    r"operator|return|if|else|for|while|do|switch|case|default|break|continue|"
    r"goto|try|catch|throw|new|delete|sizeof|this|true|false|nullptr|"
    r"static_cast|dynamic_cast|const_cast|reinterpret_cast)\b)"
    r"|(?P<type>\b(?:void|bool|char|short|int|long|float|double|signed|unsigned|"
    r"wchar_t|size_t|string|ostream|istream|ifstream|ofstream)\b)"
    r"|(?P<num>\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?[fFlLuU]*\b)",
    re.S,
)


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _highlight_cpp(code: str) -> str:
    out: list[str] = []
    pos = 0
    for m in CPP_TOKEN_RE.finditer(code):
        out.append(_esc(code[pos:m.start()]))
        out.append(f'<span class="tok-{m.lastgroup}">{_esc(m.group())}</span>')
        pos = m.end()
    out.append(_esc(code[pos:]))
    return "".join(out)


class _HtmlRenderer:
    def __init__(self):
        self.counter = 0
        self.previous_type = ""
        self.previous_lang = ""
        self.previous2_type = ""
        self.previous2_lang = ""
        self.previous_text = ""

    def render(self, blocks: list[dict], tight: bool = False) -> str:
        out: list[str] = []
        for block in blocks:
            kind = block["type"]
            if kind == "heading":
                self.counter += 1
                level = min(6, max(1, int(block["level"])))
                out.append(
                    f'<h{level} id="h-{self.counter}">{html_inline(block["text"])}</h{level}>'
                )
            elif kind == "paragraph":
                if tight:
                    out.append(html_inline(block["text"]))
                else:
                    out.append(f"<p>{html_inline(block['text'])}</p>")
            elif kind == "code":
                lang = (block.get("lang") or "").lower()
                is_cpp = lang in ("cpp", "c++", "cc", "cxx", "c")
                if is_cpp:
                    label = "C++ 代码"
                elif lang in ("text", "txt", ""):
                    if self.previous_type == "code" and self.previous_lang in ("cpp", "c++", "cc", "cxx", "c"):
                        label = "程序输出"
                    elif (
                        self.previous_type == "paragraph"
                        and self.previous2_type == "code"
                        and self.previous2_lang in ("cpp", "c++", "cc", "cxx", "c")
                        and re.search(r"(输出|运行结果|结果)\s*[：:]?\s*$", self.previous_text)
                    ):
                        label = "程序输出"
                    elif any(ch in block["text"] for ch in "├└│─"):
                        label = "结构示意"
                    else:
                        label = "文本"
                else:
                    label = lang.upper() + " 代码"
                body = _highlight_cpp(block["text"]) if is_cpp else _esc(block["text"])
                cls = "code-block output" if label == "程序输出" else "code-block"
                out.append(
                    f'<div class="{cls}"><div class="code-label">{_esc(label)}</div>'
                    f"<pre><code>{body}</code></pre></div>"
                )
            elif kind == "list":
                tag = "ol" if block.get("ordered") else "ul"
                start = block.get("start", 1)
                attr = f' start="{start}"' if tag == "ol" and start != 1 else ""
                items = []
                for item in block.get("items", []):
                    inner = self.render(item, tight=True)
                    items.append(f"<li>{inner}</li>")
                out.append(f"<{tag}{attr}>{''.join(items)}</{tag}>")
            elif kind == "table":
                header = block.get("header", [])
                rows = block.get("rows", [])
                head = "".join(f"<th>{html_inline(c)}</th>" for c in header)
                body_rows = "".join(
                    "<tr>" + "".join(f"<td>{html_inline(c)}</td>" for c in row) + "</tr>"
                    for row in rows
                )
                out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table>")
            elif kind == "quote":
                label = block.get("label") or "说明"
                parts = [html_inline(line) for line in block.get("text", "").splitlines() if line.strip()]
                body_html = "<br>".join(parts)
                out.append(
                    f'<div class="callout"><div class="callout-label">{_esc(label)}</div>'
                    f'<div class="callout-body"><p>{body_html}</p></div></div>'
                )
            elif kind == "hr":
                out.append("<hr>")
            self.previous2_type = self.previous_type
            self.previous2_lang = self.previous_lang
            self.previous_type = kind
            self.previous_lang = (block.get("lang") or "").lower() if kind == "code" else ""
            self.previous_text = block.get("text", "") if kind == "paragraph" else ""
        return "\n".join(out)


def render_markdown(text: str, out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def build_html(text: str, title: str, css_path: str | Path) -> str:
    css = Path(css_path).read_text(encoding="utf-8")
    body = _HtmlRenderer().render(parse_text(text))
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        f"<title>{_esc(title)}</title>\n<style>\n{css}\n</style>\n</head>\n"
        f"<body>\n<main class=\"doc\">\n{body}\n</main>\n</body>\n</html>\n"
    )


def render_html(text: str, title: str, out_path: str | Path, css_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_html(text, title, css_path), encoding="utf-8")
    return path


def render_pdf(html_path: str | Path, out_path: str | Path, title: str, assets_dir: str | Path) -> Path:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 node，无法调用无头 Edge 生成 PDF")
    script = Path(assets_dir) / "print_pdf.js"
    if not script.exists():
        raise RuntimeError(f"缺少 PDF 打印脚本：{script}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [node, str(script), str(Path(html_path).resolve()), str(out.resolve()), title],
        capture_output=True,
        timeout=180,
    )
    if result.returncode != 0:
        message = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"PDF 渲染失败：{message or '未知错误'}")
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("PDF 渲染失败：输出文件为空")
    return out


def _set_run_font(run, name: str, size: float | None = None, bold: bool | None = None,
                  italic: bool | None = None, color: str | None = None) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = name
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:eastAsia"), name)


def _set_style_font(style, name: str, size: float, color: str | None = None, bold: bool | None = None) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    style.font.name = name
    style.font.size = Pt(size)
    if color:
        style.font.color.rgb = RGBColor.from_string(color)
    if bold is not None:
        style.font.bold = bold
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:eastAsia"), name)


def _add_inline(paragraph, text: str, default_bold: bool = False) -> None:
    for item in inline_runs(text):
        run = paragraph.add_run(item["text"])
        _set_run_font(
            run,
            "Consolas" if item["code"] else "Microsoft YaHei",
            size=9.0 if item["code"] else None,
            bold=bool(item["bold"] or default_bold),
            italic=bool(item["italic"]),
            color="7C4939" if item["code"] else None,
        )


def _shade_paragraph(paragraph, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def _add_page_field(paragraph, field: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = field
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(separate)
    run._r.append(text)
    run._r.append(end)
    _set_run_font(run, "Microsoft YaHei", size=8, color="8E887E")


class _DocxRenderer:
    def __init__(self, title: str):
        from docx import Document
        from docx.shared import Mm

        self.doc = Document()
        self.title = title
        section = self.doc.sections[0]
        section.page_width = Mm(210)
        section.page_height = Mm(297)
        section.left_margin = Mm(20)
        section.right_margin = Mm(20)
        section.top_margin = Mm(22)
        section.bottom_margin = Mm(18)

        _set_style_font(self.doc.styles["Normal"], "Microsoft YaHei", 10.5, color="1E1C19")
        normal = self.doc.styles["Normal"].paragraph_format
        normal.line_spacing = 1.55
        normal.space_after = Mm(2.5)
        for level, size in ((1, 22), (2, 15), (3, 12), (4, 11)):
            try:
                _set_style_font(self.doc.styles[f"Heading {level}"], "Microsoft YaHei", size, color="171512", bold=True)
            except KeyError:
                pass
        self._setup_footer()

    def _setup_footer(self) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        footer = self.doc.sections[0].footer
        p = footer.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = 0
        p.paragraph_format.space_after = 0
        run = p.add_run(self.title + "  ·  第 ")
        _set_run_font(run, "Microsoft YaHei", size=8, color="8E887E")
        _add_page_field(p, "PAGE")
        run = p.add_run(" 页 / 共 ")
        _set_run_font(run, "Microsoft YaHei", size=8, color="8E887E")
        _add_page_field(p, "NUMPAGES")
        run = p.add_run(" 页")
        _set_run_font(run, "Microsoft YaHei", size=8, color="8E887E")

    def add(self, blocks: list[dict], level: int = 0) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Mm

        for block in blocks:
            kind = block["type"]
            if kind == "heading":
                hlevel = min(4, max(1, int(block["level"])))
                p = self.doc.add_paragraph(style=f"Heading {hlevel}")
                _add_inline(p, block["text"], default_bold=True)
            elif kind == "paragraph":
                p = self.doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                _add_inline(p, block["text"])
            elif kind == "code":
                label = self.doc.add_paragraph()
                run = label.add_run((block.get("lang") or "").upper() + " 代码" if block.get("lang") else "代码")
                _set_run_font(run, "Microsoft YaHei", size=8, bold=True, color="9A9183")
                label.paragraph_format.space_before = Mm(3)
                label.paragraph_format.space_after = Mm(1)
                p = self.doc.add_paragraph()
                p.paragraph_format.left_indent = Mm(2)
                p.paragraph_format.line_spacing = 1.1
                p.paragraph_format.space_before = Mm(2)
                p.paragraph_format.space_after = Mm(4)
                if len(block["text"].splitlines()) <= 30:
                    p.paragraph_format.keep_together = True
                _shade_paragraph(p, "F5F1E8")
                lines = block["text"].splitlines() or [""]
                for idx, line in enumerate(lines):
                    run = p.add_run(line)
                    _set_run_font(run, "Consolas", size=8.8, color="28231D")
                    if idx < len(lines) - 1:
                        run.add_break()
            elif kind == "list":
                for item in block.get("items", []):
                    first = True
                    for child in item:
                        if first and child["type"] == "paragraph":
                            style = "List Number" if block.get("ordered") else "List Bullet"
                            if level > 0:
                                style += f" {min(3, level + 1)}"
                            p = self.doc.add_paragraph(style=style)
                            _add_inline(p, child["text"])
                            first = False
                        else:
                            self.add([child], level + 1)
                            first = False
                    if first:
                        p = self.doc.add_paragraph(style="List Bullet")
                        p.add_run("")
            elif kind == "table":
                header = block.get("header", [])
                rows = block.get("rows", [])
                cols = len(header) or 1
                table = self.doc.add_table(rows=1, cols=cols)
                table.style = "Table Grid"
                for idx, cell_text in enumerate(header):
                    cell = table.rows[0].cells[idx]
                    cell.text = ""
                    p = cell.paragraphs[0]
                    run = p.add_run(plain_text(cell_text))
                    _set_run_font(run, "Microsoft YaHei", size=9, bold=True)
                for row in rows:
                    cells = table.add_row().cells
                    for idx in range(cols):
                        cells[idx].text = ""
                        p = cells[idx].paragraphs[0]
                        run = p.add_run(plain_text(row[idx] if idx < len(row) else ""))
                        _set_run_font(run, "Microsoft YaHei", size=9)
                self.doc.add_paragraph()
            elif kind == "quote":
                p = self.doc.add_paragraph()
                p.paragraph_format.left_indent = Mm(6)
                p.paragraph_format.space_before = Mm(2)
                p.paragraph_format.space_after = Mm(3)
                if block.get("label"):
                    run = p.add_run(block["label"] + "  ")
                    _set_run_font(run, "Microsoft YaHei", size=9, bold=True, color="C8483A")
                run = p.add_run(block.get("text", ""))
                _set_run_font(run, "Microsoft YaHei", size=9.7, italic=False, color="3D3730")
            elif kind == "hr":
                self.doc.add_paragraph()

    def save(self, out_path: str | Path) -> Path:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path))
        return path


def render_docx(text: str, title: str, out_path: str | Path) -> Path:
    renderer = _DocxRenderer(title)
    renderer.add(parse_text(text))
    return renderer.save(out_path)


def render_all(
    final_text: str,
    title: str,
    formats: list[str],
    output_dir: str | Path,
    work_dir: str | Path,
    assets_dir: str | Path,
) -> dict[str, str]:
    output_dir = Path(output_dir)
    work_dir = Path(work_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, str] = {}
    for fmt in formats:
        if fmt == "md":
            out = render_markdown(final_text, output_dir / "result.md")
        elif fmt == "docx":
            out = render_docx(final_text, title, output_dir / "result.docx")
        elif fmt == "pdf":
            html_path = render_html(final_text, title, work_dir / "result.html", Path(assets_dir) / "pdf.css")
            out = render_pdf(html_path, output_dir / "result.pdf", title, assets_dir)
        else:
            raise ValueError(f"不支持的输出格式：{fmt}")
        results[fmt] = str(out)
    return results
