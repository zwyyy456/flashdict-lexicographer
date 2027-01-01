"""One v4 headword per task. Only a validated reply becomes source.json."""
from contextlib import closing, nullcontext
from copy import deepcopy
import hashlib
import json

from jsonschema import ValidationError

from export_editorial import connect, filename
from mode_b import author_text, entries, product
from proofread import audit, quiz_task, review, save_findings, score
from audit_contract import VERSION, validate_audit
from quality import QUALITY
from word_v4 import EDITORIAL, FINAL, build, cross_hints, parse_json, prepare, publish, read, write


def explain(exc):
    if isinstance(exc, ValidationError):
        if exc.validator == "additionalProperties" and exc.schema.get("properties"):
            return f"{exc.json_path} 可用字段 {sorted(exc.schema['properties'])}，{exc.message}"[:500]
        return f"{exc.json_path}: {exc.message}"[:500]
    return str(exc)[:500]


def fingerprint(prompt):
    return hashlib.sha256(prompt.encode()).hexdigest()


def generate(client, usage, prompt, folder, accept, *, preflight=None, on_reject=None):
    """Checkpoint the response before validation. A repair sees only this word."""
    pending = folder / "pending.json"
    question = {"role": "user", "content": prompt}
    messages = [question]
    digest = fingerprint(prompt)
    origin = dict(model=client.settings.model, effort=client.settings.reasoning_effort)
    for attempt in range(client.settings.repair_retries + 1):
        if pending.exists():
            saved = read(pending)
            if saved["prompt"] != digest:
                raise ValueError(f"题面已变化，请先归档 {pending}")
            if any(saved.get(k) != v for k, v in origin.items()):
                raise ValueError(f"待处理回稿的模型或推理强度不符或缺失，请使用原配置或先归档 {pending}")
            text = saved["text"]
        else:
            if attempt:
                usage.repairs += 1
            text = client.complete(messages, usage)
            write(pending, dict(prompt=digest, text=text, **origin))
        try:
            value = parse_json(text)
            if preflight:
                value = preflight(value, attempt < client.settings.repair_retries)
            result = accept(value)
        except (ValueError, ValidationError) as exc:
            why = explain(exc)
            write(folder / "rejected.json", dict(error=why, text=text, prompt=digest, **origin))
            pending.unlink()
            if on_reject:
                on_reject(why)
            if attempt == client.settings.repair_retries:
                raise ValueError(f"回稿校验失败，{why}") from None
            messages = [question, {"role": "assistant", "content": text},
                        {"role": "user", "content": f"校验失败，{why}。仅修正相关错误，保留其余内容，重新返回完整纯 JSON。"}]
        else:
            pending.unlink()
            return result


def editorial(path, word):
    doc = read(path)
    EDITORIAL.validate(doc)
    if doc["headword"] != word:
        raise ValueError("词头和文件不符")
    return doc


