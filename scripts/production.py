"""Assemble a versioned release from frozen batches, including cross-entry work."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from copy import copy
from dataclasses import replace
import sys

import usage_report

from export_editorial import MissingLexeme, connect, filename, word_draft
from followup import ReplayMiss, indexed, resolve, strip_evidence_mode as legacy_cases
from llm import Usage, make_client
from mode_b import entries, product
from publish_dictionary import verified
from quality_report import summarize, verify_publication
from review_queue import collect, digest, refresh, rows
from word_v4 import ASSETS, ROOT, publish, read, write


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
            targets, task, why, evidence = links[word, key]
            reasons, urls = [], []
            for target in targets:
                decisions, proof, cited = results[target]
                _, reason, n = proof[task]
                cite = decisions[task][2]
                urls.append(indexed(cited[task], cite)["url"])
                reasons.append(f"{target} 第{n}义，{reason}")
            first.append(dict(id=key, action="expand", targets=targets, reason=why, evidence=evidence))
            last.append(dict(id=key, action="complete", published={t: versions[t] for t in targets},
                             reason="；".join(reasons), evidence=" ".join(urls)))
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


def evidence_mode(item, record):
    if item["category"] == "原创性复核":
        return "local"
    if item["category"] == "潜在缺义":
        return "web"
    return "auto"


def route_cases(items, cases, link):
    for key, item in items.items():
        word, stage = item["word"], item["stage"]
        record = item["records"][0]
        if stage == "另行补编":
            link(word, key, record["raw"]["关联"], item["note"], record["raw"]["编号或义序"])
        elif stage != "本轮略过":
            cases[word][key] = dict(question=item["note"], issues=record["issues"],
                                    detail=record["raw"], local=item["category"] == "原创性复核",
                                    evidence_mode=evidence_mode(item, record))


def ready_words(dirty, cases):
    """Let a pending source settle before its targets. Cycles still need a first pass."""
    ready = {word for word in dirty if not any(
        case.get("coverage") and case.get("origin") in dirty
        for case in cases.get(word, {}).values())}
    return sorted(ready or dirty)


def _reuse_preview(staged, dest, name, doc, entry):
    """The staged HTML is only an optimization. Its inputs and content must still match."""
    try:
        stamp = read(staged / "stamps" / name)
        files = [name[:-5] + suffix for suffix in (".html", ".fragment.html")]
        html = [(staged / "preview" / part).read_text(encoding="utf8") for part in files]
    except (OSError, ValueError):
        return False
    if stamp != {"stamp": digest([doc, entry, html])}:
        return False
    write(dest / "dictionary" / name, entry)
    for part, text in zip(files, html):
        write(dest / "preview" / part, text)
    for asset in ("entry.css", "flashdict_simple_extract_spec.js"):
        write(dest / "preview" / asset, (ASSETS / asset).read_text(encoding="utf8"))
    return True


def check_word(root, dest, owner, word, cases, db, client):
    """Replay one word against the caller's current cases. Never close a batch here."""
    name = filename(word)
    cost = Usage()
    try:
        if owner:
            doc = read(owner / "final/editorial" / name)
            report = read(owner / "final/reports" / name)
        else:
            doc = dict(schemaVersion=4, type="word", headword=word, lexemes=[])
            report = dict(headword=word, adopted=[], held={}, blocked=[])
        if doc["headword"] != word or report["headword"] != word:
            raise ValueError(f"{word} 底稿或定稿报告的词头不符")
        tasks = {k: dict(case) for k, case in cases.items()}
        locate(tasks, doc, owner)
        with usage_report.scope({word: dict(senses=sum(1 for _ in entries(doc)))}):
            updated, plan, check, evidence = resolve(doc, tasks, db, client, cost,
                                                      root / "release/jobs" / name[:-5])
        entry = product(updated)
        staged = root / "rolling/acceptance/staged"
        write(dest / "editorial" / name, updated)
        reused = (dest == root / "release/final" and staged.is_dir()
                  and _reuse_preview(staged, dest, name, updated, entry))
        if not reused:
            publish(dest, entry)
        # IDs can change between the group and whole-batch ledgers.
        report = dict(report, followup=plan, verification=check, sources=evidence)
        write(dest / "reports" / name, report)
        verify_publication(dest, name[:-5], updated)
        proof = digest([updated, report])
        version = digest(entry)
        if digest(verified(dest, name, proof=proof)) != version:
            raise ValueError(f"{word} 成品版本变化")
        if dest == staged:
            html = [(dest / "preview" / (name[:-5] + suffix)).read_text(encoding="utf8")
                    for suffix in (".html", ".fragment.html")]
            write(dest / "stamps" / name, {"stamp": digest([updated, entry, html])})
        return (plan, check, evidence), version, proof, cost, None
    except ReplayMiss:
        raise
    except Exception as exc:
        return None, None, None, cost, str(exc)[:500] or type(exc).__name__


