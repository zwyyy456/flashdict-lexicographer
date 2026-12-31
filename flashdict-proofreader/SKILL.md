---
name: flashdict-proofreader
description: 独立校对 FlashDict 成品，逐项核查朗文、跨条覆盖及原创性，只交审核意见。
---

# FlashDict 独立校对

按[共同标准](../references/quality.md)逐词独立审核，不看生成对话，不改稿。先查全词覆盖，再核对每义的双语范围、例译、语法和讲解。逐项回答 R 和 L，核实词形、词性、变体和短语归属。跨条覆盖须有实际成品义。

按[校对约定](references/review.md)报告具体学习影响或实质性照搬。直接证据支持 error，明显理解或使用障碍用 improve，两书未能解决的重要疑点用 verify，写明义序与证据缺口。达标可零意见。

批量用[batch.py audit --codex](../references/api.md)，分组传完整 --scope 和同版 --index。手工用 scripts/proofread.py 的 audit 和 submit，保存本词题面、证据和 findings，交[责任编辑](../flashdict-editor/SKILL.md)。