def compile_word(work, word, db, index, resume, client, usage):
    path = work / "editorial" / filename(word)
    job = work / "jobs" / path.stem
    author = job / "author.txt"
    source = job / "source.json"
    output = work / "dictionary" / path.name
    if resume and path.exists():
        doc = editorial(path, word)
        if output.exists() or any("definition" in sense for *_, sense in entries(doc)):
            final = product(doc)
            FINAL.validate(final)
            preview = work / "preview"
            files = [path.stem + ".html", path.stem + ".fragment.html",
                     "entry.css", "flashdict_simple_extract_spec.js"]
            if output.exists():
                if read(output) != final:
                    raise ValueError("底稿与成品不一致，请检查后使用 publish")
                if all((preview / name).is_file() for name in files):
                    return dict(status="skipped")
            if client is None:
                return dict(status="prepared")
            publish(work, final)
            return dict(status="published")
        if source.exists():
            if client is None:
                return dict(status="prepared")
            _, used = build(work, word)
            return dict(status="built", additions=len(used))
        if not author.exists():
            # prepare may have stopped between writing the editorial and the prompt.
            with (closing(connect(db / "oaldpe.sqlite")) as ox,
                  closing(connect(index)) if index else nullcontext() as links):
                write(author, author_text(doc, list(cross_hints(doc, ox, links))))
    else:
        with closing(connect(index)) if index else nullcontext() as links:
            prepare(work, word, db, links)
    prompt = author.read_text(encoding="utf8")
    if f"词头 {word}" not in prompt.splitlines():
        raise ValueError("题面与词头不符，请核对 author.txt")
    prompt = prompt.replace("输出纯 JSON 至 source.json", "直接返回纯 JSON", 1)
    coverage = work / "coverage" / path.name
    if coverage.is_file():
        prompt += "\n以下只供查重，不是来源。勿据此增义或套用同组特有义。" + json.dumps(read(coverage), ensure_ascii=False)
        if not doc.get("longman"):
            prompt += f"\n仅按牛津原序交 {sum(1 for _ in entries(doc))} 义，不填 source。"
        else:
            prompt += "\n只有获准增补的朗文义才填 source，须用题中具体 L 编号。"
    if client is None:
        return dict(status="prepared", prompt_chars=len(prompt))
    _, used = generate(client, usage, prompt, job / "build",
                       lambda reply: build(work, word, reply=reply, core_only=True))
    return dict(status="built", additions=len(used))


TEACHER_PROMPT = QUALITY + "\n" + """跳过已有 explanation、正文存疑或无具体误用风险的义项。只用一句 A2–B1 英文指出可迁移的关键区别，不复述例句、引入新义或泛化限制。
易读反、误解角色、非字面义、意图或句型含义用 high。语气、语域、搭配易误用时用 medium。
仅返回 JSON 数组，如 [{"n":2,"en":"…","priority":"medium"}]，无需追加返回 []。"""


def teacher_text(final):
    """Number published senses in display order, without editorial evidence."""
    context = deepcopy(final)
    for n, (_, _, _, sense) in enumerate(entries(context), 1):
        sense["n"] = n
    return TEACHER_PROMPT + "\n" + json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def add_explanations(doc, rows):
    if not isinstance(rows, list):
        raise ValueError("教师讲解应为 JSON 数组")
    updated = deepcopy(doc)
    senses = [s for *_, s in entries(updated)]
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"n", "en", "priority"}:
            raise ValueError("讲解每项必须且只能包含 n、en、priority")
        if row["priority"] not in ("high", "medium"):
            raise ValueError("priority 必须为 high 或 medium，低价值讲解请直接省略")
        n, text = row["n"], row["en"]
        if type(n) is not int or not 1 <= n <= len(senses):
            raise ValueError(f"n 必须是 1 到 {len(senses)} 的整数")
        sense = senses[n - 1]
        if "explanation" in sense:
            raise ValueError(f"第 {n} 义已有讲解或重复提交")
        if not isinstance(text, str) or not any(c.isascii() and c.isalpha() for c in text):
            raise ValueError("en 必须是非空英文讲解")
        sense["explanation"] = {"en": text.strip(), "priority": row["priority"]}
    EDITORIAL.validate(updated)
    FINAL.validate(product(updated))
    return updated


