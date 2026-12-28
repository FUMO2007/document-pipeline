---
name: document-pipeline
description: "通用文档处理流水线。用于批量提取、整理、转换一个或多个 PDF、PPTX、DOCX、Markdown、图片文件，生成笔记、报告、讲义、摘要或其他交付物。自动识别章节，支持增量处理与缓存、用 DSH workflow 自动并行章节 worker、自动校验，并按用户要求输出 Markdown、DOCX、PDF；没有指定格式时默认只输出 Markdown。任何批量文档整理或转换任务都应优先使用本 skill。"
---

# 通用文档处理流水线

本 skill 把“读文件—整理内容—验证—生成交付物”固化为一条可复用流水线。**不要为单个任务临时手写提取、分章或排版脚本**；统一使用 `scripts/pipeline.py`。

## 何时使用

- 用户要求把一个或多个文档整理成笔记、报告、讲义、摘要或其他文档。
- 用户要求批量提取、转换或汇总 PDF、PPTX、DOCX、Markdown，或扫描 PDF/图片资料。
- 用户没有指定课程、没有指定 PDF、也没有指定章节结构时，同样使用本流程。

不适用：只修改单个文件的一小段文字、或只读一个文件回答一个问题。此类任务按普通文件读写处理即可。

## 固定规则

1. **默认输出 Markdown**；只有用户明确要求时才追加 `docx`、`pdf`。
2. **课程讲义只是 profile 之一**。未指定文档类型时使用 `--profile auto`；无法判断时回退 `generic`。
3. 输入文件类型和输出格式都不能写死；不要因输入不是课程文件、或最终不是 PDF 而改变流程。
4. 不允许跳过校验门。未通过校验时不要交付结果，先修复或向用户报告。
5. 保留代码块原文；自动编译验证只生成报告，不自动改写代码。
6. 来源文件、页码或幻灯片号必须进入 `process/manifest.json`，便于追溯。
7. **启动流水线前先向用户确认具体要求**；用户明确说“别问了直接做”时才跳过，并在交付时列出假设。
8. 扫描 PDF 和图片必须经过 OCR；OCR 失败或识别为空时要报告，不能伪造内容。OCR 只恢复页面级文本，不承诺复杂版面/表格结构还原。
9. **增量优先**：已有工作任务时先判断输入是否变化；修改或新增输入使用 `extract --resume`（别名 `--only-changed`），不要直接 `--force`。`--force` 会清空整个 `process/` 和 `output/`，包括已整理的章节稿。
10. **过程文件必须集中放在 `<工作任务目录>/process/`**：manifest、chunks、chapters、final_chapters、final_chunks、normalized、reports、final.md、notes_jobs.json 等都只能放在这里；`<工作任务目录>/output/` 只放最终交付物，不要把过程文件散落在工作任务目录根。

## 需求确认（启动流水线前必须先做）

在调用 `extract` 或 `run` 之前，先用 `ask_user_question` 一轮确认下面 5 项。能从用户请求或文件中确定的内容不要重复问；其余项给出选项并标注推荐项。

1. **输入范围**：具体文件或目录是什么？是否递归处理子目录？
2. **处理目标**：只做提取/转换，还是整理成笔记、摘要、报告或其他交付物？
3. **文档类型/profile**：`auto`、`generic`、`course`、`report`、`meeting`、`manual` 中的哪一个？给出推荐项。
4. **输出格式**：Markdown、DOCX、PDF 或组合？未指定时推荐 Markdown。
5. **特殊要求**：结构、篇幅、风格、代码检查、并行处理、必须保留或不能动的内容。

用户回答后，先用 3–5 行复述“目标 / 范围 / 输出格式 / 假设”，再进入下面的工作流程。同一任务内不要重复询问。用户明确说“别问了直接做”时才跳过确认，按 Markdown + `auto`/`generic` 执行，并在交付时集中列出假设。

默认 Markdown 只决定“未指定时输出什么”，不等于跳过需求确认。

## 工作流程

### 0. 准备 Python

调用 `load_workspace_dependencies` 取得 Python 可执行文件路径。以下用 `<py>` 表示该路径，`<skill>` 表示本 skill 的基目录。

### 1. 提取：统一成 Markdown 和分块

```powershell
& "<py>" "<skill>\scripts\pipeline.py" extract `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile auto `
  --ocr auto
```

产物：

