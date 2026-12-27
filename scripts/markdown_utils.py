# -*- coding: utf-8 -*-
"""Small, dependency-free Markdown utilities for the document pipeline.

The parser intentionally covers the subset used by document notes:
headings, paragraphs, fenced code, flat/nested lists, tables, blockquotes,
inline bold/italic/code/links, and source comments.  It is not a full
CommonMark implementation.
"""
from __future__ import annotations

import html
import re
from pathlib import Path


LIST_RE = re.compile(r"^(\s*)([-*+]|\d+\.)\s+(.*)$")
FENCE_RE = re.compile(r"^\s*```([^\s`]*)\s*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
INLINE_TOKEN_RE = re.compile(
    r"(\*\*[^*\n]+?\*\*|`[^`\n]+`|\*[^*\n]+?\*|\[[^\]]+\]\([^)]+\))"
)


def read_text(path: str | Path) -> str:
    """Read UTF-8 text, with a GB18030 fallback for older Chinese files."""
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def normalize_markdown(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    return text.strip("\n") + "\n"


SOURCE_COMMENT_RE = re.compile(r"^[ \t]*<!--\s*source:.*?-->[ \t]*$", re.M)


def strip_source_comments(text: str) -> str:
    """Remove pipeline source-location comments before final rendering."""
    text = SOURCE_COMMENT_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return normalize_markdown(text)


def plain_text(text: str) -> str:
    """Approximate plain text for headings, filenames and DOCX cells."""
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "")
    text = re.sub(r"(?<!\*)\*(?!\*)([^*\n]+?)(?<!\*)\*(?!\*)", r"\1", text)
    return text.strip()


def html_inline(text: str) -> str:
    """Render the inline Markdown subset to HTML."""
    codes: list[str] = []

    def keep_code(match: re.Match) -> str:
        codes.append(match.group(1))
        return f"\x00C{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", keep_code, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(
        r"(?<!\*)\*(?!\*)([^*\n]+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", text
    )
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>',
        text,
    )
    for i, code in enumerate(codes):
        text = text.replace(
            f"\x00C{i}\x00", f"<code>{html.escape(code, quote=False)}</code>"
        )
    return text


def inline_runs(text: str) -> list[dict]:
    """Split inline Markdown into runs for python-docx.

    Each item is {"text", "bold", "italic", "code"}.  Links are reduced to
    their label.  This is intentionally simple and predictable.
    """
    runs: list[dict] = []
    pos = 0
    for m in INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            runs.append({"text": text[pos:m.start()], "bold": False, "italic": False, "code": False})
        token = m.group(0)
        if token.startswith("**") and token.endswith("**"):
            runs.append({"text": token[2:-2], "bold": True, "italic": False, "code": False})
        elif token.startswith("`") and token.endswith("`"):
            runs.append({"text": token[1:-1], "bold": False, "italic": False, "code": True})
        elif token.startswith("*") and token.endswith("*"):
            runs.append({"text": token[1:-1], "bold": False, "italic": True, "code": False})
        else:
            link = re.match(r"\[([^\]]+)\]\(([^)]+)\)", token)
            runs.append({"text": link.group(1) if link else token, "bold": False, "italic": False, "code": False})
        pos = m.end()
    if pos < len(text):
        runs.append({"text": text[pos:], "bold": False, "italic": False, "code": False})
    return runs or [{"text": text, "bold": False, "italic": False, "code": False}]


def _fence_toggle(line: str, in_fence: bool) -> tuple[bool, bool]:
    """Return (is_fence_line, new_state) for a line outside prose."""
    is_fence = bool(FENCE_RE.match(line))
    if is_fence:
        return True, not in_fence
    return False, in_fence


def top_heading_level(text: str) -> int | None:
    lines = text.splitlines()
    in_fence = False
    levels: list[int] = []
    for line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(line)
        if m:
            levels.append(len(m.group(1)))
    return min(levels) if levels else None


