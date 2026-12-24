# FlashDict Lexicographer

供 Codex 使用的英汉学习词典编纂 Skill。每个词头独立编写，默认使用 v4 精简模式 B，程序整理牛津十和朗文六的结构化材料，回填并校验原创正文，生成词条 JSON、独立 HTML 和 FlashDict 可嵌入片段。脚本本身不调用模型。

## 本机使用

仓库根目录是编纂 Skill，子目录是可单独调用的校对 Skill。两者共用底稿和发布程序。在新机器上，确认目标路径空闲后，从仓库根目录建立链接。

```sh
mkdir -p "$HOME/.codex/skills"
ln -s "$PWD" "$HOME/.codex/skills/flashdict-lexicographer"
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

例如一批词均已生成成品，只有 `go` 需要再核查短语。向 [校对 Skill](flashdict-proofreader/SKILL.md) 提供原工作目录和 `go` 即可。程序只读指定词的底稿并生成校对资料。需要修订时改对应底稿，用 `publish` 单独重建该词。

```sh
uv run --script flashdict-proofreader/scripts/proofread.py --work "$W" audit go
```

校对由 `$flashdict-proofreader` 按需执行，普通词无需调用。旧版 v3.1 工具和历史回放独立保留在仓库，不加入两个 Skill 的日常流程。

## 测试

```sh
uv run --with 'jsonschema>=4.18,<5' --with 'lxml>=6,<7' python -m unittest discover -s tests
```

上述命令同时执行单元测试和 [50 词离线回归](tests/regression50/README.md)。可直接打开 [Terra 初稿与审校报告](tests/regression50/terra/index.html) 和 [Gemini 修订对照报告](tests/regression50/gemini/index.html)。回归使用历史数据，无需调用模型。

## 参考

- [v4 编纂底稿与精简回稿](references/editorial.md) · [成品 Schema](assets/entry.v4.schema.json)
- [v3.1 事实准备与核验](references/facts.md)
- [v3.1 编纂规则及补丁格式](references/style.md)
- [v3.1 成品 JSON Schema](assets/entry.schema.json)
- [离线资源来源与许可说明](assets/NOTICE.txt)
- [独立提取朗文六与牛津十的原始层级、例句和引用](references/structure.md)

## 编纂调试与结构回归

按 [Skill 的选集约定](SKILL.md)，调试题面、释义和例句时用 [20 个普通词](tests/ordinary20.txt)。从仓库根目录运行以下命令，每轮使用新工作目录。

```sh
W="$(mktemp -d "$PWD/work/ordinary20.XXXXXX")"
xargs uv run --script scripts/word_v4.py --work "$W" prepare < tests/ordinary20.txt
# 每词独立编写，将回稿保存到对应的 jobs/<词头>/source.json 后继续
xargs uv run --script scripts/word_v4.py --work "$W" build < tests/ordinary20.txt
```

看首稿时分别记录构建失败、双语释义偏差、例句选义问题和朗文增补是否独立。只测结构时用原 40 词的词头列，保留原分层和历史评测数据。

```sh
W="$(mktemp -d "$PWD/work/structure40.XXXXXX")"
tail -n +2 tests/evaluation50/dev.tsv | cut -f2 | xargs uv run --script scripts/word_v4.py --work "$W" prepare
```

## 历史编纂评测

[40 词调试集与 10 词独立验收集](tests/evaluation50/README.md) 用于比较不同编纂流程。查看 [Terra Medium 基线 A](tests/evaluation50/baseline-A/README.md)、[编写题面实验 B](tests/evaluation50/experiment-B/README.md)、[短语检索实验 C](tests/evaluation50/experiment-C/README.md) 和 [候选排序与数量实验 D](tests/evaluation50/experiment-D/README.md)。四轮都只使用调试集，均可离线回放。
