"""Four-mode/lifecycle normalized checks, awaiting explicit wire/observer adapters."""
from checker import CITATION, validate_coverage, validate_prompt
from common import InvalidEvidence, require

PARSE_CLASSES = dict(queued='waiting',parsing='waiting',ready='ready',partially_ready='partial',
                    no_text_content='no_text_content',failed='failed',expired='expired',deleted='deleted')

def classify(*,parse_status=None,run_state=None,timed_out=False):
    if timed_out:
        return 'timeout'
    if run_state in ('cancelled','interrupted','failed'):
        return run_state
    return PARSE_CLASSES.get(parse_status,'unknown')

def check_lifecycle(observation, spec):
    errors=[]
    try:
        require(observation.get('status')=='completed', 'planned/pending/skipped scenario cannot pass')
        require(observation.get('executed') is True and observation.get('provenance')=='live_http', 'scenario not actually executed')
        require(observation.get('scenario_id')==spec['id'], 'scenario identity mismatch')
        require(observation.get('raw_http_evidence_sha256') and observation.get('run_ids') and observation.get('attachment_ids'), 'scenario trace IDs/raw HTTP evidence required')
        review=observation.get('review',{})
        require(review.get('verdict')=='pass' and review.get('reviewer') and review.get('notes'), 'observable scenario assertion review missing')
        if spec.get('hook'):
            hook=observation.get('hook_evidence',{})
            require(hook.get('coordinator_message_id') and hook.get('evidence_sha256') and hook.get('isolated') is True, 'fixture hook is unapproved/unverified')
            require(hook.get('proves_http_lifecycle') is True, 'DB fixture state alone does not prove real HTTP lifecycle')
        if spec['id']=='deadline':
            require(0 <= observation['wait_seconds'] <= 60.5 and observation['shared_deadline'] is True, 'deadline not shared/bounded to60s (0.5s measurement allowance)')
        if spec['id']=='late-ready':
            require(observation['old_context_sha256_before']==observation['old_context_sha256_after'] and observation['old_answer_sha256_before']==observation['old_answer_sha256_after'], 'late-ready rewrote old answer/context')
        if spec['id']=='stop-parse-continues':
            require(observation['run_state']=='cancelled' and observation['later_parse_status'] in ('ready','partially_ready'), 'QA stop did not preserve independent parse')
        if spec['id']=='no-text':
            require(observation['ui_text']=='已完成识别，未发现可提取文字' and observation['retry_offered'] is False, 'incorrect no-text behavior')
        if spec['id']=='worker-recovery':
            require(observation['duplicate_generations']==0 and observation['durable_task_id_before']==observation['durable_task_id_after'], 'recovery identity/duplication failure')
    except (ValueError,KeyError,TypeError) as error:
        errors.append(str(error))
    return dict(id=spec['id'],passed=not errors,errors=errors)

def check_mode(case,spec,kb_binding=None):
    errors=[]
    try:
        require(case.get('status')=='completed' and case.get('provenance')=='live_http', 'four-mode case not live completed')
        require(case.get('case_id')==spec['id'] and case.get('run_state')=='succeeded', 'mode case/run mismatch')
        context=case['context']
        require(context['mode']==spec['mode'] and context['run_id']==case['run_id'], 'mode context/run mismatch')
        kbs=context.get('selected_knowledge_base_ids',[])
        attachments=context.get('selected_attachment_ids',[])
        derived=('combined' if attachments else 'knowledge_base') if kbs else ('attachment' if attachments else 'plain')
        require(derived==spec['mode'], 'mode does not match selected scope')
        validate_prompt(context,case['prompt_capture'])
        require(case['prompt_capture']['kind']=='live_model_boundary', 'synthetic capture cannot pass four modes')
        require(case.get('actual_model_calls',0)>=1, 'real main model receipt required')
        require(case.get('model_call_receipt_sha256') and case.get('raw_evidence_index_sha256'), 'model/raw receipts missing')
        selected=dict(knowledge_base_ids=kbs,attachment_ids=attachments)
        require(case.get('submitted_scope')==selected, 'scope mutated after submission')
        if kbs:
            require(kb_binding and kb_binding.get('coordinator_message_id') and kb_binding.get('reviewed_and_indexed_evidence_path'), 'external KB scope not authorized/reviewed indexed')
            require(set(kbs) <= set(kb_binding['knowledge_base_ids']), 'unauthorized knowledge base')
        else:
            obs=case.get('retrieval_observation',{})
            require(obs.get('evidence_sha256') and obs.get('run_id')==case['run_id'], 'zero retrieval needs run-scoped diagnostics/log evidence')
            require(all(obs.get(key)==0 for key in ('kb_retrieval_calls','embedding_calls','vector_search_calls')), 'empty KB executed retrieval')
        refs=case.get('source_references',[])
        cited={int(n) for n in CITATION.findall(case['answer'])} if spec['mode']!='plain' else set()
        require(cited==set(context['cited_ref_nos']), 'cited numbers not from answer')
        require(cited <= {r['ref_no'] for r in refs}, 'unknown cited reference')
        expected=spec['expected']
        if expected.get('new_source_kinds')==[]:
            require(refs==[] and context.get('retrieved')==[] and context.get('included')==[], 'plain mode added new evidence; history must keep original attribution')
        required_kinds=set(expected.get('cited_source_kinds',[]))
        require(required_kinds <= {r['source_kind'] for r in refs if r['ref_no'] in cited}, 'missing cited source side')
        for group in ('retrieved','included','skipped'):
            require(isinstance(context.get(group),list), 'selected/retrieved/included/skipped/cited must be separate')
        for ref in refs:
            require(ref in context['included'], 'answer cites source never included in final prompt')
            require(ref.get('actual_text') and any(ref['actual_text'] in m['content'] for m in context['prompt_messages']), 'source body not in exact prompt')
        for token in expected.get('answer_required_text',[]):
            require(token in case['answer'], 'expected answer fact absent: '+token)
        # More precise per-format mappings are checked by checker.check_case. Four-mode
        # comparison semantics require an independent reviewer, never token heuristics.
        review=case.get('semantic_review',{})
        require(review.get('verdict')=='pass' and review.get('reviewer') and review.get('notes'), 'independent semantic review missing')
        require(set(expected.get('semantic_checks',[])) <= set(review.get('checked',[])), 'comparison/missing-side/conflict checks unreviewed')
    except (ValueError,KeyError,TypeError) as error:
        errors.append(str(error))
    return dict(id=spec['id'],mode=spec['mode'],passed=not errors,errors=errors)
