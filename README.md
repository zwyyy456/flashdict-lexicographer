# FlashDict Lexicographer

英汉学习词典编纂工具。可用 Python 调用模型 API 批量编纂，也可用 Codex Skill 逐词编写和调试。两种方式共用 v4 精简模式 B，程序整理牛津十和朗文六的结构化材料，回填并校验正文，生成词条 JSON、独立 HTML 和 FlashDict 可嵌入片段。

## 将定稿 JSON 导出为 HTML

从 `dictionary/` 读取 v4 词条，逐条校验并渲染，无需词典源库或模型。依赖就绪后可离线运行。

```sh
uv run --script scripts/export_html.py --fragments
# 仅导出指定词头到 work/html-sample/
uv run --script scripts/export_html.py apple arrive bank "bank on" --fragments
```

- 浏览器直接打开 `work/html/index.html`，按 `/` 搜索词头、变体或词形。整页放在 `entries/`，可通过目录跳转，点击带虚线的词形展开音标。复制网页时保留目录结构和根目录的 CSS、JS。
- `--fragments` 额外生成 `fragments/`。FlashDict 加载 [entry.css](assets/entry.css) 和词条片段，用 [提取规则](assets/flashdict_simple_extract_spec.js) 取义。片段保留 `entry://` 链接，不依赖网页脚本。网页外框由 [reader.html](assets/reader.html) 和 [reader.css](assets/reader.css) 控制。
- 可用 `--source` 和 `--output` 指定目录。导出只覆盖同名产物，缩减词表时请使用新的输出目录。词条文件名沿用 JSON 的编码，网页中的链接会再次转义字面百分号。

## 打包 MDX + MDD v2

[打包脚本](scripts/export_mdx.py) 直接读取 `dictionary/`，无需先导出网页。用 `MDICT_ANALYSIS` 指定 MdictKit 中包含 `readmdict.py` 的目录，供脚本回读校验。

```sh
MDICT_ANALYSIS=/path/to/MdictKit/mdict-analysis uv run --script scripts/export_mdx.py
```

产物保存在 `work/mdx-v2/`。将 `FlashDict.zip` 解压到单独的目录，再用闪卡词典导入该目录。请将词条和目录所在的 `FlashDict.mdx` 与提供样式和脚本的 `FlashDict.mdd` 放在一起。`verification.json` 记录词条数、链接数和文件校验值。生成物不提交到 Git。

## 整批自动编纂

准备[结构库](references/structure.md)，用 ChatGPT 账户登录 Codex CLI。下例全程使用 Codex 额度和内置网页搜索，无需 API 密钥。每批指定独立工作目录和完整词表。

```sh
uv run --script batch.py produce --codex --work work/new-batch --words tests/ordinary20.txt --resume --index work/phrase_index/phrases.sqlite
```

