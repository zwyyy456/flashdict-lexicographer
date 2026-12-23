"""Shared schema and dictionary-specific checks for composition and rendering."""
import json, re, sys, unicodedata
from pathlib import Path
from jsonschema import Draft202012Validator
def need(ok, message):
    if not ok:
        raise ValueError(message)

def index_by_id(seq):
    out={}
    for obj in seq:
        ref=obj["id"]
        need(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", ref) and ref not in out, "Invalid or duplicate id: "+ref)
        out[ref]=obj
    return out

POS={"verb":"动词","noun":"名词","adjective":"形容词","adverb":"副词","preposition":"介词","conjunction":"连词","modal":"情态动词"}
POS.update(determiner="限定词",pronoun="代词",interjection="感叹词",numeral="数词",particle="小品词",auxiliary="助动词")

BASE=Path(__file__).resolve().parents[1]/'assets'
SCHEMA=json.loads((BASE/'entry.schema.json').read_text(encoding='utf8'))
LABELS=SCHEMA['$defs']['label']['x-zh']
TIERS={"core":"核心","extended":"扩展","rare":"少见"}
READING={"default":"","strong":"强读","weak":"弱读"}
VOWELS=r'aɪ|aʊ|eɪ|ɔɪ|əʊ|oʊ|eə|ɛə|ɪə|ʊə|[ɑɒaæɔʌəɛeɪiʊuɜɝɚ]ː?'
SOURCES={variant['properties']['dataset']['const']:variant for variant in SCHEMA['$defs']['source']['oneOf']}

CHECKER=Draft202012Validator(SCHEMA)
def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))

def check_facts(d):
    """The editor supplies facts separately. Drafts may only reference a lexeme."""
    p=Path('facts')/(d['id']+'.json')
    facts=read(p)
    for k in ('id','headword','variants'):
        need(d.get(k)==facts.get(k),'facts mismatch: '+k)
    canonical=index_by_id(facts['lexemes'])
    need(set(canonical)==set(index_by_id(d['lexemes'])),'lexeme inventory')
    for l in d['lexemes']:
        for k in ('pos','pronunciations','inflections'):
            need(l[k]==canonical[l['id']][k],l['id']+' facts mismatch: '+k)

def tokens(text):
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*",text.replace('’',"'").casefold())

VERBS=set((BASE/'verb-lemmas.txt').read_text(encoding='utf8').split())
EXCEPTIONS={}
for row in (BASE/'verb-exceptions.txt').read_text(encoding='utf8').splitlines():
    inflected,lemma=row.split()
    EXCEPTIONS.setdefault(inflected,set()).add(lemma)

VERB_FORMS={}
for form,lemmas in EXCEPTIONS.items():
    for lemma in lemmas:VERB_FORMS.setdefault(lemma,set()).add(form)

def spellings(w):
    y=bool(re.search('[^aeiou]y$',w))
    third=w[:-1]+'ies' if y else w+('es' if re.search('(s|x|z|ch|sh)$',w) else 's')
    double=bool(re.fullmatch('[^aeiou]*[aeiou][bdfgklmnprt]',w))
    stem=w+w[-1] if double else w
    past=w[:-1]+'ied' if y else stem+('d' if w.endswith('e') else 'ed')
    ing=w[:-2]+'ying' if w.endswith('ie') else (w[:-1] if w.endswith('e') and not w.endswith(('ee','ye','oe')) else stem)+'ing'
    # Prefer attested doubled stems over an ambiguous single consonant.
    known=VERB_FORMS.get(w,set())
    if not double and w+w[-1]+'ing' in known and not w.endswith('l') and w!='benefit':
        ing=w+w[-1]+'ing'
        if w+w[-1]+'ed' in known:past=w+w[-1]+'ed'
    if w in ('do','go','echo','veto'):third=w+'es'
    if w.endswith('c') and w+'king' in known:past=w+'ked';ing=w+'king'
    return dict(thirdPersonSingular=third,past=past,pastParticiple=past,presentParticiple=ing)

