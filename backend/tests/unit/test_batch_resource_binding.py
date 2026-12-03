"""RS-1 exact filename binding and narrowly scoped normalization exception."""
from io import BytesIO

from PIL import Image
import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.batch_resources import bind_batch_resources, relative_filename
from app.processing.engines.lightweight.handlers import parse_markdown
from app.processing.normalization.pipeline import process_result


@pytest.fixture
def image():
    stream = BytesIO()
    Image.new('RGB', (80, 80), '#123456').save(stream, 'PNG')
    return stream.getvalue()


def output(text, settings=None):
    settings = settings or Settings(_env_file=None)
    return parse_markdown(ParserInput(('Body' + chr(10) + text).encode(), 'sample.md', 'markdown', None), settings)


@pytest.mark.parametrize('target', [
    '/tmp/image.png', '//host/image.png', 'https://example.com/image.png',
    'http://example.com/image.png', 'file:///tmp/image.png', 'C:/image.png',
    'C:image.png', '%2Ftmp/image.png', '%43%3A/image.png',
    '..%5Cimage.png', 'images/..', '.', '', 'data:image/png;base64,AAAA',
])
def test_nonrelative_paths_never_read_or_receive_batch_exception(target, image):
    assert relative_filename(target) is None
    text = f'![caption](<{target}>)'
    original = output(text)
    def forbidden(item):
        pytest.fail('unsafe path must not read any stored original')
    bound = bind_batch_resources(original, [{'filename': 'image.png'}], forbidden, Settings(_env_file=None))
    assert not bound.resources
    assert bound.diagnostics == original.diagnostics
    # Unmarked PDF/MinerU destinations retain precisely their previous behavior.
    old = process_result(original, None, Settings(_env_file=None), lambda n: '/private/' + n)
    new = process_result(bound, None, Settings(_env_file=None), lambda n: '/private/' + n)
    assert old['markdown'] == new['markdown'] and old['resources'] == new['resources']


@pytest.mark.parametrize('target', ['../png/image.png', 'image.png', './nested/image.png', 'dir/image.png?x=1#view'])
def test_filename_only_unique_match_and_repeated_reference_read_once(target, image):
    settings = Settings(_env_file=None)
    text = f'![{target}]({target} "keep title")' + chr(10) + '![again](other/image.png)'
    original = output(text)
    reads = []
    def read(item):
        reads.append(item)
        return image
    bound = bind_batch_resources(original, [{'filename': 'image.png', 'source_size': len(image)}], read, settings)
    assert len(reads) == len(bound.resources) == 1
    name = next(iter(bound.resources))
    assert f'![{target}]({name} "keep title")' in bound.markdown
    assert f'![again]({name})' in bound.markdown
    assert original.markdown != bound.markdown
    assert bound.units[1].text == original.units[1].text  # visible alt evidence unchanged
    result = process_result(bound, None, settings, lambda n: '/private/' + n)
    assert all(r['state'] == 'stored' for r in result['resources'])
    assert bound.outcome == 'succeeded'


def test_unmarked_traversal_still_degrades_but_batch_missing_is_preserved():
    settings = Settings(_env_file=None)
    text = '![caption](../png/image.png)'
    original = output(text)
    old = process_result(original, None, settings, lambda n: '/private/' + n)
    assert text not in old['markdown'] and old['resources'][0]['state'] == 'unsafe_path'
    bound = bind_batch_resources(original, [], lambda i: pytest.fail('missing cannot read'), settings)
    new = process_result(bound, None, settings, lambda n: '/private/' + n)
    assert text in new['markdown'] and new['resources'][0]['state'] == 'missing'
    assert bound.segments == original.segments and bound.outcome == 'succeeded'


@pytest.mark.parametrize('data', [b'not an image', None])
def test_unavailable_original_only_warns_and_keeps_reference(data):
    settings = Settings(_env_file=None)
    original = output('![caption](../image.png)')
    def read(item):
        if data is None:
            raise OSError('unavailable')
        return data
    bound = bind_batch_resources(original, [{'filename': 'image.png', 'source_size': 12}], read, settings)
    assert bound.markdown == original.markdown and not bound.resources
    assert bound.diagnostics[-1].code == 'resource_missing'
    assert bound.outcome == 'succeeded'


def test_budget_is_checked_before_reading_original(image):
    settings = Settings(_env_file=None)
    settings.parser_max_expanded_bytes = 1
    with pytest.raises(ParserError) as error:
        bind_batch_resources(output('![caption](image.png)'),
            [{'filename': 'image.png', 'source_size': len(image)}],
            lambda i: pytest.fail('over-budget original must not be read'), settings)
    assert error.value.code == 'archive_budget_exceeded'


def test_fenced_examples_do_not_bind_or_warn(image):
    settings = Settings(_env_file=None)
    bound = bind_batch_resources(output(chr(10).join(['```markdown', '![caption](../image.png)', '```'])), [],
        lambda i: pytest.fail('code example cannot read'), settings)
    assert len(bound.diagnostics) == 1 and not bound.resources


@pytest.mark.parametrize('separator', [' ', chr(9)])
def test_html_destination_preserves_other_attributes(image, separator):
    settings = Settings(_env_file=None)
    bound = bind_batch_resources(output('<img alt="../image.png"' + separator + 'src' + separator + '="../image.png" title="keep">'),
        [{'filename': 'image.png', 'source_size': len(image)}], lambda i: image, settings)
    name = next(iter(bound.resources))
    assert f'<img alt="../image.png"{separator}src{separator}="{name}" title="keep">' in bound.markdown

@pytest.mark.parametrize('target', ['/tmp/image.png', 'C:/image.png', 'https://host/image.png', '//host/image.png'])
def test_batch_marker_cannot_override_nonrelative_path_policy(target):
    from app.processing.normalization.output import ParseDiagnostic
    settings = Settings(_env_file=None)
    original = output(f'![caption]({target})')
    baseline = process_result(original, None, settings, lambda n: '/private/' + n)
    original.diagnostics.append(ParseDiagnostic(code='resource_missing', message='missing',
        details={'binding': 'same_upload_batch', 'reference': target}))
    marked = process_result(original, None, settings, lambda n: '/private/' + n)
    assert marked['markdown'] == baseline['markdown']
    assert marked['resources'] == baseline['resources']
