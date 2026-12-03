"""AC-R5 normalization proof regressions; all inputs are offline."""
from copy import deepcopy
import base64
import hashlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, ContractBlocked, InvalidEvidence
from normalization_proof import project_normalized
from checker import validate_locations
from app.processing.normalization.output import SourceUnit
from app.processing.normalization.source import align


def retained(text, units, **source_extra):
    source = dict(units=deepcopy(units), **source_extra)
    locations = align(text, [SourceUnit.model_validate(u).alignment_unit() for u in units])
    bundle = dict(text=text, content_hash=digest(text.encode()), locations=locations)
    ref = dict(actual_text=text, span_start=0, span_end=len(text),
               text_offset_basis='normalized_full_text', source_locations=deepcopy(locations),
               location_status='located', precise_location=False)
    source['normalization_evidence'] = deepcopy(bundle)
    return ref, source, bundle


class ProofSuccessTests(unittest.TestCase):
    def project(self, ref, source, bundle):
        try:
            return project_normalized(ref, source, bundle)
        except InvalidEvidence as error:
            self.fail('valid retained evidence was blocked: ' + str(error))


class LegacyPdfTests(ProofSuccessTests):
    def test_page_only_wire_replays_as_explicit_page_without_inventing_identity(self):
        ref, source, bundle = retained('# Legacy title' + chr(10), [
            dict(text='Legacy title', locator=dict(kind='page', page=2), source_id='provider:2')])
        self.assertNotIn('kind', bundle['locations'][0])
        projected = self.project(ref, source, bundle)
        self.assertEqual(projected[0]['locator'], dict(kind='page', page=2))
        self.assertEqual(projected[0]['normalization_proof']['source_unit_sha256'], digest(canonical_bytes(source['units'][0])))
        ref['source_locations'] = projected
        validate_locations(ref, source, dict(locator_kinds=['page'], expected_pages=[2]))


class ExactRowTests(ProofSuccessTests):
    def test_separate_percent_cell_is_proven_by_exact_row_content(self):
        text='| Error limit | ≤0.50 | % | Keep 0.50 distinct from 50. |'+chr(10)
        unit=dict(text='Error limit ≤0.50 % Keep 0.50 distinct from 50.', locator=dict(kind='page',page=3),source_id='provider:row')
        ref,source,bundle=retained(text,[unit])
        self.assertEqual(bundle['locations'], [])
        projected=self.project(ref,source,bundle)
        self.assertEqual(projected[0]['unit_index'],0)
        self.assertEqual(projected[0]['locator']['page'],3)
        self.assertIn('%',ref['actual_text'])
        for altered in ['| Error limit | 0.50 | % | Keep 0.50 distinct from 50. |',
                        '| Error limit | ≤50 | % | Keep 0.50 distinct from 50. |',
                        '| Error limit | ≤0.50 | | Keep 0.50 distinct from 50. |']:
            bad_ref,bad_source,bad_bundle=retained(altered,[unit])
            with self.assertRaises(ContractBlocked):
                project_normalized(bad_ref,bad_source,bad_bundle)


class TableSyntaxTests(ProofSuccessTests):
    def test_table_opening_tags_and_unique_heading_do_not_need_invented_units(self):
        text = '## Inventory' + chr(10)*2 + '<table>' + chr(10) + '<caption>Amounts</caption>' + chr(10) + '<tr><th>Item</th><th>Total</th></tr>' + chr(10) + '<tr><td>Valve</td><td>18.20</td></tr></table>'
        units = [dict(text=t, locator=dict(kind='block', block_index=i, block_kind='table' if i > 1 else 'paragraph'))
                 for i, t in enumerate(['Inventory', 'Amounts', 'Item Total', 'Valve 18.20'], 1)]
        ref, source, bundle = retained(text, units)
        projected = self.project(ref, source, bundle)
        self.assertTrue(any(v.get('normalization_syntax') for v in projected))
        self.assertEqual(source['units'], units)
        ref['source_locations'] = projected
        validate_locations(ref, source, dict(locator_kinds=['block']))


def image_descriptor(name='images/diagram.png', data=b'captured-image-bytes'):
    handle = 'resource://' + base64.urlsafe_b64encode(hashlib.sha256(name.encode()).digest()[:16]).decode().rstrip('=')
    return dict(name=name, reference=handle, state='stored', sha256=digest(data), media_type='image/png', width=160, height=90)


