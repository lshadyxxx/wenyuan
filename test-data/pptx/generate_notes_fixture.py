"""Rebuild the synthetic notes fixture; run with the worktree backend Python."""
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
NOTES = {
    1: '备注验收 EN4-NOTES-001：采购总额为 2514.00 元，仅供演讲者提示。',
    3: '备注验收 EN4-NOTES-003：温度误差上限为 0.50 °C，结束后安排复检。',
}


def main():
    target = ROOT / 'pptx/02-speaker-notes.pptx'
    with ZipFile(ROOT / 'pptx/01-equipment-briefing.pptx') as source, ZipFile(target, 'w', ZIP_DEFLATED) as output:
        for entry in source.infolist():
            data = source.read(entry)
            for index, text in NOTES.items():
                if entry.filename != f'ppt/notesSlides/notesSlide{index}.xml':
                    continue
                root = ET.fromstring(data)
                for shape in root.iter(P + 'sp'):
                    placeholder = shape.find('.//' + P + 'ph')
                    if placeholder is None or placeholder.get('type') != 'body':
                        continue
                    body = shape.find(P + 'txBody')
                    for paragraph in list(body.findall(A + 'p')):
                        body.remove(paragraph)
                    paragraph = ET.SubElement(body, A + 'p')
                    run = ET.SubElement(paragraph, A + 'r')
                    ET.SubElement(run, A + 't').text = text
                data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
            output.writestr(entry, data)
    path = ROOT / 'expected/fixtures-manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    relative = 'pptx/' + target.name
    data = target.read_bytes()
    record = {'format': 'pptx', 'path': relative, 'bytes': len(data),
              'sha256': hashlib.sha256(data).hexdigest(),
              'speaker_notes': {str(k): v for k, v in NOTES.items()}, 'empty_notes_slides': [2]}
    existing = next((index for index, item in enumerate(manifest['files']) if item['path'] == relative), None)
    if existing is None:
        manifest['files'].append(record)
    else:
        manifest['files'][existing] = record
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\r\n')
    print(relative, len(data), record['sha256'])


if __name__ == '__main__':
    main()
