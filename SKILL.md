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

先通读两书，理解牛津十各词元、分组、义项和短语的划分依据。保留原义序，不合并、拆分、删除或重排。先确定各义的范围和条件，再逐项核对朗文六。重要范围缺失时扩充原义，单纯用法差异融入例句或说明，独立缺义才增补。逐例反选义项。仅增补义带临时来源号。

逐条按题面的增补权限处理 L。`add_sense` 和 `add_expression` 表示程序允许的归属，仍要凭证据判断独立缺义。句型随主词义保存，已经覆盖的用法融入例句或说明。连字符复合词先查独立条目，归属不清时保留原结构交审核。标题、操作名和句型字段均由程序处理。回稿中无法自动归属的固定表达可在该词的 `jobs/<词头>/build/normalization.json` 核对。

题面提示缺失词性时，核实后在 `lexemes` 末尾单列词元，每义标明 L 号。题面列出的可自动归入短语的独立缺义，带 L 号写在所属词元的 `senses` 末尾。程序根据朗文来源确定词性及短语标题。清单中的斜杠并列形式共用一个标题，同一 L 只交一次，例句使用其中的实际形式。

确定义界后再写双语释义和原创例句。相近义保留有依据的区别，不强行为每义找对照。原书例证仅用于理解义界和句法，另选场景，避免套改。每义至少一例，单例不能体现重要的不同用途、句型或范围时加互补例句。搭配表、同反义词和词形等结构字段由程序处理，不交给编写者填写。交稿前核对义项边界、并列用途、语法限制和例译，直接修正后只交一次稿。回稿约定见 [编纂底稿](references/editorial.md)。

优先用更易懂的 A2–B1 常用词，避免只给出同样难的近义词。每义都写能独立成立的简明英释，短语和习语也一样。首稿省略 `explanation`。用户需要教师讲解时，另读已发布词条，在有独立教学价值的义项追加一句简单英文 `explanation.en`，保留原释义和例句。再标注 `explanation.priority`，容易造成实质误解的用 `high` 默认展示，补充辨析用 `medium` 按需展开。没有新信息时省略讲解。获授权使用 API 时可按[教师讲解步骤](references/api.md#可选的教师讲解)运行 `batch.py explain`。

正文疑点和结构性问题交[独立审核](flashdict-proofreader/SKILL.md)，修订交[责任编辑](flashdict-editor/SKILL.md)，保留原始成品。

调试编纂质量默认用 [20 个普通词](tests/ordinary20.txt)，[原 40 词](tests/evaluation50/dev.tsv)仅用于 v4 结构回归。日常制词按用户指定词头运行。