程序依次编纂、校对、裁定、复核、定稿，再查证疑点、修订和补编。已有同版本整批定稿时把 `produce` 换成 `finish`。仅查看计划加 `--dry-run`，需要讲解和反选加 `--teaching`。详见[运行说明](references/api.md#整批自动运行)。

结案以 `release/closure.json` 中的 `closed` 为准。交付 `release/final/`，原始定稿和过程记录留在工作目录。失败后用原命令续跑，未结案不能发布。普通批次不自动写入正式词典或提交 Git。

## API 分步编纂

先准备[两份结构库](references/structure.md)。在仓库根目录运行以下命令可离线生成 20 个普通词的题面，无需密钥。批处理使用 Python 3.11+，支持 macOS 和 Linux。

```sh
uv run --script batch.py build --words tests/ordinary20.txt --dry-run
```

确认 [config.toml](config.toml) 中的服务地址，设置环境变量 `OPENAI_API_KEY` 和 `OPENAI_MODEL`。下面的命令将按词发送题面，可能产生费用。先试一个词，再续跑其余词，按需独立校对。

```sh
uv run --script batch.py build skewer --resume
uv run --script batch.py build --words tests/ordinary20.txt --resume
# 可选，只为指定词头追加教师讲解
uv run --script batch.py explain skewer --resume
# 可选，多义词在审核前独立反选例句
uv run --script batch.py quiz skewer --resume
uv run --script batch.py audit skewer
# 以下两步各自独立，按需运行
uv run --script batch.py edit skewer --resume
uv run --script batch.py recheck skewer --resume
# 按复核结果在本地定稿
uv run --script batch.py finalize skewer
uv run --script batch.py retry
```

`build` 直接生成完整词条。`explain` 另行调用模型，阅读成品后按需追加英文讲解。高优先级默认展示，中优先级点击“查看讲解”展开。默认产物在 `work/batch/`，可打开 `preview/skewer.html` 查看词条。审核只交意见，责任编辑写入 `revised/` 副本，独立复核只报告差异。定稿程序按关联补丁整组选择，输出到 `final/`。各阶段不自动触发下一阶段。在 [API 使用说明](references/api.md) 中查看分阶段运行、限速、重试和成本统计。

## 用本机 Codex CLI 续跑 Oxford 3000

本批共 2,981 个词头。第 001 组单独试跑并保留，[续跑脚本](scripts/oxford3000_batch/run.py) 只处理第 002–100 组。每组每阶段共用一次 CLI 会话，最多三组并行。编纂、讲解、反选、审核、修订和复核分别使用脚本中指定的模型和思考强度，定稿在本地完成。

已有 `work/oxford3000/balanced/` 时沿用现有分组。首次准备时需要两份结构库和短语索引，以下步骤只在新目录执行一次。

```sh
D=work/oxford3000
python3 scripts/oxford3000.py --output "$D"
uv run --script batch.py build --words "$D/words.txt" --work "$D/run" --index work/phrase_index/phrases.sqlite --dry-run
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/oxford3000_batch/regroup.py
```

在 macOS 上确认 `/opt/homebrew/bin/codex` 已登录、同一批次没有其他进程运行后，执行下列命令会消耗 Codex 额度。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/oxford3000_batch/run.py
```

进度见 `work/oxford3000/production/progress.md`，定稿见同目录下的 `final/dictionary/`。续跑依赖原有分组、逐词文件和 `runs/` 日志。首次未收到回稿时立即重试，部分回稿时只补未交词，遇到限流则等待。

## Oxford 3000 以外的随机 3,000 词

在仓库根目录准备好两份结构库和短语索引。以下命令仅在首次创建 `work/random3000/` 时运行。默认生成随机种子，也可以传入 `--seed 整数`。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/random3000.py
```

候选词为两库共同收录的纯小写英文字母词头，排除 Oxford 3000（忽略大小写）和根目录 `dictionary/` 已有词头。按随机顺序检查底稿、朗文资料和可编写义项，补足后再打乱。默认分 100 组，每组 30 词。末批给 `scripts/random3000.py` 加 `--remaining`，收齐剩余合格词头，最多 3,000 个，最后一组可少于 30 词。保留 `seed.txt`、`selection.json`、`words.txt` 和 `groups/`。复现抽样需要相同的输入库、已有正式词表和校验规则。续跑直接使用已保存的清单。

如果之前的批次还未发布，抽样时对每个旧目录加一次 `--exclude-batch`。程序会排除该批主词表和当时已知的补编目标，并在新目录的 `exclusions.json` 保存排除清单。后续新增的补编目标仍可能跨批重复，发布前需核对冲突。

确认本机 `/opt/homebrew/bin/codex` 已用 ChatGPT 账户登录。以下命令使用 Codex 额度，按既有词表续跑，默认最多同时处理 20 组。新批次须将 `--batch-dir` 改成抽样时使用的目录。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/oxford3000_batch/run.py --random3000 --batch-dir work/random3000 --finish
```

多批重叠运行时，用 `--share-slots-with` 指向同一个旧批次，共享并发池。普通调用优先处理建池批次的队列，独立复查按等待顺序跨批分配。各批次独立保存词条、日志和验收记录。`acceptance.md` 中 Codex 占用为全池合计。续跑时沿用相同参数，保留建池批次的 `production/.cli_slots/` 目录。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/random3000.py --output work/random3000-03 --exclude-batch work/random3000 --exclude-batch work/random3000-02
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/oxford3000_batch/run.py --random3000 --batch-dir work/random3000-03 --share-slots-with work/random3000-02 --finish
```

| 流程 | 默认并发上限 | 进度 | 队列与限流状态（相对批次目录） |
| --- | --- | --- | --- |
| 主编纂 | 基础 6 组，空闲时最多 20 组 | `progress.md` | `production/queues.json`、`production/elastic.json` |
| 查证、修订、独立验收和补编 | `--rolling 10` | `followup.md` | `production/rolling/progress.json` |
| 提前重试 | `--retry-parallel 4` | `retry.md` | `production/rolling/retry/progress.json` |
| 分组验收 | 独立复查全池保底 2 路，可扩至 20 路 | `acceptance.md` | `production/rolling/acceptance/progress.json` |

主编纂的编纂、讲解、反选、审核、修订、复核、定稿各有独立队列。每组最多 30 词，逐词放行。远程环节分别派发新的子代理，失败只补未交或未通过的词。各环节共享主编纂总额度，可用 `--stage-limit audit=3 --stage-limit recheck=2` 等参数降低单环节上限。定稿在本地执行，默认一次一组。

定稿组立即进入后处理。先据两书核对，潜在缺义、补编覆盖和明确升级的疑点才开网页。加 `--direct` 可让常规修订直用 Codex，验收仍交独立子代理。补编每组最多 4 词，原词组排队时优先保留一个补编组，空闲时并行处理多组。整批收尾也按剩余词数和并发上限拆分补编。提前重试按原因分组，每组最多 4 词，每词一次。

分组命令可设 `--rolling 20` 让后处理使用空余名额，`--max-extra` 同时约束提前补编和整批结案。网页预算和用量见[运行说明](references/api.md#整批自动运行)。

随机批次共享池最多同时运行 20 个 Codex CLI 调用。主编纂默认从 6 组起步，按空位增派。后处理、重试或验收排队时，主编纂暂停借用，已有会话正常交稿后让出名额。可用 `--parallel 6 --max-parallel 12` 调整范围，单独指定 `--parallel` 保持固定上限。没有可派发任务或正在限流时，并发可以低于 20。

有疑难词等待独立复查时，全池优先补足 2 路，满载时等在途调用结束后让位。只有 1 个复查请求时，其他环节可用 19 路，没有复查请求时可用全部 20 路。超出保底的复查请求可借用闲置名额。已派发词数含等待名额的任务，实际占用看共享池的 `final`。

主编纂按词记录进度。同组通过的词先进入下一环节，失败词带上本词上次的校验错误单独重试。连续三次失败时保留记录，不阻塞同组其他词定稿。

整批验收按完成顺序记录结果，已通过的词只在本地复验。滚动批次未通过的词按每组最多 3 词补查、修订和独立验收，再逐词复核。仍有证据、结构或验收争议时，追加一次针对性裁定。核对原稿重合片段、标签归属和原书同形词编号，缺失的网页证据单独补查。结果见 `production/rolling/recovery/results/`。证据不足、校验失败或补编未覆盖目标义项时保留待处理状态。

提前验收结果暂存在 `production/rolling/acceptance/`。整批验收等待所有提前任务结束，可使用全部 20 个名额。它会重放校验，按全批编号核对证据、补编归属和依赖版本。只有整批清单和所有事项均通过，`production/release/closure.json` 才会标为 `closed`。

各流程按环节独立排队。临时限流时，受影响环节的并发减半，最低 1，优先遵守服务端等待时间。冷却后每连续成功 3 次恢复 1 个位置，直至上限。实际并发还取决于可用任务和账户额度。中断后用同一条命令续跑，已有结案记录时直接复查整批。

省略 `--finish` 只运行至定稿。`--rolling 0` 关闭提前处理，`--retry-parallel 0` 只关闭提前重试。需要自动发布时加 `--publish-and-commit`，仅在整批结案后按组在本地 main 提交新增 JSON，补编另组，不推送。冲突时停止发布并保留已有文件。

## 发布正式词典

Git 追踪根目录 `dictionary/` 下按词头编码的 v4 JSON。每词一份，跨批次共用。FlashDict 构建时直接读取这里的文件。底稿、预览、报告和临时产物保留在 `work/`。词典发布可用 `dictionary-v1.0.0` 这样的 Git 标签标记。

以下命令预览指定组的新增文件和修订差异。去掉 `--dry-run` 才写入，手动发布不执行 Git 提交。若指定工作目录已有全部定稿，可省略 `--words` 来发布该目录中的全部定稿。

```sh
uv run --script scripts/publish_dictionary.py --work work/random3000/production/release --words work/random3000/groups/001.txt --dry-run
```

发布前校验 `final/` 中的成品、底稿、词头和定稿报告。已有同名词内容不一致时整批停止，确认差异后可显式使用 `--replace` 修订。发布不会删除其他词条。

## 本机使用

仓库根目录是编纂 Skill，子目录是可单独调用的校对 Skill。另有[责任编辑 Skill](flashdict-editor/SKILL.md)。三个 Skill 共用[质量标准](references/quality.md)、底稿和发布程序。在新机器上，确认目标路径空闲后，从仓库根目录建立链接。

```sh
mkdir -p "$HOME/.codex/skills"
ln -s "$PWD" "$HOME/.codex/skills/flashdict-lexicographer"
ln -s "$PWD/flashdict-editor" "$HOME/.codex/skills/flashdict-editor"
ln -s "$PWD/flashdict-proofreader" "$HOME/.codex/skills/flashdict-proofreader"
```

在 Codex 中用 `$flashdict-lexicographer` 调用。编纂数据放在单独的工作目录，避免把草稿和生成页面混入源码。

## 试跑一个词

先按[结构库说明](references/structure.md)准备两份本地 SQLite。以下命令从仓库根目录运行，脚本依赖 Python 3.9+ 和 jsonschema 4.18–4.x。

```sh
W="$(mktemp -d)"
uv run --script scripts/word_v4.py --work "$W" prepare skewer
cat "$W/jobs/skewer/author.txt"
```

只将这份纯文本题面交给独立编写会话，把精简 JSON 回稿保存为 `$W/jobs/skewer/source.json`。在同一终端继续运行。

```sh
uv run --script scripts/word_v4.py --work "$W" build skewer
```

至此编纂完成，查看 `$W/dictionary/skewer.json` 和 `$W/preview/skewer.html`。批量运行见[编纂 Skill](SKILL.md)。

## 只对选中的复杂词加校

例如一批词均已生成成品，只有 `go` 需要再核查短语。向 [校对 Skill](flashdict-proofreader/SKILL.md) 提供原工作目录和 `go` 即可。程序只读指定词的底稿并生成校对资料。审核逐项核对全部朗文义与重合，无需准备暂存清单。手工审核后将回稿保存为 `checks/go.reply.json`，再以相同参数执行 `submit go` 收稿。需要修订时使用[责任编辑](references/api.md#责任编辑)在副本中生成候选。

```sh
uv run --script flashdict-proofreader/scripts/proofread.py --work "$W" audit go
```

校对由 `$flashdict-proofreader` 按需执行，普通词无需调用。有同批结构库构建的[跨词条短语索引](references/structure.md#跨词条短语索引)时，可在 `prepare` 或 `audit` 前加 `--index work/phrase_index/phrases.sqlite`。

## 测试

```sh
uv run --python '>=3.11' --with 'jsonschema>=4.18,<5' --with 'lxml>=6,<7' python -m unittest discover -s tests
```

测试覆盖结构提取、短语索引、底稿与成品校验、回稿合并、校对、词表检查及 API 批处理。使用小型本地样例与模拟响应，无需安装原词典或调用模型。

## 参考

- [v4 编纂底稿与精简回稿](references/editorial.md) · [成品 Schema](assets/entry.v4.schema.json)
- [复杂词校对方法](flashdict-proofreader/references/review.md)
- [定稿后的审核队列、独立查证和补编](references/review-queue.md)
- [独立提取朗文六与牛津十的原始层级、例句和引用](references/structure.md)

## 编纂调试与结构回归

按 [Skill 的选集约定](SKILL.md)，调试题面、释义和例句时用 [20 个普通词](tests/ordinary20.txt)。从仓库根目录运行以下命令，每轮使用新工作目录。

```sh
W="$(mktemp -d "$PWD/work/ordinary20.XXXXXX")"
xargs uv run --script scripts/word_v4.py --work "$W" prepare < tests/ordinary20.txt
# 每词独立编写，将回稿保存到对应的 jobs/<词头>/source.json 后继续
xargs uv run --script scripts/word_v4.py --work "$W" build < tests/ordinary20.txt
```

看首稿时分别记录构建失败、双语释义偏差、例句选义问题和朗文增补是否独立。结构回归只使用 [40 词分层清单](tests/evaluation50/dev.tsv)的词头列。另有 10 个词留作[独立验收](tests/evaluation50/README.md)。

```sh
W="$(mktemp -d "$PWD/work/structure40.XXXXXX")"
tail -n +2 tests/evaluation50/dev.tsv | cut -f2 | xargs uv run --script scripts/word_v4.py --work "$W" prepare
```

旧版工具及历史实验可从 Git 提交 `edd3757` 查阅。
