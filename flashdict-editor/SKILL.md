---
name: flashdict-editor
description: 对已完成独立审核的 FlashDict 词头逐项裁定和最小修订，保存原稿与可回滚的修订候选、证据及复核队列。
---

# FlashDict 责任编辑

先读[共同质量标准](../references/quality.md)和[补丁约定](references/revision.md)。从已审核工作目录的 editorial、checks 读取同版底稿、审核题面、证据和结果。勿覆盖原始编纂或独立审核产物。

1. 每词用独立新上下文。先核对完整原稿及两书材料，再逐条判断意见，审核者等级和质量优先级不参与裁定。不设采纳比例。只允许对有明确收益且证据充分的问题生成最小补丁。
2. 按实际后果重判 P0–P3。accept、partial 关联补丁，reject、defer 不得产生补丁。对遗漏的风险记入 risks，不擅自扩展修改范围。结构重组只记 manual。
3. 在项目根目录运行 `uv run --script batch.py edit --work "$W" --words "$LIST" --dry-run` 检查题面。用户授权后去掉 --dry-run，加 `--resume --model gpt-6.2-sol --reasoning-effort high`。沿用编纂时的结构库。
4. 查 decisions、patches、reports，并对照 revised 中的底稿、JSON 和 HTML。分别汇总采纳、落地、待核、结构阻塞和新增重合，保留原始成品。不要把结构通过或采纳数量当成语义正确率。
