"""Compose an editorial draft with a trusted, separately supplied fact record."""
import re,copy
from pathlib import Path
from validate import TIERS, need, read, validate, index_by_id, normalized, phrase_names

def compile_example(a,sid,i):
    need(set(a) in ({'en','zh','form'},{'en','zh','form','source'}),sid+' unexpected example field')
    text=a['en']
    # Offsets count Unicode code points in the unmarked source, never JSON bytes.
    out=[];spans=[];start=None;depth=0;j=0
    while j<len(text):
        pair=text[j:j+2]
        if pair in (r'\[',r'\]',r'\\'):
            out.append(pair[1]);j+=2
        elif pair=='[[':
            need(start is None,sid+' nested target')
            start=len(out);j+=2
        elif pair==']]' and depth==0:
            need(start is not None,sid+' unexpected ]]')
            piece=''.join(out[start:])
            need(piece.strip()==piece and piece,sid+' bracket spacing')
            spans.append(dict(start=start,end=len(out),text=piece))
            start=None;j+=2
        else:
            if text[j]=='[':depth+=1
            if text[j]==']':depth=max(0,depth-1)
            out.append(text[j]);j+=1
    need(start is None and spans,sid+' target brackets')
    out=''.join(out)
    obj=dict(id=f'{sid}.e{i}',en=out,zh=a['zh'],origin='generated',target=dict(form=a['form'],spans=spans))
    if 'source' in a:
        obj.update(origin='corpus',source=a['source'])
    return obj

def finish_groups(data):
    for g in data['lexemes']+data['expressions']:
        need(g['senses'],g['id']+' 至少需要一个义项')
        g['senses'].sort(key=lambda s:list(TIERS).index(s['tier']))
        if 'baseLexeme' not in g:continue
        g['tier']=g['senses'][0]['tier']
        names=phrase_names(g)
        for s in g['senses']:
            if 'collocations' not in s:continue
            keep=[a for a in s['collocations'] if normalized(a['en']) not in names]
            if keep:s['collocations']=keep
            else:del s['collocations']

def compose(key,draft):
    need(re.fullmatch('[a-z0-9][a-z0-9_-]*',key),'entry id')
    facts=read(Path('facts')/(key+'.json'))
    need(facts['id']==key and set(draft)=={'lexemes','expressions'},'draft can only supply lexemes and expressions')
    data=copy.deepcopy(draft)
    lex=index_by_id(data['lexemes'])
    need(set(lex)==set(index_by_id(facts['lexemes'])),'lexeme mismatch')
    for l in facts['lexemes']:
        content=lex[l['id']]
        need(set(content)<={'id','guide','senses','usageNotes'},'draft attempted to set facts')
        l.update(content)
    data.update(facts,schemaVersion=3)
    for x in data['expressions']:
        need('tier' not in x,'expression tier is derived')
    finish_groups(data)
    for g in data['lexemes']+data['expressions']:
        for s in g['senses']:
            s['examples']=[compile_example(a,s['id'],i) for i,a in enumerate(s['examples'],1)]
    validate(data)
    return data
