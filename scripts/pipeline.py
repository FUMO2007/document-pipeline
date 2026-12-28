#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Document pipeline CLI: extract -> [parallel notes] -> validate -> render."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(HERE))

import codecheck  # noqa: E402
import cache  # noqa: E402
import extractors  # noqa: E402
import renderers  # noqa: E402
import workflow  # noqa: E402
from markdown_utils import (  # noqa: E402
    balanced_code_fences,
    normalize_markdown,
    parse_text,
    plain_text,
    strip_source_comments,
)


PROFILE_DIR = SKILL_DIR / "profiles"
ASSETS_DIR = SKILL_DIR / "assets"
SUPPORTED_FORMATS = ("md", "docx", "pdf")
EXTRACTOR_VERSION = "1"
PROCESS_DIRNAME = "process"
PROCESS_SUBDIRS = (
    "chapters",
    "final_chapters",
    "chunks",
    "final_chunks",
    "normalized",
    "reports",
)
PROCESS_FILES = (
    "manifest.json",
    "final.md",
    "draft.md",
    "result.html",
    "notes_jobs.json",
)
LEGACY_PROCESS_DIRS = ("final_chapters_full",)
FRONT_MATTER_TITLES = ("前言", "序", "序言", "目录", "封面")
KEYWORDS = {
    "course": [
        "课件", "讲义", "复习", "考点", "本章导览", "知识点梳理", "典型代码示例",
        "高频考点", "易错点", "考前速记", "课程", "习题", "考试",
    ],
    "report": ["报告", "摘要", "结论", "调研", "研究", "论文", "建议"],
    "meeting": ["会议纪要", "议题", "待办", "参会", "会议记录", "行动项"],
    "manual": ["操作手册", "使用说明", "安装步骤", "注意事项", "故障排查", "步骤"],
}


class PipelineError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def list_profiles() -> list[dict]:
    profiles = []
    for path in sorted(PROFILE_DIR.glob("*.json")):
        data = _read_json(path)
        data["_path"] = str(path)
        profiles.append(data)
    return profiles


def load_profile(profile_id: str) -> dict:
    if profile_id == "auto":
        raise PipelineError("内部错误：auto 需要先解析")
    path = PROFILE_DIR / f"{profile_id}.json"
    if not path.exists():
        available = ", ".join(p["id"] for p in list_profiles())
        raise PipelineError(f"未知 profile：{profile_id}；可用：{available}")
    return _read_json(path)


def detect_profile(files: list[Path], ocr_mode: str = "auto") -> str:
    text_parts = [p.name for p in files]
    for p in files:
        text_parts.append(extractors.preview_file(p, 5000, ocr_mode=ocr_mode))
    text = "\n".join(text_parts)
    scores = {
        pid: sum(1 for term in terms if term in text)
        for pid, terms in KEYWORDS.items()
    }
    if re.search(r"第\s*\d+\s*章", text):
        scores["course"] += 2
    best = max(scores, key=scores.get)
    return best if scores[best] >= 2 else "generic"


def gather_inputs(input_path: Path, exclude: Path | None = None) -> list[Path]:
    if not input_path.exists():
        raise PipelineError(f"输入路径不存在：{input_path}")
    if input_path.is_file():
        if input_path.suffix.lower() not in extractors.SUPPORTED_EXTS:
            raise PipelineError(f"不支持的输入类型：{input_path.name}")
        return [input_path]
    files: list[Path] = []
    for path in input_path.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in extractors.SUPPORTED_EXTS:
            continue
        if any(part.startswith(".") for part in path.relative_to(input_path).parts):
            continue
        if exclude is not None:
            try:
                if path.resolve().is_relative_to(exclude.resolve()):
                    continue
            except ValueError:
                pass
        files.append(path)
    files.sort(key=lambda p: (str(p.relative_to(input_path)).lower()))
    if not files:
        raise PipelineError(f"目录中没有可处理的 PDF/PPTX/DOCX/MD/图片：{input_path}")
    return files


def _doc_id(raw: str) -> str:
    value = re.sub(r'[\\/:*?"<>|]+', "_", raw).strip()
    return value or "document"


def process_dir(work: Path) -> Path:
    return work / PROCESS_DIRNAME


def _manifest_path(work: Path) -> Path:
    return process_dir(work) / "manifest.json"


