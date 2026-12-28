"""Prepare a fresh context. The reviewer cannot assign editorial priorities."""
import json
import re
from copy import deepcopy

from audit_contract import validate_audit
from mode_b import addition_options, entries, materials, product
from quality import QUALITY, PRIORITIES

RULES = """你是 FlashDict 最终责任编辑。先独立通读原稿及证据，判断准确性、覆盖和用法，再看后附意见。原稿和意见均可能有错。只在明确改善时最小修订，同一根因合用补丁。逐例反选，改后复核义界、中英、例译、搭配和讲解。不得凭常识补义，不受短释重合诱导，具体例句独立换情境。不要新增未关联的修订。另发现的重要风险记在 risks 供复核。
先找原稿成立的条件及支持它的证据。分别判断问题是否成立、建议能否解决。理由写出决定性证据和修改收益或应保留的限制。原稿准确且仅属措辞偏好用 reject，问题成立但须另拟方案用 partial，缺证据用 defer。无采纳率目标。
改前改后对照检查，是否扩大或缩小义界，丢失语气、语用条件或中英对应，把可能情形写成必要条件，或把单一变体的含义、语域、句型泛化到整个短语组？保留原稿成立的部分。只改目标字段，释义意见不能授权另改例句或讲解。
按原稿 n 定位，O、L 是来源，R 是重合证据。保留审核意见的 level、动作和证据，独立重判质量优先级。verify 是待查疑点，只有从材料中找到足以消除疑点的直接证据并写明理由才可采纳，否则 defer。核对 crossReferences 中目标义的释义，不能仅凭链接认定已收。不把重合命中当作错误。structure 仅允许 manual。L 的 merge 要核对指定 n，不可误作增补。
每个义项的修改都须关联指向该 n 的意见。依据和建议中提及的邻义仅供对照。若邻义已有适用搭配，只改误列该搭配的义项。另一义确需改动却没有对应意见时，能独立完成的部分用 partial，其余记入 risks；不能独立修订时用 manual。
多条意见可共用补丁，每条采纳意见都要切实改变所指目标。例句下标从 0 开始，例句重合须改英文，可同步改译文。英释用更易懂的词，例句独立设计场景，保留互补用法。每个待裁 ID 恰好一次，格式为纯 JSON：
{"headword":"原词头","decisions":{"F1":["accept","P0","简短中文理由含证据",["P1"]],"F2":["reject","P2","理由",[]]},"patches":{"P1":["replace_definition",2,{"en":"完整新英释"}]},"risks":[]}
accept 采纳、partial 问题成立但改变方案，都必须引用补丁。reject 原稿合理、defer 缺证据，都不得引用补丁。各自重判 P0–P3，含拒绝和暂缓。risks 为简短中文字符串数组。补丁 ID 用 P 加整数。每项严格 [操作,原义序n,值]，只改相关义，同一字段合并为一个最终值。允许的操作和值如下：
replace_definition 用 {"en":"...","zh":"..."}，只写有变化的语言。
replace_example 用 {"index":0,"en":"...","zh":"..."}，例句从0编号，至少给一种变化的语言。
update_usage 用 {"notes":[{"type":"usage","zh":"..."}]}，按义项完整替换给出的字段，保留无关内容。可用 notes、grammar、labels、collocations、patterns，沿用成品格式，删除字段用 null。优先用简明 notes 补充。
replace_explanation 用 {"en":"...","priority":"medium"}，只修已有讲解。remove_explanation 用 null。set_priority 用字符串 high 或 medium。
add_sense 或 add_expression 用 {"source":"L数字","definition":{"en":"...","zh":"..."},"examples":[{"en":"...","zh":"..."}]}，n 选目标词元的一个原义。须有直接朗文来源且确未覆盖，按增补权限选操作及目标词元。句型由程序保留。复合词要查独立目标，compiledMeanings 才是实际成品证据，不能自动归属时用 manual 或 defer。单个词位的斜杠并列形式共用原题，只交一次 L，例句用实际形式。已有义范围补足优先改释义。不得合并、拆分、删除、移动原义或改变词性。
需结构重组、词元层变更或其它超出能力的操作用 manual，值为中文建议，n 用相关义或全词0。仅在确有必要时使用。"""


