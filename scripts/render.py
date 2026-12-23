#!/usr/bin/env python3
"""Build a standalone HTML page or an embeddable fragment from a validated entry."""
import html
from itertools import groupby

def esc(value):
    return html.escape(str(value), quote=True)

from validate import BASE, LABELS, TIERS, READING, POS, need, validate
REGION={"mainly_uk":"多见于英式","mainly_us":"多见于美式"}
GRAM={"usually_predicative":"通常作表语","usually_attributive":"通常作定语","predicative_only":"只作表语","attributive_only":"只作定语","usually_plural":"通常用复数","singular_only":"限单数","plural_only":"限复数","adjective":"接形容词","intransitive":"不及物","transitive":"及物","both":"及物或不及物","not_applicable":"无普通被动式","prepositional_only":"可用介词被动式","allowed":"可用被动式","countable":"可数","uncountable":"不可数","usually_singular":"通常用单数","state":"接状态补语","to":"保留 to","phrasal_verb":"短语动词","prepositional_verb":"动词＋介词","idiom":"习语","collocation":"固定搭配"}
FT={"thirdPersonSingular":"三单","past":"过去式","pastParticiple":"过去分词","presentParticiple":"现在分词","plural":"复数","comparative":"比较级","superlative":"最高级"}
MARKER={"common_mistake":"易错","usage":"用法","comparison":"辨析"}

def notes(o):
    if not o.get("usageNotes"):return ""
    return '<div class="usage-notes">'+''.join(f'<p class="usage-note" data-type="{esc(n["type"])}"><b>{MARKER[n["type"]]}</b>{esc(n["zh"])}</p>' for n in o["usageNotes"])+'</div>'

def pairs(s,key,selector,prefix,label):
    if not s.get(key):return ""
    result=f'<div class="{key}"><h5>{label}</h5>'
    for a in s[key]:
        result+=f'<div class="{selector}"><span class="{prefix}-en" lang="en">{esc(a["pattern" if key=="patterns" else "en"])}</span><span class="{prefix}-zh">{esc(a["zh"])}</span></div>'
    return result+'</div>'

def example(a):
    en=a['en'];end=0;parts=[]
    for seg in a['target']['spans']:
        parts.append(esc(en[end:seg['start']]))
        parts.append(f'<mark class="target" data-form="{esc(a["target"]["form"])}">{esc(seg["text"])}</mark>')
        end=seg['end']
    parts.append(esc(en[end:]))
    src=''
    if a['origin']=='corpus':
        source=a['source']
        if source['dataset']=='tatoeba-cc0':
            i=source['sentenceId']
            src=f'<a class="corpus-ref" href="https://tatoeba.org/en/sentences/show/{i}">Tatoeba · CC0 · {i} ↗</a>'
        else:
            src=f'<span class="corpus-ref">OANC · {esc(source["documentId"])} · {esc(source["locator"])}</span>'
    return f'''<div class="example" data-example-id="{esc(a["id"])}" data-origin="{esc(a['origin'])}">
<p class="ex-en" lang="en">{''.join(parts)}</p><p class="ex-zh">{esc(a["zh"])}</p>{src}</div>'''

def speech(l):
    return '<div class="pronunciations">'+''.join(f'<span class="pronunciation {k}" data-form="{r["form"]}"><small>{label}{READING[r["form"]]}</small> <span lang="en">/{esc(r["ipa"])}/</span></span>' for k,label in [('uk','英'),('us','美')] for r in l['pronunciations'][k])+'</div>'

def inflections(l):
    parts=[]
    for f in FT:
        for w in l["inflections"].get(f,[]):
            p=w["pronunciations"]
            sounds=[('uk-us','',p['uk'])] if p['uk']==p['us'] else [('uk','英',p['uk']),('us','美',p['us'])]
            sound=''.join(f'<small class="form-ipa" data-accent="{k}" data-form="{r["form"]}">{label}{READING[r["form"]]}/{esc(r["ipa"])}/</small>' for k,label,rs in sounds for r in rs)
            region=f'<small class="region" data-region="{w["region"]}">{REGION[w["region"]]}</small>' if "region" in w else ''
            parts.append(f'<span class="inflection" data-form="{f}"><small>{FT[f]}</small> <b lang="en">{esc(w["text"])}</b>{region}{sound}</span>')
    return '<div class="inflections">'+''.join(parts)+'</div>' if parts else ''

def grouped(items,emit,parent='core'):
    # Native disclosure stays outside the exported sense. No JS needed in a fragment.
    for tier,rows in groupby(enumerate(items,1),key=lambda pair:pair[1]['tier']):
        group=list(rows)
        fold=tier!=parent
        if fold:
            names=[x['text'] if 'text' in x else x['definition']['zh'] for i,x in group]
            title=esc(' · '.join(names[:2]))+(' …' if len(names)>2 else '')
            yield f'<details class="tier-panel" data-tier="{tier}"><summary>{TIERS[tier]} · {len(group)}　{title}</summary>'
        for i,x in group:yield emit(x,i)
        if fold:yield '</details>'

