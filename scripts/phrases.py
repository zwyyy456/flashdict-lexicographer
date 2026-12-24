"""Find compact multiword hints in the same OEWN data as the headword."""
import json
import re
import zipfile
from collections import Counter, defaultdict
from functools import lru_cache

from validate import BASE

PARTICLES = frozenset('about across after ahead along apart around aside away back by down for in into off on out over through to up with'.split())
SLOTS = {"someone": "somebody", "someone's": "somebody's"}


@lru_cache(maxsize=1)
def index(compact):
    # Multiword lemmas can start in any bucket. Share the scan across prepare calls.
    by_token = defaultdict(list)
    vocabulary = Counter()
    pairs = Counter()
    with zipfile.ZipFile(BASE / 'lookup.zip') as archive:
        for filename in archive.namelist():
            if not filename.endswith('.json'):
                continue
            for lemma, row in json.loads(archive.read(filename)).items():
                senses = row.get('senses')
                if not senses:
                    continue
                single = ' ' not in lemma
                if single or compact:
                    for _, _, gloss in senses:
                        tokens = re.findall('[a-z]+', gloss.lower())
                        if compact:
                            pairs.update(zip(tokens, tokens[1:]))
                        if single:
                            vocabulary.update(tokens)
                if single:
                    continue
                if not re.fullmatch("[a-z'-]+(?: [a-z'-]+){1,5}", lemma):
                    continue
                words = tuple(SLOTS.get(t, t) for t in lemma.split())
                item = words, len(senses), frozenset(s[0] for s in senses)
                for t in set(words):
                    by_token[t].append(item)
    return by_token, vocabulary, pairs


def candidates(head, limit=40, *, compact=False):
    """Rank short expressions and productive verb patterns ahead of specialist compounds."""
    by_token, vocabulary, pairs = index(compact)
    rows = by_token.get(head, ())
    # A dense family of multiword verbs gets a shorter, reordered shortlist.
    dense = compact and sum(n for w, n, tags in rows if w[0] == head and 'v' in tags) >= 25
    ranked = {}
    compounds = set()
    for words, count, tags in rows:
        rest = [w for w in words if w != head and w not in SLOTS.values()]
        common = min((vocabulary[w] for w in rest), default=0)
        if tags == {'n'} and common < 10:
            continue
        score = 3 * min(count, 4) + min(common.bit_length(), 8) - len(words)
        if words[0] == head:
            score += 2
        if 'v' in tags and words[0] == head and words[1] in PARTICLES:
            score += 4
        if 'r' in tags or {"one's", "somebody's"}.intersection(words):
            score += 2
        if dense and words[0] == head and 'v' in tags:
            score += 3
            if len(words) == 2:
                # Prefer established pairs over a frequent second word alone.
                occurrences = pairs[words]
                if occurrences:
                    score += 4 + min(5, (128 * occurrences // (1 + common)).bit_length())
            elif {"one's", "somebody's"}.intersection(words):
                score += 4
        phrase = ' '.join(words)
        if tags == {'n'}:
            compounds.add(phrase)
        ranked[phrase] = max(score, ranked.get(phrase, score))
    ordered = sorted(ranked, key=lambda name: (-ranked[name], name))
    # Keep space for idioms when a head occurs in many taxonomic names.
    keep = {p for p in ordered if p not in compounds}
    keep.update([p for p in ordered if p in compounds][:8])
    if dense:
        limit = min(limit, 20)
    return [p for p in ordered if p in keep][:limit]
