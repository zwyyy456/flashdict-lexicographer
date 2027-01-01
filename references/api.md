# API 编纂与校对

编纂、教师讲解、审核、裁定修订和独立复核共用[质量标准](quality.md)。先判断原稿能否通过验收，再对实质问题判级。审核允许零意见。旧意见若只涉及可选优化，裁定用 `reject`，复核两版均达标且无实质改善时用 `same`。

编纂会复用已准备的 `author.txt`。更新指令后用新工作目录准备新题面，保留原批次的输入和结果。

[batch.py](../batch.py) 从本地结构库准备题面，每个词头独立请求一次。正常编纂只发送本词的 `author.txt`，将文件交稿要求换成直接返回纯 JSON。分步模式下校对需单独运行，会发送本词正文、参考材料及本地核查线索。使用有权处理这些材料的服务，运行前确认实际地址。测试与手工编纂仍可全程离线。

## 配置

使用 Python 3.11+ 和 jsonschema 4.18–4.x，或直接使用下文的 uv 命令。默认读取仓库根目录的 [config.toml](../config.toml)，可用 `--config work/provider.toml` 切换。密钥从环境变量 `OPENAI_API_KEY` 读取，也可显式传入 `--key-file .codex-key`，优先读取文件中的单行纯密钥。脚本不会自动查找该文件。请保持文件仅本人可读写，避免提交到 Git。使用兼容 [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) 的文本模型，支持返回 JSON 对象和数组。

| 设置 | 默认值 | 用途 |
| --- | --- | --- |
| `base_url` | `https://api.openai.com/v1` | 服务根路径，常规请求追加 `/chat/completions`，独立检索追加 `/responses`。环境变量 `OPENAI_BASE_URL` 优先。远端使用 HTTPS，本机回环地址可用 HTTP |
| `model` | 留空 | 按 `--model`、环境变量 `OPENAI_MODEL`、配置文件的顺序选取 |
| `reasoning_effort` | 留空 | 留空时不传该字段。支持推理强度的模型可用 `--reasoning-effort medium` 覆盖 |
| `concurrency` | 3 | 同时处理的词数，可用 `--concurrency 10` 覆盖 |
| `requests_per_minute` | 30 | 在同一进程中均匀间隔发起请求，含重试和修稿 |
| `timeout_seconds` | 180 | 单次网络操作超时秒数 |
| `network_retries` | 2 | 连接错误、超时、HTTP 408、429、5xx 的额外重试次数，指数退避，支持秒数形式的 Retry-After |
| `repair_retries` | 1 | JSON 或结构校验失败后，携带同词题面、上次回稿和错误提示重新交稿的次数 |

## 整批自动运行

整批或分步命令可加 `--codex` 全程使用已登录 ChatGPT 的 Codex CLI。该模式不读取 API 密钥，禁止 `--key-file`，忽略 OPENAI 环境变量。常规请求使用独立只读会话，查证时开启内置网页搜索。未登录或引用未匹配时保留待办，不切换到 API。批量分组使用 `scripts/oxford3000_batch/run.py --random3000 --batch-dir 目录 --finish`，主编纂和独立验收用子代理，查证用轻量独立会话，常规修订可用 `--direct`。

分组清单和编号保持不变。每次会话按组内最多义项数分配。最多 2、5、10、20 义和超过 20 义时，分别最多处理 30、20、12、6、3 词。题面合计超过 6 万字符时提前拆组，单词题面始终完整。共享池收到明确的额度耗尽信号后暂停新请求，按服务端提示或退避时间放行一项待办，成功后恢复。普通限流只缩减对应环节的并发。

查证先核两书，同词问题合并。每项最多开 3 页，单次查证默认限 12 次网页操作。分组命令加 `--max-uncached-tokens N` 设置本批新账本网页未缓存输入上限，续跑沿用。按回执停止新搜索，已派发的请求可能超额。用 `python3 scripts/usage_report.py 批次目录` 核对各环节，未上报用量单列。

