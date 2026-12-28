#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end smoke tests for the generic document pipeline."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
PIPELINE = SKILL_DIR / "scripts" / "pipeline.py"

GENERIC_MD = """# 示例文档

这是一份用于测试通用流水线的短文档。

## 使用说明

- 支持 Markdown 输入
- 默认输出 Markdown
- 可按需输出 DOCX 与 PDF

> 提示：正文内容应当保留。
"""

COURSE_MD = """# 第1章 测试课程

## 本章导览

本章用于验证课程 profile 的必备小节与代码检查。

## 知识点梳理

类与对象是面向对象程序设计的基础。

## 典型代码示例

```cpp
#include <iostream>
using namespace std;

int main() {
    cout << "hello" << endl;
    return 0;
}
```

输出：

```text
hello
```

## 高频考点

注意程序的输出结果。

## 易错点

不要把输出写错。

## 考前速记

先理解，再记忆。
"""

COURSE_BAD_MD = COURSE_MD.replace("```text\nhello\n```", "```text\ngoodbye\n```")


def make_text_pdf(
    path: Path,
    pages: list[list[str]],
    outline: list[tuple[str, int]] | None = None,
) -> None:
    """Create a small real PDF (ASCII text) for chapter detection tests."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for lines in pages:
        page = writer.add_blank_page(width=595, height=842)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): font_ref}
                )
            }
        )
        operations = ["BT", "/F1 16 Tf", "72 760 Td"]
        for index, line in enumerate(lines):
            if index:
                operations.append("0 -24 Td")
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            operations.append(f"({safe}) Tj")
        operations.append("ET")
        content = DecodedStreamObject()
        content.set_data("\n".join(operations).encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(content)
    if outline:
        for title, page_index in outline:
            writer.add_outline_item(title, page_index)
    writer.write(str(path))


def run_cli(*args: str, expect: int = 0) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(PIPELINE), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if proc.returncode != expect:
        print("STDOUT:\n" + proc.stdout)
        print("STDERR:\n" + proc.stderr)
        raise AssertionError(
            f"command exited {proc.returncode}, expected {expect}: {args}"
        )
    return proc


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_generic(root: Path, with_pdf: bool) -> Path | None:
    sample = root / "generic.md"
    sample.write_text(GENERIC_MD, encoding="utf-8")
    work = root / "generic-work"
    formats = "md,docx,pdf" if with_pdf else "md,docx"
    run_cli("run", "--input", str(sample), "--out", str(work), "--profile", "generic", "--title", "通用测试文档", "--formats", formats)
    assert (work / "output" / "result.md").exists()
    md = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "示例文档" in md and "支持 Markdown 输入" in md
    assert "<!-- source:" not in md
    assert (work / "output" / "result.docx").exists() and (work / "output" / "result.docx").stat().st_size > 1000
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["ok"] is True
    if with_pdf:
        assert (work / "output" / "result.pdf").exists() and (work / "output" / "result.pdf").stat().st_size > 5000
        from pypdf import PdfReader

        pdf = PdfReader(str(work / "output" / "result.pdf"))
        assert len(pdf.pages) >= 1
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        assert "<!-- source:" not in text
    print("PASS generic:", formats)
    return work / "output" / "result.pdf" if with_pdf else None


def test_course_positive(root: Path) -> None:
    sample = root / "course.md"
    sample.write_text(COURSE_MD, encoding="utf-8")
    work = root / "course-work"
    # Leave profile on auto to also verify course detection.
    run_cli("run", "--input", str(sample), "--out", str(work), "--profile", "auto", "--formats", "md,docx")
    manifest = load_json(work / "process" / "manifest.json")
    assert manifest["profile"] == "course", manifest["profile"]
    assert (work / "output" / "result.md").exists() and (work / "output" / "result.docx").exists()
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["ok"] is True
    assert validation["checks"]["required_sections"] is True
    assert validation["checks"]["code_check"]["all_ok"] is True
    cache_dir = Path(os.environ["DOCPIPE_CACHE_DIR"])
    assert any((cache_dir / "codecheck").glob("*.json"))
    print("PASS course positive + auto profile")


def test_course_negative(root: Path) -> None:
    sample = root / "bad.md"
    sample.write_text(COURSE_BAD_MD, encoding="utf-8")
    work = root / "bad-work"
    proc = run_cli("run", "--input", str(sample), "--out", str(work), "--profile", "course", "--formats", "md", expect=1)
    assert "ERROR:" in proc.stdout
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["ok"] is False
    assert validation["checks"]["code_check"]["all_ok"] is False
    assert not (work / "output" / "result.docx").exists()
    print("PASS course negative: code output mismatch blocks output")


def test_final_chunks(root: Path) -> None:
    sample = root / "rewrite.md"
    sample.write_text("# 原标题\n\n原始正文。\n", encoding="utf-8")
    work = root / "rewrite-work"
    run_cli("extract", "--input", str(sample), "--out", str(work), "--profile", "generic")
    manifest = load_json(work / "process" / "manifest.json")
    chunk_id = manifest["chunks"][0]["id"]
    (work / "process" / "final_chunks" / f"{chunk_id}.md").write_text(
        "# 改写标题\n\n改写后的正文。\n", encoding="utf-8"
    )
    run_cli("finalize", "--work", str(work), "--formats", "md")
    result = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "改写后的正文" in result and "原始正文" not in result
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["used_final_chunks"] == 1
    print("PASS final_chunks merge")


def test_require_final_chapters(root: Path) -> None:
    sample = root / "require-chapters.md"
    sample.write_text(
        "# 第1章 必填\n\n第一章原文。\n\n# 第2章 必填\n\n第二章原文。\n",
        encoding="utf-8",
    )
    work = root / "require-chapters-work"
    run_cli("extract", "--input", str(sample), "--out", str(work), "--profile", "generic")
    proc = run_cli(
        "finalize",
        "--work", str(work),
        "--formats", "md",
        "--require-final-chapters",
        expect=1,
    )
    assert "缺少 final_chapters" in proc.stdout
    assert not (work / "output" / "result.md").exists()
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["require_final_chapters"] is True
    assert validation["missing_final_chapters"] == ["ch001", "ch002"]
    manifest = load_json(work / "process" / "manifest.json")
    for chapter in manifest["chapters"]:
        (work / "process" / chapter["final"]).write_text(
            f"# {chapter['title']}\n\n已整理内容。\n", encoding="utf-8"
        )
    run_cli(
        "finalize",
        "--work", str(work),
        "--formats", "md",
        "--require-final-chapters",
    )
    assert (work / "output" / "result.md").exists()
    print("PASS require_final_chapters gate")


def test_office_inputs(root: Path) -> None:
    from docx import Document
    from pptx import Presentation

    docx_path = root / "input.docx"
    doc = Document()
    doc.add_heading("测试 DOCX", level=1)
    doc.add_paragraph("这是来自 Word 的正文。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "列1"
    table.cell(0, 1).text = "列2"
    table.cell(1, 0).text = "A"
    table.cell(1, 1).text = "B"
    doc.save(str(docx_path))
    work = root / "docx-work"
    run_cli("run", "--input", str(docx_path), "--out", str(work), "--profile", "generic", "--formats", "md")
    text = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "来自 Word 的正文" in text and "| 列1 | 列2 |" in text
    print("PASS DOCX input")

    pptx_path = root / "input.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "测试幻灯片"
    slide.placeholders[1].text = "这是来自 PPT 的正文。"
    prs.save(str(pptx_path))
    work = root / "pptx-work"
    run_cli("run", "--input", str(pptx_path), "--out", str(work), "--profile", "generic", "--formats", "md")
    text = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "这是来自 PPT 的正文" in text
    print("PASS PPTX input")


def test_pdf_input(root: Path, pdf_path: Path) -> None:
    work = root / "pdf-work"
    run_cli("extract", "--input", str(pdf_path), "--out", str(work), "--profile", "generic")
    manifest = load_json(work / "process" / "manifest.json")
    assert manifest["chunks"], "PDF extraction produced no chunks"
    normalized = (work / "process" / "normalized" / "result.md").read_text(encoding="utf-8")
    assert "示例文档" in normalized
    run_cli("finalize", "--work", str(work), "--formats", "md")
    assert (work / "output" / "result.md").exists()
    print("PASS PDF input")


def test_workflow(root: Path) -> None:
    sample = root / "workflow.md"
    sample.write_text(GENERIC_MD, encoding="utf-8")

    work = root / "workflow-work"
    proc = run_cli(
        "workflow", "--name", "full",
        "--input", str(sample), "--out", str(work),
        "--profile", "generic", "--formats", "md,docx",
    )
    assert "STAGE render (render) OK" in proc.stdout
    assert (work / "output" / "result.md").exists()
    assert (work / "output" / "result.docx").exists()
    assert load_json(work / "process" / "reports" / "validation.json")["ok"] is True

    only = root / "workflow-only"
    proc = run_cli(
        "workflow", "--name", "extract_only",
        "--input", str(sample), "--out", str(only),
        "--profile", "generic",
    )
    assert "STAGE extract (extract) OK" in proc.stdout
    assert (only / "process" / "manifest.json").exists()
    assert not (only / "process" / "reports" / "validation.json").exists()
    print("PASS workflow full + extract_only")


def test_workflow_condition(root: Path) -> None:
    sample = root / "workflow-bad.md"
    sample.write_text(COURSE_BAD_MD, encoding="utf-8")
    work = root / "workflow-bad-work"
    proc = run_cli(
        "workflow", "--name", "full",
        "--input", str(sample), "--out", str(work),
        "--profile", "course", "--formats", "md,docx",
        expect=1,
    )
    assert "STAGE render (render) SKIP" in proc.stdout
    assert not (work / "output" / "result.docx").exists()
    assert load_json(work / "process" / "reports" / "validation.json")["ok"] is False
    print("PASS workflow conditional render skip")


def test_ocr_inputs(root: Path) -> None:
    sys.path.insert(0, str(SKILL_DIR / "scripts"))
    import ocr

    available, reason = ocr.ocr_available()
    if not available:
        print("SKIP OCR:", reason)
        return
    image = HERE / "ocr_test.png"
    scanned_pdf = HERE / "ocr_scan.pdf"
    assert image.exists() and scanned_pdf.exists()

    work = root / "ocr-image"
    run_cli(
        "run", "--input", str(image), "--out", str(work),
        "--profile", "generic", "--formats", "md", "--ocr", "auto",
    )
    text = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "对象" in text and "virtual" in text
    cache_dir = Path(os.environ["DOCPIPE_CACHE_DIR"])
    assert any((cache_dir / "ocr").glob("*.json"))

    work = root / "ocr-pdf"
    run_cli(
        "extract", "--input", str(scanned_pdf), "--out", str(work),
        "--profile", "generic", "--ocr", "auto",
    )
    manifest = load_json(work / "process" / "manifest.json")
    chunk_text = (work / "process" / manifest["chunks"][0]["raw"]).read_text(encoding="utf-8")
    assert "课程讲义" in chunk_text

    work = root / "ocr-never"
    proc = run_cli(
        "run", "--input", str(image), "--out", str(work),
        "--profile", "generic", "--formats", "md", "--ocr", "never",
        expect=2,
    )
    assert "需要 OCR" in (proc.stderr + proc.stdout)
    print("PASS OCR image + scanned PDF")


def test_incremental(root: Path) -> None:
    sample = root / "incremental.md"
    sample.write_text(
        "# 第1章 保留\n\n第一章原文。\n\n# 第2章 修改\n\n第二章原文。\n",
        encoding="utf-8",
    )
    work = root / "incremental-work"
    run_cli("extract", "--input", str(sample), "--out", str(work), "--profile", "generic")
    first = load_json(work / "process" / "manifest.json")
    first_ids = [chapter["id"] for chapter in first["chapters"]]
    assert len(first_ids) == 2
    for chapter in first["chapters"]:
        (work / "process" / chapter["final"]).write_text(
            f"# {chapter['title']}\n\n旧笔记 {chapter['id']}\n",
            encoding="utf-8",
        )

    proc = run_cli(
        "extract", "--input", str(sample), "--out", str(work),
        "--profile", "generic", "--resume",
    )
    assert "RESUME=no-change" in proc.stdout
    second = load_json(work / "process" / "manifest.json")
    assert [c["id"] for c in second["chapters"]] == first_ids

    sample.write_text(
        "# 第1章 保留\n\n第一章原文。\n\n# 第2章 修改\n\n第二章新原文。\n",
        encoding="utf-8",
    )
    proc = run_cli(
        "extract", "--input", str(sample), "--out", str(work),
        "--profile", "generic", "--resume",
    )
    assert "RESUME=changed" in proc.stdout
    assert "REUSED_CHAPTER_FINALS=1" in proc.stdout
    third = load_json(work / "process" / "manifest.json")
    assert [c["id"] for c in third["chapters"]] == ["ch003", "ch004"]
    assert "旧笔记 ch001" in (work / "process" / third["chapters"][0]["final"]).read_text(encoding="utf-8")
    assert not (work / "process" / third["chapters"][1]["final"]).exists()
    assert not (work / "process" / "final_chapters" / "ch001.md").exists()

    proc = run_cli("notes-jobs", "--work", str(work))
    assert "NOTES_JOBS=1" in proc.stdout
    jobs = load_json(work / "process" / "notes_jobs.json")
    assert [job["chapter_id"] for job in jobs["jobs"]] == ["ch004"]
    (work / "process" / third["chapters"][1]["final"]).write_text(
        f"# {third['chapters'][1]['title']}\n\n新笔记。\n", encoding="utf-8"
    )
    proc = run_cli("notes-jobs", "--work", str(work))
    assert "NO_PENDING_CHAPTERS" in proc.stdout
    print("PASS incremental resume + chapter final reuse + notes-jobs")


def test_process_layout(root: Path) -> None:
    sample = root / "layout.md"
    sample.write_text("# 布局测试\n\n正文内容。\n", encoding="utf-8")
    work = root / "layout-work"
    run_cli(
        "extract",
        "--input", str(sample),
        "--out", str(work),
        "--profile", "generic",
    )
    assert (work / "process" / "manifest.json").exists()
    assert not (work / "manifest.json").exists()
    for name in (
        "chapters",
        "final_chapters",
        "chunks",
        "final_chunks",
        "normalized",
        "reports",
    ):
        assert (work / "process" / name).is_dir(), name
    for name in (
        "manifest.json",
        "chapters",
        "chunks",
        "normalized",
        "reports",
        "final_chapters",
        "final_chunks",
        "final.md",
        "notes_jobs.json",
    ):
        assert not (work / name).exists(), name
    run_cli("finalize", "--work", str(work), "--formats", "md")
    assert (work / "process" / "final.md").exists()
    assert (work / "process" / "reports" / "validation.json").exists()
    assert (work / "output" / "result.md").exists()
    print("PASS process folder layout")

    legacy = root / "legacy-layout-work"
    shutil.copytree(work, legacy)
    process = legacy / "process"
    for child in list(process.iterdir()):
        shutil.move(str(child), str(legacy / child.name))
    process.rmdir()
    assert (legacy / "manifest.json").exists()
    assert not (legacy / "process").exists()
    proc = run_cli("finalize", "--work", str(legacy), "--formats", "md")
    assert "MIGRATED_LAYOUT=legacy->process" in proc.stdout
    assert (legacy / "process" / "manifest.json").exists()
    assert not (legacy / "manifest.json").exists()
    assert not (legacy / "chunks").exists()
    assert (legacy / "output" / "result.md").exists()
    print("PASS legacy process layout migration")


def test_chapters(root: Path) -> None:
    sample = root / "chapters.md"
    sample.write_text(
        "# 第1章 甲\n\n第一章原文。\n\n# 第2章 乙\n\n第二章原文。\n",
        encoding="utf-8",
    )
    work = root / "chapter-md-work"
    run_cli("extract", "--input", str(sample), "--out", str(work), "--profile", "generic")
    manifest = load_json(work / "process" / "manifest.json")
    assert manifest["chapter_count"] == 2
    assert [c["title"] for c in manifest["chapters"]] == ["第1章 甲", "第2章 乙"]
    for chapter in manifest["chapters"]:
        assert chapter["detection"] == "heading"
        assert chapter["chunk_ids"]
        assert (work / "process" / chapter["raw"]).exists()
        for chunk_id in chapter["chunk_ids"]:
            chunk = next(c for c in manifest["chunks"] if c["id"] == chunk_id)
            assert chunk["chapter_id"] == chapter["id"]
        (work / "process" / chapter["final"]).write_text(
            f"# {chapter['title']}\n\n改写 {chapter['id']}\n", encoding="utf-8-sig"
        )
    run_cli("finalize", "--work", str(work), "--formats", "md")
    result = (work / "output" / "result.md").read_text(encoding="utf-8")
    assert "改写 ch001" in result and "改写 ch002" in result
    assert "第一章原文" not in result
    validation = load_json(work / "process" / "reports" / "validation.json")
    assert validation["used_final_chapters"] == 2
    assert validation["used_final_chunks"] == 0
    print("PASS chapter manifest + final_chapters merge")

    heading_pdf = root / "chapter-heading.pdf"
    make_text_pdf(
        heading_pdf,
        [
            ["Chapter 1 Alpha", "body one"],
            ["Chapter 1 Alpha", "body two"],
            ["Chapter 2 Beta", "body three"],
        ],
    )
    work = root / "chapter-heading-work"
    run_cli(
        "extract", "--input", str(heading_pdf), "--out", str(work),
        "--profile", "generic", "--ocr", "never",
    )
    manifest = load_json(work / "process" / "manifest.json")
    assert [c["title"] for c in manifest["chapters"]] == [
        "Chapter 1 Alpha",
        "Chapter 2 Beta",
    ]
    assert all(c["detection"] == "heading" for c in manifest["chapters"])
    print("PASS PDF chapter headings (with running header)")

    outline_pdf = root / "chapter-outline.pdf"
    make_text_pdf(
        outline_pdf,
        [
            ["This is the cover page for the outline detection test."],
            ["This is the first body page with enough text to avoid OCR."],
            ["This is the second body page with enough text for extraction."],
            ["This is the third body page with enough text for extraction."],
        ],
        outline=[("Chapter 1 Outline", 0), ("Chapter 2 Outline", 2)],
    )
    work = root / "chapter-outline-work"
    run_cli(
        "extract", "--input", str(outline_pdf), "--out", str(work),
        "--profile", "generic", "--ocr", "never",
    )
    manifest = load_json(work / "process" / "manifest.json")
    assert [c["title"] for c in manifest["chapters"]] == [
        "Chapter 1 Outline",
        "Chapter 2 Outline",
    ]
    assert all(c["detection"] == "outline" for c in manifest["chapters"])
    print("PASS PDF chapter outline")

    fallback_pdf = root / "plain-file.pdf"
    make_text_pdf(
        fallback_pdf,
        [
            ["This is a plain PDF page with enough text to pass the text threshold."],
            ["This is another plain PDF page with enough characters for extraction."],
        ],
    )
    work = root / "chapter-fallback-work"
    run_cli(
        "extract", "--input", str(fallback_pdf), "--out", str(work),
        "--profile", "generic", "--ocr", "never",
    )
    manifest = load_json(work / "process" / "manifest.json")
    assert manifest["chapter_count"] == 1
    assert manifest["chapters"][0]["title"] == fallback_pdf.stem
    assert manifest["chapters"][0]["detection"] == "file"
    print("PASS PDF chapter fallback: whole file")

    from docx import Document
    from pptx import Presentation

    docx_path = root / "chapters.docx"
    doc = Document()
    doc.add_heading("第1章 DOCX", level=1)
    doc.add_paragraph("DOCX 第一章。")
    doc.add_heading("第2章 DOCX", level=1)
    doc.add_paragraph("DOCX 第二章。")
    doc.save(str(docx_path))
    work = root / "chapter-docx-work"
    run_cli(
        "extract", "--input", str(docx_path), "--out", str(work),
        "--profile", "generic",
    )
    manifest = load_json(work / "process" / "manifest.json")
    assert [c["title"] for c in manifest["chapters"]] == ["第1章 DOCX", "第2章 DOCX"]
    assert all(c["detection"] == "heading" for c in manifest["chapters"])
    print("PASS DOCX chapters")

    pptx_path = root / "chapters.pptx"
    prs = Presentation()
    for title, body in [("Chapter 1 Slides", "slide one"), ("Chapter 2 Slides", "slide two")]:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    prs.save(str(pptx_path))
    work = root / "chapter-pptx-work"
    run_cli(
        "extract", "--input", str(pptx_path), "--out", str(work),
        "--profile", "generic",
    )
    manifest = load_json(work / "process" / "manifest.json")
    assert [c["title"] for c in manifest["chapters"]] == [
        "Chapter 1 Slides",
        "Chapter 2 Slides",
    ]
    assert all(c["detection"] == "slide_title" for c in manifest["chapters"])
    print("PASS PPTX chapter slide titles")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-pdf", action="store_true", help="also render PDF through Edge")
    parser.add_argument("--keep-work", action="store_true", help="keep tests/_work after success")
    args = parser.parse_args()
    try:
        work_root = HERE / "_work"
        work_root.mkdir(parents=True, exist_ok=True)
        # Sandbox ACLs may deny deleting directories under the workspace, so
        # keep the test run artifacts in tests/_work for inspection.
        root = Path(tempfile.mkdtemp(prefix="docpipe-smoke-", dir=work_root))
        os.environ["DOCPIPE_CACHE_DIR"] = str(root / "cache")
        pdf_path = test_generic(root, args.with_pdf)
        test_course_positive(root)
        test_course_negative(root)
        test_final_chunks(root)
        test_require_final_chapters(root)
        test_office_inputs(root)
        test_workflow(root)
        test_workflow_condition(root)
        test_ocr_inputs(root)
        test_incremental(root)
        test_process_layout(root)
        test_chapters(root)
        if pdf_path is not None:
            test_pdf_input(root, pdf_path)
        if not args.keep_work:
            shutil.rmtree(root, ignore_errors=True)
    except AssertionError:
        raise
    except Exception as exc:
        print(f"TEST FAILURE: {exc}")
        return 1
    print("ALL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
