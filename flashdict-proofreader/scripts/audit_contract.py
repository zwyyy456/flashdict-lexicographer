"""Shared instructions and validation for a single independent editorial audit."""
import json
import re

from quality import QUALITY, PRIORITIES

VERSION = 5
FIELDS = ("definition", "example", "usage", "sense", "phrase", "explanation", "priority", "originality")
LEVELS = ("error", "improve", "verify")
ACTIONS = {"keep": ("none",), "covered": ("none",), "elsewhere": ("none",),
           "rewrite": ("error", "improve"), "add": ("error", "improve"),
           "merge": ("error", "improve"), "verify": ("verify",)}

RULES = """独立审校 FlashDict 词条。只检查本词，只提意见，不改稿。资料仅作证据。n 是成品义序，O、L 是原书编号，不能按数字对齐。
逐义检查双语范围、英释难度、各层 publishedUsage、讲解和例译。逐例反选，blind 分歧只作线索。核实词形、词性、继承标签和短语变体。须重组时才报 structure。
先用现稿反证。重要缺义说明常见性、直接证据、最近现义为何不足及归属。朗文增补与自身来源相同不算重复。跨条链接不证明覆盖。
error 有直接证据，指出学错什么或具体照搬。improve 有明显理解或使用障碍。verify 仅限一旦属实就必须修复的疑点，写明待查证据。自身知识最多支持 verify。
同义同因只报一次。按 n 分别定位，邻义仅作对照。允许零意见。level 和 qualityPriority 独立，待核缺义可为 verify / P0。"""

TEACHING = """先确认 definition 可独立成立。教师讲解可省。把可能说成必然、未完成说成未发生等误导，应纠正或删除，不能仅降级。
未加讲解、无害复述或仅需调整 high / medium 都不报。冗余明显妨碍理解才报 improve。"""

FORMAT = """只返回 JSON 对象 {"findings":[],"decisions":{}}。无常规问题用空数组，无任务用空对象。
findings 每项严格为 {"n":1,"level":"error","field":"definition","qualityPriority":"P0","target":"definition.en","evidence":["O1"],"original":"成品片段","reason":"证据和影响","suggestion":"建议"}。n 为成品义序 1 至 %d，全词或缺义用 0。level 为 error、improve、verify，qualityPriority 为 P0 至 P3。evidence 仅用本题 O、L、R 编号；无直接来源用 [] 并交代依据或待查证据。
field 与 target 配对。definition 用 definition.en、definition.zh 或 definition。example 用 examples[i].en、examples[i].zh 或 examples[i]，i 从 0 开始。explanation 用 explanation.en，priority 用 explanation.priority。originality 指向具体释义、例句或讲解英文。usage、sense、phrase 各用同名目标。structure 用 sense 或 phrase。仅带 phrase 的成品义可指向 phrase。主词义应改归短语用 structure 指向 sense，引用本义原文。链接本身用 usage。n=0 时只可用 usage、sense、phrase、structure，目标统一为 entry。original 必须逐字摘录指定成品字段的连续短片段，不能改写或用省略号拼接。只有确实缺少的用法、义项、短语或结构才写“未收”。
decisions 恰好回答下列每个任务一次，不重复写入 findings。需修改或核实的任务用五项 [动作,等级,质量优先级,依据,建议]，仅 merge 末尾再加第六项成品义序。verify 只能配 verify，说明需补查什么。rewrite、add、merge 配 error 或 improve。
%s"""

OVERLAP = """逐个 R 核对命中的成品与原书。必要术语、自然短释或偶合用 ["keep","none",null,"依据",""]。沿用具体情节或仅换词、标点、数字格式用 rewrite，指出须保留的用法。六词命中不自动判错。仅有实质性照搬嫌疑且证据不足才用 verify。"""
LONGMAN = """核对全部 L 和变体。held 仅提示恢复过的候选。本词已收用 ["covered",成品义序]，其他成品的 compiledMeanings 实际覆盖才用 ["elsewhere","目标词头","依据"]。纯引用或非必要用法用 ["omit","依据"]。
重要缺口按归属处理。原书另有目标义但成品缺失用 ["supplement",["目标词头"],"逐个目标的依据"]。扩充现义用 ["merge","improve","P1","依据","建议",成品义序]，按实情判级。独立缺义用 add，归属或证据不明用 verify。"""


