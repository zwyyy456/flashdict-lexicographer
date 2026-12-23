"""Parse grouped editorial JSON without exposing internal fields to the writer."""
import json, re
from build import compile_example
from validate import matches_token, need, phrase_token, phrase_terms
GRAM={'I':dict(transitivity='intransitive',passive='not_applicable'),'T':dict(transitivity='transitive',passive='allowed'),'TI':dict(transitivity='both',passive='allowed'),'TI0':dict(transitivity='both',passive='not_applicable'),'T0':dict(transitivity='transitive',passive='not_applicable'),'IT':dict(transitivity='intransitive',passive='prepositional_only',preposition='to'),'C':dict(countability='countable'),'U':dict(countability='uncountable'),'CU':dict(countability='both'),'S':dict(numberRestriction='usually_singular'),'PL':dict(numberRestriction='usually_plural'),'-':{}}
FORMS=dict(b='base',s='singular',d='default',t='thirdPersonSingular',p='past',pp='pastParticiple',ing='presentParticiple',pl='plural',cmp='comparative',sup='superlative')
TYPES=dict(v='phrasal_verb',p='prepositional_verb',i='idiom',c='collocation')


def parse(text, *, patch=False):
    def object_from(pairs):
        obj={}
        for key,value in pairs:
            need(key not in obj, '重复 JSON 键 '+key)
            obj[key]=value
        return obj
    def normalize(value):
        if isinstance(value, str):
            return re.sub(r"(?<=[a-zA-Z])[’‘](?=[a-zA-Z])","'",value.strip())
        if isinstance(value, list):
            return [normalize(v) for v in value]
        if isinstance(value, dict):
            return {k:normalize(v) for k,v in value.items()}
        if patch and (value is None or type(value)==bool):return value
        raise ValueError('草稿只允许对象、数组或字符串')
    return normalize(json.loads(text,object_pairs_hook=object_from))

def strings(obj,key):
    items=obj.get(key,[])
    need(isinstance(items,list) and all(isinstance(x,str) and x for x in items),key+' 须为非空字符串组成的数组')
    return items

def chinese(text,key):
    need(isinstance(text,str) and re.search(r'[\u3400-\u9fff]',text),key+' 应含中文')
    return text

def definition_zh(text):
    return re.sub('[;；,]','，',chinese(text,'definition.zh')).rstrip('。！？').strip()

def add_notes(obj,target):
    for value in strings(obj,'notes'):
        kind={'!':'common_mistake','?':'comparison'}.get(value[0],'usage')
        text=value if kind=='usage' else value[1:].strip()
        target.setdefault('usageNotes',[]).append(dict(type=kind,zh=chinese(text,'notes')))

def grammar_of(code):
    first,*mods=(s.strip() for s in code.split(','))
    if mods and {first,mods[0]}=={'C','U'}:
        first='CU'
        mods.pop(0)
    if first.startswith('IP:'):
        prep=' '.join(first[3:].split())
        need(re.fullmatch(r'[a-z]+(?: [a-z]+)*',prep),'IP: 后须给出介词')
        g=dict(transitivity='intransitive',passive='prepositional_only',preposition=prep)
    else:
        need(first in GRAM,'未知语法 '+first)
        g=GRAM[first].copy()
    for mod in mods:
        if mod in ('gradable','ungradable'):k,v='gradable',mod=='gradable'
        elif mod in ('state','adjective'):k,v='complement',mod
        elif mod in ('S','PL'):k,v='numberRestriction',GRAM[mod]['numberRestriction']
        elif mod in ('usually_predicative','usually_attributive','attributive_only','predicative_only'):k,v='position',mod
        else:raise ValueError('未知限制 '+mod)
        need(k not in g,'重复或冲突的语法限制 '+mod)
        g[k]=v
    return g

def form_map(head,lex):
    base={'noun':'s','verb':'b','modal':'b','auxiliary':'b'}.get(lex['pos'],'d')
    forms={head:{base}}
    for code,name in FORMS.items():
        for item in lex['inflections'].get(name,[]):
            forms.setdefault(item['text'],set()).add(code)
    return forms

def occurrences(text,forms):
    result=[]
    for word,slots in forms.items():
        for m in re.finditer(r'(?<!\w)'+re.escape(word)+r'(?!\w)',text,re.I):
            if m.group()==word or (m.start()==0 and word.islower() and m.group()==word.capitalize()):
                result.append((m.start(),m.end(),slots))
    return sorted(result)

def auto_phrase(text,names,forms):
    # Keep every possible match until a second one establishes ambiguity.
    words=list(re.finditer(r"\b[^\W_]+(?:'[^\W_]+)*",text))
    actual=[phrase_token(w.group().casefold(),forms) for w in words]
    paths=set()
    for name in names:
        seq=phrase_terms(name,forms)
        if '@' not in seq or len(seq)<2:continue
        # At a given prefix length all partial paths have the same possible suffixes.
        prefixes=[[] for _ in range(len(seq)+1)]
        prefixes[0]=[()]
        for i,token in enumerate(actual):
            for j in range(len(seq)-1,-1,-1):
                if len(prefixes[j+1])<2 and matches_token(seq[j],token):
                    prefixes[j+1].extend(p+(i,) for p in prefixes[j][:2-len(prefixes[j+1])])
        paths.update(prefixes[-1])
    need(len(paths)==1,'短语固定词无法唯一定位，请用 [[...]] 标出完整固定部分')
    spans=[]
    for i in next(iter(paths)):
        m=words[i]
        if spans and text[spans[-1][1]:m.start()]==' ':
            spans[-1][1]=m.end()
        else:spans.append([m.start(),m.end()])
    for i,j in reversed(spans):
        text=text[:i]+'[['+text[i:j]+']]'+text[j:]
    return text

