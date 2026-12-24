---
name: flashdict-proofreader
description: 对已完成编纂且被选中加校的 FlashDict 复杂词做专项校对。适用于复核多义词分义、短语归属、朗文增补、例句和原文重合，或按请求修订指定词条。仅处理指定词，不在日常编纂后自动运行。
---

# FlashDict 复杂词校对

只处理本次指定的词头。沿用原工作目录和已完成的 `editorial` 底稿，不扫描整批、不重新编写。缺少底稿或正文时报告对应词和缺口。仅请求检查时保留原稿，明确要求修订时才修改。

## 逐词校对

在本技能目录运行，使用原工作目录的绝对路径。以下以 `go` 为例，命令前缀为 `uv run --script scripts/proofread.py --work "$W"`。

1. `audit go` 为指定词生成 `checks/go.audit.txt` 和 `checks/go.review.json`。使用与编纂时同版的两份结构库，位置有别时在 audit 前加 `--db 目录`。查短语归属时，有配套索引就加 `--index 路径/phrases.sqlite`。以实际编码文件名为准。
2. 阅读题面和相关证据，核对相邻义项边界、例译及语法限制。检查朗文增补有没有重复、固定表达是否已有独立词条或应归入既有义项。必要时按[校对方法](references/review.md)回查跨词条线索、识别套改或做反向选义。脚本只整理证据，不能代替语义判断。
3. 按词和义序报告有证据的问题、原因及最小修改建议。区分需要修改和证据不足的项目。没有发现问题可直接结束。不要把某个词的疑点扩展为全批复核。
4. 获得修订指示后，只修改指定词的 `editorial` 底稿，保留来源与未涉及的义项。运行下方命令重新生成 JSON 和 HTML，核对受影响的义项及例句。无需重跑 prepare 或 build。

```sh
uv run --script "$(pwd -P)/../scripts/word_v4.py" --work "$W" publish go
```
