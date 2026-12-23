import os,sys,tempfile,unittest,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from validate import validate_speech,matches_token,BASE,read
from bootstrap import british
from word import audit,write,dump,compose,expand

class EntryTests(unittest.TestCase):
    def test_vowels(self):
        def check(x):
            validate_speech({'uk':[dict(ipa=x,form='default')],'us':[dict(ipa='laɪ',form='default')]})
        for v in ('keə','nɪə','pʊə','ˈkeərɪŋ','ˈlaɪɪŋ'):check(v)
        self.assertEqual(british('kˈɛə'),'keə')
        for v in ('keərɪŋ','laɪɪŋ','tʃɑːrdʒɪz'):
            with self.assertRaises(ValueError):check(v)
    def test_verbs(self):
        for pair in 'stop:stopped hop:hopping plan:planned prefer:preferred drop:dropping see:saw travel:travelled travel:traveled admit:admitted'.split():
            self.assertTrue(matches_token(*pair.split(':')),pair)
        for pair in 'open:openned visit:visitting offer:offerred hop:hoped stop:stoped prefer:prefered plan:planed see:seed make:maked'.split():
            self.assertFalse(matches_token(*pair.split(':')),pair)
    def setUp(self):
        self.facts=read(BASE/'facts/record.json')
        self.draft={
            'l1':{'guide':'记录','senses':[
                dict(tier='e',grammar='C,U',zh=' 记录 ',en='a written account',example='Keep a record.',translation='保留记录。',
                     patterns=['a record of something=某事的记录'],relatedSenses=['s2']),
                dict(tier='c',grammar='C',zh='纪录',en='the best result',example='She broke two records.',
                     translation='她打破了两项纪录。',collocations=['break a record=打破纪录']),
                dict(tier='e',grammar='-',phrase='i:on record',zh='有记录的',en='officially documented',
                     example='It’s on record.',translation='这有记录。',patterns=['go on record=公开表态'])]},
            'l2':{'guide':'录制','senses':[
                dict(tier='c',grammar='T',zh='录制',en='to store sounds',example='She records songs.',
                     translation='她录制歌曲。',collocations=['record music=录制音乐'],synonyms=['capture'],antonyms=['erase'])]}}
        self.verb=self.draft['l2']['senses'][0]

    def expand(self):
        return expand(dump(self.draft),self.facts)

    def test_ambiguous_form_per_example(self):
        self.verb.update(example='She recorded a song.')
        with self.assertRaisesRegex(ValueError,'form'):self.expand()
        self.verb.update(form='p',extra=[dict(example='The song was recorded.',translation='录制了这首歌。')])
        with self.assertRaisesRegex(ValueError,r'extra\[0\].*form'):self.expand()
        ex=self.verb['extra'][0]
        ex['form']='ing'
        with self.assertRaisesRegex(ValueError,'form'):self.expand()
        ex['form']='pp'
        self.assertEqual([v['form'] for v in self.expand()['lexemes'][1]['senses'][0]['examples']],['past','pastParticiple'])
        self.verb.update(example='She [[recorded]] a song.')
        del self.verb['form']
        with self.assertRaisesRegex(ValueError,'form'):self.expand()

    def test_ambiguous_target_and_separated_phrase(self):
        self.verb.update(example='We record a record.')
        with self.assertRaisesRegex(ValueError,'多次'):self.expand()
        self.verb.update(example='We [[record]] a record.')
        self.assertEqual(self.expand()['lexemes'][1]['senses'][0]['examples'][0]['form'],'base')
        for bad in ['We [[record a]] record.', 'We [[record]] a [[record]].','We record [[a]] record.']:
            self.verb['example']=bad
            with self.assertRaises(ValueError):self.expand()
        from compact import example
        x=example({'example':'She ran the battery down.', 'translation':'她耗光了电池。'}, {'run':{'b'},'ran':{'p'}}, ['run something down'])
        self.assertEqual(x['en'],'She [[ran]] the battery [[down]].')
        with self.assertRaisesRegex(ValueError,'form'):
            example({'example':'Cut the rope.', 'translation':'剪绳子。'}, {'cut':{'b','p','pp'}}, [])

    def test_forbidden_fields(self):
        with self.assertRaisesRegex(ValueError,'重复 JSON 键'):expand('{"l1":{},"l1":{}}',self.facts)
        self.verb['pronunciations']={}
        with self.assertRaisesRegex(ValueError,'未知字段'):self.expand()

    def test_heteronyms(self):
        from word import pronunciation_hint
        from validate import index_by_id
        def reads(*items):
            return {'uk':[dict(ipa=ipa,form=form) for form,ipa in items],
                    'us':[dict(ipa='kæn',form='default')]}
        self.assertIn('l2', pronunciation_hint(index_by_id(self.facts['lexemes'])))
        lex={'l1':dict(pronunciations=reads(('strong','kæn'),('weak','kən'))),
             'l2':dict(pronunciations=reads(('default','kæn')))}
        self.assertEqual(pronunciation_hint(lex),'')
        lex['l2']['pronunciations']['uk'][0]['ipa']='kɒn'
        hint=pronunciation_hint(lex)
        self.assertIn('uk',hint)
        self.assertNotIn('us',hint)

    def test_patch(self):
        from word import revise
        old=Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                write(Path('facts/record.json'),dump(self.facts))
                path=Path('entries/record.json')
                self.verb['grammar']='TI'
                write(path,dump(compose('record',self.expand())))
                def patch(**changes):
                    write(Path('patches/record.json'),dump(changes))
                    revise('record',patch=True)
                    return read(path)
                verb=read(path)['lexemes'][1]['senses'][0]
                self.assertEqual(verb['grammar'],dict(transitivity='both',passive='allowed'))
                definition=dict(zh='私下说的；非正式的', en='not for publication')
                added=dict(tier='core',definition=definition,grammar='-',
                           examples=[dict(example='This is off the record.',translation='这话不供公开。')],
                           collocations=['OFF  THE RECORD=私下说的'])
                phrase=dict(baseLexeme='l1',type='idiom',text='off the record',senses=[added])
                d=patch(delete_senses=['s2'],add_expressions=[phrase],
                        sense_updates=[dict(id='s4',grammar='TI0')])
                self.assertNotIn('relatedSenses',d['lexemes'][0]['senses'][0])
                self.assertEqual(d['lexemes'][1]['senses'][0]['grammar']['passive'],'not_applicable')
                s=d['expressions'][-1]['senses'][0]
                self.assertEqual(s['examples'][0]['target']['spans'][0]['text'],'off the record')
                self.assertEqual(s['definition']['zh'],'私下说的，非正式的')
                self.assertNotIn('collocations',s)
                for change,error in [
                    (dict(delete_senses=['s99']),'删除'),
                    (dict(lexeme_updates=[dict(id='l1',inflections={})]),'未知字段'),
                    (dict(sense_updates=[dict(id='s4',grammar={'nonsense':None})]),'未知字段'),
                    (dict(sense_updates=[dict(id='s1',relatedSenses=['s99'])]),'relatedSenses'),
                    (dict(sense_updates=[dict(id='s4',collocations=[])]),'senses'),
                    (dict(add_expressions=[dict(phrase,text='in confidence',variants=['Off the record'])]),
                     r'冲突于 x2 \(off the record\)')]:
                    with self.assertRaisesRegex(ValueError,error):patch(**change)
                    self.assertEqual(read(path),d)
                d=patch(delete_senses=['s5'],sense_updates=[dict(id='s4',grammar={'passive':'allowed'})])
                self.assertEqual(d['lexemes'][1]['senses'][0]['grammar'],verb['grammar'])
                self.assertEqual(set(d['retiredIds']),{'s2','s5','x2'})
                d=patch(add_expressions=[phrase])
                self.assertEqual(d['expressions'][-1]['id'],'x3')
                self.assertEqual(d['expressions'][-1]['senses'][0]['id'],'s6')
                d['expressions'][-1]['id']='x2'
                write(Path('revisions/record.json'),dump(d))
                with self.assertRaisesRegex(ValueError,'注销'):revise('record')
            finally:os.chdir(old)


    def test_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            old=Path.cwd()
            try:
                os.chdir(tmp)
                Path('facts').mkdir()
                shutil.copy(BASE/'facts/record.json','facts')
                d=compose('record',self.expand())
                core,note=d['lexemes'][0]['senses']
                self.assertEqual((core['id'],core['examples'][0]['target']['form']),('s2','plural'))
                self.assertEqual(note['grammar']['countability'],'both')
                self.assertEqual(note['definition']['zh'],'记录')
                self.assertEqual(d['expressions'][0]['senses'][0]['examples'][0]['en'],"It's on record.")
                self.assertEqual(d['lexemes'][1]['senses'][0]['examples'][0]['target']['form'],'thirdPersonSingular')
                write(Path('entries/record.json'),dump(d))
                audit('record')
                text=Path('checks/record.audit.txt').read_text()
                for val in ('a record of something=某事的记录','record music=录制音乐','go on record=公开表态','capture','erase','关联 s2','[[on record]]','[[records]]'):self.assertIn(val,text)
            finally:os.chdir(old)

if __name__=='__main__':unittest.main()
