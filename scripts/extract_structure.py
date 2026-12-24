# /// script
# requires-python = ">=3.9"
# dependencies = ["lxml>=6,<7"]
# ///
"""Export a single local LDOCE6 (lm6) or OALDPE dictionary to SQLite."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from lxml import etree


SCHEMA = """
CREATE TABLE pages (
  id INTEGER PRIMARY KEY, lookup TEXT NOT NULL, type TEXT NOT NULL,
  first_id INTEGER, last_id INTEGER, parse_warnings TEXT
);
CREATE TABLE nodes (
  id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL, parent_id INTEGER, last_id INTEGER NOT NULL,
  entry_id INTEGER, expression_id INTEGER, sense_id INTEGER, box_id INTEGER,
  kind TEXT, tag TEXT NOT NULL, cls TEXT, attrs TEXT, head TEXT, tail TEXT, value TEXT
);
CREATE TABLE anchors (
  page_id INTEGER NOT NULL, name TEXT NOT NULL, node_id INTEGER NOT NULL, target_id INTEGER NOT NULL
);
CREATE TABLE links (
  page_id INTEGER NOT NULL, node_id INTEGER, relation TEXT NOT NULL,
  target_key TEXT NOT NULL, fragment TEXT
);
"""

INDEXES = """
CREATE INDEX lookup_pages ON pages(lookup);
CREATE INDEX anchor_names ON anchors(name, page_id);
CREATE INDEX page_anchors ON anchors(page_id);
CREATE INDEX page_links ON links(page_id);
CREATE INDEX backlinks ON links(target_key);
CREATE INDEX node_pages ON nodes(page_id);
CREATE INDEX headings ON nodes(value) WHERE kind='headword';
CREATE INDEX sense_members ON nodes(sense_id) WHERE sense_id IS NOT NULL AND kind IS NOT NULL;
CREATE INDEX sense_nodes ON nodes(page_id) WHERE kind IN ('sense','subsense');
CREATE INDEX translated_examples ON nodes(page_id) WHERE kind='example_zh';

CREATE VIEW entries AS
 SELECT h.entry_id AS id, h.page_id, h.value AS headword, e.last_id, p.lookup
 FROM nodes h JOIN nodes e ON e.id=h.entry_id JOIN pages p ON p.id=h.page_id
 WHERE h.kind='headword' AND h.box_id IS NULL
 AND NOT EXISTS (SELECT 1 FROM nodes prev WHERE prev.id BETWEEN e.id AND h.id-1
                 AND prev.kind='headword' AND prev.box_id IS NULL);
CREATE VIEW senses AS
 SELECT n.id, n.page_id, n.entry_id, n.expression_id, n.parent_id, n.last_id,
        n.kind, n.attrs, a.name AS source_id
 FROM nodes n LEFT JOIN anchors a ON a.page_id=n.page_id AND a.target_id=n.id
 WHERE n.kind IN ('sense','subsense');
CREATE VIEW link_targets AS
 SELECT l.*, p.id AS target_page, a.target_id AS target_node
 FROM links l LEFT JOIN pages p ON p.lookup=l.target_key
 LEFT JOIN anchors a ON a.page_id=p.id AND a.name=l.fragment;

-- In Oxford the translation is inside x. In Longman expen and expcn
-- are sibling elements under the same example.
CREATE VIEW examples AS
 SELECT en.id, en.page_id, en.entry_id, en.expression_id, en.sense_id,
        en.box_id, en.parent_id AS group_id, en.value AS en, zh.value AS zh
 FROM nodes zh JOIN nodes en ON en.id=CASE WHEN zh.tag='xt' THEN zh.parent_id
                                            ELSE zh.parent_id+1 END
 WHERE zh.kind='example_zh' AND en.kind='example_en'
 AND (zh.tag='xt' OR en.parent_id=zh.parent_id);

-- Use explicit identity only. A query page is not an extra headword.
CREATE VIEW expression_sources AS
 SELECT p.id AS page_id, p.lookup, t.id AS target_page, d.target_id AS target_node
 FROM pages p JOIN anchors a ON a.page_id=p.id JOIN nodes n ON n.id=a.target_id
 JOIN anchors d ON d.name=a.name JOIN pages t ON t.id=d.page_id
 WHERE p.type='expression' AND n.kind='idiom' AND t.type='entry'
 UNION ALL
 SELECT p.id, p.lookup, l.target_page, l.target_node
 FROM pages p JOIN link_targets l ON l.page_id=p.id JOIN nodes n ON n.id=l.node_id
 JOIN pages t ON t.id=l.target_page
 WHERE p.type='expression' AND n.cls='crossRef' AND t.type='entry'
 AND l.target_node IS NOT NULL;