def split_sections(text: str, level: int = 1) -> list[tuple[str, str]]:
    """Split Markdown into sections at a heading level, respecting fences.

    Returns [(title, body_without_heading)].  Content before the first
    heading, if meaningful, becomes a "前言" section.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    sections: list[tuple[str, str]] = []
    title: str | None = None
    body: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal title, body
        content = "\n".join(body).strip()
        if title is not None or content:
            sections.append((title or "前言", content))
        title = None
        body = []

    for line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
            body.append(line)
            continue
        if not in_fence:
            m = HEADING_RE.match(line)
            if m and len(m.group(1)) == level:
                flush()
                title = plain_text(m.group(2))
                continue
        body.append(line)
    flush()
    return [
        (t, b)
        for t, b in sections
        if b.strip() or t not in ("前言",)
    ]


def _paragraph_blocks(text: str) -> list[str]:
    """Split at blank lines, keeping fenced code blocks intact."""
    lines = text.splitlines()
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
            current.append(line)
            continue
        if not in_fence and not line.strip():
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return blocks


def chunk_by_size(text: str, max_chars: int) -> list[str]:
    """Group paragraphs into chunks no larger than max_chars when possible."""
    max_chars = max(500, int(max_chars))
    blocks = _paragraph_blocks(text)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if current:
            chunks.append("\n\n".join(current).strip())
        current = []
        current_len = 0

    for block in blocks:
        if not block:
            continue
        # Keep a fenced block together even if it exceeds the soft limit.
        if block.count("\n") and any(FENCE_RE.match(line) for line in block.splitlines()):
            if current:
                flush()
            chunks.append(block)
            continue
        extra = len(block) + (2 if current else 0)
        if current and current_len + extra > max_chars:
            flush()
        if len(block) > max_chars:
            # Split unusually long prose by lines.
            buf: list[str] = []
            size = 0
            for line in block.splitlines():
                add = len(line) + 1
                if buf and size + add > max_chars:
                    chunks.append("\n".join(buf))
                    buf = []
                    size = 0
                buf.append(line)
                size += add
            if buf:
                chunks.append("\n".join(buf))
            continue
        current.append(block)
        current_len += extra
    flush()
    return chunks or [text]


def is_block_start(line: str) -> bool:
    stripped = line.lstrip(" ")
    indent = len(line) - len(stripped)
    if indent > 3:
        return False
    if stripped.startswith("```"):
        return True
    if HEADING_RE.match(stripped):
        return True
    if stripped.startswith(">"):
        return True
    if stripped.startswith("|"):
        return True
    if LIST_RE.match(line):
        return True
    return False


def _split_table_row(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    cells = re.split(r"(?<!\\)\|", row)
    return [cell.replace("\\|", "|").strip() for cell in cells]


def _is_separator(cells: list[str]) -> bool:
    return all(re.fullmatch(r":?-{1,}:?", cell.strip()) for cell in cells) and bool(cells)


def _parse_table(lines: list[str], i: int) -> tuple[dict, int]:
    n = len(lines)
    block: list[str] = []
    while i < n and lines[i].strip().startswith("|"):
        block.append(lines[i].strip())
        i += 1
    if len(block) < 2:
        return {"type": "paragraph", "text": "\n".join(block)}, i
    header = _split_table_row(block[0])
    rows_raw = [_split_table_row(r) for r in block[2:]]
    rows = [r for r in rows_raw if not _is_separator(r)]
    width = max([len(header)] + [len(r) for r in rows])
    header += [""] * (width - len(header))
    rows = [r + [""] * (width - len(r)) for r in rows]
    return {"type": "table", "header": header, "rows": rows}, i


def _parse_quote(lines: list[str], i: int) -> tuple[dict, int]:
    n = len(lines)
    parts: list[str] = []
    while i < n and lines[i].lstrip(" ").startswith(">"):
        line = lines[i].lstrip(" ")
        line = line[1:]
        if line.startswith(" "):
            line = line[1:]
        parts.append(line.rstrip())
        i += 1
    text = "\n".join(parts).strip()
    m = re.match(r"^\*\*(.+?)\*\*\s*(.*)$", text, re.S)
    if m:
        label = plain_text(m.group(1))
        body = m.group(2).strip()
    else:
        label = ""
        body = text
    return {"type": "quote", "label": label, "text": body}, i


def _parse_list(lines: list[str], i: int) -> tuple[dict, int]:
    n = len(lines)
    first = LIST_RE.match(lines[i])
    base_indent = len(first.group(1))
    ordered = first.group(2)[0].isdigit()
    start = int(re.match(r"\d+", first.group(2)).group()) if ordered else 1
    content_indent = base_indent + len(first.group(2)) + 1
    items: list[list[dict]] = []

    while i < n:
        m = LIST_RE.match(lines[i])
        if not m or len(m.group(1)) != base_indent:
            break
        if m.group(2)[0].isdigit() != ordered:
            break
        content = [m.group(3)]
        i += 1

        while i < n:
            line = lines[i]
            if not line.strip():
                j = i
                while j < n and not lines[j].strip():
                    j += 1
                if j >= n:
                    i = j
                    break
                next_indent = len(lines[j]) - len(lines[j].lstrip(" "))
                nxt = LIST_RE.match(lines[j])
                if next_indent > base_indent:
                    content.extend([""] * (j - i))
                    i = j
                    continue
                if (
                    nxt
                    and len(nxt.group(1)) == base_indent
                    and (nxt.group(2)[0].isdigit() == ordered)
                ):
                    i = j
                    break
                break

            line_indent = len(line) - len(line.lstrip(" "))
            if line_indent > base_indent:
                remove = min(line_indent, content_indent)
                content.append(line[remove:])
                i += 1
                continue

            nxt = LIST_RE.match(line)
            if nxt and len(nxt.group(1)) == base_indent:
                break
            if is_block_start(line):
                break
            content.append(line)
            i += 1

        items.append(parse_blocks(content))

        j = i
        while j < n and not lines[j].strip():
            j += 1
        if j < n:
            nxt = LIST_RE.match(lines[j])
            if (
                nxt
                and len(nxt.group(1)) == base_indent
                and (nxt.group(2)[0].isdigit() == ordered)
            ):
                i = j
                continue
        break

    return {"type": "list", "ordered": ordered, "start": start, "items": items}, i


def parse_blocks(lines: list[str]) -> list[dict]:
    out: list[dict] = []
    n = len(lines)
    i = 0
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence = FENCE_RE.match(line)
        if fence:
            lang = fence.group(1)
            i += 1
            code_lines: list[str] = []
            while i < n and not FENCE_RE.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            out.append({"type": "code", "lang": lang, "text": "\n".join(code_lines).rstrip()})
            continue

        hm = HEADING_RE.match(line)
        if hm:
            out.append({"type": "heading", "level": len(hm.group(1)), "text": hm.group(2).strip()})
            i += 1
            continue

        if line.lstrip(" ").startswith(">"):
            block, i = _parse_quote(lines, i)
            out.append(block)
            continue

        if line.strip().startswith("|"):
            block, i = _parse_table(lines, i)
            out.append(block)
            continue

        if LIST_RE.match(line):
            block, i = _parse_list(lines, i)
            out.append(block)
            continue

        if line.strip() in ("---", "***", "___"):
            out.append({"type": "hr"})
            i += 1
            continue

        para = [line]
        i += 1
        while i < n and lines[i].strip() and not is_block_start(lines[i]):
            para.append(lines[i])
            i += 1
        out.append({"type": "paragraph", "text": " ".join(p.strip() for p in para)})
    return out


def parse_text(text: str) -> list[dict]:
    return parse_blocks(text.replace("\r\n", "\n").replace("\r", "\n").splitlines())


def balanced_code_fences(text: str) -> bool:
    count = 0
    for line in text.splitlines():
        if FENCE_RE.match(line):
            count += 1
    return count % 2 == 0


def collect_headings(text: str) -> list[tuple[int, str]]:
    headings: list[tuple[int, str]] = []
    for block in parse_text(text):
        if block["type"] == "heading":
            headings.append((block["level"], plain_text(block["text"])))
    return headings
