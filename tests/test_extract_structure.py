"""Small synthetic records for the two different nesting conventions."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from extract_structure import extract


class StructureTests(unittest.TestCase):
    def test_oxford_repeated_pattern_and_nested_translation(self):
        idiom = '<span class="idm-g" id="ig"><li class="sense" id="is"></li></span>'
        senses = ''.join(
            f'<li class="sense" id="{sid}"><ul class="examples"><li>'
            '<span class="cf">a pattern</span><span class="x">A <span class="cl">test</span>.'
            '<xt><chn>测试。</chn></xt></span></li></ul></li>' for sid in ('one', 'two'))
        entry = f'<div class="entry"><h1 class="headword">test</h1><ol>{senses}</ol>{idiom}</div>'
        with closing(sqlite3.connect(':memory:')) as db:
            extract(db, 'oaldpe', [(b'test', entry.encode()), (b'phrase', idiom.encode()),
                                    (b'phrase', b'@@@LINK=test#ig\r\n')])
            self.assertEqual(db.execute("""
                SELECT s.source_id, e.en, e.zh FROM examples e JOIN senses s ON e.sense_id=s.id
                JOIN nodes n ON n.parent_id=e.group_id AND n.kind='pattern' ORDER BY e.id
            """).fetchall(), [('one', 'A test.', '测试。'), ('two', 'A test.', '测试。')])
            self.assertEqual(db.execute("""
                SELECT count(*) FROM expression_sources x JOIN link_targets l
                ON x.target_node=l.target_node WHERE l.relation='redirect'
            """).fetchone(), (1,))

    def test_longman_anchors_boxes_and_subsenses(self):
        entry = """<div><span class="entry"><span class="entryhead"><span class="hwd">try</span>
          <span class="buttons"><div class="at-link"><span class="entry">
          <span class="collo">other</span></span></div></span></span>
          <a name="s1"></a><span class="sense newline"><span class="subsense">
          <span class="gramexa"><span class="propform">try doing</span>
          <span class="example"><expen>Try it.</expen><expcn>试试。</expcn></span></span>
          </span></span></span></div>"""
        query = '<a class="crossRef" href="entry://try#s1">try</a>'
        with closing(sqlite3.connect(':memory:')) as db:
            extract(db, 'ldoce6', [(b'try', entry.encode()), (b'empty', b''),
                                    (b'try it', query.encode()), (b'try', b'@@@LINK=try it')])
            self.assertEqual(db.execute('SELECT count(*) FROM expression_sources').fetchone(), (1,))
            self.assertEqual(db.execute("""
                SELECT s.source_id, e.en, e.zh FROM expression_sources x
                JOIN senses s ON s.id=x.target_node JOIN senses sub ON sub.parent_id=s.id
                JOIN examples e ON e.sense_id=sub.id WHERE e.box_id IS NULL
            """).fetchall(), [('s1', 'Try it.', '试试。')])
            self.assertEqual(db.execute("""
                SELECT p.type, count(*) FROM entries e JOIN nodes n ON n.entry_id=e.id
                JOIN pages p ON p.id=2 WHERE n.kind='collocation' AND n.box_id IS NOT NULL
            """).fetchone(), ('empty', 1))
