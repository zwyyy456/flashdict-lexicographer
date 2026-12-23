"""Apply a single editorial delta in memory. word.revise checks IDs and facts before publication."""
from copy import deepcopy
from itertools import count

from build import compile_example, finish_groups
from compact import add_details, add_notes, chinese, definition_zh, example, form_map, grammar_of, parse, strings
from validate import SCHEMA, index_by_id, need

ACTIONS = {'lexeme_updates', 'expression_updates', 'sense_updates', 'delete_senses',
           'add_senses', 'add_expressions'}
DETAILS = {'patterns', 'collocations', 'labels', 'synonyms', 'antonyms', 'relatedSenses', 'usageNotes'}
REQUIRED = {'definition', 'examples', 'grammar', 'tier'}
GRAMMAR = set(SCHEMA['$defs']['grammar']['properties']) - {'construction'}


def fields(obj, required, optional=()):
    need(isinstance(obj, dict) and obj, '需要非空补丁对象')
    need(required <= obj.keys(), '缺少字段 '+str(sorted(required-obj.keys())))
    extra = obj.keys()-required-set(optional)
    need(not extra, '未知字段 '+str(sorted(extra)))


def grammar_change(old, value):
    if isinstance(value, str):
        return grammar_of(value)
    fields(value, set(), GRAMMAR)
    result = old.copy()
    for key, item in value.items():
        if item is None:
            need(key in result, '无法删除不存在的语法字段 '+key)
            del result[key]
        else:
            result[key] = item
    if result.get('transitivity') == 'both':
        need(result.get('passive') in ('allowed', 'not_applicable'), '两用动词须明确被动限制')
    return result


def edit_sense(s, change, group, forms):
    fields(change, set() if 'definition' in s else REQUIRED, REQUIRED | DETAILS)
    if 'tier' in change:
        s['tier'] = change['tier']
    if 'definition' in change:
        definition = change['definition']
        fields(definition, set() if 'definition' in s else {'zh','en'}, {'zh','en'})
        if 'zh' in definition:
            definition['zh'] = definition_zh(definition['zh'])
        s.setdefault('definition', {}).update(definition)
    if 'grammar' in change:
        s['grammar'] = grammar_change(s.get('grammar', {}), change['grammar'])
        if 'baseLexeme' in group:
            s['grammar']['construction'] = group['type']
    if 'examples' in change:
        items = change['examples']
        need(isinstance(items, list) and items, 'examples 不能为空')
        names = [group['text']]+group.get('variants', []) if 'baseLexeme' in group else []
        compiled = []
        for i, item in enumerate(items, 1):
            fields(item, {'example','translation'}, {'form'})
            compiled.append(compile_example(example(item, forms, names), s['id'], i))
        s['examples'] = compiled
    details = {}
    for key in DETAILS.intersection(change):
        s.pop(key, None)
        details['notes' if key == 'usageNotes' else key] = change[key]
    add_details(details, s)


def apply_patch(entry, text):
    changes = parse(text, patch=True)
    fields(changes, set(), ACTIONS)
    need(all(isinstance(v, list) for v in changes.values()) and any(changes.values()), '补丁各项须为数组且至少有一项操作')
    d = deepcopy(entry)
    lex = index_by_id(d['lexemes'])
    phrases = index_by_id(d['expressions'])
    groups = {**lex, **phrases}
    senses = index_by_id(s for g in groups.values() for s in g['senses'])
    parents = {s['id']:g for g in groups.values() for s in g['senses']}
    remove = strings(changes, 'delete_senses')
    deleted = set(remove)
    need(len(deleted)==len(remove) and deleted <= senses.keys(), '重复或未知的删除编号 '+str(remove))
    used = set(senses) | set(phrases) | set(d.get('retiredIds', []))

    def numbers(prefix):
        return count(1+max((int(k[1:]) for k in used if k.startswith(prefix)), default=0))
    sn, xn = numbers('s'), numbers('x')

    def updates(action, inventory):
        seen = set()
        for item in changes.get(action, []):
            need(isinstance(item, dict) and len(item)>1 and 'id' in item, action+' 需要 id 和修改字段')
            key = item['id']
            need(key in inventory and key not in seen and key not in deleted, action+' 编号未知、重复或与删除冲突 '+str(key))
            seen.add(key)
            yield inventory[key], {k:v for k,v in item.items() if k!='id'}

    for l, change in updates('lexeme_updates', lex):
        fields(change, set(), {'guide','usageNotes'})
        if 'guide' in change:
            l['guide'] = chinese(change['guide'], 'guide')
        if 'usageNotes' in change:
            l.pop('usageNotes', None)
            add_notes({'notes':change['usageNotes']}, l)
    for g, change in updates('expression_updates', phrases):
        fields(change, set(), {'type','text','variants'})
        if 'text' in change:
            need(isinstance(change['text'],str) and change['text'], '短语名称须为非空字符串')
        g.update(change)
        if 'variants' in change and not strings(change,'variants'):
            del g['variants']
        for s in g['senses']:
            s['grammar']['construction'] = g['type']

    def edit(g, s, change):
        l = lex[g.get('baseLexeme', g['id'])]
        try:
            edit_sense(s, change, g, form_map(d['headword'],l))
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(s['id']+' '+str(error)) from error

    def append(g, change):
        s = dict(id='s'+str(next(sn)))
        edit(g, s, change)
        g['senses'].append(s)

    for s, change in updates('sense_updates', senses):
        edit(parents[s['id']], s, change)
    for item in changes.get('add_senses', []):
        fields(item, REQUIRED | {'parent'}, DETAILS)
        need(item['parent'] in groups, '未知 parent '+str(item['parent']))
        append(groups[item['parent']], {k:v for k,v in item.items() if k!='parent'})
    for item in changes.get('add_expressions', []):
        fields(item, {'baseLexeme','type','text','senses'}, {'variants'})
        need(item['baseLexeme'] in lex, '短语词元不存在')
        need(isinstance(item['text'],str) and item['text'], '短语名称须为非空字符串')
        strings(item, 'variants')
        need(isinstance(item['senses'],list) and item['senses'], '新短语必须有义项')
        g = dict(item, id='x'+str(next(xn)), senses=[])
        for change in item['senses']:
            append(g, change)
        d['expressions'].append(g)

    for g in d['lexemes']+d['expressions']:
        g['senses'] = [s for s in g['senses'] if s['id'] not in deleted]
        for s in g['senses']:
            if 'relatedSenses' in s:
                keep = [r for r in s['relatedSenses'] if r not in deleted]
                if keep:
                    s['relatedSenses'] = keep
                else:
                    del s['relatedSenses']
    d['expressions'] = [g for g in d['expressions'] if g['senses']]
    finish_groups(d)
    return d
