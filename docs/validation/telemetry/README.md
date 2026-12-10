# 链路追踪与用量额度验证记录

本文件记录 `docs/plans/telemetry-execution.md` 各任务的测试基线和真实验证结果。

## 任务 0：测试基线

- 版本：`040fcb4`。计划写的是 `f1bba6f`，用户指定以 `040fcb4` 为基线；两者之间只新增了 `docs/plans/telemetry-execution.md` 和 `docs/specs/telemetry-design.md`，不影响测试。
- 日期：2026-12-10，Windows 11，Python 3.14（`backend/.venv`），未设置 `WENYUAN_TEST_POSTGRES`，PostgreSQL 相关用例跳过。
- 后端命令：在 `backend/` 下 `PYTHONPATH=. .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`。
- 前端命令：在 `frontend/` 下 `npm run build`。

| 项目 | 结果 |
| --- | --- |
| 后端 | 126 failed, 2987 passed, 438 skipped, 2 xfailed, 58 subtests passed，用时 1:28:34 |
| 前端构建 | 成功（`✓ built in 33.61s`） |

后续任务的全量回归失败数不得超过 126，且不得出现下表以外的失败用例。

### 失败用例

| 文件 | 数量 | 原因 |
| --- | --- | --- |
| `tests/api/chat_context/test_token_budget.py` | 1 | 预期运行失败，实际 succeeded |
| `tests/api/chat_upload35/f3/test_probes.py` | 31 | 多数缺少 `test-data/chat-upload35/F3/samples/` 下的样本文件；另有断言期望 `archive_limits_exceeded`、实际为 `invalid_file` |
| `tests/qa_routing/test_catalog.py` | 3 | 题集来源文档 `docs/plans/cross-border-qa-foundation-technical-design.md`、`docs/specs/erp-skills-mcp-extension.md` 和保留的 `runs/baseline-20261029-05-pg` 不在仓库中 |
| `tests/qa_routing/test_review_integration.py` | 1 | 断言回答提示里不含 ACOS，实际本轮用户原文含 ACOS |
| `tests/unit/chat_context/test_prompt_locations.py` | 1 | 证据预算断言失败 |
| `tests/unit/chat_upload35/f3/test_formats.py` | 37 | 缺少 `test-data/chat-upload35/F3/samples/` 下的样本文件（FileNotFoundError） |
| `tests/unit/chat_upload35/f5/test_mineru_page_layout.py` | 12 | 缺少 `test-data/chat-upload35/F5/mineru-3.4.4-cross-page.zip`（FileNotFoundError） |
| `tests/unit/chat_upload35/f5_office/test_office.py` | 34 | 缺少 `test-data/chat-upload35/F5/office/provenance.json`（FileNotFoundError） |
| `tests/unit/test_architecture.py` | 4 | 已有的分层违例：accounts、skill_runtime 引用 `app.api` 的 schema，accounts 路由直接操作数据库，若干测试互相引用 |
| `tests/unit/test_memory_extraction_contracts.py` | 1 | 断言引文截断到 500 字符，实际为 700 |
| `tests/unit/test_memory_transport_contract.py` | 1 | 计时断言（耗时 < 3 s），机器负载高时超时 |

<details><summary>完整名单（126 条）</summary>

