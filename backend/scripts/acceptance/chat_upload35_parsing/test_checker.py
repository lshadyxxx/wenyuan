"""Offline checks of the acceptance checker itself, not real service evidence."""
import copy
import unittest
import httpx
from matrix import EXACT35, HERE, audit, read_json
from run import Api, Runner, content_checks, source_checks, validate_runtime

class CheckerTests(unittest.TestCase):
    def test_generation_execution_status_is_not_parse_quality(self):
        from q28_exposure import historical_partial
        generation=dict(status='completed',attempt_id='old',diagnostics={'parse_outcome':'partially_succeeded'})
        self.assertTrue(historical_partial(generation,'old'))
        self.assertFalse(historical_partial(generation,'other'))
        generation['diagnostics']['parse_outcome']='succeeded'
        generation['status']='partially_succeeded'
        self.assertFalse(historical_partial(generation,'old'))

    def test_frozen_exact35_and_aliases(self):
        value=read_json(HERE/'expected.json')
        self.assertEqual(len(value['positives']),35)
        self.assertEqual({x['extension'] for x in value['positives']},EXACT35)
        self.assertEqual(len({x['id'] for x in value['negatives']}),len(value['negatives']))
        self.assertEqual(len([x for x in value['negatives'] if x['id'].startswith('audio-')]),6)
    def test_api_prefix_and_cross_origin_guard(self):
        requested=[]
        def reply(request):
            requested.append(str(request.url));return httpx.Response(200,json={'ok':True})
        with Api(base_url='http://127.0.0.1:18035/api/v1/',transport=httpx.MockTransport(reply)) as client:
            client.get('/tasks/example')
            self.assertEqual(requested,['http://127.0.0.1:18035/api/v1/tasks/example'])
            with self.assertRaises(AssertionError):client.get('https://external.invalid/api/v1/tasks')
            with self.assertRaises(AssertionError):client.get('http://127.0.0.1:18035/outside')
    def test_lost_upload_does_not_blindly_repeat_post(self):
        runner=Runner.__new__(Runner);runner.flush=lambda:None
        runner.reconcile_upload=lambda result:False
        result={'batch_id':'saved-batch','upload_started':'before-crash'}
        runner.upload({},result)
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['batch_id'],'saved-batch')
    def test_default_upload_uses_router_and_nondefault_is_explicit(self):
        from types import SimpleNamespace
        posted=[]
        runner=Runner.__new__(Runner);runner.flush=lambda:None
        runner.bytes=lambda case:b'synthetic'
        runner.state={'knowledge_base':{'id':'kb'}}
        def post(url,**kwargs):
            import json
            posted.append(json.loads(kwargs['data']['manifest']))
            return httpx.Response(201,json={'documents':[{'id':'doc'}]})
        runner.client=SimpleNamespace(post=post)
        case={'format':'txt','upload_filename':'F6.txt'}
        runner.upload(case,{'engine':'lightweight','default':True})
        runner.upload(case,{'engine':'builtin','default':False})
        self.assertNotIn('parser_overrides',posted[0])
        self.assertEqual(posted[1]['parser_overrides'],{'txt':'builtin'})
    def test_first_frame_cannot_pass_later_frame(self):
        case=next(x for x in read_json(HERE/'expected.json')['positives'] if x['extension']=='gif')
        self.assertTrue(all(content_checks(case,'F2 GIF FIRST ONLY 1357').values()))
        self.assertFalse(all(content_checks(case,'F2 GIF FIRST ONLY 1357 F2 GIF LATER EXCLUDED 9753').values()))
        self.assertFalse(all(content_checks(case,'F2 GIF LATER EXCLUDED 9753').values()))
    def test_missing_content_is_not_saved_as_pass(self):
        case=dict(required_text=['00123','2514'],forbidden_text=[])
        self.assertFalse(all(content_checks(case,'123').values()))
        self.assertTrue(all(content_checks(case,'00123 2514').values()))
    def test_cached_formula_recomputation_cannot_pass(self):
        case=dict(required_text=[],forbidden_text=[],sha256='a'*64,locator_kinds=['sheet_row'],formula_cache_value='999')
        doc=dict(id='d',source_file_id='f')
        draft=dict(items=[])
        locator=dict(kind='sheet_row',sheet='Visible',row=4)
        for value,expected in [('999',True),('3',False),('公式结果不可用',False)]:
            view=dict(units=[dict(text='工作表「Visible」第 4 行 · 列1: P0O-FORMULA, 列2: '+value,locator=locator)])
            checks=source_checks(case,doc,draft,{'id':'a'},view,{})
            self.assertEqual(checks['formula_value_not_recomputed'],expected)
        case.pop('formula_cache_value');case['formula_cache_missing']=True
        view=dict(units=[dict(text='工作表「Visible」第 4 行 · Label: P0O-FORMULA, Value: 0',locator=locator)])
        self.assertFalse(source_checks(case,doc,draft,{'id':'a'},view,{})['formula_value_not_recomputed'])
        view['units'][0]['text']='工作表「Visible」第 4 行 · Label: P0O-FORMULA, Value: 公式结果不可用'
        self.assertTrue(source_checks(case,doc,draft,{'id':'a'},view,{})['formula_value_not_recomputed'])
    def test_formula_original_column_labels_preserve_cache_assertion(self):
        case=dict(required_text=[],forbidden_text=[],sha256='a'*64,locator_kinds=['sheet_row'],formula_cache_value='999')
        locator=dict(kind='sheet_row',sheet='Visible',row=4)
        for label in ('Value','列2','B','B（隐藏列）'):
            for value,expected in [('999',True),('999.0',True),('3',False),('9999',False),('公式结果不可用',False)]:
                view=dict(units=[dict(text='工作表「Visible」第 4 行 · A: P0O-FORMULA, '+label+': '+value,locator=locator)])
                self.assertEqual(source_checks(case,dict(id='d',source_file_id='f'),dict(items=[]),dict(id='a'),view,{})['formula_value_not_recomputed'],expected,(label,value))
        case.pop('formula_cache_value');case['formula_cache_missing']=True
        for value,expected in [('公式结果不可用',True),('0',False),('3',False)]:
            view=dict(units=[dict(text='工作表「Visible」第 4 行 · A: P0O-FORMULA, B: '+value,locator=locator)])
            self.assertEqual(source_checks(case,dict(id='d',source_file_id='f'),dict(items=[]),dict(id='a'),view,{})['formula_value_not_recomputed'],expected)

    def test_runtime_gate_fails_closed_before_git(self):
        for value in ({},{'runtime_ready':True},{'runtime_ready':True,'acceptance_writes_authorized':True,'integration_sha':'x'*40}):
            with self.assertRaises(AssertionError):validate_runtime(value,'a'*64)
    def test_runtime_snapshot_preserves_exact_authorization_bytes(self):
        import json,tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import run
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);approval=base/'approval.json'
            raw=b'{"api":"http://127.0.0.1:18035/api/v1","integration_sha":"test"}'+bytes([10])
            approval.write_bytes(raw)
            args=SimpleNamespace(output=base/'evidence'/'run',runtime=approval)
            with patch.object(run,'EVIDENCE',base/'evidence'):
                runner=Runner(args,{},json.loads(raw));runner.client.close()
            self.assertEqual((args.output/'runtime.json').read_bytes(),raw)

    def test_wrong_generation_and_original_fail(self):
        case=dict(required_text=['00123'],forbidden_text=[],sha256='a'*64,locator_kinds=['line'])
        doc=dict(id='doc',source_file_id='file')
        draft=dict(document_id='doc',source_file_id='file',generation_id='gen',total=1,items=[dict(content='00123',source_locations=[{'locator':{'kind':'line','line_start':1,'line_end':1}}])])
        view=dict(document_id='doc',source_file_id='file',source_version='a'*64,attempt_id='attempt',generation_id='gen',units=[{'text':'00123'}],segments=[{'status':'ok'}])
        original=dict(status=200,sha256='a'*64,etag='"'+'a'*64+'"')
        self.assertTrue(all(source_checks(case,doc,draft,{'id':'attempt'},view,original).values()))
        stale=copy.deepcopy(view);stale['generation_id']='other'
        self.assertFalse(source_checks(case,doc,draft,{'id':'attempt'},stale,original)['draft_generation_pinned'])
        changed=dict(original,sha256='b'*64)
        self.assertFalse(source_checks(case,doc,draft,{'id':'attempt'},view,changed)['original_bytes'])
    def test_failed_or_unverified_coverage_is_not_full_pass(self):
        case=dict(required_text=['00123'],forbidden_text=[],sha256='a'*64,locator_kinds=['line'])
        doc=dict(id='doc',source_file_id='file')
        draft=dict(document_id='doc',source_file_id='file',generation_id='gen',total=1,items=[dict(content='00123',source_locations=[{'locator':{'kind':'line'}}])])
        for segment in ({'status':'failed'},{'status':'ok','provider_status':'unverified'}):
            view=dict(source_file_id='file',source_version='a'*64,document_id='doc',attempt_id='a',generation_id='gen',units=[{'text':'00123'}],segments=[segment])
            checks=source_checks(case,doc,draft,{'id':'a'},view,dict(status=200,sha256='a'*64,etag='"'+'a'*64+'"'))
            self.assertFalse(checks['coverage_no_failed_units'] and checks['coverage_no_unverified_units'])

    def test_tiff_optional_null_locator_is_equivalent_but_page_swap_fails(self):
        case=dict(required_text=['ONE','TWO'],forbidden_text=[],sha256='a'*64,locator_kinds=['image'],original_pages=[1,2])
        locators=[dict(kind='image',resource='images/page-0001.png'),dict(kind='image',resource='images/page-0002.png')]
        entries=[dict(locator=dict(locator,bbox=None),target=dict(kind='original_page',page_number=i+1)) for i,locator in enumerate(locators)]
        view=dict(units=[dict(text=text,locator=loc) for text,loc in zip(case['required_text'],locators)],manifest=dict(entries=entries))
        checks=source_checks(case,dict(id='d',source_file_id='f'),dict(items=[]),dict(id='a'),view,{})
        self.assertTrue(checks['tiff_page_text:1'] and checks['tiff_page_text:2'])
        view['manifest']['entries'][0]['target']['page_number']=2
        view['manifest']['entries'][1]['target']['page_number']=1
        checks=source_checks(case,dict(id='d',source_file_id='f'),dict(items=[]),dict(id='a'),view,{})
        self.assertFalse(checks['tiff_page_text:1'] or checks['tiff_page_text:2'])

if __name__=='__main__':unittest.main()
