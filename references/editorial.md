# v4 编纂底稿

[底稿 Schema](../assets/editorial.schema.json) 与 [成品 Schema](../assets/entry.v4.schema.json) 放在同一目录，均使用 JSON Schema Draft 2020-12。底稿通过相对路径复用成品字段定义。[样本导出脚本](../scripts/export_editorial.py) 在本地注册该引用，离线运行。

## 日常编纂

[单词脚本](../scripts/word_v4.py) 的 prepare、build、publish 依次用于准备、收首稿、从修订后的底稿重建。命令见 [Skill 入口](../SKILL.md)。prepare 按精确词头选取牛津有词性的词元，保留主序列、分组和词条内短语。朗文资料缺席时仍可根据牛津编写。已有同名任务、底稿或成品时不重复准备。

多词词头按真实拼写传入，例如 `prepare "give up" "ice cream"`。查词时直撇号和弯撇号等同，保留大小写及空格与连字符的区别。复合词性共用原来的义项序列，`pos` 用逗号和空格分隔。

题面里的 O 和 L 仅为本次任务的阅读序号。相邻分组连续回稿，模型无需复述组标题。带短语时按原序写进对应词元的 `expressions`，每个元素只含自己的 `senses`。只有短语的词元在回稿中保留 `"senses":[]`，底稿和成品省略空的主词序列。朗文仅有引用时保留线索，不分配 L 号。

以 skewer 为例，第一词元是名词，第二词元是动词。朗文 L3 为动词补入讽刺义。

```json
{"lexemes":[
  {"senses":[
    {"definition":{"zh":"串肉签","en":"a pointed stick used to hold food together during cooking"},"examples":[{"en":"The last piece of pepper slid off the skewer.","zh":"最后一块甜椒从串肉签上滑了下来。"}]}
  ]},
  {"senses":[
    {"definition":{"zh":"用扦子串起","en":"to push a thin pointed stick through food"},"examples":[{"en":"Skewer the mushrooms in pairs.","zh":"把蘑菇两个一组串起来。"}]},
    {"source":"L3","definition":{"zh":"尖锐地讽刺","en":"to make someone look foolish with a sharp criticism"},"examples":[{"en":"The cartoon skewers the mayor for closing the library.","zh":"这幅漫画辛辣地讽刺了市长关闭图书馆的做法。"}]}
  ]}
]}
```

- 原义项逐个回填。只有新增义可在所属序列末尾使用 L 号，不能重复或跨词性使用。同一序列若有分组，增补放在末尾无标题组。程序保留真实来源节点，按明确单一词性的朗文词头、父组、叶义项依次读取语法，更具体的同类约束优先。派生词的标注、例句内限制和局部变体不提升到主词。词形仅在原有范围生效，义项局部复数留在该义的来源资料。
- 朗文多词固定表达可融入例句、说明或已有短语。默认查牛津同形独立词头。有同版结构库生成的跨条索引时，可在 prepare 前加 `--index 路径/phrases.sqlite` 查询两书共享表达，提示只供判断，不能自动认定同义。
- build 将正文写入底稿并输出成品。结构校验不判断同长度换序或语义准确性。发布修订只需从底稿运行 publish。

## 单独导出研究样本

先按[结构库说明](structure.md)准备两本词典。以下命令从仓库根目录只读两库，输出 15 个指定词和 give up、go off。第二个参数必须是新目录，以免覆盖已编纂的文件。

```sh
uv run --script scripts/export_editorial.py work/structured_vocabulary work/v4/editorial
```

文件名按词头的 UTF-8 字节编码。小写 ASCII 字母、数字和连字符原样保留，其余用百分号和两位小写十六进制数表示。例子有 `give%20up.json`、`break-in.json`、`%50olish.json`。还原时去掉 .json 后只解码一次。查词始终使用真实拼写。相同词头的词元存在同一文件。

## 维护

