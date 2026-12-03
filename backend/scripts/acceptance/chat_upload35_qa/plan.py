"""Bounded network plan only. No HTTP imports and no service contact."""
from common import HERE, read_json

def build_plan(max_status_polls=60, max_run_polls=120, max_resources=64):
    cases = read_json(HERE/'questions.json')['cases']
    per_case = [
        dict(action='create_session',method='POST',path='/api/v1/sessions',minimum=1,maximum=1,expect_status=201),
        dict(action='upload_one_extension',method='POST',path='/api/v1/sessions/{sid}/attachments',minimum=1,maximum=1,expect_status=202,body='manifest JSON string + files singleton; one UUID client_id; parser_overrides={}; default route'),
        dict(action='poll_attachment',method='GET',path='/api/v1/sessions/{sid}/attachments/{aid}',minimum=1,maximum=max_status_polls,expect_status=200),
        dict(action='question',method='POST',path='/api/v1/sessions/{sid}/questions',minimum=1,maximum=1,expect_status=202,body='attachment_ids=[aid], knowledge_base_ids=[], fixed question, stable request_id'),
        dict(action='get_run',method='GET',path='/api/v1/runs/{rid}',minimum=1,maximum=max_run_polls,expect_status=200),
        dict(action='get_events',method='GET',path='/api/v1/runs/{rid}/events',minimum=1,maximum=1,expect_status=200),
        dict(action='get_context',method='GET',path='/api/v1/runs/{rid}/context',minimum=1,maximum=1,expect_status=200),
        dict(action='get_frozen_source',method='GET',path='/api/v1/sessions/{sid}/attachments/{aid}/source?version={hash}&attempt_id={attempt}&generation_id={generation}',minimum=1,maximum=1,expect_status=200),
        dict(action='get_original',method='GET',path='/api/v1/sessions/{sid}/attachments/{aid}/original?version={hash}',minimum=1,maximum=1,expect_status=200),
        dict(action='get_resource',method='GET',path='/api/v1/sessions/{sid}/attachments/{aid}/resources/{name}?version={hash}&attempt_id={attempt}&generation_id={generation}',minimum=0,maximum=max_resources,expect_status=200),
    ]
    fixed_min=sum(x['minimum'] for x in per_case)
    fixed_max=sum(x['maximum'] for x in per_case)
    modes=read_json(HERE/'modes.json')
    return dict(schema_version=1,dry_run=True,executed_http=False,
                actual_calls=dict(http=0,main_model=0,ocr=0,mineru=0),
                extension_cases=[dict(id=c['id'],extension=c['extension'],upload_filename=c['source_expectation']['upload_filename'],question=c['question'],parser='default',input_kind='parsed_text') for c in cases],
                per_extension_actions=per_case,
                attachment35_budget=dict(http_minimum=35*fixed_min,http_maximum=35*fixed_max,minimum_real_main_model_calls=35,maximum_real_main_model_calls=35,automatic_retries=0,
                    note='Success path bound; a blocked/failed case stops its own actions; retain raw and continue remaining cases within the same fixed budget. Provider parser/OCR attempts are measured, not inferred; default parsers can call OCR or MinerU for eligible files in later authorized AC.'),
                mode_budget=dict(fixed_questions=len(modes['cases']),main_model_maximum=len(modes['cases']),
                    http_maximum=2+len(modes['cases'])*(max_run_polls+4),
                    conditional_hooks='17 lifecycle plans blocked; no actions executed or budget silently added; require their own resolved dry-run before AC'),
                retrieval_observation='Every plain/KB[] run requires actual call diagnostics or worker logs; answer appearance is insufficient',
                dangerous_actions=[],fulltext_claim_allowed_only_if_complete_and_untruncated=True)
