"""Build the cross-entry phrase index from the two local structure databases."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

SCHEMA = """
CREATE TABLE word_alias(book TEXT,lookup TEXT,alias TEXT,PRIMARY KEY(book,lookup,alias));
CREATE TABLE headword(book TEXT,lookup TEXT,entry INTEGER,text TEXT,PRIMARY KEY(book,entry,text));
CREATE TABLE phrase(book TEXT,node INTEGER,lookup TEXT,entry INTEGER,head TEXT,
    kind TEXT,title TEXT,title_node INTEGER,parent_pv INTEGER,PRIMARY KEY(book,node));
CREATE TABLE meaning(book TEXT,node INTEGER,sense INTEGER,anchor TEXT,
    PRIMARY KEY(book,node,sense));
CREATE TABLE form(book TEXT,node INTEGER,text TEXT,norm TEXT,origin TEXT,
    PRIMARY KEY(book,node,text,origin));
CREATE TABLE query_page(book TEXT,page INTEGER,lookup TEXT,target INTEGER,
    PRIMARY KEY(book,page,target));
CREATE TABLE sidebar(source TEXT,entry INTEGER,occurrence INTEGER PRIMARY KEY,title TEXT,marked TEXT);
CREATE TABLE sidebar_target(source TEXT,title TEXT,target INTEGER,via TEXT,
    PRIMARY KEY(source,title,target));
CREATE TABLE reference(book TEXT,source TEXT,source_entry INTEGER,at_node INTEGER,
    target INTEGER,target_lookup TEXT,target_fragment TEXT,destination INTEGER,via TEXT);
CREATE TABLE component(book TEXT,source TEXT,target INTEGER,via TEXT,
    PRIMARY KEY(book,source,target));
CREATE TABLE usage(book TEXT,node INTEGER,lookup TEXT,entry INTEGER,sense INTEGER,
    kind TEXT,text TEXT,norm TEXT,PRIMARY KEY(book,node));
CREATE TABLE compound(book TEXT,node INTEGER,lookup TEXT,entry INTEGER,text TEXT,norm TEXT,
    PRIMARY KEY(book,node));
CREATE TABLE related(book TEXT,source TEXT,target INTEGER,via TEXT,
    PRIMARY KEY(book,source,target,via));