def _ensure_layout(work: Path) -> Path:
    """Return the process directory, migrating the legacy root layout if needed."""
    work = work.resolve()
    process = process_dir(work)
    legacy_manifest = work / "manifest.json"
    if legacy_manifest.exists():
        if (process / "manifest.json").exists():
            raise PipelineError(
                f"检测到新旧两套任务布局：{work}\\manifest.json 与 "
                f"{process}\\manifest.json 同时存在，请先人工确认要保留哪一套"
            )
        moves: list[tuple[Path, Path]] = []
        for name in PROCESS_SUBDIRS + LEGACY_PROCESS_DIRS:
            source = work / name
            if source.exists():
                target = process / name
                if target.exists():
                    raise PipelineError(f"迁移旧布局时目标已存在：{target}")
                moves.append((source, target))
        for name in PROCESS_FILES:
            source = work / name
            if source.exists():
                target = process / name
                if target.exists():
                    raise PipelineError(f"迁移旧布局时目标已存在：{target}")
                moves.append((source, target))
        process.mkdir(parents=True, exist_ok=True)
        for source, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
        print(f"MIGRATED_LAYOUT=legacy->process; WORKDIR={work}")
    return process


def _clean_generated(work: Path) -> None:
    process = process_dir(work)
    if process.exists():
        shutil.rmtree(process)
    output = work / "output"
    if output.exists():
        shutil.rmtree(output)


