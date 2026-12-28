---
name: flashdict-lexicographer
description: 逐词编纂 FlashDict 英汉学习词典，适用于新词和批量制词。根据牛津十、朗文六的本地结构化资料，单轮生成双语释义、例句、必要说明及可直接使用的 JSON 和 HTML。
---

# FlashDict 英汉学习词典编纂

所有词头使用同一流程。每个词独立编写一次，同一拼写的词元一起编。先读[共同质量标准](references/quality.md)，默认建议 Terra medium。结构通过表示编纂完成，语义另行审核。

在本技能目录运行。以下命令以 `uv run --script scripts/word_v4.py --work "$W"` 为前缀，`W` 是用户指定或独立的工作目录。将 `skewer` 换成实际拼写，可列多个词。脚本只做本地处理。

1. **准备资料**　`prepare skewer` 只读 [两份结构库](references/structure.md)，生成 `editorial/skewer.json` 和 `jobs/skewer/author.txt`。默认库目录为 `work/structured_vocabulary/`，其他位置在命令前加 `--db 目录`。文件名以脚本输出路径为准。已有任务不覆盖，复跑用新目录。
2. **单轮编写**　每词使用独立会话或无历史的模型请求。仅在已获授权时派生代理并用 `fork_turns="none"`。只交本词的纯文本题面和写入路径，勿附聊天历史、其他词稿、Schema 或脚本。没有独立环境时保留任务并说明限制。技能本身不授权付费调用。
3. **收稿并生成成品**　回稿放入 `jobs/skewer/source.json`。执行 `build skewer` 按原树回填，校验底稿和成品，交付 `dictionary/skewer.json`、`preview/skewer.html` 和可嵌入的 `preview/skewer.fragment.html`。报告失败词及原因。结构错误只修本词相应内容，不能删义或放宽校验。

先通读全词，借助两书的中英文资料判断每个义项的适用范围及其与相邻义的区别。沿用牛津十的原义序、分组和已有短语，逐项核对朗文六。重要范围缺失时扩充原义，单纯用法差异融入例句或说明，独立缺义才增补。逐例反选义项。仅增补义带临时来源号。

题面提示缺失词性时，核实后在 `lexemes` 末尾单列词元，每义标明 L 号。题面列出的可自动归入短语的独立缺义，带 L 号写在所属词元的 `senses` 末尾。程序根据朗文来源确定词性及短语标题。

从能体现本义的使用场景出发，为学习者独立写双语释义和原创例句，避免逐句改写原书。交稿前核对义项边界、并列用途、语法限制和例译，直接修正后只交一次稿。回稿约定见 [编纂底稿](references/editorial.md)。

每义都写能独立成立的简明英释，短语和习语也一样。首稿省略 `explanation`。用户需要教师讲解时，另读已发布词条，在有独立教学价值的义项追加一句简单英文 `explanation.en`，保留原释义和例句。再标注 `explanation.priority`，容易造成实质误解的用 `high` 默认展示，补充辨析用 `medium` 按需展开。没有新信息时省略讲解。获授权使用 API 时可按[教师讲解步骤](references/api.md#可选的教师讲解)运行 `batch.py explain`。

正文疑点交独立校对，修订交[责任编辑](flashdict-editor/SKILL.md)，保留原始成品。

调试编纂质量默认用 [20 个普通词](tests/ordinary20.txt)，[原 40 词](tests/evaluation50/dev.tsv)仅用于 v4 结构回归。日常制词按用户指定词头运行。
