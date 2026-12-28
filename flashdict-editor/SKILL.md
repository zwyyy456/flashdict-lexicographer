---
name: flashdict-editor
description: 对已完成独立审核的 FlashDict 词头逐项裁定和最小修订，保存原稿与可回滚的修订候选、证据及复核队列，按复核结论离线定稿。
---

# FlashDict 责任编辑

先读[共同质量标准](../references/quality.md)和[补丁约定](references/revision.md)。从已审核工作目录的 editorial、checks 读取同版底稿、审核题面、证据和结果。勿覆盖原始编纂或独立审核产物。

先检验原稿在哪些条件下成立，再分别裁定问题和建议。核实反例、变体和限制，改后逐项检查语义范围、语用条件、语气和双语对应。只在特定变体得到支持的句法或含义不得类推到整组。问题成立但方案需改变时用 partial，原稿合理或仅属偏好用 reject，依据不足用 defer。按增补权限和意见目标提交补丁。

1. 每词用独立新上下文。先核对完整原稿及两书材料，再逐条判断意见，阅读审核者的问题性质、原始动作、目标和证据，自行判断优先级。对 `verify` 先核实缺少的证据，只有直接证据消除疑点才采纳并说明理由，仍有疑点用 `defer`。不设采纳比例。只允许对有明确收益且证据充分的问题生成最小补丁。
2. 按实际后果重判 P0–P3。accept、partial 关联补丁，reject、defer 不得产生补丁。按关联意见的原义序修订，不能因建议提及邻义就改动邻义。遗漏的风险记入 risks。结构重组只记 manual，进入人工复核队列。精确目标必须实改，保留必要的义界和互补例句。
3. 在项目根目录运行 `uv run --script batch.py edit --work "$W" --words "$LIST" --dry-run` 检查题面。用户授权后去掉 --dry-run，加 `--resume --model gpt-6.2-sol --reasoning-effort high`。沿用编纂时的结构库。
4. 查 decisions、patches、reports，并对照 revised 中的底稿、JSON 和 HTML。分别汇总采纳、落地、待核、结构阻塞和新增重合，保留原始成品。不要把结构通过或采纳数量当成语义正确率。
5. 对重要修改按[独立复核](../references/api.md#修订后独立复核)另行运行 `batch.py recheck`。先用 `--dry-run` 检查题面，获授权后才调用模型。复核者只看两版正文、来源和变更位置，不看审核意见与裁定理由。用 `scripts/quality_report.py` 汇总，说明未复核和未确认改善的项目。复核不自动改写或替换成品。
6. 完成复核后运行 `uv run --script batch.py finalize --work "$W" --words "$LIST"`，再统计质量。交付 `final/` 中的定稿，分别报告采纳、候选落地、复核改善、最终采用及待处理项。按[定稿规则](../references/api.md#离线定稿)整组保留未通过的原文。后续需要重修时由责任编辑重新裁定，再独立复核，保留本轮记录。