- 首次导出后只维护 editorial。源库记录原始材料，底稿保存取舍、对齐、原创内容和后续修订。重新导出会生成另一批初稿，不含已有修订。成品 JSON 及 HTML 从底稿生成。单独的样本导出脚本只生成底稿。v3.1 编译流程独立运行。
- `lexemes` 以牛津词元为起点。每个非空义项序列只选 `senses` 或 `senseGroups`。组只提供上下文。短语动词独立成条，保留分组的 `pattern`。原书引用能确定唯一基础动词时，底稿的 `inflectionBase` 指向该词元。成品可展开已核实的词形或省略，不能携带来源指针。
- `source` 保存查询键、原库节点和可用的锚点。`definitions` 是参考释义。`facts` 中的 scope 限定标注的原始位置，例句中的多个搭配片段不能直接连写。`boxes` 留教学附栏与单列的错误示例。`inherited` 留原库 fk 标记，不提升为本义级别。数字节点仅对当前两份结构库有效。
- 根级 `longman` 保存朗文证据。带子义项的父节点提供分组上下文，普通义项穿插时用无标题组保序。词频只附在对应的朗文词元。主词只列出内嵌短语动词的出处，另选的短语条目才展开正文。
- `source.terms` 在同一来源范围内按原义项标题、搭配槽位和文本去重，`occurrences` 列出每个原位置。`senseNode` 仅由该朗文词元内的显式 Meaning 编号确定。牛津搭配保留槽位、原片段和截断状态。
- `longmanCandidates` 是待核线索。研究样本导出时才生成这些候选。日常编纂只按词性和必要的读音线索匹配词元，词元级 `longmanNodes` 记录用于关联词频的节点。义项级对应可在校对时确认。对应关系允许粒度不同，不能自动复制全部限制或合并义项。未命中的资料仍留在来源层。
- 编者在叶义项写 `definition` 和 `examples`，两者一起提交。必要的辨析、易错说明写在对应范围的 `notes`。源库释义、附栏和误例均不自动填入成品。成品不含内部编号、来源、排序权重或制卡定位。跨条关系用 `text` 查词，真实查词键有别时另给 `lookup`。

## 可选的逐义对齐研究

日常模式 B 无需单独执行这一步。

从朗文叶义项出发，父组的固定表达和共享条件随子义项一起读。底稿里的 `alignment.kind` 表示复核结论，未复核时省略整个 alignment。已有对应时，批内关系只写到目标牛津叶义项的 `longmanNodes`，批外目标写在朗文叶义项的 `alignment.externalOxford`，带原查询键、节点和锚点。一个朗文义项可以对应多个牛津义项，反向同理。词元对应不代表逐义对应。

| kind | 处理 |
|---|---|
| equivalent | 双方语义对应，包括分列或合列、其他词头下的独立词条。 |
| covered | 牛津较宽的义项、例句、括注或句型已覆盖这一细分。 |
| usage | 有可复用的牛津义项，补对象范围、搭配、句法条件或语用信息。 |
| new_sense | 建议补普通词义。 |
| new_expression | 建议补表达或补现有表达的独立含义。 |
| new_pattern | 建议补可迁移的语法功能或句法说明。 |
| review | 证据不足，暂缓。 |

后三类新增建议和 review 都要写明 note，不自动发布。复核结论与编写内容分开保存。

导出脚本的 `sense_candidates` 仅使用同词头内的原始材料。按词性和同形异音词的读音找词元，独立短语动词还核对原题名。分别建立两侧叶义项的索引，只采用在两侧各出现于一个叶义项的线索。中英文按 NFKC、大小写、撇号和空白归一。中义片段按分隔符切分，至少两个汉字。多个候选相互冲突时交复核。

`direct_rule` 只判断目标位置。唯一目标有完整英释相同、完整中释相同（至少两个字符）、至少两个中义片段相同，或有表达或句型与中义片段共同支持时，可作为程序直连建议。单独同名、同句型或一个中义片段不足以确定对应。复核时仍需检查两书分义差异、相邻义项和跨词头材料。过滤条件只决定是否建议直连，不能据此断言缺义。
