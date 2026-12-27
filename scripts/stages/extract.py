# -*- coding: utf-8 -*-
from pathlib import Path

from workflow import WorkflowContext, register_stage


@register_stage("extract")
def run(ctx: WorkflowContext, params: dict) -> dict:
    import pipeline

    manifest = pipeline.extract_job(
        Path(ctx.input),
        Path(ctx.out),
        profile_id=ctx.profile,
        title=ctx.title,
        doc_id=ctx.doc_id,
        force=ctx.force,
        ocr_mode=ctx.ocr_mode,
        resume=ctx.resume,
    )
    return {"manifest": manifest}
