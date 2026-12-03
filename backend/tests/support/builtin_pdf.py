"""Synthetic native/scanned PDF pages; no source checkout or model needed."""
from io import BytesIO

from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, DecodedStreamObject


def add_page(writer, kind, *, text='Native equipment EQ-2026-001', image=None):
    page = writer.add_blank_page(width=200, height=200)
    resources = DictionaryObject()
    content = b''
    if kind in {'native', 'scan_layer', 'sparse', 'logo'}:
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        resources[NameObject('/Font')] = DictionaryObject({NameObject('/F1'): writer._add_object(font)})
        content += ('BT /F1 10 Tf 10 170 Td (' + text + ') Tj ET ').encode('ascii')
    if kind in {'scanned', 'scan_layer', 'sparse', 'logo'}:
        if image is None:
            image = Image.new('RGB', (400, 400), 'white')
            ImageDraw.Draw(image).text((20, 50), 'Scanned equipment 00123', fill='black')
        image = image.convert('RGB')
        obj = DecodedStreamObject()
        obj.set_data(image.tobytes())
        obj.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
            NameObject('/Width'): NumberObject(image.width), NameObject('/Height'): NumberObject(image.height),
            NameObject('/BitsPerComponent'): NumberObject(8), NameObject('/ColorSpace'): NameObject('/DeviceRGB')})
        obj = obj.flate_encode()
        resources[NameObject('/XObject')] = DictionaryObject({NameObject('/Im0'): writer._add_object(obj)})
        size = 50 if kind == 'logo' else 80 if kind == 'sparse' else 200
        content += f'q {size} 0 0 {size} 0 0 cm /Im0 Do Q'.encode('ascii')
    page[NameObject('/Resources')] = resources
    stream = DecodedStreamObject()
    stream.set_data(content)
    page[NameObject('/Contents')] = writer._add_object(stream)
    return page


def pdf_bytes(kinds=('native', 'scanned', 'blank')):
    writer = PdfWriter()
    for kind in kinds:
        add_page(writer, kind, text='x' if kind == 'sparse' else 'Native equipment EQ-2026-001')
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()