def _unlink_if_exists(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _id_counter(records: list[dict], prefix: str) -> int:
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    highest = 0
    for record in records:
        match = pattern.match(str(record.get("id", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


def _input_artifacts_exist(
    out: Path,
    entry: dict,
    chapters_by_id: dict[str, dict],
    chunks_by_id: dict[str, dict],
) -> bool:
    normalized = entry.get("normalized")
    if not normalized or not (out / normalized).exists():
        return False
    for chapter_id in entry.get("chapter_ids", []):
        chapter = chapters_by_id.get(chapter_id)
        if not chapter:
            return False
        for key in ("raw", "final"):
            relative = chapter.get(key)
            if relative and key == "raw" and not (out / relative).exists():
                return False
    for chunk_id in entry.get("chunk_ids", []):
        chunk = chunks_by_id.get(chunk_id)
        if not chunk:
            return False
        for key in ("raw", "final"):
            relative = chunk.get(key)
            if relative and key == "raw" and not (out / relative).exists():
                return False
    return True


def _clean_input_artifacts(
    out: Path,
    entry: dict,
    chapters_by_id: dict[str, dict],
    chunks_by_id: dict[str, dict],
) -> None:
    for chapter_id in entry.get("chapter_ids", []):
        chapter = chapters_by_id.get(chapter_id)
        if not chapter:
            continue
        for key in ("raw", "final"):
            relative = chapter.get(key)
            if relative:
                _unlink_if_exists(out / relative)
    for chunk_id in entry.get("chunk_ids", []):
        chunk = chunks_by_id.get(chunk_id)
        if not chunk:
            continue
        for key in ("raw", "final"):
            relative = chunk.get(key)
            if relative:
                _unlink_if_exists(out / relative)
    normalized = entry.get("normalized")
    if normalized:
        _unlink_if_exists(out / normalized)


def _clean_stale_outputs(out: Path) -> None:
    process = process_dir(out)
    output = out / "output"
    if output.exists():
        shutil.rmtree(output, ignore_errors=True)
    for name in (
        "final.md",
        "draft.md",
        "result.html",
        "notes_jobs.json",
        "reports/validation.json",
        "reports/code.json",
    ):
        _unlink_if_exists(process / name)


def _chapter_content_hash(text: str) -> str:
    """Hash chapter text without source-location comments or file formatting noise."""
    clean = normalize_markdown(strip_source_comments(text)).strip()
    return cache.text_sha256(clean)


def extract_job(
    input_path: Path,
    out: Path,
    profile_id: str = "auto",
    title: str | None = None,
    doc_id: str | None = None,
    force: bool = False,
    ocr_mode: str = "auto",
    resume: bool = False,
) -> dict:
    if ocr_mode not in ("auto", "always", "never"):
        raise PipelineError(f"不支持的 OCR 模式：{ocr_mode}")
    if force and resume:
        raise PipelineError("--force 与 --resume/--only-changed 不能同时使用")
    input_path = input_path.resolve()
    out = out.resolve()
    if out == input_path or (input_path.is_dir() and out == input_path):
        raise PipelineError("输出目录不能与输入路径相同")

    process = _ensure_layout(out)
    manifest_path = _manifest_path(out)
    existing: dict | None = None
    if manifest_path.exists():
        if force:
            existing = None
        elif resume:
            existing = _read_json(manifest_path)
        else:
            raise PipelineError(
                f"工作任务已存在：{out}；复用未变化输入请加 --resume/--only-changed，"
                "完整重跑请加 --force"
            )
    elif out.exists() and any(out.iterdir()) and not force:
        raise PipelineError(f"输出目录非空：{out}；请换目录或加 --force")

    files = gather_inputs(input_path, exclude=out)
    if existing is not None:
        old_profile_id = str(existing.get("profile") or "generic")
        if profile_id == "auto":
            profile_id = old_profile_id
        elif profile_id != old_profile_id:
            raise PipelineError(
                f"profile 与已有任务不同：{profile_id} != {old_profile_id}；"
                "如需切换请使用 --force 重建"
            )
        if existing.get("ocr_mode") != ocr_mode:
            raise PipelineError("OCR 模式与已有任务不同；如需切换请使用 --force 重建")
        if existing.get("extractor_version") != EXTRACTOR_VERSION:
            raise PipelineError(
                "已有任务的提取器版本不同；请使用 --force 重建，或换一个新目录"
            )
        profile = load_profile(profile_id)
        if existing.get("profile_config") != profile:
            raise PipelineError("profile 配置已变化；请使用 --force 重建")
    else:
        if profile_id == "auto":
            profile_id = detect_profile(files, ocr_mode=ocr_mode)
        profile = load_profile(profile_id)

    if force:
        _clean_generated(out)
    out.mkdir(parents=True, exist_ok=True)
    process.mkdir(parents=True, exist_ok=True)
    (out / "output").mkdir(parents=True, exist_ok=True)
    for name in PROCESS_SUBDIRS:
        (process / name).mkdir(parents=True, exist_ok=True)

    current_hashes = {str(path.resolve()): cache.file_sha256(path) for path in files}
    current_keys = set(current_hashes)
    old_inputs: dict[str, dict] = {}
    old_chapters: dict[str, dict] = {}
    old_chunks: dict[str, dict] = {}
    reusable_chapter_finals: dict[str, str] = {}
    reusable: dict[str, bool] = {}
    changes = existing is None
    if existing is not None:
        old_inputs = {
            str(Path(entry["path"]).resolve()): entry
            for entry in existing.get("inputs", [])
        }
        old_chapters = {str(item["id"]): item for item in existing.get("chapters", [])}
        old_chunks = {str(item["id"]): item for item in existing.get("chunks", [])}
        for path in files:
            key = str(path.resolve())
            old_entry = old_inputs.get(key)
            reusable[key] = bool(
                old_entry is not None
                and old_entry.get("source_hash") == current_hashes[key]
                and _input_artifacts_exist(process, old_entry, old_chapters, old_chunks)
            )
        # Chapter notes are expensive to regenerate.  If a file changed but a
        # chapter's cleaned text is identical, reuse that chapter's final note.
        for path in files:
            key = str(path.resolve())
            if reusable.get(key, False):
                continue
            old_entry = old_inputs.get(key)
            if not old_entry:
                continue
            for chapter_id in old_entry.get("chapter_ids", []):
                old_chapter = old_chapters.get(chapter_id)
                if not old_chapter:
                    continue
                old_raw = process / old_chapter.get("raw", "")
                old_final = process / old_chapter.get("final", "")
                if not old_raw.exists() or not old_final.exists():
                    continue
                if old_final.stat().st_size <= 0:
                    continue
                try:
                    raw_text = old_raw.read_text(encoding="utf-8-sig")
                    final_text = old_final.read_text(encoding="utf-8-sig")
                except OSError:
                    continue
                reusable_chapter_finals[_chapter_content_hash(raw_text)] = final_text
        for key, old_entry in old_inputs.items():
            if key not in current_keys or not reusable.get(key, False):
                _clean_input_artifacts(process, old_entry, old_chapters, old_chunks)
                changes = True
        next_chapter = _id_counter(existing.get("chapters", []), "ch") + 1
        next_chunk = _id_counter(existing.get("chunks", []), "c") + 1
    else:
        next_chapter = 1
        next_chunk = 1
    reused_chapter_finals = 0

    if existing is not None:
        manifest = existing
        manifest["chapters"] = []
        manifest["chunks"] = []
        manifest["inputs"] = []
        if title:
            manifest["title"] = title
        elif not manifest.get("title"):
            manifest["title"] = input_path.stem if input_path.is_file() else input_path.name
        if doc_id:
            manifest["doc_id"] = _doc_id(doc_id)
        manifest["input_path"] = str(input_path)
        manifest["profile"] = profile_id
        manifest["profile_config"] = profile
        manifest["ocr_mode"] = ocr_mode
        manifest["extractor_version"] = EXTRACTOR_VERSION
        manifest["layout_version"] = 2
        manifest["updated_at"] = _now()
    else:
        doc_title = title or (input_path.stem if input_path.is_file() else input_path.name)
        if not doc_title:
            doc_title = doc_id or "document"
        manifest = {
            "schema": 1,
            "doc_id": _doc_id(doc_id or doc_title),
            "title": doc_title,
            "profile": profile_id,
            "profile_config": profile,
            "ocr_mode": ocr_mode,
            "extractor_version": EXTRACTOR_VERSION,
            "layout_version": 2,
            "created_at": _now(),
            "updated_at": _now(),
            "input_path": str(input_path),
            "inputs": [],
            "chapters": [],
            "chunks": [],
            "outputs": {},
            "status": "extracted",
        }

    for path in files:
        key = str(path.resolve())
        if existing is not None and reusable.get(key):
            old_entry = dict(old_inputs[key])
            manifest["inputs"].append(old_entry)
            for chapter_id in old_entry.get("chapter_ids", []):
                chapter = old_chapters.get(chapter_id)
                if chapter:
                    manifest["chapters"].append(chapter)
            for chunk_id in old_entry.get("chunk_ids", []):
                chunk = old_chunks.get(chunk_id)
                if chunk:
                    manifest["chunks"].append(chunk)
            continue

        changes = True
        units = extractors.extract_file(path, profile, ocr_mode=ocr_mode)
        input_entry = {
            "path": str(path.resolve()),
            "source_hash": current_hashes[key],
            "chunk_ids": [],
            "chapter_ids": [],
        }
        normalized_parts: list[str] = []
        grouped: list[dict] = []
        for unit in units:
            index = int(unit.get("chapter_index", 0))
            if not grouped or grouped[-1]["index"] != index:
                grouped.append({"index": index, "units": []})
            grouped[-1]["units"].append(unit)

        for group in grouped:
            first_unit = group["units"][0]
            chapter_id = f"ch{next_chapter:03d}"
            next_chapter += 1
            chapter_title = (
                plain_text(
                    first_unit.get("chapter_title")
                    or first_unit.get("title")
                    or path.stem
                )
                or path.stem
            )
            chapter_record = {
                "id": chapter_id,
                "title": chapter_title,
                "source_file": path.name,
                "detection": first_unit.get("chapter_detection") or "file",
                "chunk_ids": [],
                "raw": f"chapters/{chapter_id}.md",
                "final": f"final_chapters/{chapter_id}.md",
                "chars": 0,
            }
            manifest["chapters"].append(chapter_record)
            input_entry["chapter_ids"].append(chapter_id)
            chapter_parts: list[str] = []
            chapter_pages: list[int] = []
            chapter_slides: list[int] = []

            for unit in group["units"]:
                chunk_id = f"c{next_chunk:03d}"
                next_chunk += 1
                title_text = (
                    plain_text(unit.get("title") or f"第 {next_chunk - 1} 部分")
                    or f"第 {next_chunk - 1} 部分"
                )
                body = normalize_markdown(unit.get("body", ""))
                loc_parts = []
                if unit.get("pages"):
                    loc_parts.append("pages %s-%s" % (unit["pages"][0], unit["pages"][1]))
                if unit.get("slides"):
                    loc_parts.append("slides %s-%s" % (unit["slides"][0], unit["slides"][1]))
                loc = (" | " + ", ".join(loc_parts)) if loc_parts else ""
                comment = f"<!-- source: {path.name}{loc} -->"
                chunk_text = f"# {title_text}\n\n{comment}\n\n{body}"
                raw_rel = f"chunks/{chunk_id}.md"
                (process / raw_rel).write_text(
                    normalize_markdown(chunk_text), encoding="utf-8"
                )
                normalized_parts.append(f"# {title_text}\n\n{body}")
                manifest["chunks"].append(
                    {
                        "id": chunk_id,
                        "chapter_id": chapter_id,
                        "title": title_text,
                        "source_file": path.name,
                        "pages": unit.get("pages"),
                        "slides": unit.get("slides"),
                        "raw": raw_rel,
                        "final": f"final_chunks/{chunk_id}.md",
                        "chars": len(body),
                    }
                )
                chapter_record["chunk_ids"].append(chunk_id)
                chapter_record["chars"] += len(body)
                chapter_parts.append(f"{comment}\n\n{body}")
                if unit.get("pages"):
                    chapter_pages.extend(int(value) for value in unit["pages"])
                if unit.get("slides"):
                    chapter_slides.extend(int(value) for value in unit["slides"])
                input_entry["chunk_ids"].append(chunk_id)

            chapter_text = f"# {chapter_title}\n\n" + "\n\n".join(chapter_parts)
            (process / chapter_record["raw"]).write_text(
                normalize_markdown(chapter_text), encoding="utf-8"
            )
            reused_final = reusable_chapter_finals.get(
                _chapter_content_hash(chapter_text)
            )
            if reused_final is not None:
                (process / chapter_record["final"]).write_text(
                    normalize_markdown(reused_final), encoding="utf-8"
                )
                reused_chapter_finals += 1
            if chapter_pages:
                chapter_record["pages"] = [min(chapter_pages), max(chapter_pages)]
            if chapter_slides:
                chapter_record["slides"] = [min(chapter_slides), max(chapter_slides)]

        manifest["inputs"].append(input_entry)
        normalized_name = f"{path.stem}.md"
        normalized_path = process / "normalized" / normalized_name
        suffix = 2
        while normalized_path.exists():
            normalized_name = f"{path.stem}_{suffix}.md"
            normalized_path = process / "normalized" / normalized_name
            suffix += 1
        normalized_path.write_text(
            normalize_markdown("\n\n".join(normalized_parts)), encoding="utf-8"
        )
        input_entry["normalized"] = f"normalized/{normalized_name}"

    if (
        existing is None
        and not title
        and input_path.is_file()
        and manifest["chunks"]
    ):
        first_title = manifest["chunks"][0]["title"]
        if first_title and first_title != "前言":
            manifest["title"] = first_title
            if not doc_id:
                manifest["doc_id"] = _doc_id(first_title)

    manifest["chunk_count"] = len(manifest["chunks"])
    manifest["chapter_count"] = len(manifest["chapters"])
    if changes:
        _clean_stale_outputs(out)
        manifest["outputs"] = {}
        manifest["status"] = "extracted"
    else:
        manifest.setdefault("outputs", {})
    _write_json(manifest_path, manifest)
    draft = "\n\n".join(
        (process / chunk["raw"]).read_text(encoding="utf-8").strip()
        for chunk in manifest["chunks"]
    )
    (process / "draft.md").write_text(normalize_markdown(draft), encoding="utf-8")
    print(f"WORKDIR={out}")
    print(f"PROCESS_DIR={process}")
    print(
        f"PROFILE={profile_id}; CHAPTERS={len(manifest['chapters'])}; "
        f"CHUNKS={len(manifest['chunks'])}; TITLE={manifest['title']}"
    )
    if existing is not None:
        print(f"RESUME={'changed' if changes else 'no-change'}")
        if reused_chapter_finals:
            print(f"REUSED_CHAPTER_FINALS={reused_chapter_finals}")
    print(
        "下一步：运行 notes-jobs 列出待整理章节并启动并行 worker；"
        "完成章节稿后用 finalize --require-final-chapters 校验。"
    )
    return manifest


def _check_required_sections(text: str, required: list[str]) -> list[str]:
    if not required:
        return []
    errors: list[str] = []
    blocks = parse_text(text)
    chapters: list[dict] = []
    current: dict | None = None
    for block in blocks:
        if block["type"] == "heading" and block["level"] == 1:
            current = {"title": plain_text(block["text"]), "sections": []}
            chapters.append(current)
        elif block["type"] == "heading" and block["level"] == 2 and current is not None:
            current["sections"].append(plain_text(block["text"]))
    if not chapters:
        return [f"profile 要求必备小节，但最终 Markdown 中没有一级标题：{required}"]
    for chapter in chapters:
        if chapter["title"] in FRONT_MATTER_TITLES:
            continue
        missing = [sec for sec in required if sec not in chapter["sections"]]
        if missing:
            errors.append(f"章节“{chapter['title']}”缺少必备小节：{', '.join(missing)}")
    return errors


def _load_job(work: Path) -> tuple[Path, dict, dict, list[dict]]:
    work = work.resolve()
    _ensure_layout(work)
    manifest_path = _manifest_path(work)
    if not manifest_path.exists():
        raise PipelineError(f"找不到 manifest.json：{manifest_path}")
    manifest = _read_json(manifest_path)
    profile = manifest.get("profile_config") or load_profile(manifest.get("profile", "generic"))
    chunks = manifest.get("chunks", [])
    if not chunks:
        raise PipelineError("manifest 中没有 chunks")
    return work, manifest, profile, chunks


def _merge_job(
    work: Path, manifest: dict, chunks: list[dict]
) -> tuple[str, int, int, int, list[str]]:
    process = process_dir(work)
    raw_parts: list[str] = []
    used_final = 0
    used_raw = 0
    used_final_chapters = 0
    missing: list[str] = []

    def read_chunk(chunk: dict) -> str | None:
        nonlocal used_final, used_raw
        final_path = process / chunk["final"]
        raw_path = process / chunk["raw"]
        if final_path.exists() and final_path.stat().st_size > 0:
            used_final += 1
            return final_path.read_text(encoding="utf-8-sig")
        if raw_path.exists():
            used_raw += 1
            return raw_path.read_text(encoding="utf-8-sig")
        return None

    chapters = manifest.get("chapters") or []
    if chapters:
        chunk_by_id = {chunk["id"]: chunk for chunk in chunks if "id" in chunk}
        for chapter in chapters:
            final_rel = chapter.get("final")
            final_path = process / final_rel if final_rel else None
            if final_path is not None and final_path.exists() and final_path.stat().st_size > 0:
                raw_parts.append(
                    strip_source_comments(final_path.read_text(encoding="utf-8-sig")).strip()
                )
                used_final_chapters += 1
                continue
            for chunk_id in chapter.get("chunk_ids", []):
                chunk = chunk_by_id.get(chunk_id)
                if chunk is None:
                    missing.append(chunk_id)
                    continue
                text = read_chunk(chunk)
                if text is None:
                    missing.append(chunk_id)
                    continue
                raw_parts.append(strip_source_comments(text).strip())
    else:
        for chunk in chunks:
            text = read_chunk(chunk)
            if text is None:
                missing.append(chunk["id"])
                continue
            raw_parts.append(strip_source_comments(text).strip())

    final_text = normalize_markdown("\n\n".join(raw_parts))
    (process / "final.md").write_text(final_text, encoding="utf-8")
    return final_text, used_final, used_raw, used_final_chapters, missing


def validate_job(work: Path, require_final_chapters: bool = False) -> dict:
    """合并 final_chunks/raw，执行全部校验并写出报告；不渲染。"""
    work, manifest, profile, chunks = _load_job(work)
    process = process_dir(work)
    final_text, used_final, used_raw, used_final_chapters, missing = _merge_job(
        work, manifest, chunks
    )
    errors: list[str] = []
    warnings: list[str] = []
    chapters = manifest.get("chapters") or []
    chapter_count = len(chapters)
    missing_final_chapters: list[str] = []
    for chapter in chapters:
        final_rel = chapter.get("final")
        final_path = process / final_rel if final_rel else None
        if (
            final_path is None
            or not final_path.exists()
            or final_path.stat().st_size == 0
        ):
            missing_final_chapters.append(str(chapter.get("id", "?")))
    if missing:
        errors.append("缺少原始或整理块：" + ", ".join(missing))
    if not final_text.strip():
        errors.append("最终 Markdown 为空")
    if not balanced_code_fences(final_text):
        errors.append("最终 Markdown 的代码围栏未闭合")
    required = profile.get("required_sections") or []
    section_errors = _check_required_sections(final_text, required)
    errors.extend(section_errors)
    if require_final_chapters and missing_final_chapters:
        errors.append(
            "以下章节缺少 final_chapters 稿件："
            + ", ".join(missing_final_chapters)
        )

    validation = {
        "schema": 1,
        "ok": False,
        "profile": manifest.get("profile"),
        "title": manifest.get("title"),
        "chapter_count": chapter_count,
        "used_final_chapters": used_final_chapters,
        "used_final_chunks": used_final,
        "used_raw_chunks": used_raw,
        "require_final_chapters": require_final_chapters,
        "missing_final_chapters": missing_final_chapters,
        "required_sections": required,
        "checks": {
            "chunks_present": not missing,
            "non_empty": bool(final_text.strip()),
            "code_fences_balanced": balanced_code_fences(final_text),
            "required_sections": not section_errors,
            "final_chapters": not missing_final_chapters,
            "code_check": None,
        },
        "errors": errors,
        "warnings": warnings,
        "outputs": {},
        "checked_at": _now(),
    }
    manifest["outputs"] = {}

    code_report: dict = {"enabled": False, "all_ok": True, "errors": [], "summary": {"total": 0, "failures": 0}}
    if profile.get("code_check", False):
        code_report = codecheck.run_codecheck(final_text, process / "reports" / "code.json")
        validation["checks"]["code_check"] = {
            "all_ok": bool(code_report.get("all_ok")),
            "summary": code_report.get("summary", {}),
            "status_counts": code_report.get("status_counts", {}),
        }
        if not code_report.get("all_ok", False):
            for item in code_report.get("errors", []):
                errors.append(f"代码验证失败（第 {item.get('line')} 行，{item.get('status')}）：{item.get('message')}")
    else:
        _write_json(process / "reports" / "code.json", code_report)

    if used_raw:
        warnings.append(f"{used_raw} 个块使用原始抽取（尚未整理）；如果用户要求整理内容，请先补齐 final_chunks/。")
    if chapter_count:
        if used_final_chapters == 0:
            warnings.append(
                "尚未生成 final_chapters/ 章节稿；当前使用块级/原始内容。"
            )
        elif used_final_chapters < chapter_count:
            warnings.append(
                f"仅 {used_final_chapters}/{chapter_count} 个章节使用 final_chapters/，"
                "其余使用块级/原始内容。"
            )
    validation["warnings"] = warnings
    validation["errors"] = errors
    validation["outputs"] = {}
    validation["ok"] = not errors
    validation["finished_at"] = _now()
    manifest["status"] = "validated" if validation["ok"] else "validation_failed"
    _write_json(process / "reports" / "validation.json", validation)
    _write_json(_manifest_path(work), manifest)
    return validation


def render_finalized(work: Path, formats: list[str]) -> tuple[bool, dict]:
    """读取已校验的 final.md 并按 formats 渲染。"""
    work = work.resolve()
    _ensure_layout(work)
    process = process_dir(work)
    manifest_path = _manifest_path(work)
    validation_path = process / "reports" / "validation.json"
    if not manifest_path.exists():
        raise PipelineError(f"找不到 manifest.json：{manifest_path}")
    if not validation_path.exists():
        raise PipelineError(f"找不到 validation.json：{validation_path}")
    manifest = _read_json(manifest_path)
    validation = _read_json(validation_path)
    if not validation.get("ok"):
        raise PipelineError("校验未通过，不能渲染")
    final_path = process / "final.md"
    if not final_path.exists():
        raise PipelineError(f"找不到 final.md：{final_path}")
    final_text = final_path.read_text(encoding="utf-8")
    try:
        outputs = renderers.render_all(
            final_text,
            manifest.get("title") or manifest.get("doc_id") or "Document",
            formats,
            work / "output",
            process,
            ASSETS_DIR,
        )
        validation["outputs"] = outputs
        manifest["outputs"] = outputs
        manifest["status"] = "done"
    except Exception as exc:
        validation.setdefault("errors", []).append(f"渲染失败：{exc}")
        validation["ok"] = False
        validation["outputs"] = {}
        manifest["outputs"] = {}
        manifest["status"] = "failed"
    validation["finished_at"] = _now()
    _write_json(process / "reports" / "validation.json", validation)
    _write_json(manifest_path, manifest)
    return validation["ok"], validation


def finalize_job(
    work: Path, formats: list[str], require_final_chapters: bool = False
) -> tuple[bool, dict]:
    validation = validate_job(work, require_final_chapters)
    if not validation["ok"]:
        return False, validation
    return render_finalized(work, formats)


def parse_formats(value: str) -> list[str]:
    formats = []
    for item in (value or "md").split(","):
        fmt = item.strip().lower()
        if not fmt:
            continue
        if fmt not in SUPPORTED_FORMATS:
            raise PipelineError(f"不支持的输出格式：{fmt}；可用：md, docx, pdf")
        if fmt not in formats:
            formats.append(fmt)
    return formats or ["md"]


def _print_report(ok: bool, validation: dict) -> None:
    print(f"OK={ok}; PROFILE={validation.get('profile')}; TITLE={validation.get('title')}")
    print(
        "CHAPTERS="
        f"final:{validation.get('used_final_chapters', 0)}/{validation.get('chapter_count', 0)}"
    )
    print(
        "CHUNKS="
        f"final:{validation.get('used_final_chunks', 0)},raw:{validation.get('used_raw_chunks', 0)}; "
        f"OUTPUTS={json.dumps(validation.get('outputs', {}), ensure_ascii=False)}"
    )
    if validation.get("warnings"):
        for item in validation["warnings"]:
            print("WARNING:", item)
    if validation.get("errors"):
        for item in validation["errors"]:
            print("ERROR:", item)
    if validation.get("checks", {}).get("code_check") is not None:
        print("CODE_CHECK=" + json.dumps(validation["checks"]["code_check"], ensure_ascii=False))


def cmd_extract(args: argparse.Namespace) -> int:
    extract_job(
        Path(args.input),
        Path(args.out),
        profile_id=args.profile,
        title=args.title,
        doc_id=args.doc_id,
        force=args.force,
        ocr_mode=args.ocr,
        resume=args.resume,
    )
    return 0


def cmd_finalize(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)
    ok, validation = finalize_job(
        Path(args.work),
        formats,
        require_final_chapters=args.require_final_chapters,
    )
    _print_report(ok, validation)
    return 0 if ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)
    work = Path(args.out)
    extract_job(
        Path(args.input),
        work,
        profile_id=args.profile,
        title=args.title,
        doc_id=args.doc_id,
        force=args.force,
        ocr_mode=args.ocr,
        resume=args.resume,
    )
    ok, validation = finalize_job(work, formats)
    _print_report(ok, validation)
    return 0 if ok else 1


def cmd_workflow(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)
    ctx = workflow.WorkflowContext(
        input=args.input,
        out=args.out,
        profile=args.profile,
        formats=formats,
        title=args.title,
        doc_id=args.doc_id,
        force=args.force,
        ocr_mode=args.ocr,
        resume=args.resume,
    )
    result = workflow.run_workflow(args.name, ctx)
    validation = result.get("data", {}).get("validation")
    if isinstance(validation, dict):
        ok = bool(validation.get("ok"))
        _print_report(ok, validation)
        return 0 if ok else 1
    print(
        f"WORKFLOW={result.get('workflow')}; "
        f"STAGES={','.join(result.get('executed', []))}"
    )
    return 0


def cmd_profiles(args: argparse.Namespace) -> int:
    for profile in list_profiles():
        required = profile.get("required_sections") or []
        print(f"{profile['id']}\t{profile.get('label', '')}\trequired={len(required)}")
        print(f"  {profile.get('description', '')}")
    return 0


def notes_jobs(work: Path) -> list[dict]:
    work, manifest, profile, chunks = _load_job(work)
    process = process_dir(work)
    chunk_by_id = {chunk["id"]: chunk for chunk in chunks}
    jobs: list[dict] = []
    skill_dir = HERE.parent
    for chapter in manifest.get("chapters", []):
        final_rel = chapter.get("final")
        final_path = process / final_rel if final_rel else None
        if final_path is not None and final_path.exists() and final_path.stat().st_size > 0:
            continue
        jobs.append(
            {
                "chapter_id": chapter.get("id"),
                "title": chapter.get("title"),
                "source_file": chapter.get("source_file"),
                "raw": chapter.get("raw"),
                "final": chapter.get("final"),
                "chunk_ids": chapter.get("chunk_ids", []),
                "chunks": [
                    {
                        "id": chunk_id,
                        "raw": chunk_by_id.get(chunk_id, {}).get("raw"),
                        "final": chunk_by_id.get(chunk_id, {}).get("final"),
                    }
                    for chunk_id in chapter.get("chunk_ids", [])
                ],
                "pages": chapter.get("pages"),
                "slides": chapter.get("slides"),
                "profile": manifest.get("profile"),
                "workdir": str(work),
                "process_dir": str(process),
                "output_dir": str(work / "output"),
                "skill_dir": str(skill_dir),
                "manifest": "manifest.json",
                "prompt": str(skill_dir / "prompts" / "chapter_prompt.md"),
            }
        )
    jobs.sort(key=lambda item: str(item.get("chapter_id", "")))
    return jobs


def cmd_notes_jobs(args: argparse.Namespace) -> int:
    work = Path(args.work).resolve()
    jobs = notes_jobs(work)
    process = process_dir(work)
    payload = {
        "schema": 1,
        "workdir": str(work),
        "process_dir": str(process),
        "output_dir": str(work / "output"),
        "profile": _read_json(_manifest_path(work)).get("profile"),
        "jobs": jobs,
    }
    job_path = process / "notes_jobs.json"
    _write_json(job_path, payload)
    if jobs:
        print(f"NOTES_JOBS={len(jobs)}; FILE={job_path}")
        for job in jobs:
            print(f"PENDING {job['chapter_id']} | {job['title']} -> {job['final']}")
    else:
        print(f"NO_PENDING_CHAPTERS; FILE={job_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="通用文档处理流水线")
    parser.add_argument("--version", action="version", version="document-pipeline 0.5.0")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="提取并分块")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", default="auto")
    p.add_argument("--title")
    p.add_argument("--doc-id")
    p.add_argument("--force", action="store_true")
    p.add_argument(
        "--resume",
        "--only-changed",
        dest="resume",
        action="store_true",
        help="复用已有 manifest 中未变化的输入和 final_chapters；只重跑变化/缺失文件",
    )
    p.add_argument("--ocr", choices=["auto", "always", "never"], default="auto")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("finalize", help="合并、校验并渲染")
    p.add_argument("--work", required=True)
    p.add_argument("--formats", default="md")
    p.add_argument(
        "--require-final-chapters",
        action="store_true",
        help="要求每个章节都已生成 final_chapters/<id>.md，否则阻止交付",
    )
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("run", help="提取后直接校验并渲染（不自动整理内容）")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", default="auto")
    p.add_argument("--formats", default="md")
    p.add_argument("--title")
    p.add_argument("--doc-id")
    p.add_argument("--force", action="store_true")
    p.add_argument(
        "--resume",
        "--only-changed",
        dest="resume",
        action="store_true",
        help="复用已有 manifest 中未变化的输入和 final_chapters；只重跑变化/缺失文件",
    )
    p.add_argument("--ocr", choices=["auto", "always", "never"], default="auto")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("workflow", help="按 JSON workflow 执行阶段和条件分支")
    p.add_argument("--name", default="full", help="workflow 名称或 JSON 路径")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", default="auto")
    p.add_argument("--formats", default="md")
    p.add_argument("--title")
    p.add_argument("--doc-id")
    p.add_argument("--force", action="store_true")
    p.add_argument(
        "--resume",
        "--only-changed",
        dest="resume",
        action="store_true",
        help="复用已有 manifest 中未变化的输入和 final_chapters；只重跑变化/缺失文件",
    )
    p.add_argument("--ocr", choices=["auto", "always", "never"], default="auto")
    p.set_defaults(func=cmd_workflow)

    p = sub.add_parser("notes-jobs", help="列出缺少章节稿的章节，并写出 notes_jobs.json")
    p.add_argument("--work", required=True)
    p.set_defaults(func=cmd_notes_jobs)

    p = sub.add_parser("profiles", help="列出文档类型 profile")
    p.set_defaults(func=cmd_profiles)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PipelineError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except extractors.ExtractionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except workflow.WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("ERROR: 已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
