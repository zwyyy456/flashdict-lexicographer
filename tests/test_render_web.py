from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_html
import render_v4
from word_v4 import ROOT, read


class RenderWebTests(unittest.TestCase):
    def test_fragment_mode_unchanged_contract(self):
        doc = read(ROOT / "dictionary" / "run.json")
        frag = render_v4.render(doc)
        self.assertNotIn('id="s1"', frag)
        self.assertNotIn("badge-level", frag)
        self.assertNotIn("expressions-heading", frag)
        self.assertNotIn("patterns-more", frag)

    def test_badges_translation_tiers_and_dedup(self):
        payola = read(ROOT / "dictionary" / "payola.json")
        html = render_v4.render(payola, link=lambda w: w + ".html")
        self.assertIn("<span>不可数</span><span>北美</span><span>非正式</span>", html)
        self.assertIn("<span>不可数</span><span>尤美</span><span>非正式</span>", html)

        acc = read(ROOT / "dictionary" / "account%20for.json")
        html_acc = render_v4.render(acc, link=lambda w: w + ".html")
        # Oxford3000 on senseGroup should not be duplicated on child sense badges.
        s1 = html_acc.split('id="s1"', 1)[1].split('id="s2"', 1)[0]
        self.assertIn('<span class="badge-level">B2</span>', s1)
        self.assertNotIn('<span class="badge-level">Oxford3000</span>', s1)

    def test_relations_labels_grouping_and_plain_targets(self):
        amount = read(ROOT / "dictionary" / "amount.json")
        html = render_v4.render(amount, link=lambda w: None)
        self.assertIn('<span class="rel-label">短语动词</span><span class="rel-plain">amount to</span>', html)

        doc = {
            "schemaVersion": 4, "headword": "demo", "type": "word",
            "lexemes": [{
                "pos": "noun",
                "senses": [{
                    "definition": {"en": "a demo", "zh": "示例"},
                    "examples": [{"en": "This is a demo.", "zh": "这是一个示例。"}],
                    "relations": [
                        {"type": "synonym", "text": "alpha"},
                        {"type": "synonym", "text": "beta"},
                        {"type": "antonym", "text": "omega"},
                    ],
                }],
            }],
        }
        html_rel = render_v4.render(doc, link=lambda w: f"{w}.html" if w != "beta" else None)
        self.assertIn(
            '<span class="rel-group"><span class="rel-label">同义词</span>'
            '<a href="alpha.html">alpha</a> · <span class="rel-plain">beta</span></span>'
            '<span class="rel-group"><span class="rel-label">反义词</span>'
            '<a href="omega.html">omega</a></span>',
            html_rel,
        )

    def test_collocation_slot_simplification_and_patterns_folding(self):
        abate = read(ROOT / "dictionary" / "abate.json")
        html_abate = render_v4.render(abate, link=lambda w: w + ".html")
        self.assertIn('<span class="slot">常作主语</span>', html_abate)
        self.assertNotIn("collocation-long", html_abate)

        run = read(ROOT / "dictionary" / "run.json")
        html_run = render_v4.render(run, link=lambda w: w + ".html")
        s20 = html_run.split('id="s20"', 1)[1].split('id="s21"', 1)[0]
        # Patterns must stay before examples and fold extra patterns beyond 3.
        self.assertLess(s20.index('class="patterns"'), s20.index('class="examples"'))
        self.assertIn('<details class="patterns-more"><summary>其余 3 个句型</summary>', s20)
        self.assertIn('<h3 class="expressions-heading">短语与习语</h3>', html_run)

    def test_phrasal_verb_and_expression_highlighting(self):
        account = read(ROOT / "dictionary" / "account.json")
        account_for = read(ROOT / "dictionary" / "account%20for.json")
        vforms = export_html._collect_verb_forms([account])
        html = render_v4.render(account_for, link=lambda w: w + ".html", verb_forms=vforms)
        self.assertIn("<mark class=\"target\">accounts for</mark>", html)
        self.assertIn("<mark class=\"target\">accounted for</mark>", html)

        align = read(ROOT / "dictionary" / "align.json")
        align_with = read(ROOT / "dictionary" / "align%20yourself%20with.json")
        vforms2 = export_html._collect_verb_forms([align])
        html2 = render_v4.render(align_with, link=lambda w: w + ".html", verb_forms=vforms2)
        self.assertIn('<mark class="target">aligned</mark> herself <mark class="target">with</mark>', html2)

    def test_export_indexes_embedded_phrases_and_static_anchors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            export_html.export(ROOT / "dictionary", out, ["run", "amount"], False)
            cat = (out / "catalog.js").read_text(encoding="utf8")
            self.assertIn("window.flashDictWords=", cat)
            self.assertIn("window.flashDictPhrases=", cat)
            self.assertIn('"in the long run"', cat)
            run_html = (out / "entries" / "run.html").read_text(encoding="utf8")
            self.assertIn('id="e1"', run_html)


if __name__ == "__main__":
    unittest.main()
