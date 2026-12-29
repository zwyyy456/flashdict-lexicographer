from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from review_queue import collect, digest, read, refresh, route, rows, table, write


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.out = self.work / "tracking"
        self.dictionary = self.work / "dictionary"
        self.entry = dict(schemaVersion=4, type="word", headword="test",
                          lexemes=[dict(pos="noun", senses=[dict(definition=dict(en="a check", zh="检查"),
                                                                  examples=[dict(en="A test.", zh="一项测试。")])])])
        write(self.work / "final/dictionary/test.json", self.entry)
        write(self.work / "final/reports/test.json", dict(held=["P1", "P2"]))
        table(self.work / "reports/issues.tsv", "词头 编号 字段 等级 补丁 定稿 依据".split(), [
            ["test", "F1", "usage", "improve", "P1", "保留原稿", "润色"],
            ["test", "F2", "definition", "error", "P2", "保留原稿", "缺少条件"],
            ["test", "F3", "sense", "verify", "", "", "不确定"]])
        self.queue = self.work / "reports/queue.tsv"
        table(self.queue, "词头 类型 编号或义序 关联 复核依据".split(), [
            ["test", "recheck", "P1", "same", "效果相同"],
            ["test", "recheck", "P2", "worse", "仍有错误"],
            ["test", "defer", "F3", "P0", "核实义界"],
            ["test", "manual", "P3", "F4", "结构"],
            ["test", "supplement", "L1", "test out", "独立短语"],
            ["test", "supplement", "L2", "test out", "补充用法"]])

    def refresh(self, *events):
        return refresh(self.work, self.out, self.dictionary, events=events)

    def test_safe_routing_and_one_word_with_multiple_cases(self):
        items = collect(self.work)
        self.assertEqual([v["category"] for v in items.values()],
                         ["等效改稿已回退", "改稿回退，原问题待修", "潜在缺义", "人工结构调整", "跨条覆盖", "跨条覆盖"])
        self.assertEqual(route(items["Q001"]["records"][0]["raw"], False, [])[0], "先查证")
        data = self.queue.read_bytes()
        close = dict(id="Q001", action="skip", reason="原文可保留")
        self.refresh(close)
        self.refresh(close)
        self.assertEqual(self.queue.read_bytes(), data)
        self.assertEqual(len(read(self.out / "ledger.json")["history"]), 1)
        self.assertEqual(len(rows(self.out / "pending.tsv")), 5)
        with self.assertRaises(ValueError):
            self.refresh(dict(close, id="Q002"))
        self.queue.write_text(self.queue.read_text().replace("效果相同", "更差"))
        with self.assertRaisesRegex(ValueError, "变化"):
            self.refresh()

    def test_curated_groups_must_account_for_every_original_record(self):
        from review_queue import SOURCES
        path = self.work / "analysis.tsv"
        header = "队列序号 事项号 词头 记录来源 编号或义序 原关联 原队列理由 建议 问题 处理意见".split()
        source = rows(self.queue)
        data = [[i, f"Q{min(i,5):03}", r["词头"], SOURCES[r["类型"]], r["编号或义序"],
                 r["关联"], r["复核依据"], "另行补编" if i >= 5 else "先查证", "核对", "复核"]
                for i, r in enumerate(source, 1)]
        table(path, header, data)
        groups = collect(self.work, path)
        self.assertEqual(len(groups), 5)
        self.assertEqual([r["index"] for r in groups["Q005"]["records"]], [5, 6])
        table(path, header, data[:-1])
        with self.assertRaisesRegex(ValueError, "序号"):
            collect(self.work, path)
        data[-1][6] = "理由已变"
        table(path, header, data)
        with self.assertRaisesRegex(ValueError, "原始记录"):
            collect(self.work, path)

    def test_repairs_require_published_change_and_reopen_on_drift(self):
        path = self.dictionary / "test.json"
        write(path, self.entry)
        event = dict(id="Q002", action="fix", digest=digest(self.entry), reason="补齐", evidence="第1义")
        with self.assertRaisesRegex(ValueError, "未修订"):
            self.refresh(event)
        updated = dict(self.entry, variants=["Test"])
        write(path, updated)
        self.refresh(dict(event, digest=digest(updated)))
        self.assertEqual(self.refresh()["status"]["已修订"], 1)
        write(path, self.entry)
        self.assertEqual(self.refresh()["status"]["词条已变化，待复核"], 1)

    def test_research_is_separate_and_does_not_publish(self):
        case = dict(id="Q003", action="research", reviewer="独立查证", evidence="词典条目",
                    scope="名词", outcome="建议修订", reason="独立用法成立")
        with self.assertRaises(ValueError):
            self.refresh(dict(case, evidence=""))
        self.refresh(case)
        self.assertEqual(rows(self.out / "research.tsv")[0]["状态"], "待裁定")
        self.assertFalse(self.dictionary.exists())
        with self.assertRaises(ValueError):
            self.refresh(dict(case, action="fix"))

    def test_expansion_deduplicates_targets_but_retains_origin(self):
        events = [dict(id=k, action="expand", targets=["test out"], reason="独立短语")
                  for k in ("Q005", "Q006")]
        with self.assertRaises(ValueError):
            self.refresh(*events, events[0])
        self.assertFalse((self.out / "ledger.json").exists())
        self.assertEqual(self.refresh(*events)["targets"], 1)
        self.assertEqual(rows(self.out / "expansion.tsv")[0]["事项号"], "Q005,Q006")
        self.assertEqual((self.out / "targets.txt").read_text(), "test out\n")

    def test_retention_needs_evidence_and_tracks_the_reviewed_version(self):
        path = self.dictionary / "test.json"
        write(path, self.entry)
        decision = dict(id="Q003", action="retain", evidence="词典", reason="证据仅限短语",
                        digest=digest(self.entry))
        with self.assertRaisesRegex(ValueError, "查证"):
            self.refresh(decision)
        self.refresh(dict(id="Q003", action="research", reviewer="复核人", scope="单词",
                          evidence="词典", outcome="证据不足", reason="仅见短语"))
        with self.assertRaisesRegex(ValueError, "版本"):
            self.refresh(dict(decision, digest="old"))
        self.refresh(decision)
        self.assertEqual(self.refresh(decision)["status"]["已保留"], 1)
        self.assertEqual(read(self.out / "research-tasks.json"), [])
        write(path, dict(self.entry, variants=["Test"]))
        self.assertEqual(self.refresh()["status"]["词条已变化，待复核"], 1)

    def test_expansion_needs_verified_versions_of_all_planned_targets(self):
        other = dict(self.entry, headword="test out")
        path = self.dictionary / "test%20out.json"
        write(path, other)
        self.refresh(dict(id="Q005", action="expand", targets=["test out", "test"], reason="补齐"))
        done = dict(id="Q005", action="complete", reason="已逐义查验", evidence="例句对照",
                    published={"test out": digest(other)})
        with self.assertRaisesRegex(ValueError, "全部补编"):
            self.refresh(done)
        done["published"]["test"] = digest(self.entry)
        write(self.dictionary / "test.json", self.entry)
        self.refresh(done)
        self.assertEqual(self.refresh(done)["status"]["已补编"], 1)
        self.assertEqual(len(read(self.out / "ledger.json")["history"]), 2)
        self.assertTrue(all(r["进度"] == "已补编" for r in rows(self.out / "expansion.tsv")))
        write(path, dict(other, variants=["Test out"]))
        self.assertEqual(self.refresh()["status"]["词条已变化，待复核"], 1)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.refresh(done)

    def test_adjudication_preserves_evidence_and_checks_linked_entry(self):
        other = dict(self.entry, headword="test out")
        updated = dict(self.entry, relations=[dict(type="phrasal_verb", text="test out")])
        write(self.dictionary / "test.json", updated)
        path = self.dictionary / "test%20out.json"
        write(path, other)
        case = dict(id="Q003", action="research", reviewer="复核人", scope="短语动词",
                    evidence="独立来源", outcome="证据不足", reason="待核对")
        revise = dict(id="Q003", action="adjudicate", evidence="独立来源", reason="补充短语",
                      digest=digest(updated), linked={"test out": digest(other)})
        with self.assertRaisesRegex(ValueError, "独立查证"):
            self.refresh(revise)
        self.refresh(case)
        with self.assertRaisesRegex(ValueError, "独立查证"):
            self.refresh(revise)
        self.refresh(dict(case, outcome="建议修订", reason="已证实"))
        with self.assertRaisesRegex(ValueError, "独立查证"):
            self.refresh(dict(revise, evidence="另一个来源"))
        with self.assertRaisesRegex(ValueError, "关联词条"):
            self.refresh(dict(revise, linked={"test out": "old"}))
        self.refresh(revise)
        self.assertEqual(self.refresh(revise)["status"]["已修订"], 1)
        self.assertEqual(len(read(self.out / "ledger.json")["history"]), 3)
        record, = rows(self.out / "research.tsv")
        self.assertEqual((record["理由"], record["裁定"]), ("已证实", "补充短语"))
        write(path, dict(other, variants=["Test out"]))
        self.assertEqual(self.refresh()["status"]["词条已变化，待复核"], 1)
