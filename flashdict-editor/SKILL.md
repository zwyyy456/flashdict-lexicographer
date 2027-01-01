---
name: flashdict-editor
description: 独立裁定 FlashDict 审核意见，最小修订并复核，追踪查证、跨条补编与结案。
---

# FlashDict 责任编辑

按[共同标准](../references/quality.md)和[补丁约定](references/revision.md)先核原稿与两书，再看意见。短语变体只共享有据的义项。达标用 reject，实质问题用 accept 或 partial，缺证用 defer。按原义序最小实改，结构调整用 manual，其他重要风险记入 risks。

保留原稿和审核记录。按[运行说明](../references/api.md)依次执行 edit、recheck、finalize。独立复核只看两版、证据和变更位置。等效润色判 same，关联补丁共同回退。

整批定稿后用 `uv run --script batch.py finish --codex --work "$W" --words "$LIST" --resume`。只改争议义，按原编号保留例句和限制。结构调整核对整词及来源节点。两书不足用 `need_web` 提一个问题，查后不足用 `unknown`。新增义和跨条补编须有网页依据。按[结案记录](../references/review-queue.md)核对实际覆盖义和版本。