"""
# Only surface spelling normalization. Never use the result as a sense identifier.
def norm(text):
    text = unicodedata.normalize('NFC', text).casefold().replace('’', "'").replace('…','...')
    return ' '.join(text.split())


def reverse_aliases(db):
    edges = defaultdict(set)
    for dest, src in db.execute("""SELECT l.target_key,p.lookup FROM links l
            JOIN pages p ON p.id=l.page_id WHERE l.relation='redirect'"""):
        edges[dest].add(src)
    return edges


def aliases(edges, text):
    seen, queue = {text}, [text]
    while queue:
        for alias in edges.get(queue.pop(), ()):
            if alias not in seen:
                seen.add(alias)
                yield alias
                queue.append(alias)


def read_source(src, out, book):
    lm = book == 'ldoce6'
    db = sqlite3.connect(src.resolve().as_uri()+'?mode=ro',uri=True)
    db.row_factory = sqlite3.Row
    pages = {r['id']:r['lookup'] for r in db.execute("SELECT id,lookup FROM pages WHERE type='entry'")}
    # Load the ordered structure once. Sidebar items may recur in several homographs.
    headwords=set()
    heads, ends, titles, sense_end, side, item_titles = {}, {}, {}, {}, [], []
    groups, by_sense, pv, sidebar_boxes = {}, defaultdict(set), defaultdict(set), set()
    marked, usages, compounds = defaultdict(set), [], []
    item_end = 0
    sql = """SELECT id,last_id,entry_id,expression_id,sense_id,box_id,kind,cls,
                    value,page_id,parent_id,head FROM nodes
             WHERE (entry_id IS NOT NULL AND box_id IS NULL AND kind IN
                 ('idiom','phrasal_verb','expression_title','fixed_expression',
                  'sense','subsense','headword','collocation','pattern','example_collocation'))
             OR kind IN ('phrase_item','phrase_title','box_title') OR cls='nodeword'
             ORDER BY id"""
    for r in db.execute(sql):
        i,k,e,v,box = r['id'],r['kind'],r['entry_id'],r['value'],r['box_id']
        if r['page_id'] not in pages:
            continue
        lookup = pages[r['page_id']]
        if box:
            if k=='box_title' and v=='PHRASES FROM OTHER ENTRIES':
                sidebar_boxes.add(box)
            if box not in sidebar_boxes:
                continue
            if k=='phrase_item':
                item_end = r['last_id']
                item_titles = []
            elif k=='phrase_title':
                side.append((lookup,e,i,v))
                if i<=item_end:
                    item_titles.append(i)
            elif i<=item_end and r['cls']=='nodeword' and r['head']:
                for t in item_titles:
                    marked[t].add(r['head'].strip())
            continue
        if not e:
            continue
        if k=='headword' and v:
            heads.setdefault(e,v)
            headwords.add((book,lookup,e,v))
            if ' ' in v:
                compounds.append((book,i,lookup,e,v,norm(v)))
        elif k in ('idiom','phrasal_verb'):
            groups[i]=(lookup,e,k,None)
            if k=='phrasal_verb':
                pv[e].add(i)
            ends[i]=r['last_id']
        elif k=='expression_title':
            titles[r['expression_id']] = (i,v)
        elif k=='fixed_expression':
            groups[i]=(lookup,e,k,r['expression_id'])
            titles[i]=(i,v)
            by_sense[r['sense_id']].add(i)
        elif k in ('sense','subsense'):
            sense_end[i]=r['last_id']
        elif k in ('pattern','example_collocation','collocation') and r['sense_id'] and v:
            usages.append((book,i,lookup,e,r['sense_id'],k,v,norm(v)))
    out.executemany("INSERT INTO headword VALUES(?,?,?,?)",sorted(headwords))
    out.executemany("INSERT INTO sidebar VALUES(?,?,?,?,?)",
                    ((*t, json.dumps(sorted(marked[t[2]]),ensure_ascii=False)) for t in side))
    out.executemany("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)",usages)
    out.executemany("INSERT INTO compound VALUES(?,?,?,?,?,?)",
                    (c for c in compounds if c[3] not in pv))
    out.executemany("INSERT INTO phrase VALUES(?,?,?,?,?,?,?,?,?)",
                    ((book,i,lookup,e,heads.get(e),k,titles.get(i,(None,None))[1],
                      titles.get(i,(None,None))[0],parent) for i,(lookup,e,k,parent) in groups.items()))
    # A fixed expression may sit above multiple subsenses. Keep all original nodes.
    anchors = {r[0]:r[1] for r in db.execute("""SELECT a.target_id,a.name FROM anchors a
                    JOIN nodes n ON n.id=a.target_id WHERE n.kind IN ('sense','subsense')
                    AND n.entry_id IS NOT NULL ORDER BY a.node_id""")}
    senses = sorted(sense_end)
    for s, nodes in list(by_sense.items()):
        for i in nodes:
            ends[i]=sense_end[s]
    starts={i:s for s, nodes in by_sense.items() for i in nodes}
    meaning=[]
    for i in groups:
        for s in senses[bisect_left(senses,starts.get(i,i)):bisect_right(senses,ends[i])]:
            meaning.append((book,i,s,anchors.get(s)))
            by_sense[s].add(i)
    out.executemany("INSERT INTO meaning VALUES(?,?,?,?)",meaning)
    forms=set()
    def add(i,t,origin):
        if t:
            forms.add((book,i,t,norm(t),origin))
    for i,(lookup,e,k,parent) in groups.items():
        if i in titles:
            for title in titles[i][1].split(' | '):
                add(i,title,'title')
        if not lm and k=='phrasal_verb':
            add(i,heads.get(e),'pv_head')
    edges=reverse_aliases(db)
    for lookup in sorted(set(pages.values())):
        if TOKEN.fullmatch(norm(lookup)):
            out.executemany("INSERT INTO word_alias VALUES(?,?,?)",
                ((book,lookup,a) for a in aliases(edges,lookup) if TOKEN.fullmatch(norm(a))))
    pages_hit=set()
    for page, text, i in db.execute("SELECT page_id,lookup,target_node FROM expression_sources"):
        if i not in groups:
            raise ValueError((book,page,i))
        pages_hit.add(page)
        out.execute('INSERT INTO query_page VALUES(?,?,?,?)',(book,page,text,i))
        add(i,text,'query')
        for a in aliases(edges,text):
            add(i,a,'alias')
    for page,text in db.execute("SELECT id,lookup FROM pages WHERE type='expression'"):
        if page not in pages_hit:
            out.execute('INSERT INTO query_page VALUES(?,?,?,NULL)',(book,page,text))
    out.executemany("INSERT INTO form VALUES(?,?,?,?,?)",sorted(forms))
    # A pvrefs link may have a stale fragment. Record the page separately;
    # never claim an exact sense or a valid anchor when only its page is known.
    pv_pages=defaultdict(set)
    for i,(lookup,e,k,parent) in groups.items():
        if k=='phrasal_verb':
            pv_pages[lookup].add(i)
    page_keys=set(pages.values())
    if not lm:
        for key, ids in list(pv_pages.items()):
            for alias in aliases(edges,key):
                if alias not in page_keys:
                    pv_pages[alias].update(ids)
    references=[]
    for r in db.execute("""SELECT l.page_id,l.node_id,l.target_key,l.fragment,l.target_node,
                    a.entry_id AS src,a.box_id,g.kind AS grandparent,
                    n.entry_id,n.sense_id,n.expression_id,n.kind
            FROM link_targets l JOIN nodes a ON a.id=l.node_id JOIN pages p ON p.id=l.page_id
            LEFT JOIN nodes m ON m.id=a.parent_id LEFT JOIN nodes g ON g.id=m.parent_id
            LEFT JOIN nodes n ON n.id=l.target_node
            WHERE p.type='entry' AND a.entry_id IS NOT NULL
            AND p.lookup<>l.target_key AND (l.target_node IS NOT NULL OR g.kind='phrasal_references')"""):
        j=r['target_node']
        if r['grandparent']=='phrasal_references':
            targets=pv.get(r['entry_id']) or pv_pages.get(r['target_key'],set())
            via='pvrefs_anchor' if pv.get(r['entry_id']) else 'pvrefs_page'
            if targets and r['target_key'] not in page_keys:
                via='pvrefs_redirect'
            if not targets:
                targets=[None]
        elif j in groups:
            targets,via=[j],'anchor'
        elif r['sense_id'] in by_sense:
            targets,via=by_sense[r['sense_id']],'sense'
        elif not lm and r['kind']=='entry' and j in pv:
            targets,via=pv[j],'pv_entry'
        else:
            continue
        if r['box_id'] is not None:
            via='box_'+via
        for dest in targets:
            references.append((book,pages[r['page_id']],r['src'],r['node_id'],dest,r['target_key'],r['fragment'],j,via))
    out.executemany('INSERT INTO reference VALUES(?,?,?,?,?,?,?,?,?)',references)
    db.close()
    print(book,len(groups),'groups,',len(side),'sidebar items,',len(forms),'forms',flush=True)


def resolve_sidebar(db):
    # Match original strings first. Preserve all destinations for homographs.
    exact, indirect = defaultdict(dict), defaultdict(set)
    for text,node,origin,lookup in db.execute("""SELECT f.text,p.node,f.origin,p.lookup
            FROM phrase p JOIN form f USING(book,node) WHERE p.book='ldoce6'
            ORDER BY CASE f.origin WHEN 'query' THEN 1 WHEN 'title' THEN 2 ELSE 3 END"""):
        exact[text].setdefault((lookup,node),origin)
        indirect[norm(text)].add((lookup,node))
    links=[]
    for source,title in db.execute("SELECT DISTINCT source,title FROM sidebar"):
        hits=[(source,title,node,via) for (lookup,node),via in exact[title].items() if lookup!=source]
        if any(row[3]!='alias' for row in hits):
            hits=[row for row in hits if row[3]!='alias']
        if not hits:
            hits=[(source,title,node,'normalized') for lookup,node in indirect[norm(title)] if lookup!=source]
        links.extend(hits)
    db.executemany("INSERT INTO sidebar_target VALUES(?,?,?,?)",links)


# Reverse lookup is deliberately separate from explicit publisher references.
TOKEN = re.compile(r"(?<![\w'])[A-Za-z]+(?:[-'][A-Za-z]+)*(?!\w)")
SLOTS = set("sb sth somebody someone something etc smth".split())


def components(db,book):
    words=defaultdict(set)
    for key,word in db.execute("SELECT lookup,text FROM headword WHERE book=?",(book,)):
        if word.startswith(key) and word[len(key):].isdigit():
            word=key
        if TOKEN.fullmatch(word) and word.casefold() not in SLOTS:
            words[word].add(key)
    redirects=defaultdict(set)
    for key,alias in db.execute("SELECT lookup,alias FROM word_alias WHERE book=?",(book,)):
        if alias not in words and alias.casefold() not in SLOTS:
            redirects[alias].add(key)
    by_word={}
    # Lowercase words should not be routed to uppercase homographs (in / IN).
    # Indexed query aliases can contain an orphan possessive suffix after slot removal.
    for i, key, text, via in db.execute("""SELECT f.node,p.lookup,f.text,f.origin
            FROM form f JOIN phrase p USING(book,node)
            WHERE f.book=? ORDER BY CASE origin WHEN 'title' THEN 1 WHEN 'pv_head' THEN 2
              WHEN 'query' THEN 3 ELSE 4 END""",(book,)):
        for token in set(TOKEN.findall(text.replace('’', "'"))):
            token=token.removesuffix("'s")
            if token.casefold() in SLOTS:
                continue
            candidates=words.get(token) or words.get(token.casefold())
            if candidates:
                for src in candidates:
                    if src!=key:
                        if by_word.get((src,i)) in (None,'word_alias'):
                            by_word[src,i]=via
            else:
                for src in redirects.get(token,()):
                    if src!=key:
                        by_word.setdefault((src,i),'word_alias')
    db.executemany('INSERT INTO component VALUES(?,?,?,?)',
                   ((book,src,node,via) for (src,node),via in sorted(by_word.items())))


def assemble(db):
    resolve_sidebar(db)
    for b in ('oaldpe','ldoce6'):
        components(db,b)
    db.executescript("""
    CREATE INDEX component_target ON component(book,target);
    CREATE INDEX query_target ON query_page(book,target);
    CREATE INDEX form_key ON form(book,norm,node);
    CREATE INDEX phrase_lookup ON phrase(book,lookup);
    CREATE INDEX sidebar_key ON sidebar(source,title);
    CREATE INDEX ref_src ON reference(book,source);
    CREATE INDEX usage_key ON usage(book,norm);
    CREATE INDEX compound_key ON compound(book,norm);
    CREATE INDEX meaning_sense ON meaning(book,sense);
    INSERT OR IGNORE INTO related SELECT 'ldoce6',source,target,'sidebar' FROM sidebar_target;
    INSERT OR IGNORE INTO related SELECT book,source,target,via FROM reference WHERE target IS NOT NULL;
    INSERT OR IGNORE INTO related SELECT book,source,target,'reverse' FROM component;
    CREATE INDEX dest ON related(book,target);
    CREATE VIEW sidebar_result AS
       WITH s AS (SELECT source,title,count(*) AS occurrences FROM sidebar GROUP BY source,title)
       SELECT s.source,s.title,s.occurrences,count(t.target) AS targets,
              max(t.via='query') AS has_query
       FROM s LEFT JOIN sidebar_target t USING(source,title) GROUP BY s.source,s.title;
    CREATE VIEW lookup_links AS SELECT r.book,r.source,r.via,p.lookup,p.entry,p.head,
        p.kind,coalesce(p.title,p.head) AS title,r.target
        FROM related r JOIN phrase p ON p.book=r.book AND p.node=r.target;
    -- Match across books only on a complete multiword form.
    CREATE TABLE surface AS SELECT book,node,norm,
        max(origin IN ('title','pv_head')) AS main FROM form
        WHERE instr(norm,' ')>0 AND instr(' '||norm||' ', ' ''s ')=0 GROUP BY book,node,norm;
    CREATE INDEX surface_key ON surface(book,norm);
    CREATE UNIQUE INDEX surface_node ON surface(book,node,norm);
    CREATE TABLE shared AS SELECT l.node AS lm,o.node AS ox,l.norm AS form,
        (l.main AND o.main) AS both_titles FROM surface l CROSS JOIN surface o INDEXED BY surface_key USING(norm)
        WHERE l.book='ldoce6' AND o.book='oaldpe';
    CREATE INDEX shared_lm ON shared(lm);
    CREATE INDEX shared_ox ON shared(ox);
    -- Keep terminal punctuation variants separate: "as if!" can be a different use.
    CREATE TEMP TABLE punctuation AS SELECT book,node,norm,rtrim(norm,'!?') AS stem
        FROM surface WHERE main=1;
    CREATE INDEX punctuation_idx ON punctuation(book,stem);
    CREATE TABLE punctuation_candidate AS
        SELECT l.node AS lm,o.node AS ox,l.norm AS lm_form,o.norm AS ox_form
        FROM punctuation l CROSS JOIN punctuation o INDEXED BY punctuation_idx
        ON o.book='oaldpe' AND o.stem=l.stem
        WHERE l.book='ldoce6' AND l.norm<>o.norm
        AND NOT EXISTS(SELECT 1 FROM shared s WHERE s.lm=l.node AND s.ox=o.node);
    DROP TABLE punctuation;
    CREATE TABLE support AS
        SELECT s.book,s.node,u.book AS other,u.node AS evidence,u.kind,s.norm AS form
        FROM surface s CROSS JOIN usage u INDEXED BY usage_key ON u.book='oaldpe' AND s.norm=u.norm WHERE s.book='ldoce6'
        UNION ALL
        SELECT s.book,s.node,u.book,u.node,u.kind,s.norm
        FROM surface s CROSS JOIN usage u INDEXED BY usage_key ON u.book='ldoce6' AND s.norm=u.norm WHERE s.book='oaldpe'
        UNION ALL
        SELECT s.book,s.node,h.book,h.node,'compound',s.norm
        FROM surface s CROSS JOIN compound h INDEXED BY compound_key ON h.book='oaldpe' AND s.norm=h.norm WHERE s.book='ldoce6'
        UNION ALL
        SELECT s.book,s.node,h.book,h.node,'compound',s.norm
        FROM surface s CROSS JOIN compound h INDEXED BY compound_key ON h.book='ldoce6' AND s.norm=h.norm WHERE s.book='oaldpe';
    CREATE INDEX support_node ON support(book,node);
    CREATE TABLE comparison AS
        WITH pairs AS (
           SELECT 'ldoce6' AS book,lm AS node,max(both_titles) AS direct,count(distinct ox) AS matches FROM shared GROUP BY lm
           UNION ALL
           SELECT 'oaldpe',ox,max(both_titles),count(distinct lm) FROM shared GROUP BY ox)
        SELECT p.*,coalesce(m.matches,0) AS matches,CASE
           WHEN m.direct=1 THEN 'title'
           WHEN m.matches>0 THEN 'key'
           WHEN EXISTS(SELECT 1 FROM support s WHERE s.book=p.book AND s.node=p.node AND s.kind='compound') THEN 'compound'
           WHEN EXISTS(SELECT 1 FROM support s WHERE s.book=p.book AND s.node=p.node) THEN 'usage'
           WHEN NOT EXISTS(SELECT 1 FROM surface s WHERE s.book=p.book AND s.node=p.node) THEN 'no_multiword_form'
           ELSE 'unmatched' END AS result
        FROM phrase p LEFT JOIN pairs m USING(book,node);
    CREATE UNIQUE INDEX comparison_node ON comparison(book,node);
    -- Per-title rollups do not merge senses. Oxford PV entries can have several frames.
    CREATE VIEW title_summary AS
        WITH units AS (
          SELECT *,CASE WHEN book='oaldpe' AND kind='phrasal_verb' THEN head ELSE title END AS label,
          CASE result WHEN 'title' THEN 1 WHEN 'key' THEN 2 WHEN 'compound' THEN 3
            WHEN 'usage' THEN 4 WHEN 'unmatched' THEN 5 ELSE 6 END AS rank
          FROM comparison)
        SELECT book,kind,label,count(*) AS records,count(distinct lookup) AS owners,
             CASE min(rank) WHEN 1 THEN 'title' WHEN 2 THEN 'key' WHEN 3 THEN 'compound'
                WHEN 4 THEN 'usage' WHEN 5 THEN 'unmatched' ELSE 'no_multiword_form' END AS result
        FROM units GROUP BY book,kind,label;
    ANALYZE;
    """)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    for book in ('ldoce6','oaldpe'):
        if not (args.source/(book+'.sqlite')).is_file():
            parser.error(f"Missing input database for {book}")
    args.output.touch(exist_ok=False)
    try:
        db=sqlite3.connect(args.output)
        try:
            db.executescript(SCHEMA)
            for book in ('ldoce6','oaldpe'):
                read_source(args.source/(book+'.sqlite'),db,book)
            assemble(db)
            db.commit()
        finally:
            db.close()
    except BaseException:
        args.output.unlink()
        raise


if __name__=='__main__':
    main()