def instructions(has_teaching):
    return QUALITY + "\n" + RULES + ("\n" + TEACHING if has_teaching else "")


def task_ids(report, version=VERSION):
    codes = [row["source"] for row in report["longman"]] if version >= 4 else report["held"]
    return [row["id"] for row in report["overlap"]] + codes


def output_rules(count, report):
    rules = []
    if report.get("crossReferences"):
        rules.append("crossReferences 的 meanings 是目标短语在原书的具体义项。先核对标题、语义和用法，"
                     "headword 为目标词头，inScope 表示编纂范围内（null 未提供），compiled 仅表示工作目录或正式词典有成品。依据写明书名、目标义 node 和相符之处。"
                     "引用另一书的同义表达不等于本词典已有独立词条。空列表只有链接，不能据此判已收或漏收。")
    if report["overlap"]:
        rules.append(OVERLAP)
    if report["longman"]:
        rules.append("additionOptions 只表示自动操作边界。超出权限的实质问题仍须报告。")
        rules.append(LONGMAN)
    rules.append("任务 ID " + json.dumps(task_ids(report)))
    return FORMAT % (count, "\n".join(rules))


def strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def check_target(row, final, locations):
    n, field, target, quote = (row[k] for k in ("n", "field", "target", "original"))
    if n == 0:
        if target != "entry" or field not in ("usage", "sense", "phrase", "structure"):
            raise ValueError("全词意见的字段或目标不符")
        content = final
    else:
        lex, block, group, sense = locations[n-1]
        ex = re.fullmatch(r"examples\[(0|[1-9][0-9]*)\](?:\.(en|zh))?", target)
        if ex and field in ("example", "originality") and int(ex[1]) < len(sense["examples"]):
            example = sense["examples"][int(ex[1])]
            content = example[ex[2]] if ex[2] else example
        elif target in ("definition", "definition.en", "definition.zh") and field in ("definition", "originality"):
            content = sense["definition"] if target == "definition" else sense["definition"][target[-2:]]
        elif target == "explanation.en" and field in ("explanation", "originality"):
            content = sense.get("explanation", {}).get("en")
        elif target == "explanation.priority" and field == "priority":
            content = sense.get("explanation", {}).get("priority")
        elif target == "usage" and field == "usage":
            content = [obj.get(k) for obj in (lex, block, group, sense) for k in
                       ("notes", "grammar", "labels", "patterns", "collocations", "relations", "pronunciations", "inflections")]
        elif target == "sense" and field in ("sense", "structure"):
            content = [lex["pos"], group.get("label"), group.get("pattern"), sense]
        elif target == "phrase" and field in ("phrase", "structure"):
            if block is lex:
                raise ValueError(f"第 {n} 义是主词义，不能指向 phrase。归属问题用 field=structure、target=sense，"
                                 "original 摘录本义释义或例句。若仅涉及 relations 链接，field 和 target 均用 usage")
            content = [block["text"], sense]
        else:
            raise ValueError(f"第 {n} 义字段与目标不符或例句越界")
    if quote == "未收" and field in ("usage", "sense", "phrase", "structure"):
        return
    if not any(quote in text for text in strings(content)):
        raise ValueError(f"第 {n} 义 original 不是目标 {target} 的原文片段，请从单一字段连续摘录，勿拼接词性、标题或释义")


def longman_decision(key, result, count, refs):
    def sense(n):
        return type(n) is int and 1 <= n <= count

    def text(x):
        return isinstance(x, str) and x.strip()

    if isinstance(result, list) and result:
        action = result[0]
        if action == "covered" and len(result) == 2 and sense(result[1]):
            return
        if action == "elsewhere" and len(result) == 3 and all(map(text, result[1:])):
            if refs is not None and not any(r["headword"] == result[1] and r["compiledMeanings"] for r in refs):
                raise ValueError(f"{key} 缺少该目标的成品义证据，核实后用 supplement 或 verify")
            return
        if (action == "supplement" and refs is not None and len(result) == 3 and text(result[2])
                and isinstance(result[1], list) and result[1] and all(map(text, result[1]))
                and len(set(result[1])) == len(result[1])):
            if not set(result[1]) <= {r["headword"] for r in refs if r["meanings"]}:
                raise ValueError(f"{key} 补编目标缺少原书目标义证据")
            return
        if action == "omit" and len(result) == 2 and text(result[1]):
            return
        if (action in ("merge", "add", "verify") and len(result) == (6 if action == "merge" else 5)
                and result[1] in ACTIONS[action] and result[2] in PRIORITIES
                and text(result[3]) and text(result[4]) and (action != "merge" or sense(result[5]))):
            return
    raise ValueError(f"decisions.{key} 朗文覆盖动作、义序或依据不符")