def grammar_text(k,v):
    if k=='gradable':return '可表示程度' if v else '通常不分程度'
    if k=='preposition':return '保留 '+v
    if k=='countability' and v=='both':return '可数或不可数'
    return GRAM.get(v,v)

def render(d,standalone):
    lex,expr,sm,examples=validate(d)
    head=esc(d["headword"])
    def anchor(o):return f' id="{o["id"]}"' if standalone else ''
    def render_sense(s,i):
        sid=s['id'];defn=s['definition']
        grammar=''.join(f'<span class="{esc(k)}" data-value="{esc(str(v).lower() if isinstance(v,bool) else v)}">{esc(grammar_text(k,v))}</span>' for k,v in s["grammar"].items() if k!="construction")
        labels=''.join(f'<span class="label" data-value="{v}">{LABELS[v]}</span>' for v in s.get("labels",[]))
        refs=[]
        for ref in s.get('relatedSenses',[]):
            title=esc(sm[ref]['definition']['zh'])
            refs.append(f'<a href="#{ref}">{title}</a>' if standalone else f'<span data-ref="{ref}">{title}</span>')
        related='<div class="related-senses"><b>另见</b>'+' · '.join(refs)+'</div>' if refs else ''
        extra=''.join(f'<div class="{k}"><b>{t}</b> {esc(" · ".join(s[k]))}</div>' for k,t in [('synonyms','近义'),('antonyms','反义')] if s.get(k))
        return f'''<section class="sense" data-sense-id="{sid}" data-tier="{s['tier']}"{anchor(s)}>
<div class="definition"><h4><span class="sense-number">{i:02}</span><span class="def-zh">{esc(defn['zh'])}</span></h4>
<p class="def-en" lang="en">{esc(defn['en'])}</p></div>
<div class="grammar">{grammar}{labels}</div>
{pairs(s,'patterns','pattern','pat','句型')}
<div class="examples"><h5>例句</h5>{''.join(example(a) for a in s["examples"])}</div>
{pairs(s,'collocations','collocation','col','搭配')}
{notes(s)}{extra}{related}</section>'''
    title=f'<header class="entry-header"><h1 class="headword" lang="en">{head}</h1>'
    if d.get('variants'):title+='<div class="variants">'+esc(' · '.join(d['variants']))+'</div>'
    title+='</header>'
    body=[f'<article class="fd-dict entry" data-entry-id="{esc(d["id"])}">',title]
    navlex=[]
    def expression(g,i):
        b=g["baseLexeme"];txt=esc(g["text"])
        alt=''.join(f'<span class="expression-variant">{esc(v)}</span>' for v in g.get('variants',[]))
        senses=''.join(grouped(g['senses'],render_sense,g['tier']))
        return f'''<section class="expression" data-expression-id="{g['id']}" data-base-lexeme="{b}" data-tier="{g['tier']}"{anchor(g)}>
<header class="expression-header" data-expression-id="{g['id']}"><h3><span class="expression-text" lang="en">{txt}</span><span class="expression-type">{GRAM[g["type"]]}</span></h3>{alt}</header>
{senses}</section>'''
    for i,(k,l) in enumerate(lex.items(),1):
        guide=esc(l['guide'])
        pos=POS[l['pos']]
        navlex.append(f'<a href="#{k}"><span>{pos} {i:02}</span>{guide}<small>{len(l["senses"])}</small></a>')
        body.append(f'''<section class="lexeme" data-lexeme-id="{k}"{anchor(l)}>
<header class="lexeme-header" data-lexeme-id="{k}"><div class="lexeme-title"><h2><span class="pos" data-value="{esc(l["pos"])}">{pos} {i:02}</span>{guide}</h2>{speech(l)}</div>
{inflections(l)}{notes(l)}</header>''')
        body.extend(grouped(l['senses'],render_sense))
        children=[x for x in expr.values() if x['baseLexeme']==k]
        if children:
            body.append('<section class="expressions"><h2>短语与固定表达</h2>')
            body.extend(grouped(sorted(children,key=lambda x:list(TIERS).index(x['tier'])),expression))
            body.append('</section>')
        body.append('</section>')
    body.append('</article>')
    content='\n'.join(body)+'\n'
    return preview(d,content,sm,examples,navlex) if standalone else content