加 `--json` 可查看分阶段、重试原因、组内最大义项数、逐词参与次数和高消耗会话。逐词 Token 仅计独占会话，多词共享用量只计入组。子代理用量按本次临时目录及父子线程关系只读核对本地 Codex 计数，单列调度与子代理。记录不可用时标记缺口。历史回执未记录的明细不追算。

以下为另行授权的 API 模式。

```sh
W=work/new-batch
LIST=tests/ordinary20.txt
uv run --script batch.py produce --work "$W" --words "$LIST" --resume --dry-run
uv run --script batch.py produce --work "$W" --words "$LIST" --resume --index work/phrase_index/phrases.sqlite
```

- `produce` 顺序运行 build、audit、edit、recheck、finalize 和结案。加 `--teaching` 会在审核前追加 explain 和 quiz。准备好的任务加 `--resume`，使用同版库、题面和模型。没有同版短语索引可省略 `--index`，此时跨条检索范围较窄。
- `finish` 接续整批定稿，先重放裁定、复核和定稿。词表必须与工作目录一致。该模式下 `--teaching` 仅影响新补编词。旧版提示词的历史批次请保留原版本作回放。
- 独立查证使用同一服务和模型的 [Responses 网页搜索](https://developers.openai.com/api/docs/guides/tools-web-search/)。服务需返回检索完成记录和 HTTPS 网页引用。会向服务发送词头和相关意见，检索结果供后续独立请求使用。估价只含已配置的 token 单价，不含搜索工具费。闭环阶段当次用量见 `release/closure.json` 的 `followupUsage`，常规阶段按各自工作目录的 runs 统计。
- 默认最多额外编入 100 个词头，可用 `--max-extra` 调整。重复目标合并，补编产生的新意见也须验收。校验失败和未通过的改稿按 `repair_retries` 限次修正。缺证据、未启动、超限、版本不符或复核失败均返回非零，详见[结案与待办](review-queue.md)。修复后重跑原命令，已验收内容按输入和证据指纹复用。
- 整批模式的 `--dry-run` 只显示计划。正式运行后从 `"$W/release"` 发布，先用 `uv run --script scripts/publish_dictionary.py --work "$W/release" --dry-run` 核对差异。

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
- 只在读完正文仍容易误解或误用时追加讲解，再标记展示优先级。`high` 默认展示，`medium` 在独立页面和嵌入片段中用原生 `details` 折叠，点击“查看讲解”展开。两级都保留在 JSON 中。低价值讲解直接省略。旧成品未标优先级的讲解继续默认展示。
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
- `retry` 读取同一目录 `failed/` 下的失败项，按编纂、讲解、反选、校对、裁定、复核、离线定稿的顺序重试，仅执行有失败记录的步骤。沿用记录中的库和索引路径，可用命令行覆盖。模型及限速取本次配置。成功后移除对应失败记录。HTTP 401、403、404 会停止提交新任务。若有未开始的词或运行中断，修复配置后用原词表加 `--resume`，确保覆盖尚无失败记录的词。
- 校对不修改底稿或成品。默认重新校对，`--resume` 对付费请求只复用题面指纹、版本、模型和推理强度相符且结构有效的报告。旧版报告不会自动转成新版。比较不同轮次时请分开工作目录，避免覆盖历史报告。

### 可选的独立反选

核心编纂完成后，可挑选相近义较多的词，在审核前独立运行 `uv run --script batch.py quiz --work "$W" borrow --resume`。只发送打乱顺序的候选中义和英文例句，不发送对应关系、来源或审核意见。单义词直接跳过。每个待处理词头另行计费，使用 `--dry-run` 可先检查题面。

`blind/<词头>/` 保存 questions.txt 和 answers.json。已有答案时，`--resume` 核对题面并重新评分，不覆盖答案。换模型比较时使用新目录。审核发现本词已有反选答案时重新核对题面，分歧进入审核材料供独立判断。题面过期请归档本词反选目录并重新出题。

### 独立审核 v5

分组时给 audit 传 `--scope "$D/words.txt"` 指定完整编纂范围，默认使用 `--words`，两者都缺时范围未知。加 `--index 路径/phrases.sqlite` 核查跨条短语。其他词条的成品覆盖只核对同一工作目录，分目录时仍需对照其他批次的实际产物。审核和手动 submit 要使用相同参数及同批成品。

审核模型读取本词成品、两书资料与本地核查线索。每个 R 和底稿中的每个朗文 L 都必须在 `decisions` 中恰好回答一次。是否有 `held.tsv` 不影响范围。恢复清单按制表符分隔，至少包含 headword 和 source 两列，只标记同批底稿下本词的 L 编号。重复行去重，无效编号在请求前报错。

每词在 `checks/` 生成以下文件。

- `.audit.txt` 保存完整首轮题面。
- `.review.json` 保存重合、朗文对照、增补、恢复提示及可用的跨条和反选线索。
- `.findings.json` 保存版本、模型、推理强度、题面与底稿标识、常规意见和逐项结论。审核不会自动改稿。

常规意见 `findings` 记录成品义序 n、问题性质 level、质量优先级 qualityPriority、字段 field、目标 target、证据编号 evidence、原文 original、理由 reason、建议 suggestion。n 从 1 开始，全词或缺义用 0。例句统一从 0 编号，例如 `examples[0].en`。原文须为目标成品字段的连续片段，确实遗漏时写“未收”。结构性问题使用 structure，只交人工处理。字段配对和精确格式见[审核协议](../flashdict-proofreader/scripts/audit_contract.py)。

| 任务 | 答复形式 |
| --- | --- |
| 保留重合 R | `["keep","none",null,"依据",""]` |
| 朗文已覆盖 | `["covered",成品义序]` |
| 其他成品已有对应义 | `["elsewhere","目标词头","依据"]` |
| 原书另有归属，当前成品缺常见含义或重要用法 | `["supplement",["目标词头"],"依据"]` |
| 纯引用、非必要的罕见用法或可选细节 | `["omit","依据"]` |
| 改写 R、增补 L 或待查 | [rewrite、add 或 verify，等级，质量优先级，依据，建议] |
| 扩充现义 L | [merge，等级，质量优先级，依据，建议，成品义序] |

已处理的专项不重复写为常规意见。检查程序可验证任务编号、字段、片段和义序，证据是否充分仍需独立判断。旧版审核材料请单独保留，不要在原工作目录混用不同轮次的审核与裁定。

## 检查结果和用量

- 在 `jobs/<词头>/` 查看题面和通过校验的 `source.json`。模型回包先保存在对应操作目录的 `pending.json`，最近被拒的回稿和原因保存在 `rejected.json`。收到回包前断开连接可能导致重复计费。
- 中断后仅复用题面、模型和推理强度均匹配的 `pending.json`。不匹配时程序会保留文件并停止处理该词。可恢复原配置后续跑。若旧文件缺少模型或推理强度，或需要换模型，请先将该文件移出任务目录归档，再重新请求。
- 在 `editorial/` 查看带来源的底稿，`dictionary/` 和 `preview/` 存放成品。文件名沿用原有编码规则。结构校验不能确认释义准确、例句自然或增补义独立，首次换模型建议先核对 20 个普通词。
- 每轮生成 `runs/<UTC 时间>/results.jsonl` 和 `summary.json`。逐词记录状态、失败原因、耗时、请求次数、修稿次数和用量。汇总成功率排除跳过项和未启动项。退出码 0 表示完成，1 表示有失败项，2 表示参数、配置或运行环境错误。
- 估价按服务返回的输入、缓存输入和输出 token 及当前模型每百万 token 的美元单价计算。可在配置的 `[pricing]` 下填写 `input` 和 `output`，未填 `cached_input` 时按普通输入计算。更换模型时同步更新价格。缺少单价或用量不完整时 `estimated_usd` 为 `null`，以服务账单为准。

### 责任编辑

按[共同质量标准](quality.md)独立裁定 [v2 至 v5 审核](../flashdict-editor/references/revision.md)。从同批工作目录读取完整 editorial/ 和 checks/，归档的 v2 需核对原稿快照。运行前确保挂载相同版本的来源库。模型每个有意见的词请求一次，校验修复及网络重试另计。

```sh
uv run --script batch.py edit --work "$W" --words "$LIST" --dry-run
uv run --script batch.py edit --work "$W" --words "$LIST" --resume \
  --key-file .codex-key --model gpt-6.2-sol --reasoning-effort high
```

先完成审核并检查失败记录。保留 jobs 下的原始方案以便复现，decisions 保存裁定，patches 保存绑定原值的补丁，reports 保存逐词待查风险，revised 保存候选。重新审核时使用新目录。审核、裁定均为独立调用，使用项目配置计费。

同版题面和输入下的已有计划可用 `uv run --script batch.py edit --work "$W" --words "$LIST" --replay` 离线重建，缺计划时报错。用安装了 jsonschema 的 Python 运行 `python3 scripts/quality_report.py "$W"`，检查整批审核与修订重放，生成 reports/metrics.json、issues.tsv 和 queue.tsv。工作目录仅放本批底稿，逐词同名文件保留。词均用量含清单内跳过词，补丁均耗按实际应用数计算。人工语义复核仍需另做。

### 修订后独立复核

`edit` 只发布候选，不自动调用复核模型。另行执行以下命令，每个有重要修改的词单独计费，其他词跳过。模型只看两版成品、两书材料及变更位置，不接收原审核意见、裁定结论或优先级。

```sh
uv run --script batch.py recheck --work "$W" --words "$LIST" --dry-run
uv run --script batch.py recheck --work "$W" --words "$LIST" --resume
```

复核范围包括已应用的释义、例句、增补义、讲解内容修改或删除，以及责任编辑判为 P0、P1 的用法修改。单纯调节讲解显示等级不触发。程序重放本次方案并检查候选，按来源匹配插入新义前后的编号。每个待核补丁都须返回 better、same、worse 或 verify 及理由。结果保存到 `checks/<词头>.recheck.json`，不改动两版正文。运行质量统计时，尚未复核及未确认改善的项目进入 `reports/queue.tsv`。更换输入后旧结果不能混入新统计。

### 离线定稿

`uv run --script batch.py finalize --work "$W" --words "$LIST"` 不需要密钥。按原义序重放同一裁定或共享补丁连接的整个组。组内每项应复核的修改都为 better 才采用，same、worse、verify 或缺复核结果均保留原稿。按上述复核范围豁免的修改随组处理。过期的复核结果会报错。复核结果更新后重跑定稿。

`final/` 独立保存底稿、成品、预览和逐词取舍报告。重新运行质量统计可验证定稿，查看补编、阻塞、待复核及新增重合。`rates` 同时给出分子和分母。采纳率含 partial，落地率按采纳意见和全部补丁分别统计，改善率按已复核补丁统计，最终采用率仅按已定稿词的已应用补丁统计。分母为零时比例为空。

### 恢复固定表达回稿

build 仅移除与原题一致的冗余标题。无法自动归属的主词末尾固定表达按词保存原回稿、L 编号、位置、原因及暂存内容，详见 `jobs/<词头>/build/normalization.json`。原义和其余增补照常校验。审核直接读取逐词暂存编号，无需并发写入共享清单。


若编纂修复重试仍因模型重复提交短语标题或把程序无法归属的固定表达放在主词末尾而失败，可以运行 `uv run --script scripts/recover_held.py --work "$W" skirt extreme` 做本地检查。加 `--apply` 将同名标题移除、无法自动归属的新增固定表达原样存入 recovery，并登记 held.tsv，其他内容通过原有校验后再发布。只接收带相同题面指纹的失败回稿，不动原义序。请在独立审核时保留 held.tsv。
