# FlashDict Lexicographer

英汉学习词典编纂工具。可用 Python 调用模型 API 批量编纂，也可用 Codex Skill 逐词编写和调试。两种方式共用 v4 精简模式 B，程序整理牛津十和朗文六的结构化材料，回填并校验正文，生成词条 JSON、独立 HTML 和 FlashDict 可嵌入片段。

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

候选词为两库共同收录的纯小写英文字母词头，排除 Oxford 3000（忽略大小写）和根目录 `dictionary/` 已有词头。按随机顺序检查底稿、朗文资料和可编写义项，补足后再打乱，固定为 100 组，每组 30 词。保留 `seed.txt`、`selection.json`、`words.txt` 和 `groups/`。复现抽样需要相同的输入库、已有正式词表和校验规则。续跑直接使用已保存的清单。

确认本机 `/opt/homebrew/bin/codex` 已登录。下面的命令使用 Codex 额度，最多三组并行。每组依次编纂、讲解、反选、审核、修订、复核。有模型任务时，各阶段由独立 CLI 会话调度新子代理。按规则无需处理的词由本地程序跳过。失败只补未完成的词，整组通过再进入下一阶段，定稿在本地完成。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/oxford3000_batch/run.py --random3000 --finish --publish-and-commit
```

进度见 `work/random3000/progress.md`。中断后用同一条命令续跑。`--finish` 在分组定稿后继续使用独立 Codex 会话查证、修订、补编和验收。查证仅接受有网页访问记录的来源。后续批次用 `random3000.py --output 目录` 另存，并向分组脚本传入同一 `--batch-dir 目录`。仅需定稿时省略两个选项。`--publish-and-commit` 仅在整批结案后按组发布，补编词另组，在本地 main 提交新增 JSON，不推送。冲突会停止发布并保留已有文件。

加 `--rolling 4` 可在主流程之外并行处理最多 4 组。每组定稿后开始查证，由不同子代理修订和验收。最多一组同时补编原词表外的词头。进度见批次目录下的 `followup.md`。整批验收会重新核对跨组归属、补编覆盖和版本，只复用材料与任务仍一致的结果。

已带 `--finish` 运行的随机批次也能中途接入。另开一个终端运行以下命令，把目录改成当前批次。每批只启动一个后处理进程。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/rolling.py --batch-dir work/random3000 --parallel 4
```

首轮后处理启动后，可另开终端运行以下命令。重试程序持续接收已交稿组的失败词头，按原因分组，每组最多 4 词，每词提前重试一次。查证只采纳能核对访问记录的网页，上一轮意见只提供给查证和修订。重试进度见批次目录下的 `retry.md`，首轮统计保留在 `followup.md`。整批验收会等待重试结束，并重新核对未解决项。

```sh
uv run --with 'jsonschema>=4.18,<5' --python '>=3.11' python scripts/retry_rolling.py --batch-dir work/random3000 --parallel 3
```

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
