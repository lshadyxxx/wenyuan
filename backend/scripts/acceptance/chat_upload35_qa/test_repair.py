"""AC-R2 offline regression tests; synthetic evidence, no service/model calls."""
from copy import deepcopy
import unittest

from adapters import coverage_projection, project_locations
from checker import check_case, validate_locations
from common import InvalidEvidence
from synthetic import sample_case


class CoverageProjectionTests(unittest.TestCase):
    def test_complete_parse_counts_verified_empty_segments_separately(self):
        case, spec = sample_case()
        where = case['source']['units'][0]['locator']
        segments = [dict(locator=where, status='ok'), dict(locator=where, status='empty')]
        coverage = dict(complete=True, total_units=2, available_units=1, missing=[], limitations=[])
        case['source'].update(segments=segments, coverage=deepcopy(coverage))
        case['attachment']['coverage'] = deepcopy(coverage)
        case['attachment']['diagnostics'] = []
        value, proof = coverage_projection(case['attachment'], case['source'], dict(locations=[dict(start=0,end=1)]), warnings=[])
        self.assertEqual(value, coverage)
        self.assertEqual(proof['segment_status_counts'], dict(ok=1, empty=1, failed=0, unverified=0))
        self.assertTrue(check_case(case, spec)['checker_passed'])
        case['source']['segments'][1]['status'] = 'failed'
        self.assertFalse(check_case(case, spec)['checker_passed'])


class NormalizedMappingTests(unittest.TestCase):
    def test_csv_markup_and_normalized_case_have_reproducible_unit_proof(self):
        text = '|       |       |'+chr(10)+'|-------|-------|'+chr(10)+'| MAT-001 | 12 |'+chr(10)
        where = dict(kind='sheet_row', sheet='', row=1)
        source = dict(units=[dict(text='mat-00112', locator=where)])
        bundle = dict(text=text, content_hash=__import__('hashlib').sha256(text.encode()).hexdigest(),
                      locations=[dict(start=36, end=len(text), locator=where, mapping='exact')])
        ref = dict(actual_text=text, span_start=0, span_end=len(text), text_offset_basis='normalized_full_text',
                   source_locations=deepcopy(bundle['locations']), location_status='located', precise_location=False)
        projected = project_locations(ref, source, bundle)
        source['normalization_evidence'] = deepcopy(bundle)
        ref['source_locations'] = projected
        validate_locations(ref, source, dict(locator_kinds=['sheet_row']))
        self.assertTrue(any(v.get('normalization_proof') for v in projected))
        self.assertEqual(source['units'][0]['text'], 'mat-00112')
        ref['actual_text'] = ref['actual_text'].replace('12', '13')
        with self.assertRaises(InvalidEvidence):
            validate_locations(ref, source, dict(locator_kinds=['sheet_row']))



class ArtifactReceiptTests(unittest.TestCase):
    def test_same_bytes_artifact_receipts_deduplicate_and_keep_receipt_proofs(self):
        import sys, base64, json
        from pathlib import Path
        from common import ROOT, canonical_bytes, digest
        sys.path.insert(0,str(ROOT/'backend/tests/unit/chat_upload35/ac_live'))
        from wire_samples import sample_wire, blob
        from adapters import FrozenQ2Adapter
        raw,spec,runtime = sample_wire()
        value = json.loads(base64.b64decode(raw['observations']['source_context_receipts'][0]['body_base64']))
        value.pop('bundle'); value.pop('warnings')
        value.update(kind='artifact',name='derived.bin',sha256=digest(b'actual'),body_base64=base64.b64encode(b'actual').decode())
        first=blob(value)
        value['observed_at']='2026-10-28T00:00:02Z'
        second=blob(value)
        raw['observations']['artifact_receipts']=[first,second]
        result=FrozenQ2Adapter().normalize(raw=raw,spec=spec,runtime=runtime,live=False)
        self.assertEqual(len(result['resources']),1)
        self.assertEqual(result['resources'][0]['artifact_receipt_sha256s'],[first['sha256'],second['sha256']])
        value.update(sha256=digest(b'conflict'),body_base64=base64.b64encode(b'conflict').decode())
        raw['observations']['artifact_receipts'][1]=blob(value)
        with self.assertRaises(InvalidEvidence):
            FrozenQ2Adapter().normalize(raw=raw,spec=spec,runtime=runtime,live=False)


class CitationOracleTests(unittest.TestCase):
    def test_code_paths_and_escaped_numbers_are_not_answer_citations(self):
        from checker import CITATION
        text = r'说明[2][3]；`$.items[1]`、$.items[4].id、items[5]、\[6]。'+chr(10)+'```json'+chr(10)+'[7]'+chr(10)+'```'+chr(10)+'真正未知 [999]'
        self.assertEqual(CITATION.findall(text), ['2','3','999'])
        self.assertEqual(CITATION.findall('[0] [01] [[8]] 中文[9]'), ['9'])
        self.assertEqual(CITATION.findall('0.50 °C[1]'), ['1'])
        self.assertEqual(CITATION.findall(chr(92)*2+'[11]'), ['11'])

    def test_code_marker_cannot_supply_fact_local_support(self):
        case,spec=sample_case()
        case['answer']='采购总额2514.00元`[1]`；验收误差上限0.50 °C[1]。'
        self.assertFalse(check_case(case,spec)['checker_passed'])