"""

# Preserve unmapped markup too. A class such as "entry" or "li" is meaningful
# only in its own dictionary and context.
OX = {
    'entry': 'entry', 'headword': 'headword', 'pos': 'pos', 'grammar': 'grammar',
    'shcut-g': 'sense_group', 'shcut': 'signpost', 'sense': 'sense',
    'idm-g': 'idiom', 'idm': 'expression_title', 'pv-g': 'phrasal_verb',
    'pv': 'expression_title', 'pvrefs': 'phrasal_references', 'cf': 'pattern',
    'cl': 'example_collocation', 'x': 'example_en', 'xt': 'example_zh',
    'def': 'definition_en', 'deft': 'definition_zh', 'labels': 'label',
    'labelx': 'label_zh', 'phon': 'pronunciation', 'v': 'variant',
    'xrefs': 'references', 'xr-g': 'reference', 'topic': 'topic',
    'topic_name': 'topic_name', 'topic_cefr': 'topic_level', 'use': 'usage',
    'unx': 'note_example_en', 'unxt': 'note_example_zh', 'undt': 'note_zh',
    'inflected_form': 'inflection', 'collocs_list': 'collocation_list',
    'verb_form': 'verb_form', 'examples': 'examples', 'gloss': 'gloss',
}
LM = {
    'entry': 'entry', 'hwd': 'headword', 'pos': 'pos', 'homnum': 'homonym',
    'gram': 'grammar', 'freq': 'frequency', 'level': 'level', 'pron': 'pronunciation',
    'sense': 'sense', 'subsense': 'subsense', 'signpost': 'signpost',
    'sensenum': 'sense_number', 'phrvbentry': 'phrasal_verb',
    'phrvbhwd': 'expression_title', 'lexunit': 'fixed_expression', 'object': 'object',
    'def': 'definition_en', 'defcn': 'definition_zh', 'gramexa': 'pattern_group',
    'propform': 'pattern', 'propformprep': 'pattern', 'gramcn': 'pattern_zh',
    'colloexa': 'collocation_group', 'collo': 'collocation', 'colloc': 'collocation',
    'collocn': 'collocation_zh', 'collgloss': 'collocation_gloss',
    'collocate': 'collocation_item', 'colloinexa': 'example_collocation',
    'example': 'example', 'expen': 'example_en', 'expcn': 'example_zh',
    'geo': 'region', 'registerlab': 'register', 'syn': 'synonym', 'opp': 'antonym',
    'crossref': 'reference', 'Crossref': 'reference', 'refhwd': 'reference_headword',
    'refsensenum': 'reference_sense', 'refhomnum': 'reference_homonym',
    'lexvar': 'variant', 'orthvar': 'variant', 'verb_form': 'verb_form',
    'deriv': 'derivative', 'runon': 'run_on', 'popheader': 'box_title',
    'phrasetext': 'phrase_title', 'phrase': 'phrase_item', 'secheading': 'section_title',
    'section': 'section', 'badexa': 'incorrect_example', 'menuitem': 'menu_item',
    'grambox': 'box', 'collobox': 'box', 'thesbox': 'box', 'f2nbox': 'box',
    'buttons': 'box', 'entrymenu': 'box', 'hint': 'box', 'gloss': 'gloss',
}
GROUPS = {
    'entry', 'sense', 'subsense', 'sense_group', 'idiom', 'phrasal_verb',
    'examples', 'example', 'pattern_group', 'collocation_group', 'collocation_item',
    'collocation_list', 'section', 'phrase_item', 'phrasal_references', 'run_on',
    'box', 'references', 'menu_item', 'verb_row',
}
# Translation and other inline notes can be inside the English element.
TRANSLATIONS = {'xt', 'unxt', 'labelx', 'shcut', 'undt', 'deft', 'uset', 'chn'}


def english_parts(el):
    if el.text:
        yield el.text
    for child in el:
        if isinstance(child.tag, str) and child.tag not in TRANSLATIONS:
            yield from english_parts(child)
        if child.tail:
            yield child.tail


def compact_text(el, oxford, kind):
    if not len(el):
        text = el.text or ''
    elif oxford and not kind.endswith('_zh'):
        text = ''.join(english_parts(el))
    else:
        text = ''.join(el.itertext())
    return ' '.join(text.split()) or None


def role(oxford, tag, cls, attrs, parent):
    marker = cls.split(' ', 1)[0] if cls else None
    if oxford:
        if marker == 'unbox' and 'unbox' in attrs:
            return 'box'
        if tag == 'li' and parent == 'examples':
            return 'example'
        if tag == 'li' and parent == 'collocs_list':
            return 'collocation'
        if tag == 'tr' and marker == 'verb_form':
            return 'verb_row'
        if tag == 'shcut':
            return 'signpost_zh'
        if not cls and tag in TRANSLATIONS:
            return OX.get(tag)
        return OX.get(marker)
    if not cls:
        return LM.get(tag) if tag in ('expen', 'expcn') else None
    if marker == 'entry' and parent == 'at-link':
        return 'box'
    if marker == 'hwd' and parent != 'entryhead':
        return 'menu_headword'
    return LM.get(marker)


def destination(lookup, ref):
    key, _, fragment = ref.partition('#')
    return key or lookup, fragment or None


class Export:
    def __init__(self, db, book):
        self.db = db
        self.oxford = book == 'oaldpe'
        self.parser = etree.HTMLParser(no_network=True, collect_ids=False)
        self.last = 0
        self.counts = Counter()

    def visit(self, el, parent, parent_cls, entry=None, expression=None, sense=None, box=None):
        idx = len(self.nodes)
        self.nodes.append(None)
        nid = self.first + idx
        attrs = dict(el.attrib)
        cls = attrs.pop('class', None)
        kind = role(self.oxford, el.tag, cls, attrs, parent_cls)
        if kind == 'entry':
            entry = nid
        elif kind in ('idiom', 'phrasal_verb'):
            expression = nid
        elif kind in ('sense', 'subsense'):
            sense = nid
        elif kind == 'box':
            box = nid

        if 'id' in attrs:
            self.anchors.append((self.pid, attrs['id'], nid, nid))
        if el.tag == 'a' and 'name' in attrs:
            # Longman places anchors immediately before the item they identify.
            target = el.getnext()
            next_node = target is not None and isinstance(target.tag, str) and target.tag not in SKIP
            self.anchors.append((self.pid, attrs['name'], nid, nid + int(next_node)))
        href = attrs.get('href', '')
        if href.startswith(('entry://', '#')):
            key, fragment = destination(self.lookup, href.removeprefix('entry://'))
            self.links.append((self.pid, nid, 'href', key, fragment))

        if kind:
            self.counts[kind] += 1
        value = compact_text(el, self.oxford, kind) if kind and kind not in GROUPS else None
        for child in el:
            if isinstance(child.tag, str) and child.tag not in SKIP:
                self.visit(child, nid, cls or el.tag, entry, expression, sense, box)
        self.nodes[idx] = (
            nid, self.pid, parent, self.first + len(self.nodes) - 1, entry, expression,
            sense, box, kind, el.tag, cls,
            json.dumps(attrs, ensure_ascii=False, separators=(',', ':')) if attrs else None,
            el.text, el.tail, value,
        )

    def page(self, pid, key, data):
        self.pid, self.lookup = pid, key.decode()
        self.first = self.last + 1
        self.nodes, self.links, self.anchors = [], [], []
        warnings = None
        if not data:
            page_type = 'empty'
        elif data.startswith(b'@@@LINK='):
            page_type = 'redirect'
            ref = data[8:].decode().rstrip('\r\n\0')
            self.links.append((pid, None, 'redirect', *destination(self.lookup, ref)))
        else:
            root = etree.fromstring(data.decode(), self.parser)
            if root is None:
                raise ValueError(f'No HTML tree at record {pid}')
            if self.parser.error_log:
                warnings = json.dumps(Counter(e.type_name for e in self.parser.error_log))
            self.visit(root, None, None)
            kinds = {n[8] for n in self.nodes}
            if 'entry' in kinds:
                page_type = 'entry'
            elif 'idiom' in kinds or any(n[10] == 'crossRef' for n in self.nodes):
                page_type = 'expression'
            else:
                page_type = 'other'
            self.last += len(self.nodes)
        self.db.execute('INSERT INTO pages VALUES (?,?,?,?,?,?)',
                        (pid, self.lookup, page_type, self.first if self.nodes else None,
                         self.last if self.nodes else None, warnings))
        self.db.executemany('INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', self.nodes)
        self.db.executemany('INSERT INTO anchors VALUES (?,?,?,?)', self.anchors)
        self.db.executemany('INSERT INTO links VALUES (?,?,?,?,?)', self.links)
        self.counts[page_type + '_pages'] += 1


SKIP = {'script', 'style', 'link', 'meta'}


def extract(db, book, records):
    db.executescript(SCHEMA)
    export = Export(db, book)
    for pid, (key, data) in enumerate(records, 1):
        export.page(pid, key, data)
        if pid % 20000 == 0:
            print(f'{book} | {pid:,} records | {export.last:,} nodes', flush=True)
    if not export.counts['entry_pages'] or not export.counts['sense']:
        raise ValueError(f'No entries or senses for {book}')
    print(f'{book} | {pid:,} records | {export.last:,} nodes | indexing', flush=True)
    db.executescript(INDEXES)
    print(book, dict(sorted(export.counts.items())), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('book', choices=('ldoce6', 'oaldpe'))
    cli.add_argument('mdx', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--reader', type=Path, required=True, help='directory containing readmdict.py')
    args = cli.parse_args()
    if not (args.reader / 'readmdict.py').is_file() or not args.mdx.is_file():
        cli.error('Missing local readmdict.py or MDX file')
    sys.path.insert(0, str(args.reader.resolve()))
    import readmdict

    out = args.output
    if out.exists():
        cli.error(f'Output already exists: {out}')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        tmp = Path(folder) / 'book.sqlite'
        db = sqlite3.connect(tmp)
        try:
            extract(db, args.book, readmdict.MDX(str(args.mdx)).items())
        finally:
            db.close()
        os.link(tmp, out)


if __name__ == '__main__':
    main()
