"""Selection, publication and Git boundaries without network or real dictionaries."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_mode_b import OX, LM, body
from extract_structure import extract
from word_v4 import build, prepare, read, write
from publish_dictionary import publish, publish_group
from random3000 import load_groups, select
from oxford3000_batch.group_cli import execute


class SelectionTests(unittest.TestCase):
    def test_last_batch_exhausts_candidates_and_checks_partial_group(self):
        def check(word):
            if word == "reject":
                raise ValueError("no senses")
        pool = [f"word{i}" for i in range(39)] + ["reject"]
        words, rejected = select(pool, 42, check, count=None)
        self.assertEqual(set(words), set(pool) - {"reject"})
        self.assertEqual(rejected, {"reject": "no senses"})
        with self.assertRaises(ValueError):
            select(["reject"], 42, check, count=None)
        with self.assertRaises(ValueError):
            select(map(str, range(3001)), 42, check, count=None)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write(folder / "words.txt", "\n".join(words))
            write(folder / "groups/001.txt", "\n".join(words[:30]))
            write(folder / "groups/002.txt", "\n".join(words[30:]))
            with self.assertRaises(ValueError):
                load_groups(folder)
            write(folder / "selection.json", dict(remaining=True, selected=39, candidates=40, rejected=rejected))
            self.assertEqual(load_groups(folder), {1: words[:30], 2: words[30:]})
            write(folder / "groups/002.txt", "\n".join(words[30:-1]))
            with self.assertRaises(ValueError):
                load_groups(folder)
            write(folder / "groups/002.txt", "\n".join(words[30:]))
            write(folder / "groups/003.txt", "unexpected")
            with self.assertRaises(ValueError):
                load_groups(folder)

    def test_reproducible_random_groups_and_replacements(self):
        def check(w):
            if int(w) < 100:
                raise ValueError("no senses")
        pool = list(map(str, range(3100)))
        words, rejected = select(pool, 42, check)
        self.assertEqual(set(words), set(pool[100:]))
        self.assertEqual((words, rejected), select(reversed(pool), 42, check))
        self.assertNotEqual(words[:30], select(pool, 43, check)[0][:30])
        self.assertTrue(rejected)
        with self.assertRaises(ValueError):
            select(pool[:200], 42, check)

    def test_delegated_job_separates_instructions_and_word_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cfg = SimpleNamespace(model="test-model", reasoning_effort="medium")
            replies = [SimpleNamespace(word=w, key=f"{i:02}", prompt=f"common\ninput-{w}")
                       for i, w in enumerate(("alpha", "beta"), 1)]
            with patch("oxford3000_batch.group_cli.subprocess.run") as call:
                call.return_value = subprocess.CompletedProcess([], 0, '{"type":"turn.completed"}', "")
                info, _, reason = execute(folder, 1, "build", cfg, replies, delegate=True)
            self.assertIsNone(reason)
            self.assertTrue(info["delegated"])
            self.assertIn("子代理", call.call_args.kwargs["input"])
            self.assertNotIn("input-alpha", call.call_args.kwargs["input"])
            self.assertIn("common", (folder / "task.txt").read_text())
            self.assertEqual((folder / "in/02.txt").read_text(), "input-beta")


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "dictionary"
        self.work = self.root / "work"
        self.final = self.work / "final"
        for book, html in (("oaldpe", OX), ("ldoce6", LM)):
            with closing(sqlite3.connect(self.root / (book + ".sqlite"))) as db:
                extract(db, book, [(b"test", html.encode())])
                db.commit()
        prepare(self.final, "test", self.root)
        build(self.final, "test", reply=dict(lexemes=[dict(senses=[body("试"), body("测")],
                                             expressions=[dict(senses=[body("试探")])])]))
        write(self.final / "reports/test.json", dict(headword="test", adopted=[], held={}, blocked=[]))
        self.entry = read(self.final / "dictionary/test.json")

    def test_dry_run_idempotent_and_conflicts(self):
        target = self.dest / "test.json"
        self.assertEqual(publish(self.work, self.dest, dry_run=True), [target])
        self.assertFalse(self.dest.exists())
        write(self.dest / "keep.json", {})
        publish(self.work, self.dest)
        self.assertEqual(publish(self.work, self.dest), [])
        write(target, dict(self.entry, type="changed"))
        with self.assertRaises(ValueError):
            publish(self.work, self.dest)
        self.assertEqual(read(target)["type"], "changed")
        publish(self.work, self.dest, replace=True)
        self.assertEqual(read(target), self.entry)
        self.assertTrue((self.dest / "keep.json").exists())

    def test_entire_selection_checked_before_writing(self):
        with self.assertRaises(FileNotFoundError):
            publish(self.work, self.dest, ["test", "absent"])
        self.assertFalse(self.dest.exists())
        write(self.final / "dictionary/test.json", dict(self.entry, headword="other"))
        with self.assertRaises(ValueError):
            publish(self.work, self.dest)
        self.assertFalse(self.dest.exists())

    def test_git_only_commits_group_and_resumes(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()
        git("init", "-q", "-b", "main")
        git("config", "user.email", "test@example.invalid")
        git("config", "user.name", "Test")
        git("config", "commit.gpgsign", "false")
        git("commit", "--allow-empty", "-m", "initial")
        write(self.root / "other", "staged")
        git("add", "other")
        # Simulate an interrupted publish between git add and git commit.
        publish(self.work, self.dest)
        git("add", "dictionary/test.json")
        with patch("publish_dictionary.ROOT", self.root):
            rev = publish_group(self.work, 1, ["test"])
            self.assertEqual(git("show", "--name-only", "--format=", rev), "dictionary/test.json")
            self.assertEqual(git("diff", "--cached", "--name-only"), "other")
            self.assertEqual(publish_group(self.work, 1, ["test"]), rev)
            write(self.dest / "test.json", {})
            with self.assertRaises(ValueError):
                publish_group(self.work, 1, ["test"])
