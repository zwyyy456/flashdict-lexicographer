# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Build paired FlashDict MDX/MDD 2.0 files. Set MDICT_ANALYSIS to the
MdictKit mdict-analysis directory for independent read-back verification.
"""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from html import escape, unescape
import json
import os
from pathlib import Path
import re
import shutil
from struct import pack
import sys
import tempfile
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import zlib

from export_editorial import filename, ASSETS
from export_html import _collect_verb_forms
from mode_b import entries
from render_v4 import render
from word_v4 import FINAL, ROOT

OUT = ROOT / "work/mdx-v2"
src = ROOT / "dictionary"
reader = Path(os.environ.get("MDICT_ANALYSIS", Path.home() / "code/swift/MdictKit/mdict-analysis"))


def asset(name):
    return (ASSETS / name).read_text(encoding="utf8")


def css():
    # Keep Gemini's desktop and compact TOC styles, scoped to the dictionary.
    def select(s):
        start = 0
        parts = []
        while (i := s.find("{", start)) != -1:
            name = s[start:i].strip()
            j, level = i + 1, 1
            while level:
                level += (s[j] == "{") - (s[j] == "}")
                j += 1
            decl = s[i+1:j-1].strip()
            if name.startswith(("@supports", "@media")):
                decl = select(decl)
            elif name.startswith(":root") and "#" not in name:
                name = name.replace(":root", ".flashdict-mdx")
            elif name.startswith("aside"):
                name = ", ".join(".flashdict-mdx " + x.strip() for x in name.split(","))
            elif not name.startswith(".fd-dict"):
                decl = ""
            if decl:
                parts.append(name + "{" + decl + "}")
            start = j
        assert not s[start:].strip()
        return "".join(parts)

    def text(name):
        return re.sub(r"/\*.*?\*/", "", asset(name), flags=re.S)

    rules = text("entry.css") + select(text("reader.css")) + text("mdx.css")
    # The iframe height is the entire article, even for a two-line entry.
    # Keep the width breakpoint, but use screen height for landscape phones.
    rules = rules.replace("(orientation: landscape) and (max-height: 540px)",
                          "(max-device-height: 540px)")
    rules = re.sub(r"\s+", " ", rules)
    rules = re.sub(r"\s*([{};,])\s*", r"\1", rules).strip()
    assert all(k in rules for k in ["--fd-serif:", ".sense-title", ".card-context",
                                    "prefers-color-scheme", "aside .meaning.grouped"])
    assert "url(" not in rules and "</style" not in rules
    return rules


# Use the same labels and menu icon as the standalone reader. Populate links
# at export time, so the host can navigate even with dictionary JS disabled.
labels = asset("reader.js").split("const posLabels = {", 1)[1].split("};", 1)[0]
POS = {k.strip('"'): v for k, v in re.findall(r'("[^"]+"|\w+): "([^"]+)"', labels)}
assert POS["verb"] == "动词" and POS["phrasal verb"] == "短语动词"
ASIDE = asset("reader.html").split("<aside hidden>", 1)[1].split("</aside>", 1)[0]
ASIDE = "<aside>" + ASIDE.replace("<details open>", "<details>").replace("</nav>", "{links}</nav>") + "</aside>"
START = '<link rel="stylesheet" href="flashdict.css"><div class="flashdict-mdx">'
SCRIPT = '<script src="flashdict.js"></script>'


def resources():
    return {r"\flashdict.css": css().encode(), r"\flashdict.js": asset("mdx.js").encode()}


def outline(html):
    """Mirror reader.js on render_v4's escaped, balanced markup. Link the
    actual rendered IDs, including numbering gaps left by phrase senses.
    """
    article = ET.fromstring(html)
    lexemes = article.findall('./*[@class="lexeme"]')
    positions = [lex.findtext('.//*[@class="pos"]') for lex in lexemes]
    totals, seen = Counter(positions), Counter()
    rows = []
    targets = []

    def jump(node, label, kind, number=""):
        key = node.attrib["id"]
        targets.append(key)
        text = escape(label)
        prefix = f"<span>{escape(number)}</span> " if number else ""
        rows.append(f'<a class="{kind}" href="entry://#{key}" data-target="{key}" '
                    f'title="{text}">{prefix}{text}</a>')

    for lex, pos in zip(lexemes, positions, strict=True):
        label = " / ".join(POS.get(p, p) for p in re.split(r",\s*", pos))
        if totals[pos] > 1:
            seen[pos] += 1
            ipa = lex.findtext('.//*[@class="lexeme-title"]//*[@class="ipa"]')
            label += " " + (ipa or str(seen[pos]))
        jump(lex, label, "part")
        groups = []
        for child in lex:
            if child.get("class") == "sense":
                groups.append(("", [child]))
            elif child.get("class") == "sense-group":
                groups.append((child.findtext('.//*[@class="group-heading"]'),
                               child.findall('./*[@class="sense"]')))
        if sum(len(senses) for _, senses in groups) > 1:
            for heading, senses in groups:
                grouped = heading and len(senses) >= 2
                if grouped:
                    parts = [p.strip() for p in heading.split("　") if p.strip()]
                    title = parts[-1] if len(parts) > 1 and re.search("[一-鿿]", parts[-1]) else heading.strip()
                    rows.append(f'<h4 class="toc-group" title="{escape(heading)}">{escape(title)}</h4>')
                for sense in senses:
                    jump(sense, sense.findtext('.//*[@class="def-zh"]'),
                         "meaning grouped" if grouped else "meaning",
                         sense.findtext('.//*[@class="sense-number"]'))
        phrases = lex.findall('.//*[@class="expression"]')
        if phrases:
            rows.append("<h3>短语与习语</h3>")
            for phrase in phrases:
                jump(phrase, phrase.findtext('.//*[@class="expression-text"]'), "phrase")
    if len(targets) < 2:
        return ""
    return ASIDE.format(links="".join(rows))


def wrap(html):
    nav = outline(html)
    script = SCRIPT if nav or 'class="form"' in html else ""
    return START + nav + html + script + "</div>"


def block(raw):
    return pack("<I", 2) + pack(">I", zlib.adler32(raw)) + zlib.compress(raw, 6)


def write_v2(path, keys, emit, headword_count=None):
    # MDX v2 uses 64-bit counts and offsets. Keep each HTML record in one block.
    mdd = path.suffix.lower() == ".mdd"
    key_encoding = "utf-16le" if mdd else "utf-8"
    terminator = b"\0\0" if mdd else b"\0"

    def keyinfo(k):
        return pack(">H", len(k) // len(terminator)) + k + terminator

    header = ET.Element(
        "Library_Data" if mdd else "Dictionary",
        GeneratedByEngineVersion="2.0", RequiredEngineVersion="2.0",
        Encrypted="0", Encoding="UTF-16" if mdd else "UTF-8",
        Format="" if mdd else "Html", CreationDate=date.today().isoformat(),
        Compact="No", Compat="No", KeyCaseSensitive="No", StripKey="No", Title="FlashDict",
        Description="FlashDict CSS and JavaScript" if mdd else
                    f"FlashDict 英汉学习词典 · {headword_count} 个正式词头 · 配套 FlashDict.mdd",
        DataSourceFormat="106", StyleSheet="", RegisterBy="", RegCode="")
    h = (ET.tostring(header, encoding="unicode") + "\r\n\0").encode("utf-16le")
    keymeta, keyblocks = bytearray(), bytearray()
    record_info, records = bytearray(), bytearray()
    pending, hashes = [], {}
    nblock = key_size = offset = 0
    with tempfile.TemporaryFile(dir=path.parent) as spool:
        def flush_keys():
            nonlocal key_size, nblock
            raw = b"".join(pack(">Q", start) + k + terminator for k, start in pending)
            comp = block(raw)
            keymeta.extend(pack(">Q", len(pending)) + keyinfo(pending[0][0]) +
                           keyinfo(pending[-1][0]) + pack(">QQ", len(comp), len(raw)))
            keyblocks.extend(comp)
            nblock += 1
            pending.clear()
            key_size = 0

        def flush_records():
            comp = block(records)
            spool.write(comp)
            record_info.extend(pack(">QQ", len(comp), len(records)))
            records.clear()

        for i, word in enumerate(keys, 1):
            assert word and word.strip() == word and "\0" not in word
            k = word.encode(key_encoding)
            # MDD values are raw files. Only MDX text gets a trailing NUL.
            data = emit(word) if mdd else emit(word).encode()
            assert mdd or b"\0" not in data
            size = len(k) + 8 + len(terminator)
            if key_size + size > 8192 and pending:
                flush_keys()
            if len(records) + len(data) + (not mdd) > 131072 and records:
                flush_records()
            pending.append((k, offset))
            key_size += size
            records.extend(data)
            if not mdd:
                records.append(0)
            offset += len(data) + (not mdd)
            hashes[word] = sha256(data).digest()
            if i % 10000 == 0:
                print("已打包", i, flush=True)
        if pending:
            flush_keys()
        if records:
            flush_records()
        info = block(keymeta)
        kh = pack(">5Q", nblock, len(keys), len(keymeta), len(info), len(keyblocks))
        with path.open("wb") as f:
            f.write(pack(">I", len(h)) + h + pack("<I", zlib.adler32(h)))
            f.write(kh + pack(">I", zlib.adler32(kh)))
            f.write(info)
            f.write(keyblocks)
            f.write(pack(">4Q", len(record_info) // 16, len(keys), len(record_info), spool.tell()))
            f.write(record_info)
            spool.seek(0)
            shutil.copyfileobj(spool, f)
    return nblock, len(record_info) // 16, hashes


def docs():
    for p in sorted(src.glob("*.json")):
        obj = json.loads(p.read_bytes())
        assert p.name == filename(obj["headword"])
        yield obj


def norm(v):
    return re.sub(r"\s*(?:\((?:especially )?(?:American|British) English\)|（美式拼写；lustre 为英式拼写）)$",
                  "", v).strip()


def sortkey(k):
    return k.lower().encode(), k.encode()


def verify(obj, heads, hashes):
    assert obj._version == 2.0 and obj.header[b"RequiredEngineVersion"] == b"2.0"
    assert obj._encrypt == 0 and len(obj) == len(hashes)
    nlinks = nredir = ntoc = nanchors = 0
    for w, (name, record) in zip(hashes, obj.items(), strict=True):
        assert name.decode() == w and hashes[w] == sha256(record).digest(), w
        s = record.decode()
        if s.startswith("@@@LINK="):
            assert s[8:] in heads and w not in heads, w
            nredir += 1
            continue
        assert s.startswith(START) and s.endswith("</div>") and 'class="fd-dict entry"' in s, w
        assert (SCRIPT in s) == ("<aside>" in s or 'class="form"' in s), w
        ids = re.findall(r' id="([^"]+)"', s)
        targets = re.findall(r' href="entry://#([^"]+)"', s)
        assert len(ids) == len(set(ids)), w
        assert len(targets) == len(set(targets)) and set(targets) <= set(ids), w
        assert targets == re.findall(r' data-target="([^"]+)"', s), w
        if "s2" in ids or "e1" in ids or "l2" in ids:
            assert len(targets) >= 2 and SCRIPT in s and "<aside>" in s, w
        else:
            assert not targets and "<aside>" not in s, w
        ntoc += bool(targets)
        nanchors += len(targets)
        for target in re.findall(r'href="([^"]*)"', s[len(START):]):
            if target.startswith("entry://#"):
                continue
            assert target.startswith("entry://") and unquote(unescape(target[8:])) in hashes, (w, target)
            nlinks += 1
    return dict(links=nlinks, redirects=nredir, choices=len(hashes) - len(heads) - nredir,
                tocEntries=ntoc, tocLinks=nanchors, checkedRecords=len(hashes))


def main():
    if not __debug__:
        raise RuntimeError("MDX verification requires assertions enabled")
    sys.path.insert(0, str(reader))
    from readmdict import MDD, MDX

    OUT.mkdir(parents=True, exist_ok=True)
    heads, aliases, counts = set(), defaultdict(set), {}
    files = resources()
    for d in docs():
        w = d["headword"]
        assert w not in heads
        heads.add(w)
        for v in d.get("variants", []):
            aliases[norm(v)].add(w)
        for lex in d["lexemes"]:
            for forms in lex.get("inflections", {}).values():
                for form in forms:
                    aliases[norm(form["text"])].add(w)
    lower = {w.lower(): w for w in sorted(heads)}
    aliases = {k: v for k, v in aliases.items() if k and k.lower() not in lower}
    verbs = _collect_verb_forms(docs())
    keys = sorted(heads | set(aliases), key=sortkey)

    def link(k):
        t = k if k in heads else (lower.get(k.lower()) or (k if k in aliases else None))
        return "entry://" + quote(t, safe="") if t else None

    def render_data(w):
        if w not in heads:
            targets = sorted(aliases[w], key=sortkey)
            if len(targets) == 1:
                return "@@@LINK=" + targets[0]
            options = " · ".join(f'<a href="{link(t)}">{escape(t)}</a>' for t in targets)
            return (START + f'<article class="fd-dict entry"><h1 class="headword">{escape(w)}</h1>'
                    f'<div class="related-senses">相关词头　{options}</div></article></div>')
        obj = json.loads((src / filename(w)).read_bytes())
        FINAL.validate(obj)
        html = render(obj, link=link, verb_forms=verbs)
        counts[w] = sum(1 for _ in entries(obj))
        assert html.count('class="def-en"') == html.count('class="def-zh"') == counts[w], w
        return wrap(html)

    print("正式词头", len(heads), "检索入口", len(keys), flush=True)
    dest = OUT / "FlashDict.mdx"
    with tempfile.TemporaryDirectory(dir=OUT) as staging:
        tmp = Path(staging) / dest.name
        mdd = tmp.with_suffix(".mdd")
        write_v2(mdd, sorted(files), files.__getitem__)
        library = MDD(str(mdd))
        assert library._version == 2.0 and library.header[b"RequiredEngineVersion"] == b"2.0"
        assert not library._encrypt and {k.decode(): v for k, v in library.items()} == files
        kb, rb, hashes = write_v2(tmp, keys, render_data, len(heads))
        print("正在回读成品", flush=True)
        stats = verify(MDX(str(tmp)), heads, hashes)
        bundle = tmp.with_suffix(".zip")
        with ZipFile(bundle, "w") as archive:
            for path in (tmp, mdd):
                archive.write(path, path.name)
        with ZipFile(bundle) as archive:
            assert archive.testzip() is None
        report = dict(engine="2.0", required="2.0", encoding="UTF-8", encrypted=False,
                      headwords=len(heads), senses=sum(counts.values()), keys=len(keys),
                      keyBlocks=kb, recordBlocks=rb, bytes=tmp.stat().st_size,
                      sha256=sha256(tmp.read_bytes()).hexdigest(),
                      mdd=dict(engine="2.0", bytes=mdd.stat().st_size, keys=sorted(files),
                               sha256=sha256(mdd.read_bytes()).hexdigest()),
                      totalBytes=tmp.stat().st_size + mdd.stat().st_size,
                      reader="MdictKit/mdict-analysis/readmdict.py", **stats)
        os.replace(mdd, dest.with_suffix(".mdd"))
        os.replace(tmp, dest)
        os.replace(bundle, dest.with_suffix(".zip"))
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