def example(obj,forms,names):
    text=obj['example']
    zh=chinese(obj['translation'],'translation')
    need(isinstance(text,str) and text,'英文例句为空')
    marked='[[' in text or ']]' in text
    if marked:
        # Use the same offset/escape rules as the final renderer.
        parsed=compile_example(dict(en=text,zh=zh,form='default'),'draft',1)
        spans=parsed['target']['spans']
        parts=[m for m in occurrences(parsed['en'],forms)
               if any(t['start']<=m[0] and m[1]<=t['end'] for t in spans)]
        need(parts,'标记未命中当前词元')
        if not names:
            need(len(spans)==len(parts)==1 and (spans[0]['start'],spans[0]['end'])==parts[0][:2],
                 '主词义只能圈出一次实际词形')
    else:
        parts=occurrences(text,forms)
        need(parts,'例句未匹配本词元词形或大小写错误')
        need(len(parts)==1,'目标出现多次，请用 [[...]] 消歧')
        i,j,_=parts[0]
        text=auto_phrase(text,names,{w.casefold() for w in forms}) if names else text[:i]+'[['+text[i:j]+']]'+text[j:]
    slots=set.intersection(*(p[2] for p in parts))
    choices='/'.join(sorted(slots))
    need(slots,'标记了不同词形，请核查例句')
    if 'form' in obj:
        form=obj['form']
        need(isinstance(form,str) and form in slots,'form 与实际词形不符，应为 '+choices)
    else:
        need(len(slots)==1,'同形必须显式指定 form，可选 '+choices)
        form=next(iter(slots))
    return dict(form=FORMS[form],en=text,zh=zh)

def sense(item,forms,group,sid):
    required={'tier','grammar','zh','en','example','translation'}
    optional={'phrase','form','notes','extra','labels','synonyms','antonyms','relatedSenses','patterns','collocations'}
    need(isinstance(item,dict),'义项必须是对象')
    need(required<=item.keys(),'缺少 '+str(sorted(required-item.keys())))
    need(item.keys()<=required|optional,'未知字段 '+str(sorted(item.keys()-required-optional)))
    need(all(isinstance(item[k],str) for k in required),'必填值均为字符串')
    need(item['tier'] in ('c','e','r'),'tier 应为 c/e/r')
    need(re.search('[a-zA-Z]',item['en']),'缺少英文释义')
    gr=grammar_of(item['grammar'])
    names=[]
    if 'baseLexeme' in group:
        gr['construction']=group['type']
        names=[group['text']]+group.get('variants',[])
    out=dict(id=sid,tier={'c':'core','e':'extended','r':'rare'}[item['tier']],
             definition=dict(zh=definition_zh(item['zh']),en=item['en']),grammar=gr,
             examples=[example(item,forms,names)])
    extra=item.get('extra',[])
    need(isinstance(extra,list),'extra 应为数组')
    for idx,ex in enumerate(extra):
        try:
            need(isinstance(ex,dict) and {'example','translation'}<=ex.keys()<={'example','translation','form'},'补充例句字段错误')
            out['examples'].append(example(ex,forms,names))
        except ValueError as e:raise ValueError(f'extra[{idx}] {e}') from e
    add_details(item,out)
    return out

def add_details(item,out):
    for name,field in [('patterns','pattern'),('collocations','en')]:
        for pair in strings(item,name):
            left,sep,right=pair.rpartition('=')
            need(sep and left.strip(),name+' 需用 英文=中文')
            out.setdefault(name,[]).append({field:left.strip(),'zh':chinese(right.strip(),name)})
    add_notes(item,out)
    for key in ('labels','synonyms','antonyms','relatedSenses'):
        values=strings(item,key)
        if values:out[key]=values

def expand(text,facts):
    obj=parse(text)
    inventory={l['id']:l for l in facts['lexemes']}
    need(isinstance(obj,dict) and set(obj)==set(inventory),'顶层须且仅须包含词元 '+', '.join(inventory))
    lex=[];phr={};number=0
    for key,info in inventory.items():
        data=obj[key]
        need(isinstance(data,dict) and {'guide','senses'}<=data.keys()<={'guide','senses','notes'},key+' 只收 guide、senses、可选 notes')
        need(isinstance(data['senses'],list),key+'.senses 应为数组')
        forms=form_map(facts['headword'],info)
        group=dict(id=key,guide=chinese(data['guide'],key+'.guide'),senses=[])
        add_notes(data,group)
        lex.append(group)
        for i,item in enumerate(data['senses']):
            number+=1
            try:
                parent=group
                need(isinstance(item,dict),'需要义项对象')
                if 'phrase' in item:
                    need(isinstance(item['phrase'],str),'phrase 应为字符串')
                    kind,sep,body=item['phrase'].partition(':')
                    need(sep and kind in TYPES,'短语前缀应为 v: p: i: c:')
                    main,*variants=(v.strip() for v in body.split(' / '))
                    parent=phr.setdefault((key,kind,main),dict(id='x'+str(len(phr)+1),baseLexeme=key,type=TYPES[kind],text=main,senses=[]))
                    if variants:
                        need(parent.get('variants',variants)==variants,'短语变体不一致')
                        parent['variants']=variants
                parent['senses'].append(sense(item,forms,parent,'s'+str(number)))
            except (ValueError,KeyError,TypeError) as e:
                raise ValueError(f'{key}.senses[{i}] (s{number}) {e}') from e
        need(group['senses'],key+' 至少需要一个非短语义')
    return dict(lexemes=lex,expressions=list(phr.values()))
