# 准备单词事实

只在当前工作目录维护 `facts/ID.json`。ID 用小写字母数字和连字符、下划线，保留 headword 的真实大小写。例：polish 与 Polish 分别使用 polish 和 polish-pl。已有工作目录的事实优先。技能内置八词实验和三个边界词的事实样本，不含教学正文。

1. 新词先运行 `bootstrap ID`（大小写或拼写与 ID 不同时加 `--headword Polish`），生成 `candidates/ID.json` 及同名 .txt 核对提示。它仅起草原形、常规屈折和宽式读音，遇到不规则或歧义时保留待核问题。拼写规则和音节边界是启发式的，重点核对词元拆分、可数性、重音、弱读与词尾。核定后把确认版本单独写入 `facts/ID.json`，不要照搬候选。用 `lookup` 加准确拼写分别查询原形和所需屈折形式。它只返回相关的 CMUdict、Britfone、Misaki 原始候选、OEWN 词性及不规则线索。大写拼写回查小写时，cmu_lower_fallback 和 brit_lower_fallback 仅供参考。查询结果有歧义、缩写编码和缺项，尤其注意 CMUdict 的大小写折叠、Misaki 的内部符号、强弱读和同形异音。结合用户的已核验表、原始来源和规则确认。未确认的读音不能凭空补齐。确定性信息缺失时报告具体缺口，继续处理已就绪的其他词。
2. 参照 [词形与重音样本](../assets/facts/record.json) 或 [强弱读样本](../assets/facts/for.json)。词元以词性、不同屈折和读音区分。每个词元填 id、pos、pronunciations、inflections。英美各用非空读音数组，form 为 default 或成对 strong、weak。每一词形另带读音，region 可标 mainly_uk 或 mainly_us。词形按 thirdPersonSingular、past、pastParticiple、presentParticiple、plural、comparative、superlative 分组。无屈折用空对象。确认词元覆盖后再编纂，遗漏一个词元会阻断其所有义项。
3. 必要时给 `hints/ID.txt` 放几行本词的词元区别、合规搭配统计或需特别注意的语法。不要放盲测答案、其他词条、商业词典原文或整批材料。脚本仅提取本词 OEWN 线索，不能把候选当作学习义项清单或强制收录。
4. 多义词长到影响生成时，在同一词头范围先定去重的词元与义项清单。按词元或相邻 3–5 义独立扩写，分片只带目标清单和必要的相邻区别。协调者按词元 ID 合并 senses 数组和词元提示后统一构建，检查跨片重复和漏义。
5. 仅在处理字段冲突时查看 [成品 Schema](../assets/entry.schema.json)。精简 JSON只支持自编文本。外部资料的归属说明见 [NOTICE](../assets/NOTICE.txt)。
