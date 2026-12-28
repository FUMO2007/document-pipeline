# document-pipeline

一个面向 **DeepSeek Harness（DSH）** 的通用文档处理技能：把多个 PDF、PPTX、DOCX、Markdown 或图片资料整理成结构一致、可校验、可交付的文档。

它的目标不是“做一个课程总结脚本”，而是把下面这条流程固定下来：

```text
提取 → 章节识别 →（按需）并行章节 worker → 校验 → 按需渲染
```

默认只输出 Markdown；只有用户明确要求时才追加 DOCX 或 PDF。

## 主要能力

- **多格式输入**：PDF、PPTX、DOCX、Markdown、图片；扫描 PDF 和图片走 Windows OCR。
- **章节识别**：PDF 顶层书签 → 页首“第X章 / Chapter N”→ 文件名；DOCX/Markdown 以 H1 为章，PPTX 以页标题或文件名归类。
- **类型 profile**：`auto`、`generic`、`course`、`report`、`meeting`、`manual`。
- **自动并行章节 worker**：通过 DSH `workflow` 工具 + `workflows/notes.js`，只处理尚未完成章节稿的章节。
- **统一过程目录**：所有中间产物固定放在 `<工作任务目录>/process/`，`output/` 只放最终交付物；旧的任务根目录布局会自动迁移。
- **校验门**：章节结构、代码围栏、章节稿完整性；`course` profile 可选启用 C++ 编译/输出验证。
- **增量处理**：`extract --resume`（别名 `--only-changed`）只重算变化输入；未变化章节稿保留，变化章节稿清理。
- **本地缓存**：OCR 按图片/PDF 页缓存，代码检查按源码 hash 缓存。
- **多种输出**：Markdown、DOCX、PDF（HTML/CSS + 无头 Edge）。

## 环境要求

| 组件 | 用途 | 是否必需 |
| --- | --- | --- |
| Python 3.10+ | 运行流水线 | 必需 |
| `pypdf` | 读取 PDF、书签和页面文本 | 必需 |
| `python-docx` | 读写 DOCX | 必需 |
| `python-pptx` | 读取 PPTX | 必需 |
| Windows 10/11 | Windows OCR（`Windows.Media.Ocr`） | OCR 时必需 |
| Node.js + Microsoft Edge | PDF 渲染 | 生成 PDF 时必需 |
| `g++` | C++ 编译检查 | 仅启用代码检查时必需 |

安装 Python 依赖：

```powershell
pip install -r requirements.txt
```

## 安装为 DSH 技能

将本目录放到 DSH 的 skills 目录，例如：

```powershell
# 克隆到用户级 skills 目录
git clone https://github.com/FUMO2007/document-pipeline.git `
  "$env:USERPROFILE\.dsh\skills\document-pipeline"
```

如果已经下载了压缩包，也可以把 `document-pipeline` 整个目录复制到：

```text
%USERPROFILE%\.dsh\skills\document-pipeline
```

重新加载/重启 DSH 后，技能会以 `document-pipeline` 出现在技能列表中。技能的核心说明见 [SKILL.md](SKILL.md)。

> 本仓库中的 DSH 路径示例使用 `<skill>` 占位符；不要把个人绝对路径写进脚本。

## 快速开始

以下命令用 `<py>` 表示 Python 可执行文件，`<skill>` 表示本技能目录。

### 1. 提取

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" extract `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile auto `
  --ocr auto
```

已有任务时改用增量提取：

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" extract `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile auto `
  --ocr auto `
  --resume
```

`--resume` 会复用未变化输入、章节和章节稿；它不会把旧 PDF 冒充新结果。需要完整重跑时用 `--force`，但 `--force` 会清空整个 `process/` 和 `output/`，包括已整理的章节稿。

### 工作任务目录布局

过程文件和交付物必须分开：

```text
<工作任务目录>/
  process/                 # 所有过程文件的唯一根目录
    manifest.json
    normalized/
    chapters/
    chunks/
    final_chapters/
    final_chunks/
    reports/
    final.md
    notes_jobs.json
  output/                  # 最终交付文件，只放这里
    result.md / result.docx / result.pdf
```

不要把 `manifest.json`、`chunks/`、`final_chapters/` 等写到工作任务目录根。旧版本留在根目录的流程文件会在下次运行时自动迁移到 `process/`。

### 2. 列出待处理章节

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" notes-jobs `
  --work "<工作任务目录>"
```

输出 `NOTES_JOBS=0` 时，所有章节已有章节稿，直接进入第 4 步。

### 3. 并行章节 worker

在 DSH 中读取 `<skill>\workflows\notes.js`，调用 DSH `workflow` 工具，传入：

```json
{
  "workdir": "<工作任务目录>",
  "skill": "<skill>"
}
```

`notes.js` 先读取 `process/notes_jobs.json` 的待处理章节，再只对这些章节并行启动 worker。worker 会写入 `process/final_chapters/<id>.md`，不会改动其他章节。

### 4. 校验并渲染

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" finalize `
  --work "<工作任务目录>" `
  --formats md `
  --require-final-chapters