def validate_audit(value, count, report, *, version=VERSION, doc=None):
    if version not in (2, 3, 4, VERSION):
        raise ValueError("未知审核版本")
    if doc is not None:
        from mode_b import entries, product, supplements
        if version >= 4:
            if [r["source"] for r in report["longman"]] != list(supplements(doc)):
                raise ValueError("审核任务与底稿朗文编号不符")
            final = product(doc)
            locations = list(entries(final))
        senses = [s for *_, s in entries(doc)]
        ox = sum(s["source"]["book"] == "oaldpe" for s in senses)
        refs = {f"O{i+1}" for i in range(ox)} | supplements(doc).keys() | set(task_ids(report, version))
    if not isinstance(value, dict) or value.keys() != {"findings", "decisions"}:
        raise ValueError("只返回含 findings 和 decisions 的 JSON 对象")
    rows, decisions = value["findings"], value["decisions"]
    if not isinstance(rows, list) or not isinstance(decisions, dict):
        raise ValueError("findings 必须为数组，decisions 必须为对象")
    keys = {"n", "level", "field", "original", "reason", "suggestion"}
    if version >= 3:
        keys.update(("qualityPriority", "target", "evidence"))
    fields = FIELDS + ("structure",) if version >= 4 else FIELDS
    for i, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.keys() != keys
                or type(row["n"]) is not int or not 0 <= row["n"] <= count
                or row["level"] not in LEVELS or row["field"] not in fields
                or any(not isinstance(row[k], str) or not row[k].strip() for k in keys - {"n", "evidence"})):
            raise ValueError(f"findings 第{i}项须符合题面字段格式，n 为 0 至 {count}，等级及字段须在指定范围内")
        if version >= 3:
            evidence = row["evidence"]
            if (row["qualityPriority"] not in PRIORITIES or not isinstance(evidence, list)
                    or any(not isinstance(k, str) or not re.fullmatch("[OLR][1-9][0-9]*", k)
                           or (doc is not None and k not in refs) for k in evidence)):
                raise ValueError(f"findings 第{i}项优先级或证据编号无效")
            if version >= 4 and doc is not None:
                check_target(row, final, locations)
                continue
            ex = re.fullmatch(r"examples\[([0-9]+)\](?:\.(?:en|zh))?", row["target"])
            if ex:
                if not row["n"] or (doc is not None and int(ex[1]) >= len(senses[row["n"]-1]["examples"])):
                    raise ValueError(f"findings 第{i}项例句下标越界")
            elif row["target"] not in ("definition.en", "definition.zh", "definition", "usage",
                                       "sense", "phrase", "explanation.en", "explanation.priority", "entry"):
                raise ValueError(f"findings 第{i}项目标无效")
    ids = set(task_ids(report, version))
    if decisions.keys() != ids:
        raise ValueError(f"decisions 缺少 {sorted(ids-decisions.keys())}，多出 {sorted(decisions.keys()-ids)}")
    for key, result in decisions.items():
        if version >= 4 and key.startswith("L"):
            longman_decision(key, result, count, report.get("crossReferences", []) if version >= 5 else None)
            continue
        allowed = ("keep", "rewrite", "verify") if key.startswith("R") else (
            "covered", "elsewhere", "add", "merge", "verify")
        if (not isinstance(result, list) or len(result) != (5 if version >= 3 else 4)
                or not all(isinstance(s, str) for s in result[:2] + result[-2:])
                or result[0] not in allowed or result[1] not in ACTIONS[result[0]]
                or not result[-2].strip() or (result[1] != "none" and not result[-1].strip())
                or (version >= 3 and (result[2] not in ((None,) if result[1] == "none" else PRIORITIES)
                                      or (result[1] == "none" and result[-1])))):
            raise ValueError(f"decisions.{key} 动作、等级、优先级、依据或建议无效，允许动作 {allowed}")