def matches_token(expected,actual):
    if expected==actual:return True
    if expected not in VERBS:return False
    known=VERB_FORMS.get(expected,set())
    if actual in known:return True
    forms=spellings(expected)
    if actual==forms['thirdPersonSingular']:return expected not in ('be','have')
    if actual==forms['presentParticiple']:
        return not any(f.endswith('ing') and f!=actual for f in known) or expected.endswith('l')
    if actual!=forms['past']:return False
    # A suppletive past normally rules out -ed. Keep regular alternatives
    # where both are used, including different senses of the same spelling.
    if expected in {'learn','burn','dream','spell','smell','spill','spoil','kneel','leap','light','hang','show','sow','sew','prove','dive','wake','fit','quit','shine','speed','weave','lie','tear','wind','cost','bid','forecast','sneak','shave','swell','help','bet'}:
        return True
    return not any(not f.endswith(('ed','ing')) for f in known)

def phrase_token(w,forms):
    if w in forms:return '@'
    if w in {'my','your','his','her','its','our','their',"one's","somebody's"}:return 'POSS'
    if w in {'myself','yourself','himself','herself','itself','ourselves','yourselves','themselves','oneself'}:return 'SELF'
    if w.endswith("n't"):return 'not'
    return w

def phrase_terms(name,forms):
    return [phrase_token(w,forms) for w in tokens(name) if w not in ('something','somebody','someone','somewhere')]

def check_phrase(g,a,d,l):
    # Require all fixed words, in order. Free objects are outside the marked spans.
    forms={d['headword'].casefold()}|{v['text'].casefold() for vv in l['inflections'].values() for v in vv}
    spans=a['target']['spans']
    actual=[phrase_token(t,forms) for s in spans for t in tokens(s['text'])]
    for name in [g['text']]+g.get('variants',[]):
        expected=phrase_terms(name,forms)
        if len(expected)==len(actual)>=2 and all(matches_token(e,t) for e,t in zip(expected,actual)):return
    raise ValueError(a['id']+' fixed words of '+g['text']+' not fully marked')

def validate_speech(p):
    for k in ('uk','us'):
        readings=p[k]
        need(readings and all(v['form'] in READING and v['ipa'].strip() for v in readings),'Bad IPA')
        forms={v['form'] for v in readings}
        need(forms in ({'default'},{'strong','weak'}),'Use default or paired strong and weak readings')
        for v in readings:
            if v['form']!='weak' and len(re.findall(VOWELS,v['ipa']))>=2:
                need('ˈ' in v['ipa'],f'多音节音标缺少主重音 ˈ: {v["ipa"]}')

def check_text(x):
    if isinstance(x,dict):
        for k,v in x.items():
            if x.get('origin')=='corpus' and k in ('en','target','source'):continue
            check_text(v)
    elif isinstance(x,list):
        for v in x:check_text(v)
    elif isinstance(x,str):
        need(not re.search("[A-Za-z][’‘][A-Za-z]|[’‘](?:em|tis)\\b",x),"Use ASCII apostrophes: "+x)

def check_example(d,l,a):
    t=a['target'];f=t['form'];en=a['en'];aid=a['id']
    base={'noun':'singular','verb':'base','modal':'base','auxiliary':'base'}.get(l['pos'],'default')
    words=[d['headword']] if f==base else [v['text'] for v in l['inflections'].get(f,[])]
    need(words and a['zh'].strip(),aid+' form or translation')
    end=0
    found=False
    for seg in t['spans']:
        i,j=seg['start'],seg['end']
        need(type(i)==type(j)==int and end<=i<j<=len(en) and en[i:j]==seg['text'],aid+' span')
        for word in words:
            for match in re.finditer(r'(?<!\w)'+re.escape(word)+r'(?!\w)',en,re.I):
                if not i<=match.start()<match.end()<=j:continue
                token=match.group()
                # A lowercase spelling can be capitalized at sentence start.
                found |= token==word or (match.start()==0 and word.islower() and token==word.capitalize())
        end=j
    need(found,aid+' missing target inflection or wrong case')
    if a['origin']=='corpus':
        src=a['source'];spec=SOURCES.get(src['dataset'])
        need(spec and set(src)==set(spec['required']),aid+' dataset')
        for k,v in src.items():
            need(isinstance(v,str) and v.strip() and re.search(spec['properties'][k].get('pattern',r'.+'),v),aid+' source')
    else:
        need(a['origin']=='generated' and 'source' not in a,aid+' source')

def normalized(name):
    return ' '.join(unicodedata.normalize('NFKC',name).replace("’","'").casefold().split())

