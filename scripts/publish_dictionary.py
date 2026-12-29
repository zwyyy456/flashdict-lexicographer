# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Publish only verified final entries, never deleting unrelated headwords."""
import argparse
import difflib
import json
from pathlib import Path
import subprocess

from export_editorial import filename
from mode_b import product
from review_queue import digest
from word_v4 import ROOT, EDITORIAL, FINAL, read, write


def verified(final, name, *, proof=None):
    doc = read(final / "editorial" / name)
    EDITORIAL.validate(doc)
    entry = read(final / "dictionary" / name)
    FINAL.validate(entry)
    report = read(final / "reports" / name)
    if proof is not None and digest([doc, report]) != proof:
        raise ValueError(f"{name} 结案后底稿或复核证据已变化")
    if (filename(entry["headword"]) != name or report["headword"] != entry["headword"]
            or not {"adopted", "held", "blocked"} <= report.keys() or product(doc) != entry):
        raise ValueError(f"{name} 词头、定稿报告或底稿与成品不一致")
    return entry


def publish(work, destination, words=None, *, dry_run=False, replace=False):
    final = work / "final"
    receipt = work / "closure.json"
    expected = None
    if (work / "release/closure.json").exists():
        raise ValueError("请从已结案的 release 目录发布")
    if receipt.exists() or work.name == "release":
        manifest = read(receipt)
        if manifest["state"] != "closed":
            raise ValueError("批次尚未结案")
        expected = {filename(w): v for w, v in manifest["versions"].items()}
        if expected.keys() != {p.name for p in (final / "dictionary").glob("*.json")}:
            raise ValueError("结案后成品清单已变化")
    names = ([filename(w) for w in words] if words is not None else
             sorted(p.name for p in (final / "dictionary").glob("*.json")))
    if not names or len(set(names)) != len(names):
        raise ValueError("定稿清单为空或有重复词头")
    if destination.is_symlink():
        raise ValueError("拒绝写入符号链接目录")
    if expected is not None and words is not None:
        # A group can depend on a target from another group. Revalidate that
        # target without including it in this group's Git commit.
        queue = list(words)
        seen = set(queue)
        while queue:
            for target in manifest["dependencies"].get(queue.pop(), []):
                if target in seen:
                    continue
                name = filename(target)
                if digest(verified(final, name, proof=manifest["proofs"][name])) != expected[name]:
                    raise ValueError(f"{target} 补编版本已变化")
                seen.add(target)
                queue.append(target)
    changes, conflicts = {}, []
    for name in names:
        entry = verified(final, name, proof=manifest["proofs"][name] if expected is not None else None)
        if expected is not None and digest(entry) != expected.get(name):
            raise ValueError(f"{name} 结案后成品已变化")
        path = destination / name
        if path.is_symlink():
            raise ValueError(f"拒绝覆盖符号链接 {path}")
        if path.exists():
            if read(path) == entry:
                continue
            conflicts.append(name)
            print("".join(difflib.unified_diff(
                path.read_text(encoding="utf8").splitlines(True),
                (json.dumps(entry, ensure_ascii=False, indent=2) + "\n").splitlines(True),
                fromfile=str(path), tofile=str(final / "dictionary" / name))))
        else:
            print(f"+ {name}")
        changes[path] = entry
    if conflicts and not replace and not dry_run:
        raise ValueError(f"已有 {len(conflicts)} 个词条存在差异，本轮未写入")
    if not dry_run:
        for path, entry in changes.items():
            write(path, entry)
    print(f"新增 {len(changes)-len(conflicts)}，修订 {len(conflicts)}，相同 {len(names)-len(changes)}")
    return list(changes)


def publish_group(work, group, words):
    """Resume after interrupted publication or commit, on the original branch only."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    if git("branch", "--show-current") != "main":
        raise ValueError("自动提交仅在本次生产分支 main 执行")
    paths = ["dictionary/" + filename(w) for w in words]
    # A previous invocation may have stopped after adding new files. Never
    # include a change to a tracked entry or overwrite a user's staged edit.
    if (git("diff", "--name-only", "--", *paths)
            or git("diff", "--cached", "--no-renames", "--diff-filter=a", "--name-only", "--", *paths)):
        raise ValueError("本组正式词条存在未提交改动")
    existing = set(git("ls-tree", "-r", "--name-only", "HEAD", "--", *paths).splitlines())
    publish(work, ROOT / "dictionary", words)
    new = [p for p in paths if p not in existing]
    if new:
        git("add", "--", *new)
        git("commit", "--only", "-m", f"feat(dictionary): 收录随机词表第 {group:03} 组定稿", "--", *new)
    return git("rev-parse", "HEAD")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--words", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--replace", action="store_true", help="允许修订已有词条")
    args = parser.parse_args()
    words = args.words.read_text(encoding="utf-8-sig").splitlines() if args.words else None
    publish(args.work, ROOT / "dictionary", words, dry_run=args.dry_run, replace=args.replace)
