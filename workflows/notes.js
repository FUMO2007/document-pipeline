// DSH workflow script: run one chapter worker per pending chapter.
// Call after `pipeline.py notes-jobs --work <workdir>`.
// Call with args: { workdir: "...", skill: "<installed skill dir>" }.

const workdir = args.workdir;
if (!workdir) {
  throw new Error("args.workdir is required");
}
const skillDir = args.skill;
if (!skillDir) {
  throw new Error("args.skill is required");
}
const processDir = args.processDir || `${workdir}\\process`;

phase("读取待处理章节");

const plan = await agent(
  [
    "你是 document-pipeline 的章节规划代理。",
    `只读取 ${processDir}\\notes_jobs.json，不要修改任何文件。`,
    "读取 profile 和 jobs 数组；只返回 profile 与待处理章节 id/title 列表。",
    "只处理 notes_jobs.json 中列出的待处理章节；不要编造章节，不要遗漏，也不要加入已完成章节。",
    "必须是符合 schema 的 JSON 对象。",
  ].join("\n"),
  {
    label: "章节规划",
    phase: "读取待处理章节",
    schema: {
      type: "object",
      properties: {
        profile: { type: "string" },
        chapters: {
          type: "array",
          items: {
            type: "object",
            properties: {
              id: { type: "string" },
              title: { type: "string" },
            },
            required: ["id", "title"],
            additionalProperties: false,
          },
        },
      },
      required: ["profile", "chapters"],
      additionalProperties: false,
    },
  },
);

if (!plan || !Array.isArray(plan.chapters)) {
  throw new Error("notes_jobs.json 结构无效：缺少 chapters 数组");
}
if (plan.chapters.length === 0) {
  log("notes_jobs.json 中没有待处理章节");
  return {
    profile: plan.profile,
    chapters: [],
    completed: 0,
    skipped: "no-pending-chapters",
  };
}

phase("章节整理");
log(`开始并行整理 ${plan.chapters.length} 个章节`);

const results = await parallel(
  plan.chapters.map((chapter) => () =>
    agent(
      [
        `你是 document-pipeline 的章节 worker，只处理 notes_jobs.json 中 chapter_id=${chapter.id}（${chapter.title}）的任务。`,
        `工作任务目录：${workdir}`,
        `过程目录：${processDir}`,
        `skill 目录：${skillDir}`,
        `profile：${plan.profile}`,
        `先读取 ${skillDir}\\prompts\\chapter_prompt.md 并严格遵循。`,
        "该提示词里的 <WORK_DIR>、<PROCESS_DIR>、<CHAPTER_ID>、<PROFILE> 分别取上面的工作任务目录、过程目录、章节 ID、profile。",
        "必须读取过程目录下 notes_jobs.json 中该任务的 raw/final/chunk_ids，并结合 manifest.json 中该章节的全部 chunks；不要只看一个 chunk。",
        `只写 ${processDir}\\final_chapters\\${chapter.id}.md；不要修改其他章节或其他文件。`,
        "完成后只返回一行简短说明（不超过 80 字）：是否写入成功、是否需要人工复核。",
      ].join("\n"),
      {
        label: `章节 ${chapter.id}`,
        phase: "章节整理",
      },
    ),
  ),
);

const failed = [];
for (let index = 0; index < results.length; index++) {
  if (!results[index]) {
    failed.push(plan.chapters[index].id);
  }
}
if (failed.length > 0) {
  throw new Error(`章节 worker 未返回结果：${failed.join(", ")}`);
}

return {
  profile: plan.profile,
  chapters: plan.chapters,
  completed: plan.chapters.length,
};