```text
<工作任务目录>/
  process/             # 所有过程文件的唯一根目录
    manifest.json
    normalized/        # 各源文件的抽取结果
    chapters/          # 按章节聚合的原始材料（一个章节一个文件）
    final_chapters/    # 可选：按章节整理后的笔记（并行章节 worker 写入这里）
    chunks/            # 原始分块，每块一个 Markdown 文件
    final_chunks/      # 可选：整理后的分块（并行 worker 写入这里）
    reports/           # 校验和代码报告
    final.md           # 合并后的正文
    notes_jobs.json    # 待处理章节列表
  output/              # 最终交付文件（按需生成）
```

- 目录中支持的 PDF、PPTX、DOCX、MD、图片都会处理；目录中没有支持的文件时会报错。
- `--ocr` 取值：`auto`（默认）、`always`、`never`。`auto` 对文本层不足的 PDF 页按页 OCR，对图片直接 OCR；`always` 强制 OCR；`never` 明确拒绝 OCR。
- 扫描 PDF 没有文本层时，`auto` 会调用 Windows OCR；如果 OCR 不可用或识别为空，会报错并停止，不会返回空壳文档。
- OCR 使用 Windows 自带 `Windows.Media.Ocr`（无需联网、无需 tesseract），当前环境语言为 `zh-Hans-CN`、`en-US`。
- 章节识别顺序：PDF 顶层书签 → 页首“第X章 / Chapter N”标题 → 文件名；无法识别时整份文件作为一个章节，仍按 `pdf_pages_per_chunk` 切成大小安全的 chunk。DOCX/Markdown 以 H1 为章节，PPTX 以“第X章”页标题或文件名归类，图片按文件名归为一个章节。
- 每个章节包含一个或多个 chunk。章节标题、来源、页码范围、`chunk_ids` 以及 `raw`/`final` 路径记录在 `process/manifest.json` 的 `chapters` 数组；每个 chunk 也带有 `chapter_id`。`process/chunks/<id>.md` 和 `process/chapters/<id>.md` 都是原始材料。

### 1.1 已有工作任务：增量提取

同一个工作任务目录已经存在时，不要重新建目录，也不要直接 `--force`。先修改/新增输入，再运行：

```powershell
& "<py>" "<skill>\\scripts\\pipeline.py" extract `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile auto `
  --ocr auto `
  --resume
```

- 输入文件、章节、chunk 和章节稿按内容 hash 复用；未变化的输入不会重新提取或 OCR。
- 改动/新增的输入会重新生成章节和 chunk；未变化章节的 `process/final_chapters/<id>.md` 会保留，变化的旧章节稿会被清理。
- 已删除的输入会清理对应章节、chunk 和旧章节稿。
- 输出见 `RESUME=no-change` 或 `RESUME=changed`；有输出文件因输入变化失效时会清空 `output/`，需要重新 `finalize`。
- `--resume` 与 `--force` 不能同时使用；`--force` 是完整重跑，会清空已整理的 final 和输出。
- 旧版本 manifest（没有 `extractor_version`）不会静默复用，需先 `--force` 重建一次。
- OCR 和代码检查结果有本地缓存（默认 `%LOCALAPPDATA%\\document-pipeline\\cache`，可用环境变量 `DOCPIPE_CACHE_DIR` 覆盖）；缓存只是加速，不替代 `process/reports/` 中的校验。

### 2. 需要整理时：自动并行章节 worker（推荐）

提取完成后，**不要逐章手动调用 `subagent`**。先列出待处理章节：

```powershell
& "<py>" "<skill>\\scripts\\pipeline.py" notes-jobs `
  --work "<工作任务目录>"
```

`notes-jobs` 会写出 `process/notes_jobs.json`，只列出 `process/final_chapters/<id>.md` 缺失或为空的章节。如果输出 `NOTES_JOBS=0`（或 `NO_PENDING_CHAPTERS`），说明所有章节已有章节稿，直接进入第 3 步 `finalize --require-final-chapters`，不要再启动 worker。

仍有待处理章节时，使用 DSH 的 `workflow` 工具执行 `workflows/notes.js`，一次完成“读取待处理列表 → 并行启动每章 worker → 汇总”：

1. 读取 `<skill>\workflows\notes.js` 的全文，作为 DSH `workflow` 工具的 `script`。
2. 调用 DSH `workflow` 工具：

```json
{
  "meta": {
    "name": "document-pipeline-notes",
    "description": "自动识别章节并并行整理章节笔记",
    "phases": [
      { "title": "读取待处理章节" },
      { "title": "章节整理" }
    ]
  },
  "args": {
    "workdir": "<工作任务目录>",
    "skill": "<skill>"
  }
}
```

`notes.js` 会先派一个规划代理读取 `process/notes_jobs.json` 的 `profile` 和待处理章节，然后只对未完成章节并行启动 worker。每个 worker：

