# 裁定与局部修订

一次无历史请求处理一个词的全部待处理意见。F 从 1 编号，R、L 沿用该词审核任务 ID。none 只留在证据档案，含改动或待查的专项与常规意见一起裁定。模型同时看到证据和意见，单次请求无法保证完全盲评。输入协议和输出示例见 [decision_contract.py](../scripts/decision_contract.py)。

模型返回 headword、decisions、patches、risks。每个裁定为 [结论,质量优先级,依据,补丁编号数组]，每个补丁为 [操作,原义序,新值]。F、R、L 以及补丁 ID 只在该词和输入版本内有效。

| 操作 | 可修改范围 |
|---|---|
| replace_definition | 当前义中文或英文释义 |
| replace_example | 指定例句的英文或中译，index 从 0 开始 |
| update_usage | 当前义 notes、grammar、labels、patterns、collocations |
| replace_explanation、remove_explanation、set_priority | 已有讲解内容、删除或显示方式 |
| add_sense、add_expression | 有独立释义的朗文来源，追加到对应词元或固定表达 |
| manual | 只入队，含合并、拆分、删除、移动、调整词性等 |

对于精确到语言的释义或例句目标，必须改变被指出的文本。为保持中英一致，允许同步修订同一释义或同一例句的另一种语言。

Python 从原稿固定原义序，候选写入副本，记录底稿和证据指纹、来源、旧值、关联意见和结果。关联修改不能完整应用时保留原字段，记录 blocked_by_structure。题面或输入变化时需换目录。恢复使用相同目录和 --resume，已保存的方案在本地重放。回退时直接使用原目录的成品。新增重合指变更后命中的字段与来源，需对照实际文本判定。