```

需要 Word/PDF 时：

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" finalize `
  --work "<工作任务目录>" `
  --formats md,docx,pdf `
  --require-final-chapters
```

如果只是提取或格式转换，不需要章节 worker，可以直接：

```powershell
& "<py>" -X utf8 "<skill>\scripts\pipeline.py" run `
  --input "<源文件或目录>" `
  --out "<工作任务目录>" `
  --profile generic `
  --formats md `
  --ocr auto
```

## Profiles

| profile | 适用 | 说明 |
| --- | --- | --- |
| `generic` | 普通文档、未知类型 | 默认回退，不强制固定小节 |
| `course` | 课程讲义、复习笔记 | 每章要求六节：本章导览、知识点梳理、典型代码示例、高频考点、易错点、考前速记；默认启用代码检查 |
| `report` | 报告、论文摘要 | 引导摘要、正文、结论 |
| `meeting` | 会议纪要 | 引导议题、决定、待办 |
| `manual` | 操作手册 | 引导步骤、注意事项 |

`--profile auto` 只做启发式判断；判断错误时请显式指定 profile。除 `course` 外，其他 profile 默认不运行代码检查。

## 增量与缓存

- 输入文件按 SHA-256 判断是否变化。
- 章节稿按去掉 `<!-- source: ... -->` 注释后的内容 hash 判断是否变化。
- 未变化文件的章节、chunk、`process/final_chapters` 保留；变化或删除的输入清理旧产物。
- 输入有变化时清空 `output/` 和 `outputs`，避免交付过期文件。
- OCR 缓存：图片按文件、PDF 按页。
- 代码检查缓存：源码 hash + 编译器 + 平台。
- 缓存默认位于 `%LOCALAPPDATA%\document-pipeline\cache`，可用 `DOCPIPE_CACHE_DIR` 覆盖。
- `process/manifest.json` 中记录 `extractor_version`；提取器版本变化时不会静默复用旧任务，需要 `--force` 重建一次。

## 目录结构

```text
document-pipeline/
├─ SKILL.md                 # DSH 技能入口和工作流说明
├─ README.md
├─ requirements.txt
├─ LICENSE
├─ assets/                  # Windows OCR、PDF CSS、Edge 打印脚本
├─ profiles/                # generic/course/report/meeting/manual
├─ prompts/                 # 章节级、块级 worker 提示词
├─ scripts/
│  ├─ pipeline.py           # 命令行入口：extract/notes-jobs/finalize/run/workflow
│  ├─ extractors.py         # 多格式提取和章节检测
│  ├─ cache.py              # 文件/文本 hash 与缓存目录
│  ├─ ocr.py                # Windows OCR 封装和缓存
│  ├─ codecheck.py          # C++ 编译/输出校验
│  ├─ renderers.py          # Markdown/DOCX/PDF 渲染
│  ├─ markdown_utils.py     # Markdown 解析与规范化
│  ├─ workflow.py           # 本地 stage 引擎
│  └─ stages/               # extract/validate/render stages
├─ workflows/
│  ├─ notes.js              # DSH 并行章节 worker workflow
│  ├─ full.json
│  └─ extract_only.json
└─ tests/
   └─ smoke_test.py         # 端到端测试
```

## 测试

在 Windows 上运行：

```powershell
& "<py>" -X utf8 "<skill>\tests\smoke_test.py" --with-pdf
```

测试覆盖：

- Markdown/DOCX/PPTX/PDF 输入
- 章节识别（书签、标题、整文件回退）
- 章节稿合并与 `--require-final-chapters`
- `--resume`、章节稿复用、`notes-jobs`
- 统一 `process/` 过程目录与旧布局自动迁移
- workflow 与条件渲染
- 图片 OCR、扫描 PDF OCR
- OCR 与代码检查缓存

调试时可加 `--keep-work`。OCR 不可用时相关用例会跳过。

## 已知限制

- 这是 DSH 技能，不是独立桌面应用。
- 自动并行章节 worker 依赖 DSH 的 `workflow` 工具；Python 命令行本身不会直接启动 DSH 子代理。
- OCR 使用 Windows 自带能力，非 Windows 环境无法使用。
- OCR 只恢复页面级文本，不重建复杂版面、表格单元格关系、竖排或手写内容。
- PDF 生成依赖 Node.js、Microsoft Edge 及本机权限；失败时请给 DSH 更高权限重试。
- 代码检查面向 C++ 示例，不会自动修复代码；其他语言通常跳过。
- 旧的 `0.3.0` 之前 manifest 缺少 `extractor_version`，首次升级后需要 `--force` 重建。

## License

[MIT](LICENSE)