- 读取 `process/notes_jobs.json` 中该章节任务的 `raw/final/chunk_ids`，以及 `process/manifest.json` 中该章节的全部 chunks 和来源信息。
- 按 `profiles/<profile>.json` 的 `notes_guidance` 和 `required_sections` 整理整章内容，不要只看第一个 chunk。
- 只把结果写入 `process/final_chapters/<CHAPTER_ID>.md`，不要修改 `process/chapters/`、`process/chunks/` 或其他章节的文件。
- 保留原始代码块与代码围栏；不要伪造代码运行结果。
- 每个章节 worker 的输出保持一个一级标题 `# <章节标题>`；如果 profile 要求固定小节，使用对应的二级标题。
- 章节 worker 提示词模板见 `prompts/chapter_prompt.md`。

workflow 返回后，使用第三步的 `finalize --require-final-chapters`。任一章节没有 `process/final_chapters/<id>.md` 时校验必须失败，**不要静默回退到原始 chunk**；修复缺失章节后再交付。

worker 完成后，再运行一次 `notes-jobs` 确认 `NOTES_JOBS=0`。如果仍有待处理章节，只重跑 `workflows/notes.js`；它会只处理缺失章节，不会重做已完成章节。

如果某个章节太长，仍然由章节内的多个 chunk 承载；不要为了“按章”把巨型章节整体塞进一个提示词。只有 DSH `workflow` 工具不可用时，才退回 `subagent` 手动逐章并行；也可以退回块级 `process/final_chunks/<CHUNK_ID>.md`，使用 `prompts/chunk_prompt.md`。

如果只是格式转换或纯抽取，可以跳过并行整理，直接在第三步使用原始 `process/chunks/`。

### 3. 校验并生成最终文件

```powershell
& "<py>" "<skill>\scripts\pipeline.py" finalize `
  --work "<工作任务目录>" `
  --formats md
```

如果刚执行过自动并行章节整理，交付前必须改用/追加：

```powershell
& "<py>" "<skill>\scripts\pipeline.py" finalize `
  --work "<工作任务目录>" `
  --formats md `
  --require-final-chapters
```

- `--formats` 可写 `md`、`docx`、`pdf`；可组合，如 `md,docx,pdf`。
- 合并优先级：`process/final_chapters/<CHAPTER_ID>.md` → `process/final_chunks/<CHUNK_ID>.md` → 原始 `process/chunks/`。有章节稿时不会重复合并该章节的块级稿。
- 自动并行流程必须加 `--require-final-chapters`：每个章节都必须有非空章节稿才允许交付；缺任何一章时返回非零，报告 `missing_final_chapters`。
- 默认只生成 Markdown；不要主动加入 PDF。
- 校验失败时命令返回非零，且不会进入渲染阶段；读取 `process/reports/validation.json` 和 `process/reports/code.json` 查看原因。

也可以对原始抽取直接执行一次完整流程：

```powershell
& "<py>" "<skill>\scripts\pipeline.py" run `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile generic `
  --formats md `
  --ocr auto
```

`run` 不会自动整理内容，只适合纯提取、格式转换或 smoke test；需要笔记/报告内容时使用“提取 → 并行整理 → finalize”。

### 阶段化 workflow（可选）

流水线把提取、校验、渲染做成可组合 stage，内置：

```json
{
  "stages": [
    {"id": "extract", "use": "extract"},
    {"id": "validate", "use": "validate"},
    {"id": "render", "use": "render", "when": "validation.ok",
     "params": {"formats": "${formats}"}}
  ]
}
```

对应命令：

```powershell
& "<py>" "<skill>\scripts\pipeline.py" workflow `
  --name full `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile auto `
  --formats md,docx `
  --ocr auto
```

- `--name full`：提取 → 校验 → 仅在 `validation.ok` 时渲染；适合纯提取或格式转换。
- `--name extract_only`：只提取，不校验、不渲染。
- 需要“提取 → 并行整理 → finalize”时用上一节的 DSH `workflow` + `finalize`；`pipeline.py workflow` 只适合纯提取/转换或不经过 worker 的流程。
- 注意：`pipeline.py workflow` 只执行本地 stage，不会启动 DSH 子代理；章节 worker 的自动并行由上一节的 DSH `workflow` 工具 + `workflows/notes.js` 完成。
- stage 与条件表达式可扩展；不要为单个任务改 `pipeline.py` 主流程。

### 4. 交付

检查 `process/reports/validation.json` 的 `ok` 和 `process/reports/code.json`，只交付 `output/` 下用户要求的文件。回复中说明：

- 实际生成的格式和文件路径；
- 使用的 profile；
- 校验结果及需要人工复核的代码（如果有）。

## Profiles