def produce(args, settings, run):
    if args.dry_run or not getattr(args, "codex", False):
        return _produce(args, settings, run)
    # The upstream group runner may have launched the rolling workers separately.
    # Keep their checkpoint writes and whole-batch replay mutually exclusive.
    import fcntl
    with ((args.work / ".specialist.lock").open("a") as specialist,
          (args.work / ".acceptance.lock").open("a") as acceptance,
          (args.work / ".retry.lock").open("a") as retry,
          (args.work / ".rolling.lock").open("a") as lock):
        fcntl.flock(specialist, fcntl.LOCK_EX)
        fcntl.flock(acceptance, fcntl.LOCK_EX)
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

    if getattr(args, "codex", False):
        import cli_slots
        if not cli_slots.snapshot():
            cli_slots.configure(root)
        usage_report.configure(root)

    admission = root / "rolling/acceptance/plan.json"
    if args.action == "finish" and getattr(args, "codex", False) and admission.is_file():
        plan = read(admission)
        parallel = plan.get("parallel") if isinstance(plan, dict) else None
        if (type(parallel) is not int or not 1 <= parallel <= 20
                or plan != dict(words=digest(words), parallel=parallel)):
            raise ValueError("提前验收清单与当前批次或并发上限不一致")
        # The earlier queues have released all permits. Honor an explicit lower CLI cap.
        settings = replace(settings, concurrency=min(parallel, getattr(args, "concurrency", None) or parallel))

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

    def review_client():
        reviewer = make_client(args, settings)
        if getattr(args, "codex", False):
            from rolling import attach_researcher
            attach_researcher(reviewer)
        return reviewer

    def link(word, key, target, why, evidence):
        if not target or target == word or target != " ".join(target.split()):
            raise ValueError(f"{word} 补编目标不符")
        task = "C" + digest([word, key])[:16]
        targets, *_ = links.setdefault((word, key), ([], task, why, evidence))
        targets.append(target)
        cases[target][task] = dict(coverage=True, origin=word, question=why, evidence=evidence)

    def register(work, batch):
        items = frozen(work, batch)
        batches[work] = items
        owners.update(dict.fromkeys(batch, work))
        refresh(work, work / "closure", dest / "dictionary")
        route_cases(items, cases, link)

    def process(word, reviewer=None):
        return check_word(root, dest, owners[word], word, cases.get(word, {}), db, reviewer or client)

    def record(word, outcome):
        result, version, proof, cost, error = outcome
        for k, v in vars(cost).items():
            setattr(usage, k, getattr(usage, k) + v)
        if error is not None:
            failures[word] = error
            versions.pop(word, None)
            results.pop(word, None)
            proofs.pop(filename(word), None)
        else:
            failures.pop(word, None)
            results[word], versions[word] = result, version
            proofs[filename(word)] = proof
        if cases.get(word) or error or len(versions) % 50 == 0:
            status("running", phase="followup", total=len(owners), checked=len(versions), failures=failures)
            print(f"[{len(versions)}/{len(owners)}] 验收 {word} {error or '通过'}", flush=True)

    status("running")
    try:
        if args.action == "produce":
            core(root, words, True)
        register(root, words)
        dirty = set(words)
        deferred = set()
        routes = defaultdict(set)
        while dirty or deferred or cases.keys() - owners.keys():
            missing = sorted(cases.keys() - owners.keys())
            if len(owners) + len(missing) > len(words) + args.max_extra:
                raise ValueError("补编数超过 --max-extra 上限，未结案")
            if missing:
                normal = [w for w in missing if has_entry(db, w)]
                if incremental:
                    if args.teaching:
                        from oxford3000_batch.early_extras import compile_pending
                        unfinished = [w for w in normal if not (
                            release / "batches" / digest([w])[:16] / "final/reports" / filename(w)).is_file()]
                        if unfinished and not client:
                            client = review_client()
                        if unfinished:
                            status("running", phase="extras", checked=len(versions), failures=failures,
                                   total=len(owners) + len(missing), compiling=unfinished)
                            complete = compile_pending(root, unfinished, db, args.index, print,
                                                       limits=client.limits, parallel=settings.concurrency)
                            if set(unfinished) != complete:
                                raise ValueError(f"补编未通过，需续跑 {sorted(set(unfinished) - complete)}")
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
            # Drain signed receipts first. A later referral can complete a
            # target's case set before a new edit or search is needed.
            probing = incremental and bool(dirty)
            if not dirty:
                dirty, deferred = deferred, set()
            if not client and any(cases.get(w) for w in dirty):
                client = review_client()
            pending = ready_words(dirty, cases)
            dirty.difference_update(pending)
            deferred.difference_update(pending)
            reviewer = client
            if probing and client:
                reviewer = copy(client)
                reviewer.replay_only = True
            status("running", phase="followup", total=len(owners), checked=len(versions), failures=failures)
            with ThreadPoolExecutor(max_workers=settings.concurrency) as pool:
                # Persist completed words even when an earlier lookup is still waiting.
                tasks = {pool.submit(process, word, reviewer): word for word in pending}
                for task in as_completed(tasks):
                    word = tasks[task]
                    try:
                        record(word, task.result())
                    except ReplayMiss:
                        if not probing:
                            raise
                        deferred.add(word)
                        results.pop(word, None)
                        versions.pop(word, None)
                        proofs.pop(filename(word), None)
                        failures.pop(word, None)
            pending = [word for word in pending if word not in deferred]
            repairs = pending if incremental else [w for w in pending if "专项裁定" in failures.get(w, "")]
            if repairs and failures and client and getattr(args, "codex", False):
                from recovery import recover
                recover(root, repairs, cases, owners, failures, client, db, settings.concurrency,
                        lambda w, reviewer: record(w, process(w, reviewer)),
                        lambda attempt, remaining: status("running", phase="recovery", attempt=attempt,
                            remaining=remaining, total=len(owners), checked=len(versions), failures=failures))
            for word in pending:
                if word in failures:
                    continue
                plan, check, notes = results[word]
                for key, (action, why, cite, changes) in plan.items():
                    prior = links.get((word, key))
                    if prior:
                        if action != "target" or not set(prior[0]).issubset(changes):
                            raise ValueError(f"{word} 补编归属不一致")
                        if set(prior[0]) == set(changes) and prior[2:] == (why, notes[key][cite-1]["url"]):
                            continue
                        # A new brief or citation also changes the target's
                        # obligations, even when the headwords stay the same.
                        history = routes[word, key]
                        history.add(digest([sorted(prior[0]), *prior[2:]]))
                        if digest([sorted(changes), why, notes[key][cite-1]["url"]]) in history:
                            raise ValueError(f"{word} 补编范围反复变化，请核对互相引用的词条")
                        del links[word, key]
                    if action == "target":
                        for target in changes:
                            link(word, key, target, why, notes[key][cite-1]["url"])
                            dirty.add(target)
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
        for (word, key), (targets, *_) in links.items():
            dependencies[word].extend(targets)
        status("closed", versions=versions, proofs=proofs, dependencies=dependencies,
               outcomes=dict(counts), extra=len(versions)-len(words),
               batches=[str(w.relative_to(root)) for w in batches])
        print(f"已结案 {len(versions)} 词，{dict(counts)}，见 {receipt}")
        return 0
    except Exception as exc:
        status("pending", error=str(exc)[:500], failures=failures)
        print(str(exc)[:500], file=sys.stderr)
        return 1
