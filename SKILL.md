---
name: flashdict-lexicographer
description: 按词头独立编纂、校验或复核 FlashDict 英汉学习词典，生成 v3.1 词条 JSON、逐词 HTML 和可嵌入片段。用于新词、批量制词、例句反向选义和漏义检查，不用于普通查词或修改 App。
---

# FlashDict 英汉学习词典

协调者处理资料、调度、脚本和汇总。每个词头独立写作，同一拼写的相关词元一起编，便于分义。沿用用户选择的 GPT‑6.1 Terra Medium。技能本身不切换模型，也不授权付费调用或派生代理。

## 最小上下文

- 批量先逐词生成任务。每个词用一个全新会话或单独无历史的模型请求。已获授权且可派生时用 `fork_turns="none"`。不要在一个编者对话里串写多个词。不得把上一词、聊天历史、测试题、旧成品、整库、Schema 或脚本交给编者。
- 只交本词 `jobs/ID/author.txt` 与写入 `jobs/ID/source.json` 的指示。编者只读题面和回写结果。只返回按词元分组的精简 JSON。形态和高亮规则已内置，不要求编者加载本技能或跑工具链。无独立执行环境时先生成任务文件并说明限制。不要把同会话模拟称为独立实测。
- 复核另开新会话。反向选义只交 `blind/ID/questions.txt`，只收整数数组。语法与漏义审校只交 `checks/ID.audit.txt`。校验失败只回传本词错误及相关义项。相同错误重复出现时先检查规则和事实来源。不要通过删义、降级或放宽校验来通过。
- 调度端用文件路径交接，常规只读脚本的短摘要。批量汇总按词记录用时、初次结果、返工和可得的实际用量，区分输入、缓存、输出。没有计量就不要报费用实测。

## 单词流程

在用户指定或独立的工作目录运行，所有命令均使用本技能目录下的脚本。以下 `S` 指本技能绝对路径，`W` 指工作目录绝对路径，`record` 换成目标 ID。用 `uv run --script "$S/scripts/word.py" --work "$W"` 加下列命令。已有 Python 3.9+ 和 jsonschema 4.18–4.x 时可用 `python3 -B "$S/scripts/word.py" --work "$W"`。脚本不调用模型。

1. `prepare record` 读取本词事实表，生成短题面。新词缺事实或存在冲突时只读 [事实准备](references/facts.md)，先用 `bootstrap record` 自动起草候选，再用 `lookup record` 核查，先解决词元、词形与读音。勿给模型回写事实字段。
2. 按上述隔离规则收稿。同形例句缺 form、多处匹配缺 [[...]] 时只补出错的例句；禁止按句法猜测、删义或移除语法限制。`build record` 编译、校验并生成 `entries/record.json`、`preview/record.html` 和 `preview/record.fragment.html`，共享 CSS、Block Spec 和来源说明放在 preview。正式入库后优先按[补丁规范](references/style.md#结构化修订)将本词增量写入 `patches/record.json`，执行 `patch record`。保留原编号，勿重复应用同一添加操作。完整修订仍可用 `revisions/record.json` 和 `revise record`。旧稿 TI 曾未指定被动，重放旧 source 或补丁前逐义核对，不用重编初稿覆盖正式库。使用已有目录先确认同名源文件是否属于本次任务，实验复跑用新目录保留原稿。
3. 需要质量验证时 `quiz record` 出题，独立作答后把纯 JSON 数组存到 `blind/record/answers.json`，再 `score record`，读取 `checks/record.json` 中的主词义、短语分组命中率和分歧。同时用 `audit record` 生成 `checks/record.audit.txt`，交给独立会话核查例句词形、高亮、语法标签与上下文是否自洽、句型搭配及中译、近反义与义项关联、漏义、重复和易错点。反向命中不能证明词条完整或语法无误。两义互选错误且审校报 overlap 时优先人工复核分义、句型与例句，禁止自动合并。修订时参考 [编纂细则](references/style.md)。
4. 交付逐词 JSON、HTML 和必要的核验结论。仅在实际执行了 FlashDict 提取时报告制卡通过。保留未解决的事实或语义问题。
