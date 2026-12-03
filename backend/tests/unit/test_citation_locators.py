from app.modules.qa.retrieval import group_references


def test_grouping_deduplicates_by_tagged_structural_identity_and_keeps_segments():
    locators = [
        {'kind': 'sheet_row', 'sheet': 'A', 'row': 2},
        {'kind': 'sheet_row', 'sheet': 'B', 'row': 2},
        {'kind': 'slide', 'slide': 2, 'part': 'visible'},
        {'kind': 'slide', 'slide': 2, 'part': 'notes'},
        {'kind': 'line', 'line_start': 2, 'line_end': 2},
        {'kind': 'sheet_row', 'sheet': 'A', 'row': 2},
    ]
    refs, records = [], []
    for index, locator in enumerate(locators):
        identity = str(index)
        location = {'locator': locator, 'mapping': 'exact'}
        segment = {'revision_id': identity, 'source_locations': [location], 'actual_text': identity}
        refs.append(dict(index_id=identity, ref_no=1, actual_text=identity, content_hash='',
                         location_status='located', source_locations=[location], segments=[segment], page_ranges=[]))
        records.append(dict(id=identity, parent_id='same-parent', chunk_id=identity, draft_set_id='same-set', seq=index))
    result = group_references(refs, records)
    assert len(result) == 1
    ref = result[0]
    assert ref['location_status'] == 'located'
    assert len(ref['source_locations']) == 5
    assert [s['revision_id'] for s in ref['segments']] == [str(i) for i in range(6)]
    assert ref['page_ranges'] == []
    refs[1]['location_status'] = 'unavailable'
    refs[1]['source_locations'] = []
    assert group_references(refs, records)[0]['location_status'] == 'partial'


def test_legacy_pdf_grouping_still_keeps_page_ranges_without_source_locations():
    refs = [dict(index_id='old', ref_no=1, actual_text='old body', content_hash='', location_status='located',
                 segments=[{'actual_text': 'old body'}], page_ranges=[{'start': 2, 'end': 2}])]
    records = [dict(id='old', parent_id=None, chunk_id='old', draft_set_id='set', seq=0)]
    result = group_references(refs, records)[0]
    assert result['page_ranges'] == [{'start': 2, 'end': 2}]
    assert result['location_status'] == 'located'