def phrase_names(group):
    return {normalized(name) for name in [group['text']]+group.get('variants',[])}

def validate(d):
    error=next(CHECKER.iter_errors(d),None)
    if error:raise ValueError(error.json_path+' '+error.message[:180])
    check_facts(d)
    need(d["schemaVersion"]==3 and d["id"] and d["headword"],"Invalid entry")
    need(not (set(d)-set(SCHEMA["properties"])),"Unexpected top-level fields")
    check_text(d)
    lex=index_by_id(d["lexemes"])
    expr=index_by_id(d.get("expressions",[]))
    groups=list(lex.values())+list(expr.values())
    senses=[s for g in groups for s in g["senses"]]
    examples=[a for s in senses for a in s["examples"]]
    index_by_id(groups+senses+examples)
    sm=index_by_id(senses)
    need(not set(d.get("retiredIds",[])).intersection(set(sm)|set(expr)),"已注销编号被复用")
    need(bool(lex),"No lexemes")
    for l in lex.values():
        need(l["pos"] in POS and all(l["pronunciations"][k] for k in ("uk","us")),l["id"])
        validate_speech(l['pronunciations'])
        for key,forms in l['inflections'].items():
            allowed=('plural',) if l['pos']=='noun' else ('comparative','superlative') if l['pos'] in ('adjective','adverb') else ('past','pastParticiple','presentParticiple','thirdPersonSingular') if l['pos'] in ('verb','modal','auxiliary') else ()
            need(key in allowed and forms,l['id']+' inflection')
            for form in forms:validate_speech(form['pronunciations'])
    seen={}
    for g in groups:
        base=g.get("baseLexeme",g["id"])
        need(base in lex and g["senses"],"Missing lexeme or senses: "+g["id"])
        l=lex[base]
        if 'baseLexeme' in g:
            for name in [g['text']]+g.get('variants',[]):
                key=base,g['type'],normalized(name)
                if key in seen:
                    other=seen[key]
                    raise ValueError(f"Duplicate expression {name} ({g['id']}) 冲突于 {other['id']} ({other['text']})")
                seen[key]=g
            need(g['tier']==min((s['tier'] for s in g['senses']),key=list(TIERS).index),g['id']+' tier')
        tiers=[list(TIERS).index(s["tier"]) for s in g["senses"]]
        need(tiers==sorted(tiers),g["id"]+' tier order')
        for s in g["senses"]:
            sid=s["id"]
            need(s['tier'] in TIERS and all(x in LABELS for x in s.get('labels',[])),sid+' tier or label')
            if s['grammar'].get('passive')=='prepositional_only':
                need(s['grammar'].get('preposition'),sid+' missing preposition')
            need(all(s["definition"][k] for k in ("en","zh")) and s["examples"],sid)
            need(all(r in sm and r!=sid for r in s.get("relatedSenses",[])),sid+" relatedSenses")
            if "baseLexeme" in g:
                need(s["grammar"].get("construction")==g["type"],sid+" construction")
                for pair in s.get("collocations",[]):
                    need(normalized(pair['en']) not in phrase_names(g),sid+" 搭配重复短语或变体 "+pair['en'])
            grammar=s['grammar']
            if 'preposition' in grammar:
                need(grammar.get('passive')=='prepositional_only',sid+' unexpected preposition')
            if grammar.get('transitivity')=='intransitive':
                need(grammar.get('passive')!='allowed',sid+' intransitive passive')
            if grammar.get('passive')=='prepositional_only':
                need(grammar.get('transitivity')=='intransitive',sid+' prepositional passive')
            if 'position' in grammar or 'gradable' in grammar:
                need(l['pos']=='adjective' and 'baseLexeme' not in g,sid+' adjective grammar')
            if 'baseLexeme' not in g:
                need('construction' not in grammar,sid+' unexpected phrase grammar')
                if l['pos']!='noun':need(not {'countability','numberRestriction'}.intersection(grammar),sid+' noun grammar')
                if l['pos'] not in ('verb','modal','auxiliary'):need(not {'passive','transitivity','complement'}.intersection(grammar),sid+' verb grammar')
            for a in s['examples']:
                need(a['id'].split('.')[0]==sid,a['id']+' wrong parent')
                check_example(d,l,a)
                if 'baseLexeme' in g:check_phrase(g,a,d,l)
    return lex,expr,sm,examples