class ReplayGateTests(unittest.TestCase):
    def test_missing_review_retains_projection_but_never_passes(self):
        import sys, tempfile
        from pathlib import Path
        from common import ROOT, canonical_bytes, digest, write_new, read_json
        sys.path.insert(0,str(ROOT/'backend/tests/unit/chat_upload35/ac_live'))
        from wire_samples import sample_wire
        from replay import replay
        raw,spec,runtime=sample_wire()
        raw['observations'].pop('semantic_review_receipt')
        with tempfile.TemporaryDirectory() as folder:
            source,obs,out=(Path(folder)/v for v in ('initial','observations','replayed'))
            source.mkdir();obs.mkdir()
            path=source/(spec['id']+'.raw.json')
            write_new(path,raw,preparation_only=False)
            write_new(source/(spec['id']+'.index.json'),dict(case_id=spec['id'],raw_filename=path.name,raw_sha256=digest(path.read_bytes()),http_journal_sha256=digest(canonical_bytes(raw['http_journal']))),preparation_only=False)
            write_new(obs/(raw['run']['id']+'.json'),raw['observations'],preparation_only=False)
            result=replay(source=source,output=out,runtime=runtime,observations=obs,live=False,specs=[spec])
            self.assertEqual(result['outcomes'][0]['status'],'blocked')
            self.assertEqual(result['checker_passed'],0)
            self.assertTrue((out/(spec['id']+'.json')).is_file())
            self.assertNotIn('semantic_review',read_json(out/(spec['id']+'.json')))
            self.assertEqual(result['results'][0]['classification'],'blocked')


class FactSupportTests(unittest.TestCase):
    def test_reviewed_quote_can_connect_fact_with_separate_citation(self):
        case,spec=sample_case()
        case['answer']='采购总额2514.00元；验收误差上限0.50 °C。'+chr(10)+'引用：[1]'
        case['semantic_review']=dict(verdict='pass',reviewer='synthetic reviewer',notes='Synthetic example only',evidence_sha256='f'*64,
                                    fact_support=[dict(source_phrase=token,answer_quote=case['answer'],ref_no=1) for token in spec['answer_required_text']])
        self.assertTrue(check_case(case,spec)['checker_passed'])
        case['semantic_review']['fact_support'][0]['answer_quote']='invented quotation 2514 0.50'
        self.assertFalse(check_case(case,spec)['checker_passed'])

    def test_missing_fact_review_is_blocked_not_an_inferred_pass(self):
        case,spec=sample_case()
        case['answer']='采购总额2514.00元；验收误差上限0.50 °C。参考来源[1]'
        result=check_case(case,spec)
        self.assertFalse(result['checker_passed'])
        self.assertIn('independent fact_support review required',result['errors'][0])


class AdversarialProofTests(unittest.TestCase):
    def test_complete_empty_coverage_requires_actual_segment_evidence(self):
        from checker import validate_coverage
        from common import digest, canonical_bytes
        value=dict(complete=True,total_units=2,available_units=1,missing=[],limitations=[])
        for segments in [None, [], [dict(status='ok'),dict(status='empty',provider_status='unverified')], [dict(status='ok'),dict(status='failed')], [dict(status='ok'),dict(status='invented')], [dict(status='ok'),dict(status='ok')]]:
            with self.subTest(segments=segments),self.assertRaises(InvalidEvidence):
                if segments:
                    segments = [dict(locator=dict(kind='line',line_start=i+1,line_end=i+1), **segment) for i,segment in enumerate(segments)]
                validate_coverage(value,segments)

    def test_conversion_cannot_use_answer_to_fill_unmapped_content(self):
        from common import digest
        text='# REAL 00123'+chr(10)+chr(10)+'Invented 999'
        where=dict(kind='line',line_start=1,line_end=1)
        source=dict(units=[dict(text='real00123',locator=where)])
        bundle=dict(text=text,content_hash=digest(text.encode()),locations=[dict(start=0,end=14,locator=where,mapping='exact')])
        ref=dict(actual_text=text,span_start=0,span_end=len(text),text_offset_basis='normalized_full_text',source_locations=deepcopy(bundle['locations']),location_status='located',precise_location=False)
        with self.assertRaises(InvalidEvidence):
            project_locations(ref,source,bundle)

    def test_unknown_prose_citation_remains_rejected(self):
        case,spec=sample_case()
        for extra in [' 错误[999]',' wrong [999]']:
            with self.subTest(extra=extra):
                candidate=deepcopy(case);candidate['answer']+=extra
                self.assertFalse(check_case(candidate,spec)['checker_passed'])


