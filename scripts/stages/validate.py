# -*- coding: utf-8 -*-
from pathlib import Path

from workflow import WorkflowContext, register_stage


@register_stage("validate")
def run(ctx: WorkflowContext, params: dict) -> dict:
    import pipeline

    validation = pipeline.validate_job(Path(ctx.out))
    return {"validation": validation}
