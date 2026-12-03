"""Offline proof tests; generated PDF is a checker fixture, never business QA."""
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, InvalidEvidence
from checker import validate_locations, check_case
from normalization_proof import project_normalized, validate_alternative_sources
from app.processing.normalization.output import SourceUnit
from app.processing.normalization.source import align, mineru_page_layout_units

ROW1 = '<tr><td colspan="2">Inventory (44 rows)</td></tr>'
ROW2 = '<tr><td>Record</td><td>Amount (USD)</td></tr>'
TEXT = '<table>' + ROW1 + chr(10) + ROW2 + '</table>'
EXPECT = dict(locator_kinds=['page'], expected_pages=[1, 2])


def fixture():
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=200, height=300)
    pdf = BytesIO(); writer.write(pdf); original = pdf.getvalue()
    layout = dict(_version_name='3.4.4', _backend='hybrid', pdf_info=[
        dict(page_idx=page, page_size=[200, 300], preproc_blocks=[
            dict(index=1, type='table_body', bbox=[10, 20, 190, 280],
                 lines=[dict(spans=[dict(type='table', html=TEXT)])])]) for page in range(2)])
    units = []
    for raw in mineru_page_layout_units(layout, 2)[0]:
        where = dict(raw['locator']); source_id = where.pop('source_id')
        units.append(dict(text=raw['text'], locator=dict(kind='page', **where), source_id=source_id))
    identity = dict(attachment_id='attachment', session_id='session', attempt_id='attempt', generation_id='generation', source_hash=digest(original))
    buf = BytesIO()
    with ZipFile(buf, 'w') as archive:
        archive.writestr('layout.json', canonical_bytes(layout))
        archive.writestr('full.md', TEXT)
    data = buf.getvalue()
    source = dict(identity, format='pdf', units=units)
    bundle = dict(text=TEXT, content_hash=digest(TEXT.encode()), locations=align(TEXT, [SourceUnit.model_validate(u).alignment_unit() for u in units]))
    source['normalization_evidence'] = deepcopy(bundle)
    ref = dict(actual_text=TEXT, span_start=0, span_end=len(TEXT), text_offset_basis='normalized_full_text', location_status='located', precise_location=False)
    ref['source_locations'] = project_normalized(ref, source, bundle)
    return dict(source=source, source_references=[ref], original=dict(body_base64=base64.b64encode(original).decode(), sha256=digest(original)),
                resources=[dict(identity, name='__raw_result.zip', sha256=digest(data), body_base64=base64.b64encode(data).decode())])


def reproject(case):
    source = case['source']; bundle = source['normalization_evidence']
    bundle['locations'] = align(bundle['text'], [SourceUnit.model_validate(u).alignment_unit() for u in source['units']])
    for ref in case['source_references']:
        ref['source_locations'] = project_normalized(ref, source, bundle)


