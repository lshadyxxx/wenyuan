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

## 任务 7：第一期真实验证

### 环境

- 代码：`52c8502`（与开发分支 `a1a1c95` 内容相同，只是排在任务 0 之后）。时间为 2026-12-10，下文时间均为北京时间。
- 容器：`docker compose up --build` 在构建 `migrate` 镜像时失败，原因是 `deb.debian.org` 返回 `502 Bad Gateway`。随后改用 `up -d --wait`，沿用 25 小时前构建的镜像。`compose.override.yaml` 以只读方式挂载当前的 `backend/app` 和 `backend/migrations`，所以容器内运行的是本次代码。本次没有新增依赖，镜像依赖与代码一致。
- 数据：沿用主目录 `docker_data/runtime/` 的现有数据，配置读取根 `.env`，没有改动其中的值。迁移前用 `pg_dump -Fc` 备份了数据库，备份文件不入库。
- 迁移：`0026_capability_enabled -> 0027_trace_spans -> 0028_memory_job_trace`，`alembic_version` 为 `0028_memory_job_trace`。
- 内容采集保持默认关闭，`TRACE_*` 未写入根 `.env`。

### 应用内运行（真实服务）

在浏览器里（ego-browser）用管理员 `admin` 和新建的普通账号 `telemetry_member_1210` 各跑一次问答和一次 Skill。成员账号只获得“询报价比价”一个 Skill 的授权。

| 运行 | 账号 | 类型 | 模型调用 | 工具调用 | 输入 token | 输出 token | 后台 span | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `7abbed5e` 售后 SOP 问答 | admin | qa | 5 | 0 | 20131 | 5935 | 1（memory_extract） | succeeded，25.9 s |
| `f654f985` 翻单终审 RO-2601 | admin | skill | 11 | 9 | 35194 | 3492 | 1（memory_extract） | succeeded，25.1 s |
| `e727e234` 物流与单证 SOP 问答 | telemetry_member_1210 | qa | 4 | 0 | 18765 | 3359 | 0 | succeeded，19.0 s |
| `cad17dce` 询报价比价 PILLOW-002 | telemetry_member_1210 | skill | 7 | 4 | 11910 | 1409 | 0 | succeeded，14.7 s |

用途标签：问答为 `plan`、`review`、`verify`、`answer`（流式，带首字时间）；Skill 为 `skill_intent`、`skill_inputs`、`skill_act`、`skill_compose`、`skill_repair`；Skill 内检索为 `retrieval_analyze`、`retrieval_refine`。记忆抽取 span 为 `memory_extract`，标记 `background=true`，挂在对应运行下。成员账号没有开启个人记忆（没有 `MemorySubject`），按原有逻辑不创建记忆任务，因此没有后台 span。询报价比价得到的是部分结果，原因是演示 ERP 中没有 PILLOW 的报价，与链路追踪无关。

核对结果：

- 共 27 个 chat span 和 13 个 tool span。全部带有 `trace_id` 和 `account_id`，缺少用量的 span 为 0，`content_captured` 全部为 false。
- `/telemetry/runs` 每行的模型调用、工具调用和 token 合计，与数据库按 `trace_id` 汇总的结果一致（上表）。
- `/telemetry/usage` 当日合计为 100195：admin 64752，telemetry_member_1210 35443，与数据库中 chat span 的 `input + output` 直接求和一致（86000 + 14195）。
- 成员带 `account_id=<admin>` 查询时只返回自己的 2 次运行。成员读取管理员运行的明细时返回 404 `run_not_found`。成员用量接口中 `workspace_tokens` 为 null，只包含本人条目。
- 运行列表响应中不含提问和回答原文。

### qa_routing 子集（受控测试，真实模型）

运行 12 个 ready 案例：CB-01、02、04、06、09、11、12、14、20、21、23、24。使用 `tests/qa_routing/run_baseline.py`（临时 SQLite、私有 Milvus 集合、进程内 TestClient），时间为 15:33–15:36。题集里有 22 个案例的来源文档不在仓库中，与基线里 `test_catalog.py` 的失败原因相同。因此本次通过一个不入库的包装脚本运行：只对来源文档存在的案例做哈希和行号校验，其余检查不变；所选案例都不依赖缺失的文档。该脚本还会在临时目录删除前复制 SQLite，用于统计 span。12 个案例全部 executed，Milvus 集合已删除。

