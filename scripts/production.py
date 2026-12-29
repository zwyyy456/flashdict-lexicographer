"""Assemble a versioned release from frozen batches, including cross-entry work."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy
import sys

from export_editorial import MissingLexeme, connect, filename, word_draft
from followup import resolve
from llm import Usage, make_client
from mode_b import entries, product
from publish_dictionary import verified
from quality_report import summarize, verify_publication
from review_queue import collect, digest, refresh, rows
from word_v4 import ROOT, publish, read, write


def frozen(work, words):
    expected = {filename(w) for w in words}
    for folder in ("editorial", "final/editorial", "final/dictionary", "final/reports"):
        if {p.name for p in (work / folder).glob("*.json")} != expected:
            raise ValueError(f"{work / folder} 与整批词表不符")
    result = summarize(work)
    if result["counts"]["finalizedWords"] != len(words) or result["recheck"].get("pending"):
        raise ValueError("尚有未定稿或未经独立复核的词条")
    return collect(work)


def has_entry(db, word):
    with closing(connect(db / "oaldpe.sqlite")) as ox, closing(connect(db / "ldoce6.sqlite")) as lm:
        try:
            word_draft(ox, lm, word)
        except MissingLexeme:
            return False
    return True


def locate(cases, doc, owner):
    """Rebase original issue ordinals after the editor has inserted new senses."""
    if not cases:
        return
    senses = [s for *_, s in entries(doc)]
    indices = {digest(s["source"]): n for n, s in enumerate(senses, 1)}
    original = None
    for case in cases.values():
        if case.get("local"):
            n = int(case["detail"]["编号或义序"])
            case["targets"] = [n]
            case["original"] = senses[n-1]
        for issue in case.get("issues", []):
            if issue["字段"] not in ("definition", "example", "explanation", "originality", "en", "zh"):
                continue
            n = int(issue["原义序"])
            if n:
                if original is None:
                    base = read(owner / "editorial" / filename(doc["headword"]))
                    original = [digest(s["source"]) for *_, s in entries(base)]
                case.setdefault("targets", []).append(indices[original[n-1]])


def settle(work, out, dictionary, items, results, links, versions, model):
    """Pass every decision through the same version checks as manually imported events."""
    first, last = [], []
    for key, item in items.items():
        word = item["word"]
        if item["stage"] == "本轮略过":
            first.append(dict(id=key, action="skip", reason=item["category"]))
            continue
        plan, checks, sources = results[word]
        if (word, key) in links:
            target, task, why, evidence = links[word, key]
            _, proof, cited = results[target]
            _, reason, n = proof[task]
            cite = results[target][0][task][2]
            url = cited[task][cite-1]["url"]
            first.append(dict(id=key, action="expand", targets=[target], reason=why, evidence=evidence))
            last.append(dict(id=key, action="complete", published={target: versions[target]},
                             reason=f"{target} 第{n}义，{reason}", evidence=url))
            continue
        action, reason, cite, _ = plan[key]
        evidence = sources[key][cite-1]["url"] if cite else "本地两书与正文对照"
        keep = action == "keep"
        research = keep or item["stage"] == "先查证"
        if research:
            first.append(dict(id=key, action="research", reviewer=model, scope=word, evidence=evidence,
                              outcome="建议保留" if keep else "建议修订", reason=reason))
        last.append(dict(id=key, action="retain" if keep else "adjudicate" if research else "fix",
                         reason=checks[key][1], evidence=evidence, digest=versions[word]))
    # On resume don't append another intermediate event to a completed history.
    ledger = out / "ledger.json"
    prior = {r["event"]["id"]: r for r in read(ledger)["history"]} if ledger.exists() else {}
    start = [e for e in first if e != prior.get(e["id"], {}).get("research")
             and e != prior.get(e["id"], {}).get("plan")]
    refresh(work, out, dictionary, events=start)
    summary = refresh(work, out, dictionary, events=last)
    if rows(out / "pending.tsv") or summary["records"] != len(items):
        raise ValueError(f"{work} 仍有未结案事项")
    return summary


def route_cases(items, cases, link):
    for key, item in items.items():
        word, stage = item["word"], item["stage"]
        record = item["records"][0]
        if stage == "另行补编":
            link(word, key, record["raw"]["关联"], item["note"], record["raw"]["编号或义序"])
        elif stage != "本轮略过":
            cases[word][key] = dict(question=item["note"], issues=record["issues"],
                                    detail=record["raw"], local=item["category"] == "原创性复核")


def produce(args, settings, run):
    if args.dry_run or not getattr(args, "codex", False):
        return _produce(args, settings, run)
    # The upstream group runner may have launched the rolling workers separately.
    # Keep their checkpoint writes and whole-batch replay mutually exclusive.
    import fcntl
    with (args.work / ".retry.lock").open("a") as retry, (args.work / ".rolling.lock").open("a") as lock:
        fcntl.flock(retry, fcntl.LOCK_EX)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _produce(args, settings, run)


def _produce(args, settings, run):
    words = [*args.headwords]
    if args.words:
        words.extend(args.words.read_text(encoding="utf-8-sig").splitlines())
    words = list(dict.fromkeys(w.strip() for w in words if w.strip()))
    if not words:
        raise ValueError("请指定完整批次词表")
    root = args.work
    release = root / "release"
    rolling = root / "rolling/plan.json"
    incremental = getattr(args, "codex", False) and rolling.is_file()
    if incremental and read(rolling)["words"] != digest(words):
        raise ValueError("滚动处理清单与当前批次不一致")
    db = args.db or ROOT / "work/structured_vocabulary"
    stages = ["build", *(["explain", "quiz"] if args.teaching else []), "audit", "edit", "recheck", "finalize"]
    if args.dry_run:
        plan = " → ".join(stages) if args.action == "produce" else "已有定稿"
        print(f"{len(words)} 词，{plan} → 查证、修订、补编、验收 → {release}")
        return 0

    usage = Usage()
    receipt = release / "closure.json"
    if receipt.is_file() and read(receipt).get("words") != words:
        raise ValueError("结案目录已有不同批次，请另建工作目录")

    def status(state, **data):
        write(receipt, dict(state=state, words=words, followupUsage=usage.report(settings.pricing), **data))

    def core(work, batch, initial=False):
        opts = copy(args)
        opts.work, opts.headwords, opts.words = work, batch, None
        opts.resume = args.resume or not initial
        scope = work / "scope.txt"
        write(scope, "\n".join(batch) + "\n")
        opts.scope = scope
        for stage in stages:
            opts.action = stage
            status("running", phase=stage, batch=str(work.relative_to(root)))
            if run(opts, settings):
                raise ValueError(f"{work} 的 {stage} 未完成，请用 --resume 续跑")

    batches, owners, cases, links, results = {}, {}, defaultdict(dict), {}, {}
    versions, proofs, failures = {}, {}, {}
    dest = release / "final"
    client = None

    def link(word, key, target, why, evidence):
        if not target or target == word or target != " ".join(target.split()):
            raise ValueError(f"{word} 补编目标不符")
        task = "C" + digest([word, key])[:16]
        links[word, key] = target, task, why, evidence
        cases[target][task] = dict(coverage=True, origin=word, question=why, evidence=evidence)

    def register(work, batch):
        items = frozen(work, batch)
        batches[work] = items
        owners.update(dict.fromkeys(batch, work))
        refresh(work, work / "closure", dest / "dictionary")
        route_cases(items, cases, link)

    def process(word):
        owner = owners[word]
        name = filename(word)
        cost = Usage()
        try:
            if owner:
                doc = read(owner / "final/editorial" / name)
                report = read(owner / "final/reports" / name)
            else:
                doc = dict(schemaVersion=4, type="word", headword=word, lexemes=[])
                report = dict(headword=word, adopted=[], held={}, blocked=[])
            tasks = {k: dict(case) for k, case in cases.get(word, {}).items()}
            locate(tasks, doc, owner)
            updated, plan, check, evidence = resolve(doc, tasks, db, client, cost,
                                                      release / "jobs" / name[:-5])
            entry = product(updated)
            write(dest / "editorial" / name, updated)
            publish(dest, entry)
            report = dict(report, followup=plan, verification=check, sources=evidence)
            write(dest / "reports" / name, report)
            verify_publication(dest, name[:-5], updated)
            return (plan, check, evidence), digest(entry), digest([updated, report]), cost, None
        except Exception as exc:
            return None, None, None, cost, str(exc)[:500]

    status("running")
    try:
        if args.action == "produce":
            core(root, words, True)
        register(root, words)
        dirty = set(words)
        while dirty or cases.keys() - owners.keys():
            missing = sorted(cases.keys() - owners.keys())
            if len(owners) + len(missing) > len(words) + args.max_extra:
                raise ValueError("补编数超过 --max-extra 上限，未结案")
            if missing:
                normal = [w for w in missing if has_entry(db, w)]
                if incremental:
                    if args.teaching:
                        from oxford3000_batch.early_extras import compile_extras
                        unfinished = [w for w in normal if not (
                            release / "batches" / digest([w])[:16] / "final/reports" / filename(w)).is_file()]
                        for start in range(0, len(unfinished), 30):
                            group = unfinished[start:start+30]
                            complete = compile_extras(root, group, db, args.index, 0, print)
                            if set(group) != complete:
                                raise ValueError(f"补编未通过，需续跑 {sorted(set(group) - complete)}")
                    for word in normal:
                        work = release / "batches" / digest([word])[:16]
                        if not (work / "final/reports" / filename(word)).is_file():
                            core(work, [word])
                        register(work, [word])
                elif normal:
                    work = release / "batches" / digest(normal)[:16]
                    core(work, normal)
                    register(work, normal)
                for word in missing:
                    owners.setdefault(word, None)
                dirty.update(missing)
                dirty.update(w for w in cases if w in owners and w in results and cases[w].keys() != results[w][0].keys())
            if not client and any(cases.get(w) for w in dirty):
                client = make_client(args, settings)
            pending = sorted(dirty)
            dirty.clear()
            status("running", phase="followup", total=len(owners), checked=len(versions))
            with ThreadPoolExecutor(max_workers=settings.concurrency) as pool:
                for word, (result, version, proof, cost, error) in zip(pending, pool.map(process, pending)):
                    for k, v in vars(cost).items():
                        setattr(usage, k, getattr(usage, k) + v)
                    if error is not None:
                        failures[word] = error
                        versions.pop(word, None)
                    else:
                        failures.pop(word, None)
                        results[word], versions[word] = result, version
                        proofs[filename(word)] = proof
                    if cases.get(word) or error or len(versions) % 50 == 0:
                        status("running", phase="followup", total=len(owners), checked=len(versions), failures=failures)
                        print(f"[{len(versions)}/{len(owners)}] 验收 {word} {error or '通过'}", flush=True)
            for word in pending:
                if word in failures:
                    continue
                plan, check, notes = results[word]
                for key, (action, why, cite, changes) in plan.items():
                    prior = links.get((word, key))
                    if prior:
                        if action != "target" or changes[0] != prior[0]:
                            raise ValueError(f"{word} 补编归属不一致")
                    elif action == "target":
                        link(word, key, changes[0], why, notes[key][cite-1]["url"])
                        dirty.add(changes[0])
        if failures:
            raise ValueError(f"{len(failures)} 词未通过，详见 {receipt}。{next(iter(failures.values()))}")
        if set(versions) != owners.keys() or {p.name for p in (dest / "dictionary").glob("*.json")} != {
                filename(w) for w in versions}:
            raise ValueError("交付清单与实际成品不一致")
        for word, version in versions.items():
            name = filename(word)
            if digest(verified(dest, name, proof=proofs[name])) != version:
                raise ValueError(f"{word} 成品版本变化")
        counts = Counter()
        for work, items in batches.items():
            summary = settle(work, work / "closure", dest / "dictionary", items, results, links, versions, settings.model)
            counts.update(summary["status"])
        dependencies = defaultdict(list)
        for (word, key), (target, *_) in links.items():
            dependencies[word].append(target)
        status("closed", versions=versions, proofs=proofs, dependencies=dependencies,
               outcomes=dict(counts), extra=len(versions)-len(words),
               batches=[str(w.relative_to(root)) for w in batches])
        print(f"已结案 {len(versions)} 词，{dict(counts)}，见 {receipt}")
        return 0
    except Exception as exc:
        status("pending", error=str(exc)[:500], failures=failures)
        print(str(exc)[:500], file=sys.stderr)
        return 1
