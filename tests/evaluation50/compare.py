"""Paired development-set changes and retrieval diagnostics. No model calls."""
import argparse
import json
import re
from collections import Counter

from replay import HERE, rows, word


def changed(record):
    def inventory(source):
        return Counter((lid, json.dumps(s, sort_keys=True))
                       for lid, group in json.loads(source).items() for s in group['senses'])
    if 'initial' not in record:
        return 0
    return sum((inventory(record['source']) - inventory(record['initial'])).values())


def usage(records):
    calls = [c for r in records.values() for c in r['calls'].values()]
    start = min(c['started'] for c in calls)
    end = max(c['started'] + c['seconds'] for c in calls)
    return dict(changed=sum(map(changed, records.values())),
                seconds=round(sum(c['seconds'] for c in calls), 1),
                span=round(end - start, 1),
                output=sum(c['usage']['output_tokens'] for c in calls))


def surface(text):
    # Retrieval only. A form hint cannot establish that a specific sense was covered.
    name = re.split(r'[\u4e00-\u9fff]', text)[0].strip()
    return re.sub(r'\b(?:somebody|something)\b(?!\x27s)', '', name).strip().replace('  ', ' ')


def compare(latest='experiment-C'):
    folders = [HERE / n for n in ('baseline-A', 'experiment-B', 'experiment-C')]
    if latest == 'experiment-D':
        folders.append(HERE / latest)
    candidates = word.read(folders[-1] / 'candidates.json')
    ratings = [{r['word']: r for r in rows(f / 'ratings.tsv')} for f in folders]
    result = {f.name: usage(word.read(f / 'run.json')['words']) for f in folders}
    pairs = Counter()
    changes = []
    for row in rows(HERE / 'dev.tsv'):
        k = row['word']
        forms = {surface(x) for x in candidates[k]}
        targets = row['phrases'].split('|')
        for target, *ids in zip(targets, *(r[k]['phrases'].split(',') for r in ratings)):
            hint = surface(target) in forms
            hits = [i not in ('-', '?') for i in ids]
            pairs[('hint' if hint else 'other') + '_' + ''.join(map(str, map(int, hits[-2:])))] += 1
            if hits[-2] != hits[-1]:
                changes.append(dict(word=k, target=target, hint=hint, evidence=ids))
    report = dict(usage=result, pairs=pairs, changes=changes)
    if latest == 'experiment-D':
        report['cohorts'] = cohorts(folders[-2:], candidates)
        before = word.read(folders[-2] / 'candidates.json')
        report['cutoffs'] = cutoffs(before, candidates)
    return report


def cutoffs(before, after):
    """Retrieval only, on the words whose candidate list changed."""
    group = [row for row in rows(HERE / 'dev.tsv') if before[row['word']] != after[row['word']]]
    def stats(hints, limit=None):
        names = {r['word']: hints[r['word']][:limit] for r in group}
        forms = {k: set(map(surface, items)) for k, items in names.items()}
        return dict(candidates=sum(map(len, names.values())),
                    three_or_more=sum(len(t.split()) >= 3 for items in names.values() for t in items),
                    targets=sum(surface(t) in forms[r['word']] for r in group for t in r['phrases'].split('|')))
    return dict(C=stats(before), C20=stats(before, 20), D16=stats(after, 16), D=stats(after))


def cohorts(folders, candidates):
    # Separate words whose prompt actually changed from independent same-prompt reruns.
    before = word.read(folders[0] / 'candidates.json')
    result = {}
    for folder, hints in zip(folders, (before, candidates)):
        records = word.read(folder / 'run.json')['words']
        summary = word.read(folder / 'summary.json')['words']
        grouped = {'changed': Counter(), 'unchanged': Counter()}
        for key, record in records.items():
            counts = grouped['changed' if candidates[key] != before[key] else 'unchanged']
            counts.update(summary[key]['counts'])
            counts['candidates'] += len(hints[key])
            counts['author_output'] += record['calls']['author']['usage']['output_tokens']
            counts['edited_senses'] += changed(record)
        result[folder.name] = grouped
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--latest', choices=['experiment-C', 'experiment-D'], default='experiment-C')
    print(word.dump(compare(cli.parse_args().latest)), end='')