共 16 次运行（含历史铺垫轮）、42 个 chat span，没有缺少用量或出错的 span。耗时按最近秩计算：

| purpose | method | 次数 | p50 ms | p95 ms | 首字 p50 ms | 首字 p95 ms | 输入 token | 输出 token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| plan | invoke | 15 | 1566 | 2390 | — | — | 46563 | 4064 |
| review | invoke | 7 | 2730 | 3260 | — | — | 21815 | 4259 |
| verify | invoke | 7 | 1796 | 2142 | — | — | 11924 | 1693 |
| answer（记为 unlabeled，见下） | stream | 13 | 2487 | 4080 | 1609 | 3774 | 4866 | 3489 |

在这个子集里，回答 span 的 purpose 记成了 `unlabeled`。原因是 `run_baseline.py` 用一个异步生成器包装了 `Models.stream`：执行器的 `span_purpose('answer')` 块结束后，包装器才在第一次迭代时调用内层的 `stream()`，所以没有读到标签。应用里直接调用 `Models.stream`，上表四次真实运行中流式回答都记为 `answer`。

按用户要求已修复：`telemetry/context.py` 新增 `labeled_stream`，在创建流和每次取下一段时都设置标签；执行器的两处回答调用改用它。`tests/telemetry/test_labels.py` 新增一个用异步生成器包装模型的用例，修复前失败（`[('unlabeled', 'stream')] == [('answer', 'stream')]`），修复后通过。修复后在 16:28:48–16:29:08 用同一脚本重跑 CB-01、02、04：8 个 chat span，3 个回答 span 全部记为 `answer`（p50 1156 ms，首字 p50 774 ms），没有 unlabeled。上表保留修复前的数据。这次重跑在上面核对的 15:00–16:00 窗口之外，另外产生了 8 次 DeepSeek 调用（输入 14508，输出 1970 token）。

### 与 DeepSeek 控制台对比

用户在 16:20 左右读取 DeepSeek 开放平台“用量信息”页，并提供了截图。当天只有 15:00–16:00 一个小时有用量，模型为 `deepseek-flash`，来自同一个 API key（`sk-30aae**22d6`）。控制台最细只能看到小时，因此按这一小时比较。

| 来源 | 请求数 | tokens |
| --- | --- | --- |
| DeepSeek 控制台，15:00–16:00 | 71 | 199543 |
| span 合计：应用内 27 个 + qa_routing 42 个 | 69 | 198868（输入 171168，输出 27700） |
| 差 | 2 | 675（0.34%） |

差出的 2 次请求来自启动探测。`bootstrap.py:58` 在每个 API 进程启动时调用一次 `supports_native_tools`。这次调用不在运行内，没有 trace scope，按技术设计第 55 行不记录。这一小时内 API 启动过两次：约 15:06 用户启动 Docker Desktop 时一次，15:18:53 重建容器时一次。`/health/ready` 的分词器漂移记录显示，那次 provider 调用的 prompt 为 291 token。两次合计 582，剩下 93 约为两次工具调用回复的输出，数量吻合。qa_routing 进程启动时 `qa_executor_enabled=false`，所以不做这次探测。

控制台显示消费 ¥0.46。本次未配置 `TRACE_PRICE_*`，span 的 `cost_micro` 为空，所以没有比较金额。

核对人：用户读数，Claude 汇总 span 并解释差额。差额的解释来自代码和启动时间的推断，没有单独抓取这两次请求。

需求文档 `agent-tracing.md` 第 118 行写的是“没有账户的调用（如启动探测）只计入工作空间合计”，技术设计第 55 行写的是“不记录”。两者不一致，以技术设计为准实现，因此工作空间合计比供应商账单少这两次探测。用户确认本期先不修。

### 全量回归

版本 52c8502（任务 1–6），15:38 开始，在 `backend/` 下运行 `PYTHONPATH=. .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`：

```
126 failed, 3045 passed, 439 skipped, 2 xfailed, 4 warnings, 58 subtests passed in 5536.21s (1:32:16)
```

