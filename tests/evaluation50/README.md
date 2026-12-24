# FlashDict 编纂评测 v1

这里的“调试集”指 v1 历史实验使用的 40 词。v4 沿用其词头做结构回归，日常编纂调试见[当前选集和运行方法](../../README.md#编纂调试与结构回归)。

[调试集](dev.tsv) 每层 8 词，共 40 词。[独立验收集](holdout.tsv) 每层 2 词，共 10 词。两者与 [50 词历史回放](../regression50/README.md) 互斥。basic、poly、large、function、edge 分别考查基础用法、多义边界、大词短语、功能词和特殊词元。分组按预先选词，不能根据首轮产量调组。

## 先冻结，再编写

清单是模型拟定的教学目标，尚未经过人工裁定。每行用制表符分列，竖线分隔计分点，点内的近义表述或替代表达按一个目标算。它不要求与词典一一对应地拆义。只把词头交给事实准备环节，编者、盲测者、审校者分别只收 Skill 原生的单词题面。不要将清单复制到 hints 或模型工作目录。先完成独立作答，再由协调者持清单核对成品。

基线 A 以 df0396ddd8b484103e008af2f085969a4087c149 的原题面、脚本和资产生成，只跑 dev。使用 GPT-6.1 Terra Medium，各环节独立会话。初稿只修阻塞编译的局部错误，保留初次返回和错误，不按语义意见返修。正式对照每轮只改变一个因素，保持事实、模型、审校口径和样本一致。若变更判义候选，旧成品也按新规则重新答题，不沿用旧分数。验收集只在候选版本冻结后启用。用验收结果继续调参则换留出样本。

## 计分细则

- 核心义覆盖率。每项需由可定位的释义或明确的词形指引支持，且语义正确。允许一个义项覆盖多个目标。单纯例句提及不算。另记首次展开可见的覆盖，避免把错分层当漏义。
- 短语与搭配覆盖率。短语、句型、搭配、明确的用法说明均可给分，须体现目标含义或结构。接受屈折、代词替换和英美变体。仅有字符串命中、例句偶然共现或同名异义不得分。
- 语法要点。按词逐条核对 facts、grammar、例句和说明。全部要点有依据且一致为通过，有明确错误为冲突，其他为证据不足。少用不等于不可被动。词形/读音来自事实表的贡献单列说明，避免误归因于编者。
- 每个覆盖点留存义项或短语 ID，缺失与存疑分别记号。主结果按全体目标汇总，只计明确命中，另列各层与逐词结果。未产出单列并保留在计划分母，不能以缺数据表示零错误。
- 语义与教学价值。按 meaning、grammar、usage、missing、overlap、tier 统计独立审校疑点。复核时检查中英范围与否定、搭配自然度、语法与例句、自足可制卡、核心义可见性、过拆和易错提示。每个问题给出 ID、理由及严重程度。误导学习者为实质问题，表达改良为轻微，可接受替代为误报，证据不足留待核。相同根因同一位置去重。仅在完整复核后报告每百义实质问题数（漏义另按清单统计）。疑点数不能当错误数。
- 判义按主词义、短语分别累计正确题数与总题数，另列单候选题和分歧。单候选不作为分义能力证据。相邻义项互选且有 overlap 时优先复核，禁止自动合并。
- 效率按计划词数报告首编通过数、最终通过数、返工次数、各阶段实际输入、缓存、输出和耗时。累计请求耗时与并行经过时间分开。没有独立计量不推算价格。基线只描述现状，不用一个总分掩盖质量差异。

## 事实口径

采用英美宽式代表读音，按学习用途选词元，省略专名、缩写和生僻同形词。不将 putt 的词形归入 put。left 的方位义独立编写，leave 的屈折身份可用提示。生成候选后结合仓库 [离线来源](../../assets/NOTICE.txt)、规则和下列读音核对，尤其区分 [refuse 的名动读音](https://dictionary.cambridge.org/pronunciation/english/refuse)、[do](https://dictionary.cambridge.org/pronunciation/english/do)、[have](https://dictionary.cambridge.org/pronunciation/english/have)、[has](https://dictionary.cambridge.org/pronunciation/english/has) 与 [had](https://dictionary.cambridge.org/pronunciation/english/had) 的强弱读。事实表是本轮固定输入，后续修订须单独注明。

## 离线复验 A、B、C 与 D

[基线报告](baseline-A/README.md) · [逐词清单判定](baseline-A/ratings.tsv) · [逐词统计](baseline-A/summary.json) · [原始会话返回、事实与用量](baseline-A/run.json)

[实验 B 与 A 对比](experiment-B/README.md) · [B 逐词清单判定](experiment-B/ratings.tsv) · [B 统计](experiment-B/summary.json) · [B 原始记录](experiment-B/run.json)

[实验 C 三轮对比](experiment-C/README.md) · [C 逐词判定](experiment-C/ratings.tsv) · [检索候选](experiment-C/candidates.json) · [C 统计](experiment-C/summary.json) · [C 原始记录](experiment-C/run.json)

[实验 D 四轮对比](experiment-D/README.md) · [D 逐词判定](experiment-D/ratings.tsv) · [缩短后的候选](experiment-D/candidates.json) · [D 统计](experiment-D/summary.json) · [D 原始记录](experiment-D/run.json)

在仓库根目录执行下列命令，回放请使用尚不存在的输出目录。

```sh
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/replay.py work/replay-A
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/replay.py --archive experiment-B work/replay-B
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/replay.py --archive experiment-C work/replay-C
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/compare.py
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/replay.py --archive experiment-D work/replay-D
uv run --with 'jsonschema>=4.18,<5' python -B tests/evaluation50/compare.py --latest experiment-D
```

回放重建词条与 HTML，逐词比对编写、审校、盲测题面及成品摘要，重放答案并检查逐题分歧。仅重算已留存的判断，不会调用模型或重新评审。回放时使用各轮冻结的 writer.txt，仍用项目脚本和资产生成其余部分。编写、审校或判义题面的完整哈希与归档不符时会中止。A、B 回放关闭短语候选，C 使用原候选排序，D 使用精简排序，两轮均根据 lookup.zip 重新生成候选，并比对完整题面。compare.py 汇总三轮用量和义项改动，按候选是否包含目标形式分别统计 B 到 C 的得失。hint_01 表示收到候选且由未命中变为命中，other_10 表示未收到候选且由命中变为未命中。使用 --latest experiment-D 时比较 C 到 D，cohorts 还会按实际候选变化分组，分别汇总题面有变化及题面相同的词。cutoffs 对有变化的词比较不同排序和截断位置的候选命中数，不涉及重新编写。开发新版本时请另开实验目录。

ratings.tsv 的 core 和 phrases 依清单原顺序列证据，数字 12 指 s12，l1 指词元提示，- 表示缺失，? 表示存疑。语法 pass / conflict / unknown 分别为通过、冲突、证据不足，按清单核对，不表示整个词条语法无误。例句有所体现但缺乏释义或专门用法支持时不计覆盖。表中同一个 ID 可同时支持两个不同目标。首屏覆盖取成品中证据义项的 tier；词元提示在首屏展示。结果由协调模型核对，未经人工复核。

run.json 中 source 是可编译的精简稿。首次失败时 initial 留存原始稿，first_error 是首次编译错误，repairs 为按次记录的协调者局部修订。调用记录中的 input_tokens 已含 cached_input_tokens。output_tokens 与其中的 reasoning_output_tokens 同样不重复相加。每个阶段的耗时包含本地 CLI 启动。现场原始文件在独立工作目录中，仓库只保留回放所需记录和汇总。
