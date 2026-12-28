# API 编纂与校对

[batch.py](../batch.py) 从本地结构库准备题面，每个词头独立请求一次。正常编纂只发送本词的 `author.txt`，将文件交稿要求换成直接返回纯 JSON。校对需单独运行，会发送本词正文、参考材料及本地核查线索。使用有权处理这些材料的服务，运行前确认实际地址。测试与手工编纂仍可全程离线。

## 配置

使用 Python 3.11+ 和 jsonschema 4.18–4.x，或直接使用下文的 uv 命令。默认读取仓库根目录的 [config.toml](../config.toml)，可用 `--config work/provider.toml` 切换。密钥从环境变量 `OPENAI_API_KEY` 读取，也可显式传入 `--key-file .codex-key`，优先读取文件中的单行纯密钥。脚本不会自动查找该文件。请保持文件仅本人可读写，避免提交到 Git。使用兼容 [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) 的文本模型，支持返回 JSON 对象和数组。

| 设置 | 默认值 | 用途 |
| --- | --- | --- |
| `base_url` | `https://api.openai.com/v1` | 服务根路径，程序追加 `/chat/completions`。环境变量 `OPENAI_BASE_URL` 优先。远端使用 HTTPS，本机回环地址可用 HTTP |
| `model` | 留空 | 按 `--model`、环境变量 `OPENAI_MODEL`、配置文件的顺序选取 |
| `reasoning_effort` | 留空 | 留空时不传该字段。支持推理强度的模型可用 `--reasoning-effort medium` 覆盖 |
| `concurrency` | 3 | 同时处理的词数，可用 `--concurrency 10` 覆盖 |
| `requests_per_minute` | 30 | 在同一进程中均匀间隔发起请求，含重试和修稿 |
| `timeout_seconds` | 180 | 单次网络操作超时秒数 |
| `network_retries` | 2 | 连接错误、超时、HTTP 408、429、5xx 的额外重试次数，指数退避，支持秒数形式的 Retry-After |
| `repair_retries` | 1 | JSON 或结构校验失败后，携带同词题面、上次回稿和错误提示重新交稿的次数 |

## 逐步运行

词表按 UTF-8 读取，一行一个词头，保留大小写和内部空格，空行和重复词头跳过。也可直接列出多个词头，多词表达用引号括起。每个工作目录同时只运行一个批处理。换模型做对照实验时使用新目录。

```sh
W=work/ordinary-api
uv run --script batch.py build --work "$W" --words tests/ordinary20.txt --dry-run
# 设置好密钥与模型后，复用上一步题面
uv run --script batch.py build --work "$W" skewer --resume
uv run --script batch.py build --work "$W" --words tests/ordinary20.txt --resume --concurrency 5
uv run --script batch.py audit --work "$W" skewer apple
uv run --script batch.py retry --work "$W"
```

### 可选的教师讲解

`build` 完成后可以直接使用词条。需要讲解时，在同一个工作目录对指定词头或词表运行 `explain`。每个待处理词头单独调用模型，额外计费。需要校对最终讲解时，在追加后再执行 `audit`。

```sh
uv run --script batch.py explain --work "$W" skewer --dry-run
uv run --script batch.py explain --work "$W" skewer --resume
# 也可对整份词表运行
uv run --script batch.py explain --work "$W" --words tests/ordinary20.txt --resume
```

- 题面只包含教师指令和标了临时义序的成品，不附两书的原始资料。可在 `jobs/<词头>/explain/prompt.txt` 查看。回稿形如 `[{"n":2,"en":"…","priority":"medium"}]`，`[]` 表示无需讲解，也算处理成功。
- 同一次请求先决定讲什么，再标记展示优先级。`high` 默认展示，`medium` 在独立页面和嵌入片段中用原生 `details` 折叠，点击“查看讲解”展开。两级都保留在 JSON 中。低价值讲解直接省略。旧成品未标优先级的讲解继续默认展示。
- 程序只向指定义项追加 `explanation.en` 和 `explanation.priority`。新回稿缺少优先级、使用其他等级、义序越界、重复、覆盖既有讲解或提交其他字段都会被拒绝。校验通过且有新增时更新底稿、成品和预览，首轮 `source.json` 保留原样。要比较不同指令，请从未加讲解的同一份底稿和成品分别运行。
- `--resume` 按题面指纹复用 `explain/result.json`，包括空结果。省略时重新判断尚无讲解的义项。全部义项已有讲解时直接跳过。人工改稿后先用 `publish` 同步底稿和成品，再运行讲解阶段。

