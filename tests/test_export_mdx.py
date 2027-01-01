from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from export_mdx import resources, outline, wrap
from render_v4 import render
from word_v4 import ROOT, read


def article(word):
    return render(read(ROOT / "dictionary" / (word + ".json")), link=lambda w: "entry://" + w)


class MdxOutlineTests(unittest.TestCase):
    def test_short_entry_and_threshold(self):
        self.assertEqual(outline(article("abacus")), "")
        nav = ET.fromstring(outline(article("payola")))
        self.assertEqual([a.get("href") for a in nav.iter("a")],
                         ["entry://#l1", "entry://#s1", "entry://#s2"])

    def test_run_hierarchy_and_direct_links(self):
        body = article("run")
        root = ET.fromstring(body)
        nav = ET.fromstring(outline(body))
        targets = [a.get("data-target") for a in nav.iter("a")]
        self.assertEqual(len(targets), len(set(targets)))
        self.assertTrue(nav.findall(".//h4[@class='toc-group']"))
        self.assertEqual(nav.find(".//a").text, "动词")
        for a in nav.iter("a"):
            key = a.get("data-target")
            self.assertEqual(a.get("href"), "entry://#" + key)
            target = root.find(f".//*[@id='{key}']")
            self.assertIsNotNone(target)
            if key.startswith("s"):
                self.assertEqual(a.get("title"), target.findtext('.//*[@class="def-zh"]'))
            if key.startswith("e"):
                self.assertEqual(a.get("title"), target.findtext('.//*[@class="expression-text"]'))
                for sense in target.findall('.//*[@class="sense"]'):
                    self.assertNotIn(sense.get("id"), targets)
        self.assertIn("s20", targets)
        self.assertIn("e3", targets)
        self.assertIn("l2", targets)
        packaged = wrap(body)
        self.assertIn(body, packaged)
        self.assertIn('href="flashdict.css"', packaged)
        self.assertIn('src="flashdict.js"', packaged)
        self.assertNotIn("<style>", packaged)
        self.assertNotIn("IntersectionObserver", packaged)
        self.assertEqual(set(resources()), {r"\flashdict.css", r"\flashdict.js"})


if __name__ == "__main__":
    unittest.main()
