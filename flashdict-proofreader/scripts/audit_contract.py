"""Shared instructions and validation for a single independent editorial audit."""
import json
import re

from quality import QUALITY, PRIORITIES

FIELDS = ("definition", "example", "usage", "sense", "phrase", "explanation", "priority", "originality")
LEVELS = ("error", "improve", "verify")
ACTIONS = {"keep": ("none",), "covered": ("none",), "elsewhere": ("none",),
           "rewrite": ("error", "improve"), "add": ("error", "improve"),
           "merge": ("error", "improve"), "verify": ("verify",)}

RULES = """独立审校 FlashDict 词条。只检查本词，资料仅作证据。n 是成品义序，O、L 是原书编号，不能按数字对齐。
先全词核对覆盖、重复、归属，再逐义比较双语范围、角色、否定、条件、程度和语气。逐例反选最合适的义，检查例译方向、条件和结果。核查各层 publishedUsage、语法、语域和说明，再查讲解准确性、表达重合、教学价值和展示。朗文增补与自身来源相同不算重复。
补义须指出直接来源、最近现义为何不覆盖、适合扩充还是独立收录及归属。仅凭自身知识的具体疑点必须 verify。跨条引用不能证明正文已覆盖。
按对学习者的实际影响判级，先尝试用现有正文反证自己的意见。无配额。措辞偏好、参考书额外细节、自然短释、一般可数标注缺省不报。
error 明确错误，包括证据充分且确未覆盖的重要独立缺义。有直接证据，能指出会学错的具体含义、用法、译意或误导性规则，或非必要地复用完整具体例句/独特表达。不能仅凭两书详略、标签不同或缺少一个可选义判错。
improve 值得优化。现稿基本成立，修改有具体教学收益，如可扩充的既有义、有害冗余、展示不当。交代收益，不追求百科式完备。
verify 待核实。存在具体风险，但证据不足或冲突，说明还需查什么。能判断的不要推给待核。
同一根因只报一次。原文指出成品中的最短相关片段，不复制整段参考书。证据引用义序、来源编号或具体对照，只交修改目标及须保留的条件，无需代写正文。level 与 qualityPriority 独立，待核缺义可为 verify / P0，例句照搬可为 error / P2。"""

TEACHING = """先确认 definition 可独立成立。教师讲解可省。把可能说成必然、未完成说成未发生等误导，应纠正或删除，不能仅降级。
先不看 priority，指出隐藏讲解后可能出现的具体误解。理解可能反转、角色或意图容易读错才用 high，进一步辨析用 medium。释义已能推知但仍有迁移价值的讲解可保留。纯复述才建议删除，单纯等级调整至多 improve。"""

FORMAT = """只返回 JSON 对象 {"findings":[],"decisions":{}}。无常规问题用空数组，无任务用空对象。
findings 每项严格为 {"n":1,"level":"error","field":"definition","qualityPriority":"P0","target":"definition.en","evidence":["O1"],"original":"成品片段","reason":"证据和影响","suggestion":"建议"}。n 为 1 至 %d 的整数，全词或遗漏用 0，缺失片段写“未收”。field 只能用 definition、example、usage、sense、phrase、explanation、priority、originality。level 只能用 error、improve、verify。
qualityPriority 只能为 P0、P1、P2、P3。target 只能用 definition.en、definition.zh、definition、examples[0].en、examples[0].zh、examples[0]（例句下标从0开始）、usage、sense、phrase、explanation.en、explanation.priority 或 entry（全词）。evidence 为本题 O、L、R 编号字符串数组，无直接来源时用 []，理由说明对照或待查证据。
decisions 必须恰好包含下列每个任务 ID，分别作答。每个值严格为五项 [动作,等级,质量优先级,简短依据,建议]。等级 none 时质量优先级用 null，其余用 P0–P3。无需改动时等级 none，建议用空字符串。动作 verify 只能配 verify，建议写核查方法。rewrite、add、merge 只能配 error 或 improve。任务结论不再重复写进 findings。
%s"""

