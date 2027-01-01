---
name: flashdict-lexicographer
description: 按牛津十和朗文六编纂 FlashDict 英汉学习词典，支持单词调试和整批查证、修订、补编、结案。
---

# FlashDict 编纂

先读[共同标准](references/quality.md)。同形词元一起编，逐词独立。按牛津原序保留各义，逐项对照朗文。能用例句或扩充现义解决就不另分义。只补有依据的重要缺口，逐例反选，首稿省略讲解。

- 整批在项目根目录运行 `uv run --script batch.py produce --codex --work "$W" --words "$LIST" --resume`。每批独立目录，沿用同版[结构库](references/structure.md)和短语索引。已整批定稿用 `finish`。[分组续跑和用量](references/api.md#整批自动运行)只用 Codex。
- 手工调试用 `scripts/word_v4.py --work "$W"` 的 `prepare` 和 `build`。独立上下文只看本词 author.txt，按[底稿约定](references/editorial.md)交 source.json。保留原稿，交[校对](flashdict-proofreader/SKILL.md)和[责任编辑](flashdict-editor/SKILL.md)。
- 分组按义项数和题面长度自动拆分。定稿后先核两书，仅缺义、补编及 `need_web` 联网。复用已通过项，独立验收整词。
- 核对 `release/closure.json`。仅交付已结案的 `release/final/` 中 JSON 和预览，未通过时报告具体阻塞项。发布另按授权执行。
