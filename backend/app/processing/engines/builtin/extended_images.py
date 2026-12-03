"""Required GIF/BMP/TIFF/WebP OCR with immutable original/PNG provenance."""
from io import BytesIO
import json

from PIL import Image, ImageOps, __version__ as PILLOW_VERSION, features

from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.image_ocr import VisionClient, recognize_image, vision_availability
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.formats.probes.extended_images import IMAGE_TYPES, decoded_frames
from app.processing.formats.registry import BY_FORMAT
from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.source_manifest import (
    SOURCE_MANIFEST_NAME, build_source_manifest, serialize_source_manifest,
    verify_source_manifest,
)

ADAPTER_VERSION = 'extended-images-v1/pillow-' + PILLOW_VERSION


def availability(settings):
    Image.init()
    if any(name not in Image.OPEN for name in IMAGE_TYPES.values()) or not features.check('webp'):
        return '扩展图片解析缺少 Pillow GIF/BMP/TIFF/WebP 解码支持'
    return vision_availability(settings)


def _limits(settings):
    return {
        'max_image_pixels': settings.upload_probe_max_image_pixels,
        'max_expanded_bytes': min(settings.upload_probe_max_expanded_bytes, settings.parser_max_expanded_bytes),
        'max_archive_entries': min(settings.upload_probe_max_archive_entries, settings.parser_max_archive_files),
    }


def _png(image):
    # TIFF's decoder already honors its orientation tag; exif_transpose handles
    # remaining EXIF orientations and removes the tag from the derived image.
    oriented = ImageOps.exif_transpose(image)
    try:
        alpha = oriented.mode in {'RGBA', 'LA', 'PA'} or 'transparency' in oriented.info
        metadata = any(key in oriented.info for key in ('exif', 'icc_profile', 'xmp', 'comment'))
        if alpha:
            with oriented.convert('RGBA') as rgba:
                rgb = Image.new('RGB', rgba.size, 'white')
                with rgba.getchannel('A') as mask:
                    rgb.paste(rgba, mask=mask)
        else:
            rgb = oriented.convert('RGB')
        try:
            # Do not forward EXIF, comments, profiles or hidden transparent RGB.
            rgb.info.clear()
            buffer = BytesIO()
            rgb.save(buffer, format='PNG')
            return buffer.getvalue(), alpha, metadata
        finally:
            rgb.close()
    finally:
        oriented.close()


def parse(source: ParserInput, settings, *, client: VisionClient | None = None) -> ParsedOutput:
    if source.format not in IMAGE_TYPES:
        raise ParserError('unsupported_parser_format', '扩展图片解析不支持该格式')
    limits = _limits(settings)
    resources, entries, diagnostics = {}, [], []
    resource_bytes = 0
    count = 0
    try:
        # Complete decoding/conversion before making any external OCR call.
        for number, image in decoded_frames(BytesIO(source.content), limits, source.format):
            count = number
            if source.format == 'gif' and number != 1:
                continue
            name = f'images/page-{number:04d}.png'
            data, alpha, metadata = _png(image)
            resources[name] = data
            resource_bytes += len(data)
            if resource_bytes > settings.parser_max_expanded_bytes or len(resources) + 1 > settings.parser_max_archive_files:
                raise ParserError('archive_budget_exceeded', '图片派生产物超过处理上限')
            locator = {'kind': 'image', 'resource': name}
            if source.format == 'tiff':
                target = {'kind': 'original_page', 'page_number': number}
            else:
                label = ('GIF first frame (frame 1); later frames excluded' if source.format == 'gif'
                         else f'{source.format.upper()} frame {number}, converted PNG preview')
                target = {'kind': 'derived_position', 'artifact': name, 'position': locator, 'label': label}
            entries.append({'locator': locator, 'target': target})
            diagnostics.append({
                'code': 'conversion_applied', 'message': '原始图片已按方向转换为 PNG 识别预览，原件身份保留',
                'severity': 'info', 'locator': locator,
                'details': {'original_format': source.format, 'original_frame': number,
                            'alpha_composited_white': alpha},
            })
            if alpha or metadata:
                diagnostics.append({
                    'code': 'safety_content_omitted', 'severity': 'info', 'locator': locator,
                    'message': '识别预览已去除隐藏透明像素及附带元数据，仅识别可见图像',
                    'details': {'transparent_rgb_omitted': alpha, 'metadata_omitted': metadata},
                })
    except ProbeRejected as error:
        raise ParserError(error.code, '图片损坏、类型不符或累计解码像素超过限制') from None
    if source.format == 'gif':
        diagnostics.append({
            'code': 'coverage_limited', 'severity': 'warning',
            'message': 'GIF 仅识别第一帧，后续帧内容未纳入正文',
            'locator': entries[0]['locator'],
            'details': {'included_frame': 1, 'actual_frames': count, 'excluded_frames': count - 1},
        })
    try:
        manifest = build_source_manifest(
            original_filename=source.filename, original_media_type=BY_FORMAT[source.format].media_type,
            original_data=source.content, adapter_name='builtin.extended_images',
            adapter_version=ADAPTER_VERSION, entries=entries,
            derived={name: ('image/png', data) for name, data in resources.items()},
        )
    except ValueError:
        raise ParserError('invalid_artifact_path', '原始图片文件名不符合安全来源清单约束') from None
    segments, units, recognized = [], [], []
    for entry in entries:
        locator = entry['locator']
        result = recognize_image(resources[locator['resource']], 'image/png', settings, client=client)
        segment = {'locator': locator, 'status': result.status}
        if result.error_code:
            segment['error_code'] = result.error_code
            diagnostics.append({
                'code': 'recognition_failed', 'severity': 'error', 'locator': locator,
                'message': '本页图片文字识别失败，其他页结果和本页来源已保留',
                'details': {'error_code': result.error_code},
            })
        segments.append(segment)
        if result.status == 'ok':
            units.append({'text': result.text, 'locator': locator})
        recognized.append({**segment, 'text': result.text})
    verify_source_manifest(manifest, original_data=source.content, derived_data=resources,
        original_page_count=count, locators=[item['locator'] for item in [*units, *segments, *diagnostics]])
    raw = json.dumps({'format': source.format, 'actual_frames': count, 'segments': recognized},
                     ensure_ascii=False, sort_keys=True).encode('utf-8')
    return ParsedOutput(
        markdown=(chr(10) * 2).join(unit['text'] for unit in units), resources=resources, units=units,
        segments=segments, diagnostics=diagnostics,
        artifacts={SOURCE_MANIFEST_NAME: serialize_source_manifest(manifest),
                   'source-original.bin': source.content},
        raw_artifact={'data': raw, 'extension': 'json', 'media_type': 'application/json'},
    )


FORMAT_HANDLERS = dict.fromkeys(IMAGE_TYPES, parse)
# Registration belongs to F5 after independent real-model acceptance.
