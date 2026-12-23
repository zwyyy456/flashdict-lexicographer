"""Offline replay of Terra's sources and Gemini's patches against their original inputs."""
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TESTS = Path(__file__).resolve().parent
DATA = TESTS / 'regression50'
sys.path.insert(0, str(TESTS.parent / 'scripts'))
import word
from validate import read


def expected_entry(stage, key, changes):
    """Apply only the known historical differences recorded in the first offline replay."""
    entry = read(stage / 'entries' / f'{key}.json')
    senses = {s['id']: s for g in entry['lexemes'] + entry['expressions'] for s in g['senses']}
    for item in changes['explicit_TI']:
        head, sid = item.split()
        if head == key:
            senses[sid]['grammar']['passive'] = 'allowed'
    for item in changes['duplicates_removed']:
        head, sid, phrase = item.split(' ', 2)
        if head == key:
            sense = senses[sid]
            pairs = sense['collocations']
            pairs.remove(next(pair for pair in pairs if pair['en'] == phrase))
            if not pairs:
                del sense['collocations']
    if key in changes['retired']:
        entry['retiredIds'] = changes['retired'][key]
    return entry


def html_targets(path):
    # Compare ordered card targets, including split highlights, without freezing CSS or page layout.
    return re.findall(r'data-(?:sense|example)-id="[^"]+"|<mark [^>]*data-form="[^"]+"[^>]*>[^<]*</mark>',
                      path.read_text(encoding='utf8'))


class Regression50(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = read(DATA / 'regression.json')
        cls.keys = sorted(path.stem for path in (DATA / 'facts').glob('*.json'))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        shutil.copytree(DATA / 'facts', 'facts')

    def check_output(self, stage, key, changes):
        actual = read(Path('entries', f'{key}.json'))
        self.assertEqual(expected_entry(stage, key, changes), actual, f'{key}: entry JSON')
        for suffix in ('.html', '.fragment.html'):
            page = Path('preview', key + suffix)
            targets = html_targets(stage / page)
            self.assertTrue(targets, str(page))
            self.assertEqual(targets, html_targets(page), str(page))

        word.audit(key)
        audit = Path('checks', f'{key}.audit.txt').read_text(encoding='utf8')
        for group in actual['lexemes'] + actual['expressions']:
            for sense in group['senses']:
                for example in sense['examples']:
                    self.assertIn(example['id'] + '(' + example['target']['form'] + ')', audit)
        # score checks that the live question text and ordering match the stored questions.
        word.reverse(key, True)
        score = Path('checks', f'{key}.json')
        self.assertEqual(read(stage / score), read(score), f'{key}: quiz scores and misses')

    def test_terra_build(self):
        self.assertEqual(len(self.keys), 50)
        stage = DATA / 'terra'
        changes = self.history['build']
        shutil.copytree(stage / 'blind', 'blind')
        for key in self.keys:
            with self.subTest(word=key), redirect_stdout(io.StringIO()):
                word.prepare(key)
                job = Path('jobs', key)
                author = (job / 'author.txt').read_text(encoding='utf8')
                self.assertEqual('异音提示' in author, key in changes['heteronyms'])
                shutil.copyfile(DATA / job / 'source.json', job / 'source.json')
                word.compile_one(key)
                self.check_output(stage, key, changes)

    def test_gemini_patch(self):
        stage = DATA / 'gemini'
        # Gemini edited published entries. Rebuilding from source would change legacy TI semantics.
        shutil.copytree(DATA / 'terra' / 'entries', 'entries')
        shutil.copytree(stage / 'patches', 'patches')
        shutil.copytree(stage / 'blind', 'blind')
        patched = {path.stem for path in Path('patches').glob('*.json')}
        self.assertEqual(len(patched), 48)
        self.assertEqual(patched, set(self.keys) - set(self.history['unchanged']))
        for key in self.keys:
            with self.subTest(word=key), redirect_stdout(io.StringIO()):
                if key in patched:
                    word.revise(key, patch=True)
                else:
                    word.publish(key, read(Path('entries', f'{key}.json')))
                self.check_output(stage, key, self.history['patch'])


if __name__ == '__main__':
    unittest.main()