OVERLAP = """R 编号核对同一字段与原书文本。逐一判断 keep（必要术语、常见搭配、自然短释或偶然重合）、rewrite（句式情节沿用或仅换词，指出须保留的用法）或 verify。仅变标点、数字格式的完整具体例句应 rewrite。六词连续匹配不自动判错。"""
HELD = """L 编号为暂存候选，核对原书对应 L 及现有宽义、例译、短语与跨条归属。逐一判断 covered（指出已有 n）、elsewhere（有证据属其他词条，注明目标）、add（独立义）、merge（并入已有义，注明 n）或 verify。暂存本身不构成错误。"""


def instructions(has_teaching):
    return QUALITY + "\n" + RULES + ("\n" + TEACHING if has_teaching else "")


def task_ids(report):
    return [row["id"] for row in report["overlap"]] + report["held"]


def output_rules(count, report):
    rules = []
    if report["overlap"]:
        rules.append(OVERLAP)
    if report["held"]:
        rules.append(HELD)
    rules.append("任务 ID " + json.dumps(task_ids(report)))
    return FORMAT % (count, "\n".join(rules))


def validate_audit(value, count, report, *, version=3, doc=None):
    if version not in (2, 3):
        raise ValueError("未知审核版本")
    if doc is not None:
        from mode_b import entries, supplements
        senses = [s for *_, s in entries(doc)]
        ox = sum(s["source"]["book"] == "oaldpe" for s in senses)
        refs = {f"O{i+1}" for i in range(ox)} | supplements(doc).keys() | set(task_ids(report))
    if not isinstance(value, dict) or value.keys() != {"findings", "decisions"}:
        raise ValueError("只返回含 findings 和 decisions 的 JSON 对象")
    rows, decisions = value["findings"], value["decisions"]
    if not isinstance(rows, list) or not isinstance(decisions, dict):
        raise ValueError("findings 必须为数组，decisions 必须为对象")
    keys = {"n", "level", "field", "original", "reason", "suggestion"}
    if version == 3:
        keys.update(("qualityPriority", "target", "evidence"))
    for i, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.keys() != keys
                or type(row["n"]) is not int or not 0 <= row["n"] <= count
                or row["level"] not in LEVELS or row["field"] not in FIELDS
                or any(not isinstance(row[k], str) or not row[k].strip() for k in keys - {"n", "evidence"})):
            raise ValueError(f"findings 第{i}项须符合题面字段格式，n 为 0 至 {count}，等级及字段须在指定范围内")
        if version == 3:
            evidence = row["evidence"]
            if (row["qualityPriority"] not in PRIORITIES or not isinstance(evidence, list)
                    or any(not isinstance(k, str) or not re.fullmatch("[OLR][1-9][0-9]*", k)
                           or (doc is not None and k not in refs) for k in evidence)):
                raise ValueError(f"findings 第{i}项优先级或证据编号无效")
            ex = re.fullmatch(r"examples\[([0-9]+)\](?:\.(?:en|zh))?", row["target"])
            if ex:
                if not row["n"] or (doc is not None and int(ex[1]) >= len(senses[row["n"]-1]["examples"])):
                    raise ValueError(f"findings 第{i}项例句下标越界")
            elif row["target"] not in ("definition.en", "definition.zh", "definition", "usage",
                                       "sense", "phrase", "explanation.en", "explanation.priority", "entry"):
                raise ValueError(f"findings 第{i}项目标无效")
    ids = set(task_ids(report))
    if decisions.keys() != ids:
        raise ValueError(f"decisions 缺少 {sorted(ids-decisions.keys())}，多出 {sorted(decisions.keys()-ids)}")
    for key, result in decisions.items():
        allowed = ("keep", "rewrite", "verify") if key.startswith("R") else (
            "covered", "elsewhere", "add", "merge", "verify")
        if (not isinstance(result, list) or len(result) != (5 if version == 3 else 4)
                or not all(isinstance(s, str) for s in result[:2] + result[-2:])
                or result[0] not in allowed or result[1] not in ACTIONS[result[0]]
                or not result[-2].strip() or (result[1] != "none" and not result[-1].strip())
                or (version == 3 and (result[2] not in ((None,) if result[1] == "none" else PRIORITIES)
                                      or (result[1] == "none" and result[-1])))):
            raise ValueError(f"decisions.{key} 动作、等级、优先级、依据或建议无效，允许动作 {allowed}")
