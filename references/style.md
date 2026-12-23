# FlashDict 学习词典编纂规范 · v3.1

供协调者审校使用。写作任务的全部格式由脚本生成，编者只接收当前词的 author.txt。

1. **保留事实。** 词元只引用给定 id，填写 guide、senses 和必要的 notes。不要输出词头、词性、音标、屈折表或来源猜测。发现事实错误时单独报疑，交回事实表维护者。region 描述拼写偏好，与读音口音分开。保留 Polish 与 polish 的大小写区别。
2. **正式稿保留编号。** source.json 仅起草，首轮编译生成 s、x 和例句编号。之后优先用 patch，或在 revisions/ID.json 编辑完整成品，保留现有 ID，新义和新增短语分配未使用的正整数编号。不要复用已删除编号。新增例句用所属 sN.eM。spans 以 Unicode 码点从零起算，左闭右开。调整 tier 后按层级稳定排序，更新关联 ID。完整稿执行 revise。脚本拦截部分意外改号，语义是否延续仍需复核。
3. **明确分义。** 换义、换语法限制才考虑分义。同一词元下的同类型同名短语只建一次。可替换宾语写 something 或 somebody。lie in 与 lie in something 可按句法分列。
4. **控制层级。** core 是首次查词优先看的用法，extended 是常见扩展，rare 是少见或特定领域用法。每义至少一条双语例句，核心义至少有一个可复用的句型或搭配。固定习语和固定搭配本身已示范用法时可省。patterns 表示可复用结构，collocations 提供具体词组。构建和补丁会移除与所属短语或变体同文的搭配，完整修订遇到此类重复会报错。编译时按核心、扩展、少见稳定排序，同层保留原顺序和 ID。短语层级取所含义项中最常用的一档。
5. **中文释义与导语。** 词元导语用简短概括短语（约 12 字内、不带句号）。中文简释先写最直接译义，近义译法用全角逗号，避免前置括号、分号和句末句号；把领域、语体和语法限制放到对应字段。动词英文简释统一以 `to` 开头。例句译文用完整中文标点。
6. **语法和标签。** countability 只写可数性，通常单数写 numberRestriction=usually_singular。按[编写与审校共用规则](grammar.txt)逐义标被动。TI 是两用且及物用法可被动，TI0 是两用且本义不适用普通被动。旧稿 both 未标 passive 时保留待核。异音词按提示在相关词元 notes 说明区别。形容词的定语或表语限制用 position，是否可分程度用 gradable，只在有把握时填写。labels 只用 Schema 英文枚举，缺词先提出，不自行造标签。
7. **例句独立消歧。** 按所属词元的实际拼写选槽位。唯一时省略 form，多个时每条例句独立填写短码，过去式 p、过去分词 pp、原形 b 等，不允许静默推断。默认自动高亮。多处目标或短语固定成分有多种匹配时，显式标出全部固定部分，如 I waited for you [[for]] an hour. 或 She [[ran]] the battery [[down]]. 可替换宾语不入框。高亮与词形互不替代。
8. **来源。** 精简 JSON仅支持原创教学例句。OEWN 只作查漏线索。保留 list[int] 和 [12] 等字面方括号，双重方括号和反斜线须逐个转义。不得将外部句子标成自编。
9. **审校。** 反向选义检验例句区分度，再配合 `audit` 独立核查语法自洽（如可数性/被动式与例句矛盾）、漏义、重复、易错用法和语体。通过格式校验不代表审校通过。存疑内容交人工核对，尤其注意大小写、异音、专业义与形式相同的短语。

## 精简 JSON 输入

按事实表的词元顺序和各 senses 的原始顺序分配 sN，再按 tier 稳定排序。每词元包含 guide、senses、可选 notes。每义必填 tier、grammar、zh、en、example、translation。额外例句写入 extra，每条含 example、translation 和按需填写的 form。按题面的值域输入，不得新增事实字段。字符串去首尾空白，英语单词内部弯撇号转直撇号，C,U 和 U,C 归一为 CU，保留其后的数限制。

- 词元、义项的 notes 是字符串数组，! 开头为易错，? 为辨析。patterns 与 collocations 各用字符串数组，每项取最后一个等号分隔英文和中文。
- 同词元内写 phrase 如 i:not going to lie / not gonna lie，明确写出每个变体。短语义和主词义使用同一例句规则。介词被动用 IP:on、IP:up with 等。
- labels、synonyms、antonyms 和 relatedSenses 使用字符串数组。relatedSenses 仅引用已确认的本词 sN，不能指向自身。正式稿补充关联可用 patch。

## 结构化修订

`patch ID` 读取当前 `entries/ID.json` 和 `patches/ID.json`，校验通过后直接更新词条和两种 HTML。只向修订者提供本词相关义项、所属 ID、可用词形和待核问题。补丁只写要改的字段，未提及的保留。下例中 s12 是待核动词义的示意编号。

```json
{"sense_updates":[{"id":"s12","grammar":{"passive":"allowed"}}]}
```

- 各操作均为数组。`lexeme_updates` 按 id 改 guide、usageNotes。`expression_updates` 按 id 改 text、type、variants。type 使用 phrasal_verb、prepositional_verb、idiom 或 collocation。短语名与变体冲突时查看报错中的原 xN，同一短语的新义使用 add_senses。
- `sense_updates` 按 id 改 tier（core、extended、rare）、definition（可单改 zh 或 en）、grammar、examples、patterns、collocations、usageNotes、labels、synonyms、antonyms 或 relatedSenses。grammar 短码整体替换，务必带齐原有限制。对象只改所列字段，null 删除对应限制。construction 自动跟随短语类型。
- 数组整体替换，空数组清除可选内容。usageNotes 沿用 notes 字符串前缀，句型和搭配沿用英文=中文。examples 是原创例句对象数组，填 example、translation 和必要的 form，按顺序编成 sN.eM，保留仍需使用的旧例句及顺序。语料例句用完整 revise 保留来源。
- `add_senses` 填 parent（现有 lN 或 xN）、tier、definition（含 zh 和 en）、grammar、examples，可带上列可选字段。`add_expressions` 填 baseLexeme、type、text、可选 variants 和非空 senses，每义同新增义项，省略 parent。新增项不写 id。
- `delete_senses` 只列存在的 sN。移除空短语和指向已删义项的关联，不允许清空词元。自本版起，删除的义项和短语编号由脚本记入正式词条的可选 retiredIds，不再分配。此前已删除且无记录的编号无法自动恢复。