class HttpArtifactOverlapTests(unittest.TestCase):
    def test_http_resource_and_artifact_require_identical_bytes_and_scope(self):
        import sys, base64, json
        from urllib.parse import urlencode
        from common import ROOT, canonical_bytes, digest
        sys.path.insert(0,str(ROOT/'backend/tests/unit/chat_upload35/ac_live'))
        from wire_samples import sample_wire, blob, update_receipt, sync_wire
        from adapters import FrozenQ2Adapter
        raw,spec,runtime=sample_wire()
        identity={k:raw['source'][k] for k in ('attachment_id','session_id','attempt_id','generation_id','source_hash')}
        name='images/sample.png';data=b'retained synthetic bytes';encoded=base64.b64encode(data).decode()
        path='/api/v1/sessions/'+identity['session_id']+'/attachments/'+identity['attachment_id']+'/resources/'+name
        query=urlencode(dict(version=identity['source_hash'],attempt_id=identity['attempt_id'],generation_id=identity['generation_id']))
        descriptor=dict(state='stored',name=name,url=path+'?'+query,sha256=digest(data),media_type='image/png')
        raw['source']['resources']=[descriptor]
        update_receipt(raw,'source_context_receipts',lambda v:v['bundle'].update(resources=[descriptor]),index=0)
        sync_wire(raw)
        raw['resources']=[dict(name=name,status_code=200,sha256=digest(data),body_base64=encoded,response_headers={'Content-Type':'image/png'})]
        raw['http_journal'].append(dict(seq=len(raw['http_journal'])+1,method='GET',path=path+'?'+query,status_code=200,response_headers={'Content-Type':'image/png'},response_sha256=digest(data),response_body_base64=encoded))
        receipt=json.loads(base64.b64decode(raw['observations']['source_context_receipts'][0]['body_base64']))
        receipt.pop('bundle');receipt.pop('warnings')
        receipt.update(kind='artifact',name=name,sha256=digest(data),body_base64=encoded)
        raw['observations']['artifact_receipts']=[blob(receipt)]
        result=FrozenQ2Adapter().normalize(raw=raw,spec=spec,runtime=runtime,live=False)
        self.assertEqual(len(result['resources']),1)
        self.assertEqual(result['resources'][0]['evidence_kind'],'http_resource')
        self.assertEqual(result['resources'][0]['artifact_receipt_sha256s'],[raw['observations']['artifact_receipts'][0]['sha256']])
        receipt.update(sha256=digest(b'conflict'),body_base64=base64.b64encode(b'conflict').decode())
        raw['observations']['artifact_receipts']=[blob(receipt)]
        with self.assertRaises(InvalidEvidence):
            FrozenQ2Adapter().normalize(raw=raw,spec=spec,runtime=runtime,live=False)


class KnownSemanticFailureTests(unittest.TestCase):
    def test_explicit_semantic_failure_is_rejected_before_missing_fact_support(self):
        case,spec=sample_case()
        case['answer']='采购总额2514.00元；验收误差上限0.50 °C。参考[1]'
        case['semantic_review']=dict(verdict='fail',reviewer='synthetic independent reviewer',notes='Wrong relation')
        result=check_case(case,spec)
        self.assertFalse(result['checker_passed'])
        self.assertEqual(result['errors'],['independent semantic review failed'])


class AuthoredAtomTests(unittest.TestCase):
    def test_epub_natural_answer_atoms_still_require_full_source_phrase(self):
        from fact_support import reviewed_support
        from checker import contains,CITATION
        phrase='Arrival Rotterdam 2514.00'
        quote='到达地为 Rotterdam，金额 2514.00。引用[1]'
        case=dict(extension='epub',answer=quote,semantic_review=dict(verdict='pass',reviewer='synthetic',notes='Synthetic only',evidence_sha256='a'*64,fact_support=[dict(source_phrase=phrase,answer_quote=quote,ref_no=1)]))
        refs=[dict(ref_no=1,actual_text=phrase)]
        self.assertTrue(reviewed_support(case,phrase,refs,contains=contains,tolerant=False,citation=CITATION))
        refs[0]['actual_text']='Arrival Rotterdam 9999'
        with self.assertRaises(InvalidEvidence):
            reviewed_support(case,phrase,refs,contains=contains,tolerant=False,citation=CITATION)

    def test_manifest_null_optional_locator_does_not_change_identity(self):
        text='F2 GIF FIRST ONLY 1357'
        where=dict(kind='image',resource='images/page.png')
        target=dict(kind='derived_position',artifact='images/page.png',label='First frame',position=dict(where,bbox=None))
        source=dict(units=[dict(text=text,locator=where)],manifest=dict(entries=[dict(locator=dict(where,bbox=None),target=target)]))
        bundle=dict(text=text,locations=[dict(start=0,end=len(text),locator=where,mapping='exact')])
        ref=dict(actual_text=text,span_start=0,span_end=len(text),text_offset_basis='normalized_full_text',source_locations=deepcopy(bundle['locations']),location_status='located',precise_location=True)
        projected=project_locations(ref,source,bundle)
        self.assertEqual(projected[0]['manifest_target'],target)
        self.assertEqual(projected[0]['mapping'],'derived')
        ref['source_locations']=projected
        validate_locations(ref,source,dict(locator_kinds=['image'],manifest_required=True,derived_precision_required=True))


if __name__ == '__main__':
    unittest.main()