class ResourceSyntaxTests(ProofSuccessTests):
    def test_pptx_image_destination_rewrite_preserves_following_source_text(self):
        resource = image_descriptor()
        image = '![](' + resource['reference'] + ')'
        text = 'Inspection' + chr(10)*2 + image + chr(10) + 'Equipment EQ-003'
        resource.update(start=text.index(image), end=text.index(image)+len(image))
        where = dict(kind='slide', part='visible', slide=3)
        units = [dict(text='Inspection', locator=where),
                 dict(text='![](' + resource['name'] + ')' + chr(10) + 'Equipment EQ-003', locator=where)]
        ref, source, bundle = retained(text, units, resources=[resource])
        projected = self.project(ref, source, bundle)
        body = next(v for v in projected if v.get('unit_index')==1)
        self.assertEqual(text[body['start']:body['end']], 'Equipment EQ-003')
        self.assertEqual(body['locator'], where)
        ref['source_locations'] = projected
        validate_locations(ref, source, dict(locator_kinds=['slide'], no_original_pdf_page_claim=True))

    def test_xmind_fixed_image_label_binds_manifest_and_hashed_resource(self):
        resource = image_descriptor()
        image = '![Topic image](' + resource['reference'] + ')'
        text = 'Road map' + chr(10)*2 + image + chr(10)*2 + 'Maintenance'
        resource.update(start=text.index(image), end=text.index(image)+len(image))
        image_locator = dict(kind='image', resource=resource['name'])
        member = dict(filename='resources/map.png', media_type='image/png', sha256=resource['sha256'])
        manifest = dict(adapter=dict(name='builtin-archives-xmind', version='f4-v1'),
                        derived=[dict(filename=resource['name'], sha256=resource['sha256'], media_type='image/png')],
                        entries=[dict(locator=image_locator, target=dict(kind='archive_member', member=member))])
        units = [dict(text='Road map', locator=dict(kind='json_path', path='$[0].title')),
                 dict(text='Maintenance', locator=dict(kind='json_path', path='$[0].rootTopic'))]
        manifest['entries'].extend(dict(locator=u['locator'], target=dict(kind='archive_member', member=dict(filename='content.json', media_type='application/json', sha256=digest(b'captured-source')))) for u in units)
        ref, source, bundle = retained(text, units, resources=[resource], manifest=manifest)
        projected = self.project(ref, source, bundle)
        images = [v for v in projected if v.get('normalization_syntax') and v['normalization_proof']['algorithm']=='bound-resource-image/v1']
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]['normalization_proof']['resource_sha256'], resource['sha256'])
        self.assertNotIn('unit_index', images[0])


class FailClosedTests(unittest.TestCase):
    def test_unbound_empty_alt_image_cannot_hide_inside_a_replayed_location(self):
        ref,source,bundle=retained('Known source ![](resource://forged)',[dict(text='Known source',locator=dict(kind='line',line_start=1,line_end=1))])
        with self.assertRaises(ContractBlocked):
            project_normalized(ref,source,bundle)

    def test_unlocated_raster_remark_remains_blocked(self):
        ref, source, bundle = retained('Inspection' + chr(10)*2 + 'Remark: repeat calibration after 24 hours',
            [dict(text='Inspection', locator=dict(kind='image', resource='original.png'))])
        with self.assertRaisesRegex(ContractBlocked, 'unproven gap'):
            project_normalized(ref, source, bundle)

    def test_arbitrary_html_image_caption_remains_blocked(self):
        resource = image_descriptor()
        image = '![Unverified equipment status](' + resource['reference'] + ')'
        text = 'Inspection' + chr(10)*2 + image
        resource.update(start=text.index(image), end=len(text))
        ref, source, bundle = retained(text, [dict(text='Inspection', locator=dict(kind='block', block_index=1, block_kind='paragraph'))], resources=[resource])
        with self.assertRaisesRegex(ContractBlocked, 'bound resource/caption'):
            project_normalized(ref, source, bundle)

    def test_table_tag_allowlist_does_not_hide_attributes_or_prose(self):
        for gap in ['<script>18.20</script>', '<td title="approved">', '<!-- hidden business fact -->', '<tr>UNKNOWN</tr>', '<td data-total="18.20">']:
            with self.subTest(gap=gap):
                ref, source, bundle = retained('Known source' + chr(10)*2 + gap, [dict(text='Known source', locator=dict(kind='line', line_start=1, line_end=1))])
                with self.assertRaises(ContractBlocked):
                    project_normalized(ref, source, bundle)

    def test_resource_descriptor_offset_handle_and_hash_mutations_are_rejected(self):
        for field,value in [('start',0), ('reference','resource://forged'), ('sha256','bad-hash')]:
            with self.subTest(field=field):
                resource=image_descriptor();image='![]('+resource['reference']+')';text='Inspection'+chr(10)*2+image
                resource.update(start=text.index(image),end=len(text));resource[field]=value
                ref,source,bundle=retained(text,[dict(text='Inspection',locator=dict(kind='slide',part='visible',slide=1))],resources=[resource])
                with self.assertRaises(InvalidEvidence):
                    project_normalized(ref,source,bundle)

    def test_replayed_location_mutation_never_falls_back_to_same_text_elsewhere(self):
        ref,source,bundle=retained('Known source',[dict(text='Known source',locator=dict(kind='page',page=1))])
        bundle['locations'][0]['page']=2
        with self.assertRaisesRegex(ContractBlocked,'cannot be reproduced'):
            project_normalized(ref,source,bundle)

    def test_duplicate_unmapped_heading_is_not_assigned_an_arbitrary_source_unit(self):
        units=[dict(text='Overview',locator=dict(kind='slide',part='visible',slide=i)) for i in [1,2]]
        ref,source,bundle=retained('Overview',units)
        with self.assertRaisesRegex(ContractBlocked,'unproven gap'):
            project_normalized(ref,source,bundle)

    def test_proof_hash_and_adopted_text_mutations_are_rejected(self):
        for mutation in ['hash','text']:
            ref,source,bundle=retained('Known source',[dict(text='Known source',locator=dict(kind='line',line_start=1,line_end=1))])
            if mutation=='hash':
                bundle['content_hash']=digest(b'other')
            else:
                ref['actual_text']='Unknown text'
            with self.assertRaises(InvalidEvidence):
                project_normalized(ref,source,bundle)


if __name__ == '__main__':
    unittest.main()