def overlap_field(field):
    # Archived v2/v3 reports numbered example hits from one.
    if field.startswith("example "):
        return f"examples[{int(field.split()[1])-1}].en"
    return field


def issues_for(doc, report, audit):
    validate_audit({k: audit[k] for k in ("findings", "decisions")},
                   len(list(entries(doc))), report, version=audit["version"], doc=doc)
    if audit["headword"] != doc["headword"] or report["headword"] != doc["headword"]:
        raise ValueError("审核词头不符")
    issues = {f"F{i}": {k: v for k, v in row.items() if k != "qualityPriority"}
              for i, row in enumerate(audit["findings"], 1)}
    overlap = {r["id"]: r for r in report["overlap"]}
    for key, value in audit["decisions"].items():
        action, level = value[:2]
        if action in ("covered", "elsewhere", "supplement", "omit", "keep"):
            continue
        r = overlap.get(key, {})
        n = value[5] if len(value) == 6 else r.get("sense", 0)
        reason, suggestion = value[2:4] if audit["version"] == 2 else value[3:5]
        issues[key] = dict(n=n, field=overlap_field(r.get("field", "sense")), action=action,
                           level=level, evidence=[key], reason=reason, suggestion=suggestion)
    return issues


def task(doc, report, issues):
    final = deepcopy(product(doc))
    for i, (*_, sense) in enumerate(entries(final), 1):
        sense["n"] = i
    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    hits = [dict(r, field=overlap_field(r["field"])) for r in report["overlap"]]
    return "\n".join([QUALITY, RULES, "原稿", compact(final), materials(doc),
                      "原书重合及跨条线索", compact(dict(overlap=hits, crossReferences=report.get("crossReferences", []), blind=report.get("blind"))),
                      "增补权限（按词元编号，补丁 n 仍用该词元内原义序）", compact(dict(addition_options(doc))),
                      "待裁意见", compact(issues)])


def validate_plan(value, word, issues):
    if (not isinstance(value, dict) or value.keys() != {"headword", "decisions", "patches", "risks"}
            or value["headword"] != word or not isinstance(value["risks"], list)
            or not all(isinstance(x, str) for x in value["risks"])):
        raise ValueError("检查词头和四个顶层字段")
    decisions, patches = value["decisions"], value["patches"]
    if not isinstance(decisions, dict) or decisions.keys() != issues.keys() or not isinstance(patches, dict):
        raise ValueError(f"必须逐一裁定 {list(issues)}，patches 是对象")
    refs = {p: [] for p in patches}
    for key, row in decisions.items():
        if not isinstance(row, list) or len(row) != 4:
            raise ValueError(f"{key} 须为四项数组")
        action, priority, reason, ids = row
        if (action not in ("accept", "partial", "reject", "defer") or priority not in PRIORITIES
                or not isinstance(reason, str) or not reason.strip() or not isinstance(ids, list)
                or not all(isinstance(p, str) and p in patches for p in ids)
                or len(set(ids)) != len(ids) or bool(ids) != (action in ("accept", "partial"))):
            raise ValueError(f"{key} 裁定、理由或补丁引用不符")
        for p in ids:
            refs[p].append(key)
    for key, patch in patches.items():
        if (not refs[key] or not re.fullmatch("P[1-9][0-9]*", key) or not isinstance(patch, list)
                or len(patch) != 3 or not isinstance(patch[0], str) or type(patch[1]) is not int):
            raise ValueError(f"{key} 缺少关联或格式错误")
        op, n, value = patch
        if op == "manual" and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{key} manual 必须写明具体处理建议")
        targets = {issues[k]["n"] for k in refs[key]}
        if op != "manual" and 0 not in targets and n not in targets:
            raise ValueError(f"{key} 修改第 {n} 义，关联意见 {refs[key]} 仅指向 {sorted(targets)}。"
                             "只修改指定义项，未获授权的邻义改动移至 risks，不要直接改换补丁义序。")
    return refs