| profile | 适用 | 备注 |
| --- | --- | --- |
| `generic` | 不确定类型或普通文档 | 默认回退，不强制小节 |
| `course` | 课程讲义/复习笔记 | 要求每章六节：本章导览、知识点梳理、典型代码示例、高频考点、易错点、考前速记；默认开启代码检查 |
| `report` | 报告/论文摘要 | 引导摘要、正文、结论，不强制固定节名 |
| `meeting` | 会议纪要 | 引导议题、决定、待办 |
| `manual` | 操作手册 | 引导步骤、注意事项 |

`auto` 只做启发式判断；判断错了就用 `--profile <id>` 明确指定。

除 `course` 外，其他 profile 默认不运行代码检查；如果某类技术文档也需要验证代码，可在对应 profile 中把 `code_check` 设为 `true`。

## 校验和代码验证

- 代码围栏必须闭合，所有块必须存在且非空。
- `course` profile 会检查每章的一级标题下的必需二级小节。
- 校验报告会记录 `chapter_count`、`used_final_chapters`、`used_final_chunks`；尚未生成章节稿时会给出 warning。
- 若 profile 开启 `code_check`，会抽取 C++ 代码块：
  - 有 `main` 的完整程序：用 `g++` 编译，必要时运行；若无 `cin` 且能找到“输出/运行结果”代码块，则比对输出。
  - 片段、伪代码、其他语言：标记跳过，不误报为失败。
  - 标记“错误/不能编译”的示例：检查编译失败，而不是要求成功。
  - 编译失败或输出不一致会阻止交付，报告在 `process/reports/code.json`。
- 代码在临时目录中运行，有超时；不要用它执行不可信代码。

## 增量与缓存

- **文件级复用**：比较输入文件 sha256；未变化文件直接复用已有输入记录、章节、chunk 和 `process/normalized/` 文件。
- **章节稿复用**：对旧章节稿去掉 `<!-- source: ... -->` 注释后比较内容 hash；内容没变时搬入新的 `process/final_chapters/`，不要求 worker 重写。
- **变化清理**：输入文件变化时，移除该文件旧章节、chunk、`process/final_chapters`、`process/final_chunks`；删掉整个输入目录时同样处理。未变化文件的 final 保留。
- **输出失效**：有输入变化时清空 `output/`、`outputs` 和 `status`，需重新校验/渲染；`--resume` 不会把旧 PDF 冒充新结果。
- **OCR 缓存**：图片按整文件、PDF 按页缓存识别文本；同一页/同一图片只识别一次。
- **代码检查缓存**：按源码 hash + 编译器 + 平台缓存编译/运行报告；但 `finalize` 仍会把当前 `process/reports/code.json` 纳入校验。
- **版本门禁**：manifest 记录 `extractor_version`、输入 `source_hash`；提取器版本变化时拒绝静默复用，需要 `--force`。
- 缓存目录可由 `DOCPIPE_CACHE_DIR` 指定；缓存清空不影响正确性，只会变慢。

## 输出格式

- `md`：`output/result.md`
- `docx`：`output/result.docx`（python-docx）
- `pdf`：`output/result.pdf`（HTML+CSS，经无头 Edge 打印；需要本机有 Edge 和 Node）

如果 PDF 渲染因权限失败，在 DSH 中使用更高权限重试；不要改为临时截图或手工打印路线。

## 扩展

- 新输入格式：在 `scripts/extractors.py` 增加提取函数并在 `extract_file` / `preview_file` 注册。
- 新输出格式：在 `scripts/renderers.py` 增加渲染函数并在 `pipeline.py` 注册。
- 新文档类型：增加 `profiles/<id>.json`，并按需在 `detect_profile` 加关键词。
- 新阶段：在 `scripts/stages/` 增加函数并用 `register_stage("名称")` 注册；在 `workflows/*.json` 中通过 `use` 引用。条件表达式支持 `validation.ok`、`profile_id`、`formats` 等变量，以及 `and/or/not`、比较、属性访问和下标；不支持函数调用。
- 修改后运行 `tests/smoke_test.py`，不要只验证单个样例。

```powershell
& "<py>" -X utf8 "<skill>\tests\smoke_test.py" --with-pdf
```

测试会覆盖 Markdown/DOCX/PPTX/PDF、章节识别（书签/标题/整文件回退）、章节稿合并、增量 `--resume` 与章节稿复用、`notes-jobs`、`--require-final-chapters` 门禁、workflow、条件渲染、图片 OCR 与扫描 PDF OCR、OCR/代码检查缓存；OCR 不可用时会跳过 OCR 用例。测试产物默认清理，调试时加 `--keep-work`。