失败用例与任务 0 的 126 个逐条比对，完全相同：没有新增失败，也没有基线失败变为通过。通过数比基线多 58、跳过数多 1，对应任务 1–6 新增的测试。

前端构建：`npm run build` 成功（`✓ built in 39.33s`）。

标签修复（d96eb3a）在这次全量回归开始后才提交，只有以下受控测试覆盖了它：

| 范围 | 版本 | 结果 |
| --- | --- | --- |
| `tests/telemetry`、`tests/api/test_telemetry.py` | d96eb3a | 59 passed, 1 skipped |
| `tests/api/chat_context`、`tests/qa_routing`、`tests/integration` | d96eb3a | 5 failed, 505 passed, 379 skipped；5 个失败都在基线中，`test_token_budget` 的断言与基线相同 |

修复只改动后端的执行器和 telemetry 上下文，没有在 d96eb3a 上重跑全量回归。

## 第二期基线

- 版本：`a391684`，包含回答标签修复 `d96eb3a`、补齐 Office 测试样本的 `f518004` 和文档对齐 `a391684`。这一轮也补上了 `d96eb3a` 之后的全量回归。
- 日期：2026-12-12，环境与任务 0 相同，未设置 `WENYUAN_TEST_POSTGRES`。
- 命令：与任务 0 相同，但把测试树按目录分成 6 组并行运行，每组一个 pytest 进程：`tests/unit`（不含 `chat_upload35`）、`tests/unit/chat_upload35` 与 `tests/api/chat_upload35`、`tests/api`（不含 `chat_upload35`）、`tests/integration`、`tests/skill_runtime`、`tests/qa_routing` 与 `tests/telemetry` 与 `tests/agent_runtime` 与 `tests/fixtures`。最慢的一组用时 1:01:04。

| 项目 | 结果 |
| --- | --- |
| 后端（6 组合计） | 12 failed, 3160 passed, 439 skipped, 2 xfailed, 58 subtests passed |

12 个失败与任务 0 名单中除 `chat_upload35` 以外的 12 条逐条相同。任务 0 中因缺少样本文件失败的 114 条，在 `f518004` 补齐样本后全部通过。用例总数比任务 7 的全量回归多 1 条，来自 `d96eb3a` 新增的测试。

第二期各任务的全量回归失败数不得超过 12，且不得出现下列以外的失败用例：

```text
tests/api/chat_context/test_token_budget.py::test_answer_exact_count_overflow_does_not_send_a_stream_request
tests/qa_routing/test_catalog.py::test_audit_detects_tampering_with_raw_http
tests/qa_routing/test_catalog.py::test_catalog_covers_all_ids_and_pins_provenance
tests/qa_routing/test_catalog.py::test_retained_postgres_baseline_has_consistent_raw_evidence
tests/qa_routing/test_review_integration.py::test_mixed_plan_keeps_independent_plain_result_without_generating_evidence_claim
tests/unit/chat_context/test_prompt_locations.py::test_structural_metadata_participates_in_evidence_budget
tests/unit/test_architecture.py::test_business_and_processing_do_not_depend_on_entry_points
tests/unit/test_architecture.py::test_business_code_does_not_import_http_routes
tests/unit/test_architecture.py::test_http_routers_delegate_database_operations
tests/unit/test_architecture.py::test_tests_never_import_other_test_implementations
tests/unit/test_memory_extraction_contracts.py::test_contract_is_strict_and_bounds_quotes
tests/unit/test_memory_transport_contract.py::test_sync_partial_write_timeout_has_no_completion_or_retry
```

## 第二期：任务 8–11

提交：`0a16034`（任务 8）、`39b3ec1`（任务 9）、`687a598`（任务 10）、`56c075d`（任务 11 的浏览器测试和两处修复）、`7c31deb`（把额度保存和已知悉的 `commit` 从路由移到服务层）。

### 自动化测试