### 生产批次先生成后审核

从本机牛津结构库提取 Oxford 3000 时，指定一个新目录。程序按 A1、A2、B1、B2 顺序读取内置词表，保留 `oxford3000.tsv` 的等级、原词、链接、词性和实际词头。同形词共用一次编纂任务，按原词条保留各词性和短语。本版词表的 3,805 行对应 2,981 个词头，原表的 `ought` 按 `ought to` 编纂。

```sh
D=work/oxford3000
python3 scripts/oxford3000.py --output "$D"
W="$D/terra"
uv run --script batch.py build --work "$W" --words "$D/words.txt" --resume \
  --index work/phrase_index/phrases.sqlite \
  --key-file .codex-key --model gpt-6.1-terra --reasoning-effort medium
uv run --script batch.py explain --work "$W" --words "$D/words.txt" --resume \
  --key-file .codex-key --model gpt-6.1-terra --reasoning-effort medium
```

提取词表在本机完成。`build` 和 `explain` 分别调用 API 并计费。每步完成后查看汇总，先处理失败词再进入下一步。需要独立审核时另行运行以下命令，按词计费，复核报告写入 `checks/`，不会自动改稿。跨模型续跑时用对应步骤的原命令，避免用同一个 `retry` 模型处理两种任务。

```sh
uv run --script batch.py audit --work "$W" --words "$D/words.txt" --resume \
  --index work/phrase_index/phrases.sqlite \
  --key-file .codex-key --model gpt-6.2-sol --reasoning-effort high
```

- 默认工作目录为 `work/batch`，结构库在 `work/structured_vocabulary`。其他位置加 `--db 目录`。有同版短语索引时，在准备和校对时加 `--index work/phrase_index/phrases.sqlite`。续跑会复用已准备的题面，换库或换索引重新编纂时请换目录。
- `--dry-run` 只准备本地文件，运行后加 `--resume` 接着做。首次编纂默认拒绝覆盖已有任务。续跑优先检查成品和底稿，缺页面时重新发布，有已保存的回稿时先读本地文件。人工回稿无效时保留原件并报错。修订已有正文后用 [publish](editorial.md) 发布。
- `retry` 读取同一目录 `failed/` 下的失败项，按编纂、讲解、校对、裁定的顺序重试，仅执行有失败记录的步骤。沿用记录中的库和索引路径，可用命令行覆盖。模型及限速取本次配置。成功后移除对应失败记录。HTTP 401、403、404 会停止提交新任务。若有未开始的词或运行中断，修复配置后用原词表加 `--resume`，确保覆盖尚无失败记录的词。
- 校对不修改底稿或成品。默认重新校对，`--resume` 对付费请求只复用题面指纹、版本、模型和推理强度相符且结构有效的报告。旧版报告不会自动转成新版。比较不同轮次时请分开工作目录，避免覆盖历史报告。

### 独立审核 v3

可在 `--work` 指定目录下放置同批次的 `held.tsv`，表头至少有 `headword` 和 `source`，按制表符分隔。程序只选择当前词头的行，按朗文 L 编号去重。无此文件时不检查外部暂存项。遇到无效编号会在请求前报错。L 编号依赖底稿的朗文原序，请勿跨版本复用。

每词在 `checks/` 生成三个文件。

- `.audit.txt` 保存发给模型的完整首轮 user 消息，含成品、两书资料、逐项任务及格式约束。
- `.review.json` 保存本地证据。每条 `overlap` 记录附有任务编号 R、义序、字段、原书节点及匹配文本。`held` 列出本词待核的 L 编号。
- `.findings.json` 保存版本、模型、强度、题面指纹、常规意见 `findings` 和逐项结论 `decisions`。API 成功表示取得结构有效的意见，尚未裁定或修订。

