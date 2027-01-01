# 朗文六和牛津十的本地结构库

[提取脚本](../scripts/extract_structure.py) 每次读取一本本机 MDX，输出一个独立的 SQLite 文件。支持 lm6 版朗文六和 OALDPE 版牛津十。两库保留各自的划分、顺序和引用，不与 `merged_vocabulary` 合并。v4 的 prepare 按指定词头只读两库。数据库含原词典文本，只放在本地工作目录。

## 重建

在仓库根目录运行。把 `READER` 指向本地已有的 MdictKit 项目中包含 `readmdict.py` 的目录。复跑时另选空闲的输出路径，脚本不会替换已有数据库。

```sh
READER="$HOME/code/swift/MdictKit/mdict-analysis"
OUT=work/structured_vocabulary
uv run --script scripts/extract_structure.py ldoce6 \
  "$HOME/Documents/English/lm6/朗文当代高级英语词典6th.mdx" \
  "$OUT/ldoce6.sqlite" --reader "$READER"
uv run --script scripts/extract_structure.py oaldpe \
  "$HOME/Documents/English/OALDPEX/OALDPEX/oaldpe.mdx" \
  "$OUT/oaldpe.sqlite" --reader "$READER"
```

## 结构与查询口径

| 表或视图 | 用途 |
|---|---|
| `pages` | 每条 MDX 记录一行，按原序号编号。`lookup` 可以重复。`type` 区分正式页 entry、短语查询页 expression、跳转 redirect、其他页 other 和空记录 empty。`parse_warnings` 记录 HTML 解析器警告的类型和次数。 |
| `nodes` | 正文、附栏和其他内容的有序树。按 `id` 顺序排列，`parent_id` 指直接父节点，闭区间 `[id, last_id]` 包含自身与整棵子树。 |
| `entries` | 正式词条节点与其首个词头。其他并列词头仍保留在 `nodes`。一个查询键可以包含多个词条。 |
| `senses` | 义项、子义项及原始标识 `source_id`。只统计正式页时用 `entry_id IS NOT NULL`。朗文子义项可没有单独的锚点。 |
| `examples` | 根据原始结构配对的例句。牛津取 x 内的 xt，朗文取同一 example 下的 expen、expcn。空译文为 NULL。附栏中的其他示例保留在树中。 |
| `anchors` | 记录原 id 或 name 所在的节点和目标节点。朗文的 name 通常放在目标元素前面。 |
| `links`、`link_targets` | 单步跳转、entry:// 及页内引用。按原键精确匹配候选页，按片段匹配锚点。重复键可返回多行，未命中的目标为 NULL。未指定片段时只定位到页。连续跳转可沿目标页继续查。 |
| `expression_sources` | 从独立短语查询页定位正式页及具体节点。牛津用相同习语组 ID，朗文用原文回链及锚点。 |

`nodes.entry_id`、`expression_id`、`sense_id` 和 `box_id` 指向最近的正式词条、习语组或短语动词组、义项或子义项、附栏。朗文的 lexunit 是义项内的固定表达标题，标为 fixed_expression，同义项内的释义与例句用 sense_id 关联。正文查例句时排除附栏和独立查询页，避免把重复页面和说明框中的用法算进正文。

`kind` 是便于查询的类别。未专门分类的节点仍然保留。`tag`、`cls`、`attrs` 分别保存标签、原 class 和其余属性，包含 CEFR、词表标记、动词槽位、链接与音频路径等。`head` 为首个子节点之前的文本，`tail` 是本节点之后属于父节点的文本。`value` 是方便检索的压缩空白文本，英文示例剔除内嵌译文。需要区分宾语、可分标记、括注或标签时读子树。解析基于 HTML 结构，忽略脚本、样式、元数据和注释，不复制 MDD 音频或图片。

库内数字 ID 仅在本次导出内使用。跨页面追溯应同时看原始查询键和来源标识。不同词典的编号没有对应关系。

## 查询示例

在任一数据库中执行以下 SQL。例如从仓库根目录用 `sqlite3 -readonly work/structured_vocabulary/oaldpe.sqlite` 打开牛津库。

### 查看 borrow 的句型归属

同一句型在不同义项下出现时保留各次记录。用节点编号查看对应的例句组。

```sql
SELECT e.headword, s.source_id, n.id, n.parent_id, n.value
FROM entries e JOIN nodes n ON n.id BETWEEN e.id AND e.last_id
LEFT JOIN senses s ON s.id = n.sense_id
WHERE e.headword = 'borrow' AND n.kind = 'pattern' AND n.box_id IS NULL
ORDER BY n.id;
```