| 范围 | 版本 | 结果 |
| --- | --- | --- |
| `tests/telemetry`、`tests/api/test_telemetry_quota.py`、`tests/api/test_telemetry.py`、`tests/unit/test_architecture.py` | 7c31deb | 4 failed, 89 passed, 1 skipped；4 个失败是基线里的架构测试 |
| `node --experimental-strip-types --test src/utils/telemetry.test.ts` | 7c31deb | 6 pass, 0 fail |
| `npm run build` | 7c31deb | 成功（`✓ built in 22.25s`），只有原有的包体积提示 |
| 浏览器测试 `frontend/tests/telemetry.browser.ts`（ego 浏览器，Vite 开发服务器，内存假接口） | 56c075d | 行为检查 52 项、布局检查 10 项、夹具核对 2 项，全部通过 |

浏览器测试的行为检查：标签栏 11 项、红点和条数 10 项、额度表单 11 项、“查看运行”筛选 10 项、调用明细抽屉 10 项。布局检查覆盖 1440px 和 375px 下的能力、链路追踪、用量额度三个标签和抽屉，均无横向溢出。

架构测试 `test_http_routers_delegate_database_operations` 遇到第一个违规文件就停止，基线里停在 `accounts/router.py`，因此掩盖了任务 8 在 `telemetry/router.py` 加的 3 处 `commit`。`7c31deb` 已修正。逐个检查全部路由后，仍违规的是 `accounts`（基线已有）、`capabilities` 的 `scalars` 和 `qa` 的 `commit`，后两处在遥测工作之前就存在，同样被这个测试掩盖。

### 全量回归

版本 56c075d，命令和 6 组分法与“第二期基线”相同，最慢的一组（`tests/api`）用时 0:58:08。

| 分组 | 结果 |
| --- | --- |
| `tests/unit`（不含 `chat_upload35`） | 7 failed, 781 passed |
| `chat_upload35` | 911 passed, 34 skipped, 58 subtests passed |
| `tests/api`（不含 `chat_upload35`） | 1 failed, 665 passed, 1 skipped |
| `tests/integration` | 2 passed, 377 skipped |
| `tests/skill_runtime` | 270 passed, 23 skipped |
| 其余 | 4 failed, 558 passed, 4 skipped, 2 xfailed |
| 合计 | 12 failed, 3187 passed, 439 skipped, 2 xfailed, 58 subtests passed |

12 个失败与第二期基线名单逐条相同。通过数比基线多 27，对应任务 8 新增的 23 个判定测试和 4 个接口测试。`7c31deb` 只改了路由、`quota.py` 和 `tests/telemetry/test_quota.py`，没有重跑全量回归，由上表第一行的受控测试覆盖。

### 真实验证

环境：

- worktree `wenyuan-telemetry-dev` 快进到 56c075d，用根 `.env` 启动 Docker（`--env-file ../wenyuan-public/.env`）。
- 迁移从 `0028_memory_job_trace` 执行到 `0029_usage_quota`，迁移前用 `pg_dump` 做了备份。
- 执行器循环在 API 进程中运行（`QA_EXECUTOR_ENABLED=true`）。浏览器经 Vite 5187 代理访问 API。
- 询报价比价 Skill 第一次运行时报“所需工具 demo-erp.list_suppliers 不可用”，原因是没有启动 `demo` profile。启动 `demo-erp`、`demo-hub` 后，管理员重新扫描来源（22 项更新，无缺失），Skill 恢复可执行。

账号：重置了 `telemetry_member_1210` 的密码，新建了 `telemetry_member_1212`，并给两者开通 `supplier-quote-compare` 的授权。两个账号都按首次登录要求改了密码。

两个账号各跑一次问答和一次 Skill，时间为 2026-12-12 18:12（北京时间），全部成功：

| 账号 | 类型 | 运行 id | 状态 |
| --- | --- | --- | --- |
| telemetry_member_1210 | 问答 | `6fb4c926-01c9-4f14-87b6-019a36fd16c3` | succeeded |
| telemetry_member_1210 | Skill | `eeb76ed6-eaf4-4eeb-8beb-854be9795b9c` | succeeded |
| telemetry_member_1212 | 问答 | `24ac6891-414f-4f41-9567-64ffac755a50` | succeeded |
| telemetry_member_1212 | Skill | `6b94b73a-b454-4e81-bbae-30221a3fc512` | succeeded |

