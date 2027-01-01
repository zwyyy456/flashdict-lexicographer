# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Build the offline FlashDict reader from published JSON. No editorial database needed."""
import argparse
from html import escape
import json
from pathlib import Path
from string import Template
from urllib.parse import quote, unquote

from export_editorial import ASSETS, filename
from render_v4 import render
from word_v4 import FINAL, ROOT, read, write


def _collect_verb_forms(docs_iter):
    forms = {}
    for doc in docs_iter:
        hw = doc["headword"]
        for lex in doc["lexemes"]:
            if lex["pos"] == "verb" or "verb" in lex["pos"].split(", "):
                bag = forms.setdefault(hw.lower(), {hw})
                bag.update(doc.get("variants", []))
                for items in lex.get("inflections", {}).values():
                    bag.update(it["text"] for it in items)
    return forms


def export(source, out, selected, fragments):
    paths = ([source / filename(word) for word in dict.fromkeys(selected)]
             if selected else list(source.glob("*.json")))
    if not paths or any(not p.is_file() for p in paths):
        raise ValueError(f"未找到词条，请核对 {source} 和指定词头。")
    if out.resolve() == source.resolve() or source.resolve() in out.resolve().parents:
        raise ValueError("输出目录须在正式 JSON 目录之外")
    # The percent escapes in dictionary filenames are literal filesystem characters.
    files = {unquote(p.stem): p for p in paths}
    if len(files) != len(paths):
        raise ValueError("文件名解码后有重复词头")
    words = sorted(files, key=lambda w: (w.casefold(), w))
    links = {w: quote(files[w].stem + ".html", safe="") for w in words}

    # Preload verb inflections for accurate phrasal-verb and idiom example highlighting.
    verb_forms = {}
    if selected:
        needed_verbs = set()
        for word in words:
            doc = read(files[word])
            if doc.get("type") == "phrasal_verb":
                needed_verbs.add(word.split()[0].lower())
            for lex in doc["lexemes"]:
                if lex["pos"] == "verb" or "verb" in lex["pos"].split(", "):
                    needed_verbs.add(word.lower())
                for expr in lex.get("expressions", []):
                    first = expr["text"].split()[0].lower()
                    if first.isalpha():
                        needed_verbs.add(first)
        extra_docs = []
        for v in needed_verbs:
            vp = source / filename(v)
            if vp.is_file():
                extra_docs.append(read(vp))
        verb_forms = _collect_verb_forms(extra_docs)
    else:
        for p in paths:
            doc = read(p)
            for lex in doc["lexemes"]:
                if lex["pos"] == "verb" or "verb" in lex["pos"].split(", "):
                    hw = doc["headword"]
                    bag = verb_forms.setdefault(hw.lower(), {hw})
                    bag.update(doc.get("variants", []))
                    for items in lex.get("inflections", {}).values():
                        bag.update(it["text"] for it in items)

    template = Template((ASSETS / "reader.html").read_text(encoding="utf8"))
    home = "apple" if "apple" in files else words[0]
    catalog = []
    phrases = []
    for i, word in enumerate(words):
        path = files[word]
        try:
            doc = read(path)
            if doc["headword"] != word or filename(word) != path.name:
                raise ValueError("词头与规范文件名不一致")
            FINAL.validate(doc)
        except Exception as exc:
            raise ValueError(f"{path} 无法导出，{exc}") from exc
        aliases = set(doc.get("variants", []))
        e_idx = 0
        for lex in doc["lexemes"]:
            aliases.update(form["text"] for forms in lex.get("inflections", {}).values() for form in forms)
            for expr in lex.get("expressions", []):
                e_idx += 1
                text = expr["text"]
                evars = sorted({v for v in expr.get("variants", []) if v.casefold() != text.casefold()})
                phrases.append([text, i, e_idx, evars] if evars else [text, i, e_idx])
        alias_list = sorted(aliases - {word})
        href = links[word]
        custom_href = "" if href == word + ".html" else href
        if alias_list:
            catalog.append([word, custom_href, alias_list])
        elif custom_href:
            catalog.append([word, custom_href])
        else:
            catalog.append([word])

        def page(root=False):
            prefix = "entries/" if root else ""

            def lookup(key):
                return prefix + links[key] if key in links else None

            def adjacent(index, title, arrow):
                if 0 <= index < len(words):
                    other = words[index]
                    return (f'<a href="{lookup(other)}" aria-label="{title} {escape(other)}">'
                            f'<span aria-hidden="true">{arrow}</span>{escape(other)}</a>')
                return "<span></span>"

            return template.substitute(
                title=escape(word), base="" if root else "../", prefix=prefix,
                article=render(doc, link=lookup, verb_forms=verb_forms),
                prev=adjacent(i - 1, "上一词", "←"), next=adjacent(i + 1, "下一词", "→"))

        write(out / "entries" / (path.stem + ".html"), page())
        if word == home:
            write(out / "index.html", page(root=True))
        if fragments:
            write(out / "fragments" / (path.stem + ".html"), render(doc))
        if (i + 1) % 2500 == 0:
            print(f"已转换 {i + 1:,} / {len(words):,}", flush=True)
    for asset in ("entry.css", "reader.css", "reader.js", "flashdict_simple_extract_spec.js"):
        write(out / asset, (ASSETS / asset).read_text(encoding="utf8"))
    write(
        out / "catalog.js",
        "window.flashDictWords=" + json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
        + ";\nwindow.flashDictPhrases=" + json.dumps(phrases, ensure_ascii=False, separators=(",", ":")) + ";\n",
    )
    print(f"已导出 {len(words):,} 个词条，{len(phrases):,} 条内嵌短语，入口为 {out / 'index.html'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("words", nargs="*", help="只导出指定词头，默认全部")
    parser.add_argument("--source", type=Path, default=ROOT / "dictionary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fragments", action="store_true", help="额外生成 FlashDict 嵌入片段")
    args = parser.parse_args()
    output = args.output or ROOT / "work" / ("html-sample" if args.words else "html")
    export(args.source, output, args.words, args.fragments)
