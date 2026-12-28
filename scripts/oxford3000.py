"""Export the four embedded Oxford 3000 lists for batch.py, preserving source rows."""
import argparse
from contextlib import closing
import csv
from pathlib import Path
import sqlite3


PREFIX = "@wordlists_oxford3000-5000_dataset=english&list=ox3000&level="


def records(db):
    for level in ("a1", "a2", "b1", "b2"):
        rows = db.execute("""
            SELECT li.id, a.head, json_extract(a.attrs, '$.href'), pos.value
            FROM pages p JOIN nodes li ON li.id BETWEEN p.first_id AND p.last_id
            LEFT JOIN nodes a ON a.parent_id=li.id AND a.tag='a'
            LEFT JOIN nodes pos ON pos.parent_id=li.id AND pos.cls='pos'
            WHERE p.lookup=? AND li.tag='li' ORDER BY li.id
        """, (PREFIX + level,))
        seen = set()
        for node, word, target, pos in rows:
            if node in seen or not (word and target and pos):
                raise ValueError(f"无法唯一解析 Oxford 3000 {level} 节点 {node}")
            seen.add(node)
            # Prefer the displayed spelling. Some links (e.g. mission) point
            # to an unrelated entry. The modal is filed under its full form.
            head = "ought to" if (word, target) == ("ought", "entry://ought-to") else word
            yield level, word, target, pos, head
        if not seen:
            raise ValueError(f"缺少 Oxford 3000 {level} 词表")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[1]
                        / "work/structured_vocabulary/oaldpe.sqlite")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = list(records(db))
    words = list(dict.fromkeys(r[-1] for r in rows))
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "oxford3000.tsv").open("x", encoding="utf8", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(["level", "word", "target", "pos", "headword"])
        writer.writerows(rows)
    (args.output / "words.txt").write_text("".join(w + "\n" for w in words), encoding="utf8")
    print(f"{len(rows)} 条词表记录，{len(words)} 个词头")


if __name__ == "__main__":
    main()
