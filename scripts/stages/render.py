# -*- coding: utf-8 -*-
from pathlib import Path

from workflow import WorkflowContext, WorkflowError, register_stage


@register_stage("render")
def run(ctx: WorkflowContext, params: dict) -> dict:
    import pipeline

    formats = params.get("formats", ctx.formats)
    if isinstance(formats, str):
        formats = pipeline.parse_formats(formats)
    if not isinstance(formats, list):
        raise WorkflowError("render 参数 formats 必须是字符串或数组")
    ok, validation = pipeline.render_finalized(Path(ctx.out), [str(item) for item in formats])
    return {"validation": validation}
