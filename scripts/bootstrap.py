"""Draft conservative candidates. Never install them as verified facts."""
import re
from validate import EXCEPTIONS, VOWELS, spellings

CMU=dict(zip(
    'AA AE AH AO AW AY B CH D DH EH ER EY F G HH IH IY JH K L M N NG OW OY P R S SH T TH UH UW V W Y Z ZH'.split(),
    'ɑː æ ʌ ɔː aʊ aɪ b tʃ d ð e ɝ eɪ f ɡ h ɪ iː dʒ k l m n ŋ oʊ ɔɪ p r s ʃ t θ ʊ uː v w j z ʒ'.split()))
ONSETS=set('pr br tr dr kr ɡr fr θr ʃr pl bl kl ɡl fl sl sp st sk sm sn sw tw kw spr str skr spl'.split())

def stressed(parts):
    nuclei=[i for i,(v,_) in enumerate(parts) if re.fullmatch(VOWELS,v)]
    if not nuclei:return None
    marks={}
    for n,i in enumerate(nuclei):
        mark=parts[i][1]
        if not mark or len(nuclei)==1:continue
        left=0 if n==0 else nuclei[n-1]+1
        onset=i
        if n==0:onset=0
        elif left<i and parts[i-1][0]!='ŋ':
            onset=i-1
            while onset>left and ''.join(p[0] for p in parts[onset-1:i]) in ONSETS:onset-=1
        marks[onset]=mark
    return ''.join(marks.get(i,'')+v for i,(v,_) in enumerate(parts))

def american(raw):
    parts=[]
    for token in raw.split():
        p=token.rstrip('012')
        if p not in CMU:return None
        v={'AH0':'ə','ER0':'ɚ'}.get(token,CMU[p])
        parts.append((v,{'1':'ˈ','2':'ˌ'}.get(token[-1],'')))
    return stressed(parts)

def british(raw):
    raw=raw.replace('ɹ','r').replace('ɐ','ʌ').replace('ɛ','e').replace('g','ɡ')
    parts=[];mark=''
    for p in re.findall(VOWELS+r'|tʃ|dʒ|.',raw):
        if p in ('ˈ','ˌ'):mark=p;continue
        if not re.fullmatch(VOWELS+r'|tʃ|dʒ|[pbtdkɡfvθðszʃʒhmnŋlrwj]',p):return None
        parts.append((p,mark));mark=''
    return stressed(parts)

def inflected(ipa,kind,base_word='',side=''):
    linking_r=False
    if kind in ('thirdPersonSingular','plural'):
        end='ɪz' if ipa.endswith(tuple('szʃʒ')) else 's' if ipa.endswith(tuple('ptkfθ')) else 'z'
    elif kind=='presentParticiple':
        if side=='uk' and base_word.endswith(('r','re')) and not ipa.endswith('r'):
            end='rɪŋ'
            linking_r=True
        else:
            end='ɪŋ'
    else:end='ɪd' if ipa.endswith(('t','d')) else 't' if ipa.endswith(tuple('pkfθsʃ')) else 'd'
    if 'ˈ' not in ipa and 'ɪ' in end:ipa='ˈ'+ipa
    return ipa+end,linking_r

def draft(key,head,lookup):
    src=lookup(head)
    issues=[];derived=[];seen={}
    def sounds(text,base=None,kind=None):
        if text in seen:return seen[text]
        rec=lookup(text) if text!=head else src
        result={}
        for side,field,convert in [('uk','brit',british),('us','cmu',american)]:
            raw=rec.get(field,[])
            values=list(dict.fromkeys(filter(None,map(convert,raw))))
            if raw and (len(raw)!=1 or not values):
                issues.append(f'{text} {side} 核对原始读音 {raw}')
            if base and len(base[side])==1:
                expected,linking_r=inflected(base[side][0]['ipa'],kind,head,side)
                if not raw:
                    values=[expected]
                    derived.append(f'{text} {side}')
                    if linking_r:
                        issues.append(f'{text} {side} 规则补入连读 r ({expected})，须核对')
                elif expected not in values:
                    issues.append(f'{text} {side} 字典 {values} 与规则 {expected} 不同')
            if not values:issues.append(f'{text} {side} 缺少可用读音')
            result[side]=[dict(ipa=v,form='default') for v in values]
        seen[text]=result
        return result
    root=sounds(head)
    if any(k.endswith('_lower_fallback') for k in src):issues.append('大小写不同的候选不进入音标，须人工选择')
    tags={p for p,_,_ in src.get('senses',[])}
    lex=[]
    if 'n' in tags:issues.append('核实名词可数性，复数仅为拼写候选，不可数义不据此自动收复数')
    for tag,pos in [('v','verb'),('n','noun'),('a','adjective'),('r','adverb')]:
        if tag not in tags:continue
        forms={}
        if pos in ('noun','verb') and re.fullmatch('[a-z]+',head):
            regular=spellings(head)
            if tag=='n':regular={'plural':regular['thirdPersonSingular']}
            doubled_extra=set()
            if tag=='v' and not re.fullmatch('[^aeiou]*[aeiou][bdfgklmnprt]',head) and re.search('[^aeiou][aeiou][bdfgklmnprt]$',head):
                doubled_ed=head+head[-1]+'ed'
                doubled_ing=head+head[-1]+'ing'
                v_forms=set(src.get('forms',{}).get('v',[]))
                in_wn=doubled_ed in v_forms and doubled_ing in v_forms
                has_dbl=in_wn or any(lookup(w).get(f) for w in (doubled_ed,doubled_ing) for f in ('cmu','brit'))
                has_reg=any(lookup(w).get(f) for w in (regular['past'],regular['presentParticiple']) for f in ('cmu','brit'))
                if head.endswith('l'):
                    if has_dbl and not has_reg:
                        regular.update(past=doubled_ed,pastParticiple=doubled_ed,presentParticiple=doubled_ing)
                        issues.append(f'verb {head} 采用双写词形 ({doubled_ed}/{doubled_ing})，请核实')
                    elif has_dbl:
                        doubled_extra.update((doubled_ed,doubled_ing))
                elif in_wn or (has_dbl and not has_reg):
                    regular.update(past=doubled_ed,pastParticiple=doubled_ed,presentParticiple=doubled_ing)
                    issues.append(f'verb {head} 采用双写词形 ({doubled_ed}/{doubled_ing})，请核实')
                elif has_dbl:
                    doubled_extra.update((doubled_ed,doubled_ing))
            extra=(set(src.get('forms',{}).get(tag,[]))|doubled_extra)-set(regular.values())
            if tag=='v':
                extra.update(f for f,lemmas in EXCEPTIONS.items() if head in lemmas and f not in regular.values())
            if extra:
                issues.append(f'{pos} 存在其他变形 {sorted(extra)}，需核实语法槽位，未自动填写')
            else:
                for kind,text in regular.items():
                    forms[kind]=[dict(text=text,pronunciations=sounds(text,root,kind))]
        elif pos in ('noun','verb','adjective'):
            issues.append(f'{pos} 核对词形和适用限制')
        lex.append(dict(id='l'+str(len(lex)+1),pos=pos,pronunciations=root,inflections=forms))
    if not lex or tags-{'v','n','a','r'}:issues.append('核实词性和词元清单')
    return dict(id=key,headword=head,variants=[],lexemes=lex),list(dict.fromkeys(issues)),derived
