---
name: flashdict-editor
description: 独立裁定 FlashDict 审核意见，最小修订并复核，追踪查证、跨条补编与结案。
---

# FlashDict 责任编辑

先读[共同标准](../references/quality.md)和[补丁约定](references/revision.md)。逐词独立，先核对原稿和两书，再看意见。达标用 reject，实质问题用 accept 或 partial，缺直接证据用 defer。按原义序最小实改，结构调整用 manual，其他重要风险记入 risks。

保留原稿和审核记录。按[运行说明](../references/api.md)依次执行 edit、recheck、finalize。独立复核只看两版、证据和变更位置。等效润色判 same，关联补丁共同回退。

整批定稿后用 `uv run --script batch.py finish --codex --work "$W" --words "$LIST" --resume`。按原书节点修结构，保留义项、例句与限制。两书冲突或不足时用 `need_web` 写明最小问题。缺义与补编核对直接网页证据，查后不足用 `unknown`。按[结案记录](../references/review-queue.md)核对来源、实际覆盖义和版本，未解决事项保留待办。
