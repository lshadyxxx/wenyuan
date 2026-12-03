"""Original-byte HTML alt proof tests; no recognition or external resources."""
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import sys
import unittest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, InvalidEvidence
from checker import validate_locations
from normalization_proof import project_normalized, validate_authored_html_alts
from app.processing.normalization.output import SourceUnit
from app.processing.normalization.source import align


def fixture(alt='设备巡检记录与区域示意', around=False):
    image=BytesIO(); Image.new('RGB',(160,90),'white').save(image,format='PNG'); data=image.getvalue()
    name='images/'+digest(data)+'.png'
    handle='resource://'+base64.urlsafe_b64encode(__import__('hashlib').sha256(name.encode()).digest()[:16]).decode().rstrip('=')
    uri='data:image/png;base64,'+base64.b64encode(data).decode()
    img='<img alt="'+alt+'" src="'+uri+'">'
    block=('<p>Before '+img+' After</p>') if around else '<figure>'+img+'</figure>'
    original=('<html><body><h1>Equipment</h1>'+block+'</body></html>').encode()
    text='Equipment'+chr(10)*2+('Before ' if around else '')+'!['+alt+']('+handle+')'+(' After' if around else '')
    unit_text=('Before ' if around else '')+alt+(' After' if around else '')
    units=[dict(text='Equipment',locator=dict(kind='block',block_index=1,block_kind='paragraph')),dict(text=unit_text,locator=dict(kind='block',block_index=2,block_kind='paragraph'))]
    token='!['+alt+']('+handle+')';at=text.index(token)
    resource=dict(name=name,reference=handle,sha256=digest(data),state='stored',start=at,end=at+len(token),media_type='image/png',width=160,height=90)
    source=dict(format='html',filename='original.html',source_hash=digest(original),units=units,resources=[resource],diagnostics=[])
    bundle=dict(text=text,content_hash=digest(text.encode()),locations=align(text,[SourceUnit.model_validate(u).alignment_unit() for u in units]))
    source['normalization_evidence']=deepcopy(bundle)
    ref=dict(actual_text=text,span_start=0,span_end=len(text),text_offset_basis='normalized_full_text',location_status='located',precise_location=False)
    ref['source_locations']=project_normalized(ref,source,bundle)
    return dict(source=source,source_references=[ref],original=dict(sha256=digest(original),body_base64=base64.b64encode(original).decode()))


def reproject(case):
    source=case['source']; bundle=source['normalization_evidence']
    bundle['locations']=align(bundle['text'],[SourceUnit.model_validate(u).alignment_unit() for u in source['units']])
    case['source_references'][0]['source_locations']=project_normalized(case['source_references'][0],source,bundle)