### 查看 bank 的例句搭配及其所属义项

```sql
SELECT e.headword, n.sense_id, n.id, n.value
FROM entries e JOIN nodes n ON n.id BETWEEN e.id AND e.last_id
WHERE e.headword = 'bank' AND n.kind = 'example_collocation'
  AND n.sense_id IS NOT NULL AND n.box_id IS NULL
ORDER BY n.id;
```

### 从短语查询页追到原词条

```sql
SELECT x.lookup, p.lookup AS source_page, n.kind, n.id, n.entry_id, n.sense_id
FROM expression_sources x JOIN pages p ON p.id = x.target_page
JOIN nodes n ON n.id = x.target_node
WHERE x.lookup = 'kick the bucket';
```

### 查看 take 的短语动词及外部引用

```sql
SELECT n.id, n.kind, n.value, l.target_key, l.fragment
FROM entries e JOIN nodes n ON n.id BETWEEN e.id AND e.last_id
LEFT JOIN links l ON l.page_id = n.page_id AND l.node_id = n.id
WHERE e.headword = 'take' AND n.box_id IS NULL
  AND (n.kind = 'expression_title' OR EXISTS (
    SELECT 1 FROM nodes r WHERE r.page_id = e.page_id
      AND r.kind = 'phrasal_references' AND n.id BETWEEN r.id AND r.last_id
      AND l.node_id IS NOT NULL
  ))
ORDER BY n.id;
```

## 跨词条短语索引

用 [extract_phrase_links.py](../scripts/extract_phrase_links.py) 从两份结构库离线构建 SQLite 索引。输入只读，输出需使用尚不存在的路径。此索引保留原始节点，只配合同批结构库使用。

```sh
python3 -B scripts/extract_phrase_links.py work/structured_vocabulary work/phrase_index/phrases.sqlite
```

- 用 `lookup_links` 按 `source`（原书查词键）反查。按 `book,target` 合并同一目标的不同证据，保留各词条下的同名短语。朗文 `sidebar` 为其他词条短语附栏，`anchor`、`sense` 是正文锚点，`box_*` 为附栏内的引用，未必是当前词的组成短语。`pvrefs_page` 和 `pvrefs_redirect` 指向牛津短语动词页，列出页内结构作为候选。仅有 `reverse` 的记录来自词面反查，不代表词典原有引用。
- `phrase` 的主键为 `book,node`。牛津取习语组或短语动词结构组，朗文取固定表达标题节点或短语动词组。`meaning` 保留关联的义项、子义项和可用锚点。`sidebar_target` 先查短语查询页和同名正文，再查别名及规范化形式。缺失和多重目标可在 `sidebar_result` 中查到。
- `form` 和 `component` 分别保存完整形式和反查线索。跨书 `shared` 只比较含空格的完整形式，统一大小写、弯撇号、空白及省略号。保留斜杠、括号和宾语位置，不机械拼接变体。`support` 保存对方多词词头或有标记的用法，`punctuation_candidate` 单列句末问号、感叹号差异。`comparison` 逐节点记录结果，`title_summary` 仅供按标题统计。匹配不表示语义等价，不能据此自动删义或新建义项。

```sql
SELECT book, lookup, title, target, group_concat(via) AS evidence
FROM lookup_links WHERE source='as'
GROUP BY book, target ORDER BY lookup, title;

SELECT p.book, p.lookup, p.title, p.node, group_concat(DISTINCT m.sense) AS senses
FROM form f JOIN phrase p USING(book,node) LEFT JOIN meaning m USING(book,node)
WHERE f.norm='as well as' GROUP BY p.book, p.node;
```

## 短语动词批次

从引用核查的 `evidence.json` 冻结任务。每项含目标拼写、任务主词、优先级、来源引用、牛津结构组、朗文短语节点及在库线索。每个拼写独立交稿，同组形式保留在相同的逻辑分组。复用目标另见 `pv-plan.json` 的 `reuse`，不交给主队列重写。

```sh
B=work/pv-batch
E=work/pv-audit/results/evidence.json
uv run --script scripts/pv_batch.py freeze "$B" "$E"
uv run --script scripts/pv_batch.py preflight "$B" "$E"
```

预检逐项核对两书来源，核对通过后用[分组命令](api.md#整批自动运行)运行。朗文按短语索引或原库跳转找候选，核对父动词、结构节点和标题。同形词按原词头读音绑定。索引命中只提供材料，不能代替判义。
