"""Frozen dev baseline. The holdout inventory is checked without generating any jobs."""
import hashlib
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE / 'evaluation50'
sys.path.insert(0, str(EVAL))
import replay
import compare


class Evaluation50(unittest.TestCase):
    def test_strata_and_isolation(self):
        seen = {p.stem for p in (HERE / 'regression50/facts').glob('*.json')}
        for split, size in [('dev', 8), ('holdout', 2)]:
            rows = replay.rows(EVAL / (split + '.tsv'))
            groups = ('basic', 'poly', 'large', 'function', 'edge')
            self.assertEqual(Counter(r['group'] for r in rows), dict.fromkeys(groups, size))
            for row in rows:
                self.assertNotIn(row['word'], seen)
                seen.add(row['word'])
                for field in ('core', 'phrases', 'grammar'):
                    points = row[field].split('|')
                    self.assertTrue(all(p.strip() for p in points), row)
                    self.assertEqual(len(points), len(set(points)), row)

    def test_same_inputs(self):
        a, b, c, d = [replay.word.read(EVAL / name / 'run.json')
                   for name in ('baseline-A', 'experiment-B', 'experiment-C', 'experiment-D')]
        hints = replay.word.read(EVAL / 'experiment-C/candidates.json')
        for key in ('skill', 'model', 'effort', 'cli', 'rubric_sha256'):
            self.assertEqual(a[key], b[key])
            self.assertEqual(b[key], c[key])
            self.assertEqual(c[key], d[key])
        self.assertEqual(a['words'].keys(), b['words'].keys())
        for key, left in a['words'].items():
            right = b['words'][key]
            self.assertEqual(left['facts'], right['facts'], key)
            self.assertNotEqual(left['calls']['author']['sha256'], right['calls']['author']['sha256'])
            treatment = c['words'][key]
            self.assertEqual(right['facts'], treatment['facts'], key)
            different = right['calls']['author']['sha256'] != treatment['calls']['author']['sha256']
            self.assertEqual(different, bool(hints[key]), key)
            self.assertEqual(treatment['facts'], d['words'][key]['facts'])
            for record in (left, right, treatment, d['words'][key]):
                self.assertEqual(set(record['calls']), {'author', 'quiz', 'audit'})
                for stage, call in record['calls'].items():
                    self.assertEqual((call['word'], call['stage'], call['tools'], call['exit']), (key, stage, 0, 0))

    def test_candidates(self):
        b, c = EVAL / 'experiment-B', EVAL / 'experiment-C'
        self.assertEqual((b / 'writer.txt').read_bytes(), (c / 'writer.txt').read_bytes())
        hints = replay.word.read(c / 'candidates.json')
        self.assertEqual(set(hints), {r['word'] for r in replay.rows(EVAL / 'dev.tsv')})
        for key, phrases in hints.items():
            self.assertEqual(phrases, replay.word.candidates(key))
            self.assertLessEqual(len(phrases), 40)
            self.assertEqual(len(phrases), len(set(phrases)))
            self.assertTrue(all(key in name.split() for name in phrases))
        self.assertIn('take into account', replay.word.candidates('account'))
        self.assertIn("pull somebody's leg", hints['pull'])
        self.assertIn('one by one', replay.word.candidates('one'))
        self.assertIn('follow up on', replay.word.candidates('follow'))

    def test_shortlist(self):
        c, d = EVAL / 'experiment-C', EVAL / 'experiment-D'
        self.assertEqual((c / 'writer.txt').read_bytes(), (d / 'writer.txt').read_bytes())
        old = replay.word.read(c / 'candidates.json')
        new = replay.word.read(d / 'candidates.json')
        self.assertEqual(old.keys(), new.keys())
        changed = {k for k in new if new[k] != old[k]}
        self.assertEqual(changed, {r['word'] for r in replay.rows(EVAL / 'dev.tsv') if r['group'] == 'large'})
        for key, names in new.items():
            self.assertEqual(names, replay.word.candidates(key, compact=True))
            self.assertEqual(len(set(names)), len(names))
            self.assertLessEqual(len(names), 20 if key in changed else 40)
        for row in replay.rows(EVAL / 'dev.tsv'):
            key = row['word']
            targets = {compare.surface(t) for t in row['phrases'].split('|')}
            self.assertEqual(targets.intersection(map(compare.surface, old[key])),
                             targets.intersection(map(compare.surface, new[key])), key)
        self.assertEqual(replay.word.read(d / 'comparison.json'), compare.compare('experiment-D'))

    def test_comparison(self):
        c = EVAL / 'experiment-C'
        expected = replay.word.read(c / 'comparison.json')
        self.assertEqual(compare.compare(), expected)
        self.assertEqual(sum(expected['pairs'].values()), 161)
        for archive in (c, EVAL / 'experiment-D'):
            words = replay.word.read(archive / 'run.json')['words']
            for call in replay.word.read(archive / 'excluded.json'):
                accepted = words[call['word']]['calls'][call['stage']]
                self.assertEqual(accepted['sha256'], call['sha256'])
                self.assertGreater(call['tools'], 0)
                self.assertLess(call['started'], accepted['started'])

    def test_replay(self):
        for name in ('baseline-A', 'experiment-B', 'experiment-C', 'experiment-D'):
            with self.subTest(archive=name):
                self.check_archive(EVAL / name)

    def check_archive(self, archive):
        expected = json.loads((archive / 'summary.json').read_text(encoding='utf8'))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'replay'
            actual = replay.run(archive, out)
            self.assertEqual(expected, actual)
            self.assertEqual({p.stem for p in (out / 'entries').glob('*.json')}, set(expected['words']))
            if archive.name in ('experiment-C', 'experiment-D'):
                before = replay.word.read(EVAL / 'experiment-B/run.json')['words']
                hints = replay.word.read(archive / 'candidates.json')
                for key, names in hints.items():
                    prompt = (out / 'jobs' / key / 'author.txt').read_text(encoding='utf8')
                    if names:
                        suffix = 'OEWN 短语查漏线索（仅候选）\n' + ' · '.join(names) + '\n'
                        self.assertTrue(prompt.endswith(suffix), key)
                        prompt = prompt[:-len(suffix)]
                    self.assertEqual(hashlib.sha256(prompt.encode()).hexdigest(),
                                     before[key]['calls']['author']['sha256'], key)
            self.assertEqual(len(list((out / 'preview').glob('*.fragment.html'))), 40)


if __name__ == '__main__':
    unittest.main()