```text
tests/api/chat_context/test_token_budget.py::test_answer_exact_count_overflow_does_not_send_a_stream_request
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[docm]
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[odp]
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[ods]
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[odt]
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[pptm]
tests/api/chat_upload35/f3/test_probes.py::test_archive_entry_and_expand_budget[xlsm]
tests/api/chat_upload35/f3/test_probes.py::test_encrypted_rejected_before_handlers[encrypted.odt]
tests/api/chat_upload35/f3/test_probes.py::test_encrypted_rejected_before_handlers[upstream-encrypted.doc]
tests/api/chat_upload35/f3/test_probes.py::test_encrypted_rejected_before_handlers[upstream-encrypted.docm]
tests/api/chat_upload35/f3/test_probes.py::test_encrypted_rejected_before_handlers[upstream-encrypted.ppt]
tests/api/chat_upload35/f3/test_probes.py::test_encrypted_rejected_before_handlers[upstream-encrypted.xls]
tests/api/chat_upload35/f3/test_probes.py::test_malformed_cfb_header_budget
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[absolute]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[backslash]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[dtd]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[duplicate]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[external-structure]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[ratio]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[symlink]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[traversal]
tests/api/chat_upload35/f3/test_probes.py::test_malicious_zip_structures[utf16-dtd]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[doc]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[docm]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[odp]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[ods]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[odt]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[ppt]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[pptm]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[rtf]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[xls]
tests/api/chat_upload35/f3/test_probes.py::test_real_file_public_probe_wrapper[xlsm]
tests/qa_routing/test_catalog.py::test_audit_detects_tampering_with_raw_http
tests/qa_routing/test_catalog.py::test_catalog_covers_all_ids_and_pins_provenance
tests/qa_routing/test_catalog.py::test_retained_postgres_baseline_has_consistent_raw_evidence
tests/qa_routing/test_review_integration.py::test_mixed_plan_keeps_independent_plain_result_without_generating_evidence_claim
tests/unit/chat_context/test_prompt_locations.py::test_structural_metadata_participates_in_evidence_budget
tests/unit/chat_upload35/f3/test_formats.py::test_active_content_and_external_relationships_removed_with_cache_unchanged
tests/unit/chat_upload35/f3/test_formats.py::test_actual_uno_derived_bytes_run_through_current_handlers[doc]
tests/unit/chat_upload35/f3/test_formats.py::test_actual_uno_derived_bytes_run_through_current_handlers[ppt]
tests/unit/chat_upload35/f3/test_formats.py::test_actual_uno_derived_bytes_run_through_current_handlers[rtf]
tests/unit/chat_upload35/f3/test_formats.py::test_converter_parent_rejects_unsafe_output_path
tests/unit/chat_upload35/f3/test_formats.py::test_converter_parent_timeout_signals_and_waits_for_worker
tests/unit/chat_upload35/f3/test_formats.py::test_empty_text_is_no_text_content_and_not_ocr_failure[empty.docm]
tests/unit/chat_upload35/f3/test_formats.py::test_empty_text_is_no_text_content_and_not_ocr_failure[empty.ods]
tests/unit/chat_upload35/f3/test_formats.py::test_external_formula_actions_removed_while_cached_value_and_identity_survive
tests/unit/chat_upload35/f3/test_formats.py::test_external_structural_relationship_rejected
tests/unit/chat_upload35/f3/test_formats.py::test_hidden_rows_columns_and_sheets_preserve_original_numbering[ods]
tests/unit/chat_upload35/f3/test_formats.py::test_hidden_rows_columns_and_sheets_preserve_original_numbering[xls]
tests/unit/chat_upload35/f3/test_formats.py::test_hidden_rows_columns_and_sheets_preserve_original_numbering[xlsm]
tests/unit/chat_upload35/f3/test_formats.py::test_hidden_slides_and_separate_notes[odp]
tests/unit/chat_upload35/f3/test_formats.py::test_hidden_slides_and_separate_notes[pptm]
tests/unit/chat_upload35/f3/test_formats.py::test_missing_cache_is_not_zero_or_formula_text[empty-cache.xls]
tests/unit/chat_upload35/f3/test_formats.py::test_missing_cache_is_not_zero_or_formula_text[missing-cache.ods]
tests/unit/chat_upload35/f3/test_formats.py::test_missing_cache_is_not_zero_or_formula_text[missing-cache.xlsm]
tests/unit/chat_upload35/f3/test_formats.py::test_native_odf_nested_groups_repeats_whitespace_and_cache
tests/unit/chat_upload35/f3/test_formats.py::test_native_odf_partial_semantic_row_failure_preserves_other_rows
tests/unit/chat_upload35/f3/test_formats.py::test_odf_budget_bounded_before_expansion
tests/unit/chat_upload35/f3/test_formats.py::test_opaque_real_vba_removed_in_each_macro_container[docm]
tests/unit/chat_upload35/f3/test_formats.py::test_opaque_real_vba_removed_in_each_macro_container[pptm]
tests/unit/chat_upload35/f3/test_formats.py::test_partial_slide_failure_preserves_other_slide
tests/unit/chat_upload35/f3/test_formats.py::test_partial_xls_formula_metadata_failure_preserves_other_sheet
tests/unit/chat_upload35/f3/test_formats.py::test_real_fixture_hashes_are_current
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[docm-P0O-DOC-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[odp-P0O-PPT-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[ods-P0O-XLS-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[odt-P0O-DOC-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[pptm-P0O-PPT-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[xlsm-P0O-XLS-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_real_native_formats[xls-P0O-XLS-TEXT]
tests/unit/chat_upload35/f3/test_formats.py::test_stale_formula_cache_is_999_never_recalculated[ods]
tests/unit/chat_upload35/f3/test_formats.py::test_stale_formula_cache_is_999_never_recalculated[xls]
tests/unit/chat_upload35/f3/test_formats.py::test_stale_formula_cache_is_999_never_recalculated[xlsm]
tests/unit/chat_upload35/f3/test_formats.py::test_wrong_format_and_unavailable_dependency
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_actual_retained_layout_preserves_every_row_and_page_after_normalization
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[bad_box]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[bad_index]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[bad_size]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[bad_spans]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[bool_page]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[duplicate]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[missing_page]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[out_of_bounds]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_malformed_explicit_page_layout_is_rejected[reordered]
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_page_identity_comes_from_explicit_page_index_not_array_offset
tests/unit/chat_upload35/f5/test_mineru_page_layout.py::test_unknown_version_does_not_guess_page_or_prefer_unrecognized_layout
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\geq 0.50^{\\circ}C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\leq -0.50^{\\circ}C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\leq 0.50C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\leq 0.51^{\\circ}C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\leq 050^{\\circ}C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_math_near_misses_do_not_verify_original_comparison[$\\unknown{0.50}C$]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_docx_table_preserves_original_empty_cells_and_literal_units
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_pptx_table_keeps_repeated_amounts_in_original_table_context
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_pptx_temperature_repeated_in_ocr_is_not_assigned_to_visible_text
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_provider_math_binds_original_literal_without_rewriting_markdown[docx-locator0-\u9a8c\u6536\u6807\u51c6\uff1a\u6e29\u5ea6\u8bef\u5dee \u2264 0.50 \xb0C\uff0c\u8fde\u7eed\u8fd0\u884c\u65f6\u95f4\u4e0d\u5c11\u4e8e24\u5c0f\u65f6\u3002]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_provider_math_binds_original_literal_without_rewriting_markdown[docx-locator1-\u8bbe\u5907\u7f16\u53f7 EQ-003\uff0c\u5b9e\u6d4b\u6e29\u5ea623.6 \xb0C\uff0c\u5f53\u524d\u72b6\u6001\u4e3a\u5f85\u6821\u51c6\u3002]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_provider_math_binds_original_literal_without_rewriting_markdown[pptx-locator2-\u9a8c\u6536\u8bef\u5dee \u2264 0.50 \xb0C\uff0c\u8fde\u7eed\u8fd0\u884c\u4e0d\u5c11\u4e8e24\u5c0f\u65f6\u3002]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_table_near_miss_or_omitted_cell_is_never_verified[<td>0</td>-<td></td>]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_table_near_miss_or_omitted_cell_is_never_verified[2.50-25.0]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_table_near_miss_or_omitted_cell_is_never_verified[600.00-600.01]
tests/unit/chat_upload35/f5_office/test_office.py::test_actual_table_near_miss_or_omitted_cell_is_never_verified[85.50--85.50]
tests/unit/chat_upload35/f5_office/test_office.py::test_empty_original_docx_table_is_empty_instead_of_unverified_body
tests/unit/chat_upload35/f5_office/test_office.py::test_identical_original_blocks_are_not_assigned_by_occurrence_order
tests/unit/chat_upload35/f5_office/test_office.py::test_missing_native_grid_keeps_literal_table_only_as_partial_unverified_segment
tests/unit/chat_upload35/f5_office/test_office.py::test_omitted_original_speaker_notes_remain_failed_without_markdown_insertion
tests/unit/chat_upload35/f5_office/test_office.py::test_only_unverified_table_never_makes_document_successful
tests/unit/chat_upload35/f5_office/test_office.py::test_original_docx_run_boundaries_do_not_change_literal_decimal_or_sign
tests/unit/chat_upload35/f5_office/test_office.py::test_original_malformed_table_is_rejected_instead_of_flattened_as_verified
tests/unit/chat_upload35/f5_office/test_office.py::test_original_native_merge_stays_partial_even_if_flat_text_matches[docx]
tests/unit/chat_upload35/f5_office/test_office.py::test_original_native_merge_stays_partial_even_if_flat_text_matches[pptx]
tests/unit/chat_upload35/f5_office/test_office.py::test_original_nested_table_retains_literal_evidence_but_never_flat_maps
tests/unit/chat_upload35/f5_office/test_office.py::test_original_pptx_merge_flags_never_claim_rectangular_table[hMerge-1]
tests/unit/chat_upload35/f5_office/test_office.py::test_original_pptx_merge_flags_never_claim_rectangular_table[rowSpan-2]
tests/unit/chat_upload35/f5_office/test_office.py::test_original_pptx_merge_flags_never_claim_rectangular_table[vMerge-1]
tests/unit/chat_upload35/f5_office/test_office.py::test_original_slide_relationship_cannot_point_at_wrong_xml_structure
tests/unit/chat_upload35/f5_office/test_office.py::test_provider_table_shape_changes_do_not_verify_original_matrix[</tr><tr><td>MAT-002-</tr><tr><td></td><td>MAT-002]
tests/unit/chat_upload35/f5_office/test_office.py::test_provider_table_shape_changes_do_not_verify_original_matrix[<td>12</td><td>85.50</td>-<td>1285.50</td><td></td>]
tests/unit/chat_upload35/f5_office/test_office.py::test_provider_table_shape_changes_do_not_verify_original_matrix[<td>600.00</td><td>600.00</td>-<td>600.00</td>]
tests/unit/chat_upload35/f5_office/test_office.py::test_table_cell_boundary_changes_are_not_equivalent_to_original_values
tests/unit/test_architecture.py::test_business_and_processing_do_not_depend_on_entry_points
tests/unit/test_architecture.py::test_business_code_does_not_import_http_routes
tests/unit/test_architecture.py::test_http_routers_delegate_database_operations
tests/unit/test_architecture.py::test_tests_never_import_other_test_implementations
tests/unit/test_memory_extraction_contracts.py::test_contract_is_strict_and_bounds_quotes
tests/unit/test_memory_transport_contract.py::test_sync_partial_write_timeout_has_no_completion_or_retry
```

</details>
