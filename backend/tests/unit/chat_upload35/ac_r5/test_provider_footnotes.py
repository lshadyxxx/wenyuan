"""Provider footnotes stay source-grounded in offline non-PDF ZIP conversion."""
from io import BytesIO
import json
import unittest
from zipfile import ZipFile

from PIL import Image
from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.mineru.output import non_pdf_zip_to_output
from app.processing.normalization.pipeline import process_result


def provider(layout, markdown):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as archive:
        archive.writestr('full.md', markdown)
        archive.writestr('sample_content_list.json', json.dumps(layout))
    return buffer.getvalue()


def image_source():
    buffer = BytesIO()
    with Image.new('RGB', (160, 100), 'white') as image:
        image.save(buffer, 'PNG')
    return ParserInput(buffer.getvalue(), 'original.png', 'png', None,
        config_snapshot={'parser_runtime': {'adapter_version': 'mineru-cloud-v1'}})


class ProviderFootnoteTests(unittest.TestCase):
    def test_exact_image_footnote_is_kept_without_using_image_bbox_for_note(self):
        note = 'Remark: repeat calibration after 24 hours.'
        layout = [dict(type='text', text='Inspection record', bbox=[0, 0, 800, 100]),
                  dict(type='image', image_footnote=[note], image_caption=['caption is not OCR'],
                       bbox=[100, 200, 900, 700], page_idx=47)]
        source = image_source()
        data = provider(layout, 'Inspection record' + chr(10)*2 + note)
        output = non_pdf_zip_to_output(data, None, Settings(_env_file=None), source=source)
        notes = [u for u in output.units if u.text == note]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].source_id, 'mineru:image:1:image_footnote:0')
        self.assertEqual(notes[0].locator.model_dump(exclude_none=True), dict(kind='image', resource='original.png'))
        self.assertNotIn('caption is not OCR', [u.text for u in output.units])
        self.assertEqual(output.raw_artifact.data, data)
        normalized = process_result(output, None, Settings(_env_file=None), lambda name: '/captured/' + name)
        at = normalized['markdown'].index(note)
        self.assertTrue(any(v['start'] <= at < v['end'] for v in normalized['locations']))


    def test_table_footnote_retains_exact_text_without_guessing_a_pdf_page(self):
        note='Table note: amounts include 13% tax.'
        layout=[dict(type='table',table_body='<table><tr><td>Valve</td><td>18.20</td></tr></table>',
                     table_footnote=[note],bbox=[100,200,900,700],page_idx=999)]
        data=provider(layout,'Valve 18.20'+chr(10)*2+note)
        output=non_pdf_zip_to_output(data,None,Settings(_env_file=None),source=image_source())
        unit=next((u for u in output.units if u.text==note),None)
        self.assertIsNotNone(unit)
        self.assertEqual(unit.source_id,'mineru:image:0:table_footnote:0')
        self.assertEqual(unit.locator.model_dump(exclude_none=True),dict(kind='image',resource='original.png'))

    def test_missing_malformed_and_caption_only_notes_do_not_create_units_or_text(self):
        for value in [None,42,dict(text='not a note'),['absent from Markdown'],[42],[]]:
            with self.subTest(value=value):
                layout=[dict(type='text',text='Inspection record'),dict(type='image',image_caption=['caption is not OCR'],image_footnote=value)]
                data=provider(layout,'Inspection record')
                output=non_pdf_zip_to_output(data,None,Settings(_env_file=None),source=image_source())
                self.assertEqual([u.text for u in output.units],['Inspection record'])
                self.assertEqual(output.markdown,'Inspection record')

    def test_string_footnote_is_not_silently_dropped(self):
        note='Inspect 0.50 percent tolerance.'
        data=provider([dict(type='image',image_footnote=note)],note)
        output=non_pdf_zip_to_output(data,None,Settings(_env_file=None),source=image_source())
        self.assertEqual([u.text for u in output.units],[note])
        self.assertEqual(output.markdown,note)


if __name__ == '__main__':
    unittest.main()
