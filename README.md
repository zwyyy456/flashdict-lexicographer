# FlashDict Lexicographer

英汉学习词典编纂工具。可用 Python 调用模型 API 批量编纂，也可用 Codex Skill 逐词编写和调试。两种方式共用 v4 精简模式 B，程序整理牛津十和朗文六的结构化材料，回填并校验正文，生成词条 JSON、独立 HTML 和 FlashDict 可嵌入片段。

## API 批量编纂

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
