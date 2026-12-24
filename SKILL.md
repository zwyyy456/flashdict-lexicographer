---
name: flashdict-lexicographer
description: 逐词编纂 FlashDict 英汉学习词典，适用于新词和批量制词。根据牛津十、朗文六的本地结构化资料，单轮生成双语释义、例句、必要说明及可直接使用的 JSON 和 HTML。
---

# FlashDict 英汉学习词典编纂

所有词头使用同一流程。每个词独立编写一次，同一拼写的词元一起编。结构校验通过并生成成品即完成。

在本技能目录运行。以下命令以 `uv run --script scripts/word_v4.py --work "$W"` 为前缀，`W` 是用户指定或独立的工作目录。将 `skewer` 换成实际拼写，可列多个词。脚本只做本地处理。

1. **准备资料**　`prepare skewer` 只读 [两份结构库](references/structure.md)，生成 `editorial/skewer.json` 和 `jobs/skewer/author.txt`。默认库目录为 `work/structured_vocabulary/`，其他位置在命令前加 `--db 目录`。文件名以脚本输出路径为准。已有任务不覆盖，复跑用新目录。
2. **单轮编写**　每词使用独立会话或无历史的模型请求。仅在已获授权时派生代理并用 `fork_turns="none"`。只交本词的纯文本题面和写入路径，勿附聊天历史、其他词稿、Schema 或脚本。没有独立环境时保留任务并说明限制。技能本身不授权付费调用。
3. **收稿并生成成品**　回稿放入 `jobs/skewer/source.json`。执行 `build skewer` 按原树回填，校验底稿和成品，交付 `dictionary/skewer.json`、`preview/skewer.html` 和可嵌入的 `preview/skewer.fragment.html`。报告失败词及原因。结构错误只修本词相应内容，不能删义或放宽校验。

牛津十提供原义序、分组和已有短语，朗文六提供补充资料。模型按序写双语释义、原创例句及译文、必要说明，同轮判断缺义。交稿前自检中英文释义是否一致、例句是否体现本义、朗文增补义是否独立，直接修正后只交一次稿。仅增补义带临时来源号。回稿约定见 [编纂底稿](references/editorial.md)。

已有正文只维护 `editorial/skewer.json`，修订后用 `publish skewer` 重建成品。

调试编纂质量默认用 [20 个普通词](tests/ordinary20.txt)，[原 40 词](tests/evaluation50/dev.tsv)仅用于 v4 结构回归。日常制词按用户指定词头运行。