class AlternativeProofTests(unittest.TestCase):
    def test_literal_rows_prove_all_candidates_without_unique_location(self):
        case = fixture(); ref = case['source_references'][0]
        validate_locations(ref, case['source'], EXPECT)
        validate_alternative_sources(case)
        alternatives = [v for v in ref['source_locations'] if 'source_candidates' in v]
        self.assertEqual(len(alternatives), 2)
        for v in alternatives:
            self.assertNotIn('locator', v); self.assertNotIn('unit_index', v)
            self.assertFalse(v['precise_location'])
            self.assertEqual(v['mapping'], 'structural')
            self.assertEqual(v['ambiguity'], 'one_of_original_page_sources')
            self.assertEqual([c['locator']['page'] for c in v['source_candidates']], [1, 2])
            self.assertEqual(v['normalization_proof']['full_text_sha256'], digest(TEXT.encode()))
            self.assertEqual(v['normalization_proof']['row_sha256'], digest(TEXT[v['start']:v['end']].encode()))
            for c in v['source_candidates']:
                self.assertEqual(c['source_unit_sha256'], digest(canonical_bytes(case['source']['units'][c['unit_index']])))
        coverage = {i for v in ref['source_locations'] for i in range(v['start'], v['end'])}
        self.assertTrue(all(c.isspace() or i in coverage for i,c in enumerate(TEXT)))

    def test_strict_checker_rebuilds_provider_roster_not_just_self_consistent_proof(self):
        from synthetic import sample_case
        case, spec = sample_case(); evidence = fixture()
        source = evidence['source']; ref = evidence['source_references'][0]
        identity = {k:source[k] for k in ('attachment_id','session_id','attempt_id','generation_id','source_hash')}
        coverage = dict(complete=True,total_units=2,available_units=2,missing=[],limitations=[])
        source.update(coverage=coverage,diagnostics=[])
        ref.update(identity,source_kind='attachment',ref_no=1,content_hash=digest(TEXT.encode()))
        case.update(source=source,source_references=[ref],extension='pdf',case_id='test-pdf',
                    original=evidence['original'],resources=evidence['resources'],answer='Inventory [1]。')
        case['attachment'].update(identity,coverage=coverage)
        case['submitted_selection']=identity
        case['context'].update(selected_attachment_ids=[identity['attachment_id']],included=[deepcopy(ref)])
        messages=[dict(role='system',content=TEXT),dict(role='user',content='Inventory?')]
        case['context']['prompt_messages']=messages
        case['prompt_capture']=dict(kind='synthetic_checker',messages=deepcopy(messages),messages_sha256=digest(canonical_bytes(messages)),
            captured_before_model_call=True,logical_messages_sha256=digest(canonical_bytes(messages)),
            logical_messages_bytes_base64=base64.b64encode(canonical_bytes(messages)).decode())
        case['original'].update(status_code=200,computed_from_bytes=True,etag=chr(34)+source['source_hash']+chr(34))
        case['resources'][0]['computed_from_bytes']=True
        spec.update(id='test-pdf',extension='pdf',answer_required_text=[],answer_forbidden_text=[],
                    source_expectation=dict(EXPECT,sha256=source['source_hash'],required_text=[]))
        self.assertTrue(check_case(case,spec)['checker_passed'],check_case(case,spec))
        # This extra unit is not adopted; source and regenerated proof remain
        # internally consistent. Only the retained provider roster can reject it.
        source['units'].append(dict(text='Unadopted forged source',locator=dict(kind='page',page=2),source_id='mineru:3.4.4:1:99/0'))
        reproject(case)
        case['context']['included']=deepcopy(case['source_references'])
        result=check_case(case,spec)
        self.assertFalse(result['checker_passed'])
        self.assertIn('retained provider layout',result['errors'][0])

    def test_excerpt_uses_relative_range_and_full_row_hash(self):
        case = fixture(); ref = case['source_references'][0]; source = case['source']
        a = TEXT.index('Inventory')+2; b = TEXT.index('44 rows')+2
        ref.update(span_start=a, span_end=b, actual_text=TEXT[a:b], location_status='partial')
        reproject(case); validate_locations(ref, source, EXPECT)
        v = next(v for v in ref['source_locations'] if 'source_candidates' in v)
        self.assertEqual((v['start'],v['end']), (0,b-a))
        self.assertEqual(v['normalization_proof']['row_sha256'],digest(ROW1.encode()))

    def test_candidate_missing_extra_replaced_identity_and_order_are_rejected(self):
        mutations = [lambda v:v['source_candidates'].pop(),
            lambda v:v['source_candidates'].append(deepcopy(v['source_candidates'][0])),
            lambda v:v['source_candidates'][0].update(locator=dict(kind='page',page=2)),
            lambda v:v['source_candidates'][0].update(source_id='foreign'),
            lambda v:v['source_candidates'].reverse(),
            lambda v:v['source_candidates'][0].update(source_unit_sha256='0'*64),
            lambda v:v.update(locator=dict(kind='page',page=1)),
            lambda v:v.update(mapping='exact'),
            lambda v:v.update(precise_location=True),
            lambda v:v['normalization_proof'].update(full_text_sha256='0'*64),
            lambda v:v['normalization_proof'].update(row_sha256='0'*64),
            lambda v:v['normalization_proof'].update(source_units_sha256='0'*64),
            lambda v:v['normalization_proof'].update(full_end=0),
            lambda v:v.update(start=v['start']+1)]
        for i, mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                case=fixture(); ref=case['source_references'][0]
                v=next(v for v in ref['source_locations'] if 'source_candidates' in v); mutate(v)
                with self.assertRaises(InvalidEvidence): validate_locations(ref,case['source'],EXPECT)

    def test_source_roster_mutations_fail_even_with_recomputed_proof(self):
        mutations = [lambda u:u.pop(0),
            lambda u:u.append(dict(text='Inventory (44 rows)',locator=dict(kind='page',page=3),source_id='mineru:3.4.4:2:1/0')),
            lambda u:u[0].update(text='Inventory (45 rows)'),
            lambda u:u[0]['locator'].update(page=2),
            lambda u:u[0].update(source_id='mineru:3.4.4:0:99/0'),
            lambda u:u[0]['locator'].update(bbox=[0.1,0.1,0.9,0.9]),
            lambda u:u.reverse()]
        for i, mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                case=fixture();mutate(case['source']['units'])
                try: reproject(case)
                except InvalidEvidence: continue
                with self.assertRaisesRegex(InvalidEvidence,'retained provider layout'):
                    validate_alternative_sources(case)

    def test_replacing_all_duplicate_source_text_and_normalized_text_still_fails_raw_bytes(self):
        case=fixture(); source=case['source']; bundle=source['normalization_evidence']
        for unit in source['units']:
            unit['text']=unit['text'].replace('44 rows','45 rows')
        text=TEXT.replace('44 rows','45 rows')
        bundle.update(text=text,content_hash=digest(text.encode()))
        case['source_references'][0].update(actual_text=text,span_end=len(text))
        reproject(case)
        validate_locations(case['source_references'][0],source,EXPECT)
        with self.assertRaisesRegex(InvalidEvidence,'retained provider layout'):
            validate_alternative_sources(case)

    def test_missing_or_wrong_provider_and_original_bytes_are_rejected(self):
        mutations=[lambda c:c.update(resources=[]),
            lambda c:c['resources'].append(deepcopy(c['resources'][0])),
            lambda c:c['resources'][0].update(sha256='0'*64),
            lambda c:c['resources'][0].update(attempt_id='foreign'),
            lambda c:c['original'].update(body_base64=base64.b64encode(b'foreign PDF').decode())]
        for i,mutate in enumerate(mutations):
            with self.subTest(mutation=i):
                case=fixture();mutate(case)
                with self.assertRaises(InvalidEvidence):validate_alternative_sources(case)

    def test_literal_content_change_or_unmapped_extra_text_is_never_syntax(self):
        for text in [TEXT.replace('44 rows','45 rows'),TEXT.replace('Amount','Amount!'),TEXT+'UNKNOWN',TEXT.replace('</td>','</td>EXTRA',1)]:
            with self.subTest(text=text):
                case=fixture();bundle=case['source']['normalization_evidence'];bundle.update(text=text,content_hash=digest(text.encode()))
                ref=case['source_references'][0];ref.update(actual_text=text,span_end=len(text))
                with self.assertRaises(InvalidEvidence):reproject(case)

    def test_alternative_cannot_claim_unique_exact_original_page(self):
        case=fixture();ref=case['source_references'][0];ref['precise_location']=True
        with self.assertRaises(InvalidEvidence):reproject(case)
        case=fixture()
        with self.assertRaises(InvalidEvidence):validate_locations(case['source_references'][0],case['source'],dict(locator_kinds=['page'],expected_pages=[1]))


if __name__=='__main__':
    unittest.main()
