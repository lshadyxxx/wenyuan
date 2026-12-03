"""Regenerate exclusively synthetic F2 image samples; no external image inputs."""
from hashlib import sha256
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
FONT = ImageFont.truetype('C:/Windows/Fonts/arial.ttf', 44)

def page(text):
    image = Image.new('RGB', (1000, 300), 'white')
    ImageDraw.Draw(image).text((40, 95), text, fill='black', font=FONT)
    return image

def main():
    a, b = page('F2 TIFF PAGE ONE 4101'), page('F2 TIFF PAGE TWO 8202')
    a.save(ROOT / 'two-pages.tiff', save_all=True, append_images=[b], compression='tiff_deflate')
    first, later = page('F2 GIF FIRST ONLY 1357'), page('F2 GIF LATER EXCLUDED 9753')
    first.save(ROOT / 'animated.gif', save_all=True, append_images=[later], duration=600, loop=0)
    page('F2 BMP ORIGINAL 2468').save(ROOT / 'text.bmp')
    page('F2 WEBP ORIGINAL 3690').save(ROOT / 'text.webp', lossless=True)
    Image.new('RGB', (300, 200), 'white').save(ROOT / 'blank.bmp')
    alpha = Image.new('RGBA', (300, 200), (255, 0, 0, 0))
    ImageDraw.Draw(alpha).rectangle((50, 50, 99, 99), fill=(0, 0, 0, 255))
    alpha.save(ROOT / 'alpha.webp', lossless=True)
    orientation = Image.new('RGB', (160, 80), 'white')
    ImageDraw.Draw(orientation).rectangle((0, 0, 39, 39), fill='red')
    exif = Image.Exif(); exif[274] = 6
    orientation.save(ROOT / 'oriented.tiff', exif=exif)
    manifest = {'synthetic': True, 'generator': 'generate.py', 'samples': []}
    expected = {
        'two-pages.tiff': ['F2 TIFF PAGE ONE 4101', 'F2 TIFF PAGE TWO 8202'],
        'animated.gif': ['F2 GIF FIRST ONLY 1357'],
        'text.bmp': ['F2 BMP ORIGINAL 2468'], 'text.webp': ['F2 WEBP ORIGINAL 3690'],
        'blank.bmp': [], 'alpha.webp': [], 'oriented.tiff': [],
    }
    for name, texts in expected.items():
        data = (ROOT / name).read_bytes()
        with Image.open(ROOT / name) as image:
            frames = image.n_frames if hasattr(image, 'n_frames') else 1
        manifest['samples'].append({'filename': name, 'sha256': sha256(data).hexdigest(),
            'bytes': len(data), 'actual_frames': frames, 'expected_text': texts,
            'excluded_text': ['F2 GIF LATER EXCLUDED 9753'] if name == 'animated.gif' else []})
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')

if __name__ == '__main__':
    main()