前两次尝试在 Skill 步骤失败，失败前 `telemetry_member_1210` 已各完成一次问答，所以该账号当天比计划多 2 次问答。

额度与红点（18:12:59–18:13:28）：

1. 原额度全部为空，比例 80%。当时 `telemetry_member_1212` 当天已用 4,585 token。
2. 管理员把每账户日额度设为 4,586、预警比例设为 99%，再把已有条目全部标记为已知悉，未处理条数为 0。打开能力中心，侧栏没有红点。
3. `telemetry_member_1212` 另开会话跑一次问答（运行 `5fa08332-07b7-4cb6-b82a-0afea62a4f2c`，succeeded）。该会话用独立 cookie 发起，管理员页面保持登录。
4. 运行结束后 7.2 秒，`/alerts/summary` 的未处理条数变为 1；11.3 秒，侧栏出现红点。设计要求不超过 1 分钟。
5. 告警条目：每账户日额度，告警级别，`limit_tokens` 4,586，`used_tokens` 8,968，触线时间 18:13:04。

核对（`telemetry_member_1212`，2026-12-12 北京时间）：

| 来源 | token |
| --- | --- |
| 告警条目 `used_tokens` | 8,968 |
| 链路追踪运行列表（3 次运行）的输入加输出合计 | 8,968 |
| `/telemetry/usage` 的账户合计 | 8,968 |
| 数据库 `trace_spans` 中 5 条 `kind='chat'` 的 `input_tokens + output_tokens` | 8,968，5 条都返回了 token |

在用量额度标签上点击条目的“已知悉”后，红点消失，未处理条数为 0。最后把额度恢复为全部为空、比例 80%，额度设置记录为 admin 修改。

以上在 56c075d 上运行。`7c31deb` 改了额度保存和已知悉的提交方式，因此把 worktree 快进到 7c31deb、重启 api 和 worker 后（代码以只读卷挂载），19:14 重跑了额度与红点这一段：

| 项目 | 结果 |
| --- | --- |
| 调低后的每账户日额度 | 8,969（`telemetry_member_1212` 当时已用 8,968），比例 99%，已知悉后未处理条数为 0，没有红点 |
| 成员问答 | 运行 `037c85ad-6734-449b-ad5e-9aed5d54db15`，succeeded |
| 延迟 | 服务端 20 毫秒（判定循环恰好在运行结束时触发），侧栏红点 11.2 秒 |
| 告警条目 `used_tokens` / 运行列表（4 次运行）/ 用量接口 / 数据库 7 条 chat span | 都是 13,628，没有缺 token 的 span |
| 已知悉 | 点击后红点消失，未处理条数为 0 |
| 恢复 | 额度恢复为全部为空、比例 80% |

### 与技术设计不一致的地方

| 设计 | 实现 | 理由 |
| --- | --- | --- |
| 链路追踪的时间范围为今天、近 7 天 | 另加“本月”；月度告警的“查看运行”跳到本月（从月初开始） | 用户确认的调整，月度告警才能跳到对应周期 |
| 侧栏每 30 秒轮询一次 | 每 20 秒一次 | 用户确认的调整；加上判定循环的 30 秒，红点最多晚约 50 秒，仍在 1 分钟以内 |
| 未写同一额度多级条目怎么显示 | 同一额度、同一账户、同一周期只显示级别最高的一条 | 与原型一致，避免预警和告警重复出现 |
| 告警条目记录 `used_tokens` | 表里保存触线时的用量，接口返回的是当前实时用量 | 管理员看到的是现在用了多少，与用量卡和链路追踪的数字一致 |

### 未完成或未验证

- 未设置 `WENYUAN_TEST_POSTGRES`，PostgreSQL 专用的自动化用例仍跳过。窗口累计求和和 BigInteger 绑定只在真实验证的 PostgreSQL 上跑过。
- 7c31deb 没有重跑全量回归，只跑了受控测试和额度这一段的真实验证。
- 月度额度和工作空间额度的告警，以及月度告警“查看运行”跳到本月，只有自动化测试和浏览器测试覆盖，没有在真实环境里触发。
- 基线里的 12 个失败没有处理。其中 `test_token_budget.py`（超预算的回答仍发出请求）可能是真实的行为偏差，不在遥测范围内。