PAGE_CSS="""
:root{color-scheme:light dark;--bg:#f7f6f1;--paper:#fffefa;--ink:#1f302d;--sub:#5a6b67;--line:#d7dfd9;--green:#126a56;--tint:#e5f2ea}
@media(prefers-color-scheme:dark){:root{--bg:#131b19;--paper:#182420;--ink:#e4ece8;--sub:#b1c1ba;--line:#30483e;--green:#91dcbe;--tint:#244238}}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
main{max-width:1110px;margin:auto;padding:0 4vw 4em}
a{color:var(--green);text-decoration:none}
.top{padding:22px 0 16px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--line)}
.top a:first-child{letter-spacing:.08em;font-weight:700}
.layout{display:grid;grid-template-columns:225px minmax(0,1fr);gap:28px;margin-top:24px}
aside{position:sticky;top:1.4em;align-self:start}
aside a{display:block;padding:.8em 0;border-bottom:1px solid var(--line);color:inherit}
aside span{display:block;font-size:12px;color:var(--green)}
aside small{float:right;color:var(--sub)}
.dim{color:var(--sub);font-size:13px}
.panel{min-width:0;padding:clamp(16px,3vw,42px);background:var(--paper);border:1px solid var(--line);border-radius:12px}
.tools{display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin:0 0 1.3em}
button,input,select{font:inherit;background:var(--paper);border:1px solid var(--line);border-radius:7px;padding:7px 11px;color:inherit;min-width:0;max-width:100%;box-sizing:border-box}
input{flex:1 1 170px}
button,select{cursor:pointer}
button[aria-pressed=true],button:hover{background:var(--tint);color:var(--green)}
[hidden]{display:none!important}
.fd-dict{--fd-font-size:18px}
.panel .headword{font-size:3.4em}
footer{margin:2em 0;text-align:right}
@media(max-width:760px){
.layout{grid-template-columns:minmax(0,1fr);gap:14px;margin-top:14px}
aside{position:static}aside a{display:inline-block;border:0;padding:.4em 1em .4em 0;font-size:13px}
aside small{display:none}.fd-dict{--fd-font-size:16px}.panel .headword{font-size:2.6em}
}
"""
JS="""
const root=document.querySelector('article'),q=document.querySelector('input');
const all=s=>[...root.querySelectorAll(s)], buttons=[...document.querySelectorAll('button[data-level]')];
const rows=all('.sense'), panels=all('details'), groups=all('.expression,.expressions,.lexeme').reverse();
const statusLine=document.getElementById('summary');
let level=0;
function count(){
 const n=rows.filter(s=>!s.hidden&&!s.closest('details:not([open])')).length;
 statusLine.textContent='已展开 '+n+' / '+rows.length+' 个用法'+(q.value?' · 检索全部层级':'');
}
function update(){
 const term=q.value.trim().toLowerCase().replaceAll('’',"'");
 for(const s of rows){
  const title=s.closest('.expression')?.querySelector('h3').textContent||'';
  const text=[title,s.querySelector('.def-zh').textContent,s.querySelector('.def-en').textContent,...[...s.querySelectorAll('.grammar,.patterns,.collocations,.examples,.usage-notes,.synonyms,.antonyms')].map(x=>x.textContent)].join(' ');
  s.hidden=!!term&&!text.toLowerCase().replaceAll('’',"'").includes(term);
 }
 for(const g of [...groups,...panels]){
  g.hidden=!g.querySelector('.sense:not([hidden])');
 }
 for(const p of panels)p.open=!!term||level===2||(level===1&&p.dataset.tier==='extended');
 buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===level&&!term)));
 count();
}
function reveal(id){
 const t=document.getElementById(id);if(!t||!root.contains(t))return;
 if(q.value){q.value='';update()}
 for(let p=t.parentElement;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;
 t.scrollIntoView();count();
}
buttons.forEach((b,i)=>b.onclick=()=>{q.value='';level=i;update()});
panels.forEach(p=>p.ontoggle=count);
q.oninput=update;
window.onhashchange=()=>reveal(location.hash.slice(1));
document.addEventListener('click',e=>{let a=e.target.closest('a[href^="#"]');if(a)reveal(a.hash.slice(1))});
update();reveal(location.hash.slice(1));
"""
def preview(d,content,sm,examples,navlex):
    css=(BASE/'entry.css').read_text(encoding='utf8')
    word=esc(d['headword'])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{word} · FlashDict 学习词典</title><style>{css}{PAGE_CSS}</style></head>
<body><main id="top"><div class="top"><span>FlashDict　/　学习词典</span>
<a href="../entries/{d['id']}.json">查看 JSON ↗</a></div>
<div class="layout"><aside><div class="dim">词元索引　/　{len(navlex)} 组</div>{''.join(navlex)}
<p class="dim">{len(sm)} 个用法 · {len(examples)} 条例句<br>点开扩展和少见用法，或搜索全部内容。</p></aside>
<div class="panel"><div class="tools"><button data-level="0">核心</button><button data-level="1">含扩展</button><button data-level="2">全部</button><input type="search" placeholder="搜索义项、短语或例句" aria-label="搜索全部用法"></div>
<div class="dim" id="summary" aria-live="polite"></div>
{content}</div></div><footer><a href="#top">返回词头 ↑</a></footer></main><script>{JS}</script></body></html>"""
