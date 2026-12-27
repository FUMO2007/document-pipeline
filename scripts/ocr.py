# -*- coding: utf-8 -*-
"""Windows OCR adapter for images and scanned PDF pages."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import cache


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
OCR_CACHE_VERSION = 1


class OCRError(RuntimeError):
    pass


def ocr_script_path() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "ocr_windows.ps1"


def ocr_available() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Windows OCR 仅在 Windows 上可用"
    if not shutil.which("powershell.exe"):
        return False, "未找到 powershell.exe"
    if not ocr_script_path().exists():
        return False, f"缺少 OCR 脚本：{ocr_script_path()}"
    return True, ""


def _normalize_ocr(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Windows OCR may insert spaces between CJK characters and CJK/digits.
    # Keep newlines so page/line structure is not collapsed.
    text = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=\d)", "", text)
    text = re.sub(r"(?<=\d)[ \t]+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[，。；：、！？）》」』])", "", text)
    text = re.sub(r"(?<=[，。；：、！？《（「『])[ \t]+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _run_windows_ocr(
    input_path: Path,
    mode: str,
    pages: list[int] | None = None,
    language: str = "zh-Hans-CN",
) -> dict:
    available, reason = ocr_available()
    if not available:
        raise OCRError(reason)
    script = ocr_script_path()
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-InputPath",
        str(input_path.resolve()),
        "-Mode",
        mode,
        "-Language",
        language,
    ]
    if pages:
        cmd.extend(["-Pages", ",".join(str(p) for p in pages)])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise OCRError(f"OCR 超时：{input_path.name}") from exc
    except Exception as exc:
        raise OCRError(f"无法启动 Windows OCR：{exc}") from exc
    stdout = (proc.stdout or b"").decode("ascii", errors="replace")
    stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
    encoded = ""
    for line in stdout.splitlines():
        if line.startswith("OCR_BASE64="):
            encoded = line[len("OCR_BASE64="):].strip()
    if proc.returncode != 0 or not encoded:
        message = stderr or stdout.strip() or f"exit code {proc.returncode}"
        raise OCRError(f"Windows OCR 失败（{input_path.name}）：{message}")
    try:
        raw = base64.b64decode(encoded)
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise OCRError(f"OCR 结果无法解析（{input_path.name}）：{exc}") from exc
    pages_out = data.get("pages") or []
    if isinstance(pages_out, dict):
        pages_out = [pages_out]
    data["pages"] = pages_out
    return data


def _cache_key(path: Path, mode: str, language: str) -> str:
    digest = cache.file_sha256(path)
    raw = f"{digest}|{mode}|{language}|{OCR_CACHE_VERSION}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save_cache(path: Path, data: dict) -> None:
    try:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def ocr_image(path: Path, language: str = "zh-Hans-CN", use_cache: bool = True) -> str:
    cache_path = cache.cache_file("ocr", "image-" + _cache_key(path, "image", language))
    if use_cache:
        cached = _load_cache(cache_path)
        if isinstance(cached.get("text"), str):
            return cached["text"]
    data = _run_windows_ocr(path, "image", language=language)
    pages = data.get("pages") or []
    text = _normalize_ocr(pages[0].get("text", "") if pages else "")
    if use_cache:
        _save_cache(cache_path, {"version": OCR_CACHE_VERSION, "text": text})
    return text


def ocr_pdf(
    path: Path,
    pages: list[int] | None = None,
    language: str = "zh-Hans-CN",
    use_cache: bool = True,
) -> dict[int, str]:
    requested: list[int] | None = None
    if pages:
        requested = sorted({int(number) for number in pages})
    else:
        try:
            from pypdf import PdfReader

            requested = list(range(1, len(PdfReader(str(path)).pages) + 1))
        except Exception:
            requested = None

    cache_path = cache.cache_file("ocr", "pdf-" + _cache_key(path, "pdf", language))
    cached = _load_cache(cache_path) if use_cache else {}
    cached_pages = cached.get("pages") if isinstance(cached.get("pages"), dict) else {}

    def run(numbers: list[int] | None) -> dict:
        return _run_windows_ocr(path, "pdf", pages=numbers, language=language)

    if requested is None:
        # Very old pypdf fallback: perform the request without page-level caching.
        data = run(None)
        result: dict[int, str] = {}
        for item in data.get("pages") or []:
            try:
                number = int(item.get("page"))
            except (TypeError, ValueError):
                continue
            text = _normalize_ocr(item.get("text", ""))
            result[number] = text
            cached_pages[str(number)] = text
        if use_cache:
            _save_cache(cache_path, {"version": OCR_CACHE_VERSION, "pages": cached_pages})
        return result

    missing = [number for number in requested if str(number) not in cached_pages]
    if missing:
        data = run(missing)
        returned: set[int] = set()
        for item in data.get("pages") or []:
            try:
                number = int(item.get("page"))
            except (TypeError, ValueError):
                continue
            returned.add(number)
            cached_pages[str(number)] = _normalize_ocr(item.get("text", ""))
        # A valid page can legitimately contain no text; remember that fact.
        for number in missing:
            if number not in returned:
                cached_pages[str(number)] = ""
        if use_cache:
            _save_cache(cache_path, {"version": OCR_CACHE_VERSION, "pages": cached_pages})

    return {number: cached_pages.get(str(number), "") for number in requested}
