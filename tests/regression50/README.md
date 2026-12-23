# 50 词离线回归集

[Terra 编纂与审校报告](terra/index.html) · [Gemini 修订前后对照](gemini/index.html) · [回归测试代码](../test_regression50.py)

在本地浏览器打开两份 HTML 即可查阅历史实验。数据来自同一批 50 个词。Gemini Hydrogen Medium 修订了 48 个词，`avoid` 和 `suggest` 没有补丁，仍参加回归。

## 从仓库根目录运行

```sh
uv run --with 'jsonschema>=4.18,<5' python -m unittest discover -s tests -p 'test_regression50.py' -v
```

已安装 jsonschema 4.18–4.x 时可直接运行 `python3 tests/test_regression50.py -v`。测试调用本仓库脚本，在临时目录构建，退出时清理。无需本机 Skill 安装目录、其他项目、模型账户或网络服务。uv 首次准备环境可能需要下载依赖。

| 历史结果 | Terra 编纂后 | Gemini 修订后 |
| --- | ---: | ---: |
| 词头 | 50 | 50 |
| 短语 | 303 | 340 |
| 义项（含短语义） | 1,192 | 1,257 |
| 例句 | 1,219 | 1,304 |
| 主词义判义命中 | 846 / 856 | 864 / 867 |
| 短语判义命中 | 360 / 363 | 437 / 437 |
| 模型审校疑点 | 243 | 111 |

两阶段的例句集合和作答模型不同。命中数是当时各自的结果，审校疑点仍需判断。回放使用已保存的答案，不重新调用模型，不测新的语义质量、用时或费用。48 份补丁均为最终版，首次通过和返工记录见 [修订统计](gemini/revise_results.json)。

## 数据与回放路径

1. **初稿构建**。用 `facts/` 和 `jobs/ID/source.json` 调用 prepare、build。核对异音提醒、完整词条、页面和片段中的义项与例句 ID、词形和高亮。历史题面在 `jobs/ID/author.txt`，中间稿在 `terra/drafts/`。
2. **补丁回放**。直接复制 `terra/entries/` 作为起点，逐词应用 `gemini/patches/`，与 `gemini/entries/` 比较。Gemini 使用的是已校正 6 处例句词形的成品，校正前后值见 [Terra 结果](terra/results.json) 的 `words[].fix`。若改用当前脚本重建初稿，旧版 TI 的含义会随之变化。
3. **两阶段共用**。各自的 `preview/` 保存逐词页面和嵌入片段。测试重新生成 audit 题面，核对例句与词形，并通过 score 校验 `blind/ID/questions.txt` 的题面及顺序，重放 `answers.json`，与 `checks/ID.json` 比对分组得分和逐题分歧。历史审校题面和意见分别在 `checks/ID.audit.txt`、`checks/ID.audit-results.txt`。

[上次离线回放结果](regression.json) 记录了脚本升级后与历史成品间的已知差异。测试只在内存中对指定的义项补上明确 TI 的被动标记、移除指定的重复搭配、补入已注销编号。其余字段完整比较。修订后还有 24 处旧版 both 未指定被动，保留原值供人工核对。

## 查阅一个词

以 record 为例，依次查看 [事实](facts/record.json)、[精简稿](jobs/record/source.json)、[初稿页面](terra/preview/record.html)、[审校意见](terra/checks/record.audit-results.txt)、[补丁](gemini/patches/record.json)、[修订页面](gemini/preview/record.html) 和 [复验意见](gemini/checks/record.audit-results.txt)。

- [历史制卡样本](terra/cards/) 包含 7 个代表词的提取结果和 8 张截图。离线回放不启动 FlashDict 或运行 UI 测试。
- [Terra 用量](terra/usage.json)、[Gemini 疑点复核](gemini/triage_results.json)、[复验记录](gemini/verify_results.json) 和 [实验汇总](gemini/final_summary.json) 用于追溯当时的实验。
- 不要把历史成品、补丁或盲测答案送入新词编写上下文。若题面或顺序改变，需要重新独立作答后才能比较分数。
