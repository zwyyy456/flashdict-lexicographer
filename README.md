# FlashDict Lexicographer

供 Codex 使用的英汉学习词典编纂 Skill。每个词头独立编写，脚本合并核定的读音和词形，校验义项与例句，生成词条 JSON、独立 HTML 和 FlashDict 可嵌入片段。脚本本身不调用模型。

## 本机使用

仓库根目录就是 Skill 目录。在新机器上，确认目标路径空闲后，从仓库根目录建立链接。

```sh
mkdir -p "$HOME/.codex/skills"
ln -s "$PWD" "$HOME/.codex/skills/flashdict-lexicographer"
```

在 Codex 中用 `$flashdict-lexicographer` 调用。编纂数据放在单独的工作目录，避免把草稿、盲测答案和生成页面混入源码。

## 试跑一个词

在仓库根目录使用 uv。脚本声明了 Python 3.9+ 和 jsonschema 4.18–4.x 依赖。首次运行可能需要下载依赖，词典查询使用本地资源。

```sh
W="$(mktemp -d)"
uv run --script scripts/word.py --work "$W" prepare record
cat "$W/jobs/record/author.txt"
```

默认沿用实验 C。`prepare` 从本地 lookup.zip 检索包含完整词头的多词表达，按相关性排序后在题面末尾追加至多 40 个候选，供编者查漏。试用实验 D 时执行 `prepare record --compact-phrases`，对动词短语密集的词头按释义中的共现情况调整顺序，最多保留 20 个候选。

把这份题面交给独立的编写会话，将返回的精简 JSON 保存为 `$W/jobs/record/source.json`。在同一终端继续运行。

```sh
uv run --script scripts/word.py --work "$W" build record
uv run --script scripts/word.py --work "$W" audit record
uv run --script scripts/word.py --work "$W" quiz record
```

查看 `$W/entries/record.json` 和 `$W/preview/record.html`。后两条命令只生成审校题面和反向选义题面。独立作答、评分和补丁修订详见 [Skill 流程](SKILL.md)。

## 测试

```sh
uv run --with 'jsonschema>=4.18,<5' --with 'lxml>=6,<7' python -m unittest discover -s tests
```

上述命令同时执行单元测试和 [50 词离线回归](tests/regression50/README.md)。可直接打开 [Terra 初稿与审校报告](tests/regression50/terra/index.html) 和 [Gemini 修订对照报告](tests/regression50/gemini/index.html)。回归使用历史数据，无需调用模型。

## 参考

- [事实准备与新词核验](references/facts.md)
- [编纂规则及补丁格式](references/style.md)
- [成品 JSON Schema](assets/entry.schema.json)
- [离线资源来源与许可说明](assets/NOTICE.txt)
- [独立提取朗文六与牛津十的原始层级、例句和引用](references/structure.md)

## 编纂质量评测

[40 词调试集与 10 词独立验收集](tests/evaluation50/README.md) 用于比较不同编纂流程。查看 [Terra Medium 基线 A](tests/evaluation50/baseline-A/README.md)、[编写题面实验 B](tests/evaluation50/experiment-B/README.md)、[短语检索实验 C](tests/evaluation50/experiment-C/README.md) 和 [候选排序与数量实验 D](tests/evaluation50/experiment-D/README.md)。四轮都只使用调试集，均可离线回放。
