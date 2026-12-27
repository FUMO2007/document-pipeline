# -*- coding: utf-8 -*-
"""Compile and optionally run C++ examples found in the final Markdown."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import cache
from markdown_utils import FENCE_RE, HEADING_RE, plain_text


CPP_LANGS = {"cpp", "c++", "cc", "cxx"}
CODECHECK_CACHE_VERSION = 1
FAILING = {
    "compile_failed",
    "runtime_failed",
    "output_mismatch",
    "expected_error_not_raised",
    "compile_unavailable",
}


def _decode(data: bytes) -> str:
    if not data:
        return ""
    for encoding in ("utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _norm_output(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def scan_blocks(text: str) -> list[dict]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    blocks: list[dict] = []
    heading = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        hm = HEADING_RE.match(line)
        if hm:
            heading = plain_text(hm.group(2))
            i += 1
            continue
        fm = FENCE_RE.match(line)
        if not fm:
            i += 1
            continue
        lang = (fm.group(1) or "").strip().lower()
        start = i
        i += 1
        body: list[str] = []
        while i < len(lines) and not FENCE_RE.match(lines[i]):
            body.append(lines[i])
            i += 1
        if i < len(lines):
            i += 1
        end = i - 1
        blocks.append(
            {
                "lang": lang,
                "code": "\n".join(body).rstrip(),
                "start_line": start + 1,
                "end_line": end + 1,
                "heading": heading,
                "before": "\n".join(lines[max(0, start - 6):start]),
                "after": "\n".join(lines[end + 1:min(len(lines), end + 8)]),
            }
        )
    return blocks


def _find_expected_output(blocks: list[dict], idx: int) -> str | None:
    if idx + 1 >= len(blocks):
        return None
    current = blocks[idx]
    nxt = blocks[idx + 1]
    gap = current["after"] + "\n" + nxt["before"]
    if len(gap) > 900:
        return None
    if nxt["lang"] not in ("text", "txt", ""):
        return None
    if not re.search(r"输出|运行结果|运行后|结果|output", gap, re.I):
        return None
    return nxt["code"]


def _compile_and_run(block: dict, expected_output: str | None, expected_error: bool) -> dict:
    result = {
        "lang": block["lang"],
        "heading": block["heading"],
        "line": block["start_line"],
        "status": "skipped_language",
        "message": "",
        "standard": None,
        "compile_output": "",
        "run_output": "",
        "expected_output": expected_output or "",
    }
    if block["lang"] not in CPP_LANGS:
        return result
    code = block["code"]
    if "int main" not in code and "void main" not in code:
        if "..." in code or "…" in code:
            result["status"] = "skipped_pseudo"
            result["message"] = "片段/伪代码，未编译"
        else:
            result["status"] = "skipped_fragment"
            result["message"] = "无 main，按片段处理，未单独编译"
        return result
    if "..." in code or "…" in code:
        result["status"] = "skipped_pseudo"
        result["message"] = "包含省略号占位，未编译"
        return result

    compiler = shutil.which("g++")
    if not compiler:
        result["status"] = "compile_unavailable"
        result["message"] = "未找到 g++，无法验证 C++ 代码"
        return result

    with tempfile.TemporaryDirectory(prefix="docpipe-cpp-") as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / "main.cpp"
        exe = tmp_path / "main.exe"
        src.write_text(code + "\n", encoding="utf-8")
        compile_result = None
        standard = None
        for std in ("c++17", "c++98"):
            try:
                compile_result = subprocess.run(
                    [compiler, f"-std={std}", "-O0", "-o", str(exe), str(src)],
                    capture_output=True,
                    timeout=30,
                    cwd=tmp_path,
                )
            except Exception as exc:
                result["status"] = "compile_failed"
                result["message"] = f"g++ 调用失败：{exc}"
                return result
            if compile_result.returncode == 0:
                standard = std
                break
        result["standard"] = standard
        if standard is None:
            err = _decode(compile_result.stderr or compile_result.stdout).strip()
            result["compile_output"] = err
            if expected_error:
                result["status"] = "expected_error_ok"
                result["message"] = "示例预期编译失败，已验证"
            else:
                result["status"] = "compile_failed"
                result["message"] = err[-1200:]
            return result

        if expected_error:
            result["status"] = "expected_error_not_raised"
            result["message"] = "示例标注为错误程序，但实际编译成功"
            return result

        if re.search(r"\bcin\b|std::cin", code):
            result["status"] = "compiled_stdin_skipped"
            result["message"] = "编译成功；程序需要标准输入，未自动运行"
            return result

        try:
            run_result = subprocess.run(
                [str(exe)],
                capture_output=True,
                timeout=5,
                cwd=tmp_path,
                input=b"",
            )
        except subprocess.TimeoutExpired:
            result["status"] = "runtime_failed"
            result["message"] = "运行超时（5 秒）"
            return result
        except Exception as exc:
            result["status"] = "runtime_failed"
            result["message"] = f"运行失败：{exc}"
            return result
        output = _decode(run_result.stdout)
        result["run_output"] = output
        if run_result.returncode != 0:
            result["status"] = "runtime_failed"
            result["message"] = f"退出码 {run_result.returncode}：{_decode(run_result.stderr).strip()[-800:]}"
            return result
        if expected_output is not None:
            if _norm_output(output) == _norm_output(expected_output):
                result["status"] = "output_ok"
                result["message"] = "运行输出与“输出”代码块一致"
            else:
                result["status"] = "output_mismatch"
                result["message"] = "运行输出与“输出”代码块不一致"
            return result
        result["status"] = "ok"
        result["message"] = "编译并运行成功；未找到可自动比对的输出块"
        return result


def cache_key(text: str) -> str:
    compiler = shutil.which("g++") or ""
    raw = f"{cache.text_sha256(text)}|{compiler}|{os.name}|{CODECHECK_CACHE_VERSION}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def run_codecheck(
    text: str,
    report_path: str | Path | None = None,
    use_cache: bool = True,
) -> dict:
    cache_path = cache.cache_file("codecheck", cache_key(text))
    if use_cache and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and "all_ok" in cached:
                if report_path:
                    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
                    Path(report_path).write_text(
                        json.dumps(cached, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                return cached
        except Exception:
            pass

    blocks = scan_blocks(text)
    results: list[dict] = []
    for idx, block in enumerate(blocks):
        expected_output = _find_expected_output(blocks, idx)
        context = (block["heading"] + "\n" + block["before"])[-600:]
        expected_error = bool(re.search(r"错误|编译失败|不能编译|无法编译|改错|找出.{0,8}错", context))
        results.append(_compile_and_run(block, expected_output, expected_error))

    errors = [
        {
            "line": r["line"],
            "heading": r["heading"],
            "status": r["status"],
            "message": r["message"],
        }
        for r in results
        if r["status"] in FAILING
    ]
    summary: dict[str, int] = {}
    for r in results:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    report = {
        "enabled": True,
        "blocks": results,
        "summary": {
            "total": len(results),
            "compiled_ok": sum(
                1
                for r in results
                if r["status"] in ("ok", "output_ok", "compiled_stdin_skipped", "expected_error_ok")
            ),
            "failures": len(errors),
        },
        "status_counts": summary,
        "errors": errors,
        "all_ok": not errors,
        "note": "仅编译带 main 的 C++ 完整程序；片段、伪代码和其他语言跳过；含 cin 的程序只编译不运行。",
    }
    if report_path:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if use_cache:
        try:
            cache_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass
    return report
