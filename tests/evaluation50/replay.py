"""Replay a frozen development run without model calls. Writes only to a new directory."""
import argparse
import csv
import hashlib
import io
import json
import os
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import word


def rows(path):
    with path.open(encoding='utf8') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def measure(rubric, rating, entry, answers, flags):
    key = rubric['word']
    senses = {s['id']: s for g in entry['lexemes'] + entry['expressions'] for s in g['senses']}
    lexemes = {l['id'] for l in entry['lexemes']}
    counts = Counter(words=1, core=0, phrases=0, senses=len(senses), expressions=len(entry['expressions']))
    gaps = []
    for category in ('core', 'phrases'):
        targets = rubric[category].split('|')
        refs = rating[category].split(',')
        require(len(refs) == len(targets), (key, category, refs, targets))
        counts[category + '_total'] = len(targets)
        for target, ref in zip(targets, refs):
            if ref in ('-', '?'):
                gaps.append(('待核 ' if ref == '?' else '') + target)
                counts[category + ('_missing' if ref == '-' else '_pending')] += 1
                continue
            if ref.startswith('l'):
                require(ref in lexemes and category == 'phrases', (key, ref))
                counts[category + '_visible'] += 1
            else:
                require('s' + ref in senses, (key, ref))
                if senses['s' + ref]['tier'] == 'core':
                    counts[category + '_visible'] += 1
            counts[category] += 1
    require(rating['grammar'] in ('pass', 'conflict', 'unknown'), key)
    counts['grammar_' + rating['grammar']] += 1
    for name, group in answers['groups'].items():
        counts[name + '_ok'] = group['correct']
        counts[name + '_total'] = group['total']
    if not answers['discriminating']:
        counts['single_option_questions'] += answers['total']
    counts['misses'] = len(answers['misses'])
    counts['flagged_words'] = int(bool(flags))
    for flag in flags:
        counts['flags'] += 1
        counts['flag_' + flag[1]] += 1
    return counts, gaps


def replay(archive):
    data = word.read(archive / 'run.json')
    live_writer = (word.BASE.parent / 'references/writer.txt').read_text(encoding='utf8').strip()
    frozen_writer = (archive / 'writer.txt').read_text(encoding='utf8').strip()
    dev = rows(HERE / 'dev.tsv')
    ratings = rows(archive / 'ratings.tsv')
    scores = {r['word']: r for r in ratings}
    keys = {r['word'] for r in dev}
    require(len(keys) == len(dev) == len(ratings) == 40, 'development set size')
    require(keys == set(scores) == set(data['words']), 'unexpected or missing word')
    require(digest((HERE / 'dev.tsv').read_text(encoding='utf8')) == data['rubric_sha256'], 'changed dev checklist')
    totals = {'all': Counter()}
    output = {}
    for rubric in dev:
        k = rubric['word']
        record = data['words'][k]
        calls = record['calls']
        word.write(Path('facts', k+'.json'), word.dump(record['facts']))
        word.prepare(k, include_phrases=(archive / 'candidates.json').is_file(),
                     compact=archive.name != 'experiment-C')
        job = Path('jobs', k)
        # Only the writer instructions vary. Regenerate the rest from the same
        # facts and assets, then verify the entire prompt against the call log.
        prompt = (job / 'author.txt').read_text(encoding='utf8')
        require(prompt.startswith(live_writer + '\n'), (k, 'unexpected writer prefix'))
        prompt = frozen_writer + prompt[len(live_writer):]
        require(digest(prompt) == calls['author']['sha256'], (k, 'changed author prompt'))
        word.write(job / 'author.txt', prompt)
        if 'initial' in record:
            try:
                draft = word.expand(record['initial'], record['facts'])
                word.compose(k, draft)
            except (ValueError, TypeError, KeyError, IndexError, StopIteration):
                pass
            else:
                raise ValueError(k + ' first attempt unexpectedly passed')
        word.write(job / 'source.json', record['source'])
        word.compile_one(k)
        word.audit(k)
        word.reverse(k, False)
        for action, path in [('audit', Path('checks', k+'.audit.txt')), ('quiz', Path('blind', k, 'questions.txt'))]:
            require(digest(path.read_text(encoding='utf8')) == calls[action]['sha256'], (k, 'changed '+action))
        word.write(Path('blind', k, 'answers.json'), record['answers'])
        word.reverse(k, True)
        word.write(Path('checks', k+'.audit-results.txt'), record['audit'])
        entry = word.read(Path('entries', k+'.json'))
        require(digest(word.dump(entry)) == record['entry_sha256'], (k, 'entry changed'))
        results = word.read(Path('checks', k+'.json'))
        flags = []
        for line in record['audit'].splitlines():
            if not line.strip() or line.strip() == 'OK':
                continue
            parts = [x.strip() for x in line.split('|', 2)]
            require(len(parts) == 3 and parts[1] in ('meaning', 'grammar', 'usage', 'missing', 'overlap', 'tier'), (k, line))
            flags.append(parts)
        require(flags or record['audit'].strip() == 'OK', (k, 'missing audit'))
        counts, gaps = measure(rubric, scores[k], entry, results, flags)
        counts['first_pass'] = int('initial' not in record)
        counts['repair_attempts'] = len(record['repairs'])
        initial = json.loads(record.get('initial', record['source']))
        missing = [
            f"{lid}.senses[{i}]" for lid, group in initial.items()
            for i, sense in enumerate(group['senses'])
            if sense['tier'] == 'c' and not sense.get('phrase', '').startswith(('c:', 'i:'))
            and not sense.get('patterns') and not sense.get('collocations')
        ]
        counts['initial_missing_usage'] = len(missing)
        counts['words_missing_usage'] = int(bool(missing))
        totals['all'].update(counts)
        totals.setdefault(rubric['group'], Counter()).update(counts)
        output[k] = dict(counts=counts, gaps=gaps, misses=results['misses'],
                         initial_missing_usage=missing)
    return dict(totals=totals, words=output)


def run(archive, destination):
    archive = archive.resolve()
    original = Path.cwd()
    try:
        destination = destination.resolve()
        with redirect_stdout(io.StringIO()):
            # Only change the working directory after ensuring it is fresh.
            destination.mkdir(parents=True, exist_ok=False)
            os.chdir(destination)
            return replay(archive)
    finally:
        os.chdir(original)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('destination', type=Path)
    cli.add_argument('--archive', choices=['baseline-A', 'experiment-B', 'experiment-C', 'experiment-D'], default='baseline-A')
    args = cli.parse_args()
    result = run(HERE / args.archive, args.destination)
    word.write(args.destination / 'summary.json', word.dump(result))
    print(word.dump(result['totals']['all']))