def explain_word(work, word, db, index, resume, client, usage):
    path = work / "editorial" / filename(word)
    folder = work / "jobs" / path.stem / "explain"
    output = work / "dictionary" / path.name
    result = folder / "result.json"
    doc = editorial(path, word)
    final = product(doc)
    FINAL.validate(final)
    prompt = teacher_text(final)
    digest = fingerprint(prompt)
    saved = read(result) if result.exists() else None
    published = read(output)
    if resume and saved and saved["after"] == digest:
        # If interrupted after writing editorial, finish the same publication locally.
        if published != final and fingerprint(teacher_text(published)) != saved["before"]:
            raise ValueError("底稿与成品不一致，请先核对并 publish")
        if published != final or (folder / "publishing.json").exists():
            if client is None:
                return dict(status="prepared")
            publish(work, final)
            (folder / "publishing.json").unlink(missing_ok=True)
            return dict(status="published")
        return dict(status="skipped")
    if published != final:
        raise ValueError("底稿与成品不一致，请先核对并 publish")
    if not any("explanation" not in s for *_, s in entries(doc)):
        return dict(status="skipped")
    if client is None:
        write(folder / "prompt.txt", prompt)
        return dict(status="prepared", prompt_chars=len(prompt))

    def accept(rows):
        updated = add_explanations(doc, rows)
        after = fingerprint(teacher_text(product(updated)))
        write(result, dict(before=digest, after=after, rows=rows))
        return updated, len(rows)

    if resume and saved and saved["before"] == digest:
        updated = add_explanations(doc, saved["rows"])
        count = len(saved["rows"])
    else:
        write(folder / "prompt.txt", prompt)
        updated, count = generate(client, usage, prompt, folder, accept)
    if read(path) != doc or read(output) != final:
        raise ValueError("生成期间词条已变更，未应用讲解")
    if count:
        write(folder / "publishing.json", dict(before=digest))
        write(path, updated)
        publish(work, product(updated))
        (folder / "publishing.json").unlink()
    return dict(status="explained", explanations=count)


def quiz_word(work, word, db, index, resume, client, usage):
    path = work / "editorial" / filename(word)
    doc = editorial(path, word)
    FINAL.validate(product(doc))
    if sum(1 for _ in entries(doc)) < 2:
        return dict(status="skipped")
    folder = work / "blind" / path.stem
    if (folder / "answers.json").exists():
        if not resume:
            raise FileExistsError("该次反选已有答案，请先归档或使用 --resume")
        result = review(work, doc, "score")
        return dict(status="skipped", differences=len(result["wrong"]))
    prompt, options, questions = quiz_task(doc)
    write(folder / "questions.txt", prompt)
    if client is None:
        return dict(status="prepared", prompt_chars=len(prompt))

    def accept(answers):
        result = score(answers, options, questions)
        if read(path) != doc or (folder / "answers.json").exists():
            raise RuntimeError("反选期间底稿或答案已变化")
        write(folder / "answers.json", answers)
        write(work / "checks" / (path.stem + ".score.json"), result)
        return dict(status="quizzed", differences=len(result["wrong"]))

    return generate(client, usage, prompt, work / "jobs" / path.stem / "quiz", accept)


def audit_word(work, word, db, index, resume, client, usage, *, scope=None):
    path = work / "editorial" / filename(word)
    doc = editorial(path, word)
    FINAL.validate(product(doc))
    evidence = audit(work, doc, db, index, scope)
    checks = work / "checks"
    prompt = (checks / (path.stem + ".audit.txt")).read_text(encoding="utf8")
    count = sum(1 for _ in entries(doc))
    findings = checks / (path.stem + ".findings.json")
    digest = fingerprint(prompt)
    if resume and findings.exists():
        saved = read(findings)
        if (saved.get("prompt") == digest and saved.get("version") == VERSION
                and saved.get("editorial") == hashlib.sha256(path.read_bytes()).hexdigest()
                and (client is None or (saved.get("model"), saved.get("effort")) ==
                     (client.settings.model, client.settings.reasoning_effort))):
            validate_audit({k: saved.get(k) for k in ("findings", "decisions")}, count, evidence, doc=doc)
            return dict(status="skipped")
    if client is None:
        return dict(status="prepared", prompt_chars=len(prompt))

    def accept(reply):
        return save_findings(work, doc, evidence, prompt, reply, client.settings.model,
                             client.settings.reasoning_effort)

    return generate(client, usage, prompt, work / "jobs" / path.stem / "audit", accept)