常规意见含 `n`（成品义序，0 为全词或遗漏）、`level`（error、improve、verify）、`field`、`qualityPriority`（P0–P3）、`target`（例句从 0 编号）、`evidence`（本词 O/L/R 编号数组）、`original`、`reason`、`suggestion`。每个 R、每个待核 L 均须在 `decisions` 返回一个五元数组 [动作,等级,质量优先级,依据,建议]，none 对应 null。按下列动作和等级组合校验，依据不能为空，需改动或待核时建议不能为空。

| 任务 | 保留，none | 修改，error 或 improve | 待核，verify |
| --- | --- | --- | --- |
| 重合 R | keep | rewrite | verify |
| 暂存 L | covered、elsewhere | add、merge | verify |

例如 `"R1":["keep","none",null,"基本术语的自然短释",""]`。常规意见数量不含逐项结论，统计待修项时须同时读取两部分。具体判级与工作流程见[校对 Skill](../flashdict-proofreader/SKILL.md)。

## 检查结果和用量

- 在 `jobs/<词头>/` 查看题面和通过校验的 `source.json`。模型回包先保存在对应操作目录的 `pending.json`，最近被拒的回稿和原因保存在 `rejected.json`。收到回包前断开连接可能导致重复计费。
- 在 `editorial/` 查看带来源的底稿，`dictionary/` 和 `preview/` 存放成品。文件名沿用原有编码规则。结构校验不能确认释义准确、例句自然或增补义独立，首次换模型建议先核对 20 个普通词。
- 每轮生成 `runs/<UTC 时间>/results.jsonl` 和 `summary.json`。逐词记录状态、失败原因、耗时、请求次数、修稿次数和用量。汇总成功率排除跳过项和未启动项。退出码 0 表示完成，1 表示有失败项，2 表示参数、配置或运行环境错误。
- 估价按服务返回的输入、缓存输入和输出 token 及当前模型每百万 token 的美元单价计算。可在配置的 `[pricing]` 下填写 `input` 和 `output`，未填 `cached_input` 时按普通输入计算。更换模型时同步更新价格。缺少单价或用量不完整时 `estimated_usd` 为 `null`，以服务账单为准。

### 责任编辑

按[共同质量标准](quality.md)独立裁定 [v2、v3 审核](../flashdict-editor/references/revision.md)。从同批工作目录读取完整 editorial/ 和 checks/，归档的 v2 需核对原稿快照。运行前确保挂载相同版本的来源库。模型每个有意见的词请求一次，校验修复及网络重试另计。

```sh
uv run --script batch.py edit --work "$W" --words "$LIST" --dry-run
uv run --script batch.py edit --work "$W" --words "$LIST" --resume \
  --key-file .codex-key --model gpt-6.2-sol --reasoning-effort high
```

先完成审核并检查失败记录。保留 jobs 下的原始方案以便复现，decisions 保存裁定，patches 保存绑定原值的补丁，reports 保存逐词待查风险，revised 保存候选。重新审核时使用新目录。审核、裁定均为独立调用，使用项目配置计费。

已有计划可用 `uv run --script batch.py edit --work "$W" --words "$LIST" --replay` 离线重建，缺计划时报错。用安装了 jsonschema 的 Python 运行 `python3 scripts/quality_report.py "$W"`，检查整批审核与修订重放，生成 reports/metrics.json、issues.tsv 和 queue.tsv。工作目录仅放本批底稿，逐词同名文件保留。词均用量含清单内跳过词，补丁均耗按实际应用数计算。人工语义复核仍需另做。

### 恢复固定表达回稿

若编纂修复重试仍因模型重复提交短语标题或把程序无法归属的固定表达放在主词末尾而失败，可以运行 `uv run --script scripts/recover_held.py --work "$W" skirt extreme` 做本地检查。加 `--apply` 将同名标题移除、无法自动归属的新增固定表达原样存入 recovery，并登记 held.tsv，其他内容通过原有校验后再发布。只接收带相同题面指纹的失败回稿，不动原义序。请在独立审核时保留 held.tsv。