class AuthoredHtmlAltTests(unittest.TestCase):
    def test_exact_authored_alt_is_source_text_not_caption_syntax(self):
        case=fixture();ref=case['source_references'][0]
        validate_locations(ref,case['source'],dict(locator_kinds=['block']))
        validate_authored_html_alts(case)
        proof=next(v for v in ref['source_locations'] if v.get('normalization_proof',{}).get('algorithm')=='bound-resource-authored-html-alt/v1')
        self.assertNotIn('normalization_syntax',proof)
        self.assertEqual(proof['locator'],dict(kind='block',block_index=2,block_kind='paragraph'))
        self.assertEqual(proof['normalization_proof']['authored_alt'],'设备巡检记录与区域示意')
        self.assertEqual(proof['unit_index'],1)
        self.assertEqual(proof['normalization_proof']['source_unit_sha256'],digest(canonical_bytes(case['source']['units'][1])))

    def test_inline_original_dom_order_is_preserved(self):
        case=fixture(around=True)
        validate_authored_html_alts(case)
        validate_locations(case['source_references'][0],case['source'],dict(locator_kinds=['block']))

    def test_old_source_units_without_alt_stay_blocked(self):
        case=fixture();case['source']['units'].pop()
        with self.assertRaisesRegex(InvalidEvidence,'bound resource/caption'):
            reproject(case)

    def test_original_alt_change_cannot_be_replaced_by_changed_source_hash(self):
        case=fixture();original=base64.b64decode(case['original']['body_base64']).decode().replace('设备巡检记录与区域示意','Unverified replacement')
        data=original.encode();case['source']['source_hash']=digest(data)
        case['original'].update(sha256=digest(data),body_base64=base64.b64encode(data).decode())
        with self.assertRaisesRegex(InvalidEvidence,'absent from original'):
            validate_authored_html_alts(case)

    def test_changed_alt_and_recomputed_projection_still_fail_original(self):
        case=fixture();source=case['source'];bundle=source['normalization_evidence'];old='设备巡检记录与区域示意';new='伪造巡检记录与区域示意'
        source['units'][1]['text']=new;bundle['text']=bundle['text'].replace(old,new);bundle['content_hash']=digest(bundle['text'].encode())
        ref=case['source_references'][0];ref.update(actual_text=bundle['text'],span_end=len(bundle['text']))
        resource=source['resources'][0];resource['end']+=len(new)-len(old)
        reproject(case)
        with self.assertRaisesRegex(InvalidEvidence,'absent from original'):
            validate_authored_html_alts(case)

    def test_block_identity_mutations_fail_after_regenerating_proofs(self):
        for field,value in [('block_index',99),('block_kind','table')]:
            with self.subTest(field=field):
                case=fixture();case['source']['units'][1]['locator'][field]=value;reproject(case)
                with self.assertRaisesRegex(InvalidEvidence,'another block|block differs'):
                    validate_authored_html_alts(case)

    def test_forged_surrounding_text_cannot_reuse_authored_image_block(self):
        case=fixture(around=True);source=case['source'];bundle=source['normalization_evidence']
        source['units'][1]['text']=source['units'][1]['text'].replace('Before','Forged')
        bundle['text']=bundle['text'].replace('Before','Forged')
        bundle['content_hash']=digest(bundle['text'].encode())
        case['source_references'][0]['actual_text']=bundle['text']
        reproject(case)
        validate_locations(case['source_references'][0],source,dict(locator_kinds=['block']))
        with self.assertRaisesRegex(InvalidEvidence,'block differs'):
            validate_authored_html_alts(case)

    def test_same_alt_in_ordinary_text_cannot_impersonate_image_block(self):
        case=fixture();alt='设备巡检记录与区域示意'
        data=base64.b64decode(case['original']['body_base64']).decode().replace('<figure>','<p>'+alt+'</p><figure>').encode()
        case['original'].update(body_base64=base64.b64encode(data).decode(),sha256=digest(data))
        case['source']['source_hash']=digest(data)
        # unit block2 now matches ordinary original prose exactly, but the img
        # belongs to block3. Projection alone must not legitimize that claim.
        reproject(case)
        with self.assertRaisesRegex(InvalidEvidence,'another block'):
            validate_authored_html_alts(case)

    def test_descriptor_and_proof_mutations_are_rejected(self):
        for field,value in [('authored_alt','invented'),('source_unit_sha256','0'*64),('unit_index',0),('resource_sha256','0'*64)]:
            with self.subTest(field=field):
                case=fixture();ref=case['source_references'][0]
                v=next(v for v in ref['source_locations'] if v.get('normalization_proof',{}).get('authored_alt'));v['normalization_proof'][field]=value
                with self.assertRaises(InvalidEvidence):validate_locations(ref,case['source'],dict(locator_kinds=['block']))

    def test_same_alt_on_unrelated_format_does_not_grant_html_proof(self):
        case=fixture();case['source']['format']='markdown'
        with self.assertRaisesRegex(InvalidEvidence,'bound resource/caption'):
            reproject(case)

    def test_image_resource_hash_must_match_original_data_uri(self):
        case=fixture();proof=next(v['normalization_proof'] for v in case['source_references'][0]['source_locations'] if v.get('normalization_proof',{}).get('authored_alt'))
        proof['resource_sha256']='0'*64
        with self.assertRaisesRegex(InvalidEvidence,'absent from original'):
            validate_authored_html_alts(case)


if __name__=='__main__':
    unittest.main()
