#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Config-driven stage workflow engine for document-pipeline."""
from __future__ import annotations

import ast
import json
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


HERE = Path(__file__).resolve().parent
WORKFLOW_DIR = HERE.parent / "workflows"
_REGISTRY: dict[str, Callable[..., Any]] = {}
_EXPR_RE = re.compile(r"^\$\{([^{}]+)\}$")
_COMPARE_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda left, right: left in right,
    ast.NotIn: lambda left, right: left not in right,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}


class WorkflowError(RuntimeError):
    pass


class AttrDict(dict):
    """Dict that also exposes keys as attributes for condition expressions."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


@dataclass
class WorkflowContext:
    input: str
    out: str
    profile: str = "auto"
    formats: list[str] = field(default_factory=lambda: ["md"])
    title: str | None = None
    doc_id: str | None = None
    force: bool = False
    ocr_mode: str = "auto"
    resume: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    results: dict[str, Any] = field(default_factory=dict)

    def to_env(self) -> dict[str, Any]:
        env: dict[str, Any] = {
            "input": self.input,
            "out": self.out,
            "profile_id": self.profile,
            "formats": list(self.formats),
            "title": self.title,
            "doc_id": self.doc_id,
            "force": self.force,
            "ocr": self.ocr_mode,
            "resume": self.resume,
        }
        env.update(self.data)
        return env


def register_stage(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        if name in _REGISTRY:
            raise WorkflowError(f"stage 重复注册：{name}")
        _REGISTRY[name] = func
        return func

    return decorator


def _load_builtin_stages() -> None:
    try:
        import stages  # noqa: F401
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise WorkflowError(f"无法加载内置 stage：{exc}") from exc


def _to_view(value: Any) -> Any:
    if isinstance(value, dict):
        return AttrDict({key: _to_view(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return [_to_view(item) for item in value]
    return value


def _eval_node(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise WorkflowError(f"未知变量：{node.id}")
    if isinstance(node, ast.Attribute):
        value = _eval_node(node.value, env)
        if isinstance(value, dict) and node.attr in value:
            return value[node.attr]
        raise WorkflowError(f"未知属性：{node.attr}")
    if isinstance(node, ast.Subscript):
        value = _eval_node(node.value, env)
        key = _eval_node(node.slice, env)
        try:
            return value[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise WorkflowError(f"无效下标：{key!r}") from exc
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for item in node.values:
                result = _eval_node(item, env)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for item in node.values:
                result = _eval_node(item, env)
                if result:
                    return result
            return result
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval_node(node.operand, env)
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, env)
            func = _COMPARE_OPS.get(type(op))
            if func is None:
                raise WorkflowError(f"不支持的条件运算符：{type(op).__name__}")
            if not func(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.List):
        return [_eval_node(item, env) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(item, env) for item in node.elts)
    if isinstance(node, ast.Dict):
        return {
            _eval_node(key, env): _eval_node(value, env)
            for key, value in zip(node.keys, node.values)
        }
    raise WorkflowError(f"不支持的表达式：{type(node).__name__}")


def evaluate_expression(expr: str, env: dict[str, Any]) -> Any:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise WorkflowError(f"条件表达式语法错误：{expr}") from exc
    try:
        return _eval_node(tree.body, env)
    except WorkflowError:
        raise
    except Exception as exc:
        raise WorkflowError(f"条件表达式执行失败：{expr}（{exc}）") from exc


def evaluate_condition(expr: Any, env: dict[str, Any]) -> bool:
    if expr is None:
        return True
    if isinstance(expr, bool):
        return expr
    if not isinstance(expr, str) or not expr.strip():
        return True
    return bool(evaluate_expression(expr.strip(), env))


def _resolve_value(value: Any, env: dict[str, Any]) -> Any:
    if isinstance(value, str):
        match = _EXPR_RE.fullmatch(value.strip())
        if match:
            return evaluate_expression(match.group(1), env)
        return value
    if isinstance(value, dict):
        return {key: _resolve_value(item, env) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_value(item, env) for item in value]
    return value


def load_workflow(name: str) -> dict:
    candidate = Path(name)
    path = candidate if candidate.is_file() else WORKFLOW_DIR / f"{name}.json"
    if not path.exists():
        available = ", ".join(sorted(p.stem for p in WORKFLOW_DIR.glob("*.json"))) or "无"
        raise WorkflowError(f"未知 workflow：{name}；可用：{available}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise WorkflowError(f"workflow 不是有效 JSON：{path}：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list) or not data["stages"]:
        raise WorkflowError(f"workflow 缺少 stages：{path}")
    return data


def run_workflow(name: str, ctx: WorkflowContext) -> dict:
    _load_builtin_stages()
    definition = load_workflow(name)
    executed: list[str] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for index, stage in enumerate(definition["stages"], 1):
        if not isinstance(stage, dict):
            raise WorkflowError(f"workflow 第 {index} 个 stage 不是对象")
        stage_id = str(stage.get("id") or f"stage_{index}")
        if stage_id in seen:
            raise WorkflowError(f"workflow stage 重复：{stage_id}")
        seen.add(stage_id)
        use = stage.get("use")
        if not isinstance(use, str) or use not in _REGISTRY:
            raise WorkflowError(f"workflow stage {stage_id} 使用了未知 stage：{use}")
        env = _to_view(ctx.to_env())
        if not evaluate_condition(stage.get("when"), env):
            print(f"STAGE {stage_id} ({use}) SKIP")
            skipped.append(stage_id)
            continue
        raw_params = stage.get("params") or {}
        if not isinstance(raw_params, dict):
            raise WorkflowError(f"workflow stage {stage_id} 的 params 必须是对象")
        params = _resolve_value(raw_params, env)
        try:
            result = _REGISTRY[use](ctx, params)
        except WorkflowError:
            raise
        except Exception as exc:
            raise WorkflowError(f"stage {stage_id}（{use}）执行失败：{exc}") from exc
        ctx.results[stage_id] = result
        if isinstance(result, dict):
            ctx.data.update(result)
        executed.append(stage_id)
        print(f"STAGE {stage_id} ({use}) OK")
    return {
        "workflow": definition.get("id") or name,
        "executed": executed,
        "skipped": skipped,
        "data": ctx.data,
    }
