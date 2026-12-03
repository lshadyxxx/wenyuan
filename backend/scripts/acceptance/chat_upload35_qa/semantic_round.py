"""Package explicit AC-S2 R3 human-style review decisions; never infer verdicts.

Only immutable coordinator-complete R3 inputs are accepted. No HTTP, DB or model
client is used. The existing exporter creates a NEW observation directory; the
coordinator-selected strict checkout is used read-only in a separate process.
Run --self-test without any runtime evidence to exercise fail-closed validation.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

from checker import contains
from citation_oracle import CITATION
from common import (HERE, InvalidEvidence, canonical_bytes, digest, read_json,
                    require, utc_now, validate_no_credentials, write_new)
from fact_support import reviewed_support
from observations import DirectoryObservations, model_capture, scoped

ALLOWED = frozenset('pdf json png jpg jpeg html htm'.split())
IDENTITY = ('attachment_id', 'session_id', 'attempt_id', 'generation_id', 'source_hash')
CODE_FILES = ('adapters.py', 'checker.py', 'fact_support.py', 'fact_atoms.json',
              'normalization_proof.py', 'replay.py', 'questions.json',
              'observations.py', 'citation_oracle.py', 'common.py')
ROUND = dict(raw='ac-qa35-raw-r3', observations='observations-r3',
             observer='observations-raw-r3', runtime='ac-runtime-r3.json',
             output='observations-r3-semantic-s2')


def git(*args, cwd):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


def inventory(root):
    """Only explicit R3 directories; never enumerate the temp root or old rounds."""
    paths = [root / ROUND['runtime'], root / 'export_observations.py']
    for name in ('raw', 'observations', 'observer'):
        directory = root / ROUND[name]
        require(directory.is_dir(), 'R3 input directory missing: ' + str(directory))
        paths.extend(p for p in directory.rglob('*')
                     if p.is_file() and '__pycache__' not in p.parts)
    require(all(p.is_file() and not p.is_symlink() for p in paths), 'input file missing or symlink')
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in sorted(set(paths))}


def validate_decision(raw, spec, decision):
    """Check supplied review anchors; tokens cannot select a verdict."""
    require(spec['extension'] in ALLOWED, 'case outside seven-format R3 scope')
    require(decision.get('case_id') == spec['id'], 'review case identity mismatch')
    require(decision.get('verdict') in ('pass', 'fail', 'blocked') and decision.get('notes'),
            'explicit verdict and substantive review notes required')
    run = raw.get('run')
    supports = decision.get('fact_support')
    require(isinstance(supports, list), 'fact_support must be explicitly supplied')
    if not isinstance(run, dict):
        require(decision.get('run_id') is None and decision['verdict'] == 'blocked'
                and not supports, 'no actual run can only be blocked without fact support')
        return None
    require(run['id'] == decision.get('run_id'), 'reviewed run identity changed')
    answer = run['content']
    require(digest(answer.encode('utf-8')) == decision.get('answer_sha256'), 'reviewed answer bytes changed')
    refs = run['source_references']
    require(refs == raw['context']['included'] and raw['context'] == run['turn_context'],
            'review refs differ from frozen adopted context')
    cited = {int(n) for n in CITATION.findall(answer)}
    facts = spec['answer_required_text']
    require(len({f['source_phrase'] for f in supports}) == len(supports), 'duplicate reviewed fact')
    require({f['source_phrase'] for f in supports} <= set(facts), 'review cannot change author facts')
    units = raw['source']['units']
    tolerant = spec['source_expectation'].get('numeric_punctuation_insensitive', False)
    for fact in supports:
        quote, number = fact.get('answer_quote'), fact.get('ref_no')
        require(isinstance(quote, str) and quote and quote in answer, 'answer quote is not exact contiguous text')
        require(type(number) is int and number in cited and ('[' + str(number) + ']') in quote,
                'support requires an actual answer-local literal marker and a globally recognized cited reference')
        matches = [r for r in refs if r['ref_no'] == number]
        require(len(matches) == 1 and contains(matches[0]['actual_text'], fact['source_phrase'], tolerant),
                'adopted citation does not support the author fact')
        index = fact.get('source_unit_index')
        require(type(index) is int and 0 <= index < len(units), 'review source unit anchor invalid')
        unit = units[index]
        source_quote = fact.get('source_quote')
        require(isinstance(source_quote, str) and source_quote and source_quote in unit['text']
                and contains(source_quote, fact['source_phrase'], tolerant), 'source quote absent from actual unit')
        require(fact.get('source_locator') == unit['locator'], 'review locator differs from actual source unit')
        require(fact.get('notes'), 'each fact requires a manual relationship/unit/citation explanation')
    if decision['verdict'] == 'pass':
        require(run['run_state'] == 'succeeded', 'original unsuccessful run cannot receive pass')
        require({f['source_phrase'] for f in supports} == set(facts), 'pass requires every fixed fact')
        checks = decision.get('manual_checks')
        require(isinstance(checks, dict) and checks and all(
            isinstance(v, dict) and v.get('verdict') == 'pass' and v.get('notes') for v in checks.values()),
            'pass requires explicit explanatory manual checks')
        require({'question_fulfilment', 'source_relationships', 'coverage_limits', 'actual_model_boundary'} <= set(checks),
                'manual checks incomplete')
        for fact in supports:
            locator = fact['source_locator']
            if spec['extension'] == 'pdf':
                require('actual_page_citations' in checks, 'PDF actual page review missing')
                page = locator.get('page')
                page_quote = fact.get('page_answer_quote')
                require(type(page) is int and isinstance(page_quote, str) and page_quote in fact['answer_quote']
                        and re.search(r'(?:第\s*' + str(page) + r'\s*页|(?:page|p\.)\s*' + str(page) + r'\b)', page_quote, re.I),
                        'PDF pass needs actual source page written in answer, not only ref_no')
            elif spec['extension'] == 'json':
                require('json_field_paths' in checks, 'JSON field/path review missing')
                expected = {'MAT-001': '$.items[0].id', '2514': '$.total_amount'}[fact['source_phrase']]
                require(locator.get('path') == expected and expected in fact['answer_quote'],
                        'JSON pass needs correct explicit actual field path in answer quote')
            elif spec['extension'] in ('png', 'jpg', 'jpeg'):
                require('recognized_text_not_caption' in checks, 'raster OCR versus caption review missing')
        review = dict(verdict='pass', reviewer='validation-only', notes=decision['notes'], fact_support=supports)
        case = dict(extension=spec['extension'], answer=answer, semantic_review=dict(
            **review, evidence_sha256=digest(canonical_bytes(review))))
        for phrase in facts:
            reviewed_support(case, phrase, refs, contains=contains, tolerant=tolerant, citation=CITATION)
    return run


def audit_boundary(raw, envelope, runtime):
    """Retain exact scope/prompt/adopted/DB/retrieval identities and receipt hashes."""
    run, context = raw['run'], raw['context']
    scope = dict(run_id=run['id'], session_id=raw['session']['id'], runtime=runtime, provenance='live_observation')
    capture, count, _ = model_capture(envelope, run_id=run['id'], session_id=raw['session']['id'], runtime=runtime, live=True)
    require(count == 1 and capture['messages'] == context['prompt_messages'], 'actual boundary differs from frozen prompt')
    require(context['coverage']['prompt_messages_sha256'] == capture['messages_sha256'], 'public frozen prompt hash mismatch')
    require(run['execution_context']['knowledge_base_ids'] == context['selected_knowledge_base_ids'] == []
            and run['execution_context']['attachment_ids'] == context['selected_attachment_ids']
            == [raw['source']['attachment_id']], 'actual scope is not this attachment with KB[]')
    retrieval = scoped(envelope['retrieval_receipt'], 'retrieval', **scope)
    database = scoped(envelope['database_receipt'], 'database', **scope)
    return dict(run_id=run['id'], session_id=raw['session']['id'], actual_main_model_calls=count,
        logical_messages_sha256=capture['messages_sha256'],
        submitted_scope_sha256=digest(canonical_bytes(raw['question'])),
        execution_context_sha256=digest(canonical_bytes(run['execution_context'])),
        frozen_context_sha256=digest(canonical_bytes(context)),
        included_sha256=digest(canonical_bytes(context['included'])),
        source_units_sha256=digest(canonical_bytes(raw['source']['units'])),
        source_identity={k: raw['source'][k] for k in IDENTITY},
        model_receipt_hashes=[b['sha256'] for b in envelope['model_receipts']],
        retrieval_receipt_sha256=envelope['retrieval_receipt']['sha256'],
        database_receipt_sha256=envelope['database_receipt']['sha256'],
        retrieval_counts={k: retrieval[k] for k in ('kb_retrieval_calls', 'embedding_calls', 'vector_search_calls')},
        database_before=database['before'], database_after=database['after'],
        source_context_receipt_hashes=[b['sha256'] for b in envelope['source_context_receipts']],
        artifact_receipt_hashes=[b['sha256'] for b in envelope['artifact_receipts']])


def execute(root, report_dir, decisions_path, strict_dir, strict_commit, completion_message_id):
    root, report_dir, strict_dir = Path(root).resolve(), Path(report_dir).resolve(), Path(strict_dir).resolve()
    require(completion_message_id, 'coordinator actual collection completion message ID required')
    require(re.fullmatch('[0-9a-f]{40}', strict_commit) is not None, 'exact strict code commit required')
    strict_root = strict_dir.parents[3]
    require(git('rev-parse', 'HEAD', cwd=strict_root) == strict_commit, 'strict checkout HEAD differs from authorized commit')
    require(not git('status', '--porcelain', '--', 'backend', cwd=strict_root), 'strict backend must be immutable and clean')
    before = inventory(root)
    runtime = read_json(root / ROUND['runtime'])
    require(re.fullmatch('[0-9a-f]{40}', runtime['integration_commit']) is not None, 'exact actual R3 runtime identity required')
    require((strict_dir / 'questions.json').read_bytes() == (HERE / 'questions.json').read_bytes(), 'fixed question manifest differs')
    decisions_file = read_json(decisions_path)
    validate_no_credentials(decisions_file)
    require(decisions_file.get('reviewer') and decisions_file.get('reviewed_on'), 'named reviewer and review date required')
    require(decisions_file.get('collection_complete_message_id') == completion_message_id, 'review completion authority mismatch')
    require(decisions_file.get('integration_commit') == runtime['integration_commit'], 'review runtime identity mismatch')
    decisions = decisions_file['decisions']
    raw_paths = sorted((root / ROUND['raw']).glob('attachment-*.raw.json'))
    require(0 < len(raw_paths) <= 7 and len(decisions) == len(raw_paths), 'R3 review budget or decision count mismatch')
    require({d['case_id'] for d in decisions} == {p.name.removesuffix('.raw.json') for p in raw_paths}, 'actual R3 case set mismatch')
    require(len({d['case_id'] for d in decisions}) == len(decisions), 'duplicate manual case decision')
    observations = DirectoryObservations(root / ROUND['observations'])
    observations.preflight(runtime)
    specs = read_json(HERE / 'questions.json')['cases']
    reviews, audit, boundaries, round_specs = {}, [], [], []
    for path in raw_paths:
        case_id = path.name.removesuffix('.raw.json')
        decision = next(d for d in decisions if d['case_id'] == case_id)
        require(digest(path.read_bytes()) == decision['raw_sha256'], 'reviewed raw file bytes changed')
        spec = next(s for s in specs if s['id'] == case_id)
        raw = read_json(path)
        run = validate_decision(raw, spec, decision)
        round_specs.append(spec)
        audit.append(dict(decision=decision, question=spec['question'], required_facts=spec['answer_required_text'],
                          answer=run['content'] if run else None, source=raw.get('source'),
                          adopted_refs=run['source_references'] if run else [], original_run_state=run.get('run_state') if run else None))
        if run is None:
            continue
        reviews[run['id']] = dict(verdict=decision['verdict'], reviewer=decisions_file['reviewer'],
            notes=decisions_file['reviewed_on'] + ' offline actual R3 independent review: ' + decision['notes'],
            fact_support=deepcopy(decision['fact_support']))
        try:
            boundary = audit_boundary(raw, observations.load(run['id']), runtime)
            boundary['boundary_status'] = 'verified'
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            require(decision['verdict'] != 'pass', 'semantic pass cannot bypass incomplete actual model boundary: ' + str(error))
            boundary = dict(run_id=run['id'], session_id=raw['session']['id'],
                boundary_status='blocked', reason=str(error), error_type=type(error).__name__)
        boundaries.append(dict(case_id=case_id, **boundary))
    output = root / ROUND['output']
    require(not output.exists(), 'semantic observation output must be NEW')
    for filename in ('reviews-r3.json', 'answer-source-audit.json', 'boundary-audit.json',
                     'retained-input-hashes.json', 'strict-replay-driver.json', 'replay-specs.json', 'summary.json'):
        require(not (report_dir / filename).exists(), 'report output already exists: ' + filename)
    module_spec = importlib.util.spec_from_file_location('r3_retained_exporter', root / 'export_observations.py')
    exporter = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(exporter)
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('offline review forbids network')), \
         patch.object(socket, 'create_connection', side_effect=AssertionError('offline review forbids network')):
        exporter.export(root / ROUND['observer'], output, runtime, reviews)
    exported = DirectoryObservations(output)
    exported.preflight(runtime)
    receipt_hashes, nonreview_comparisons = {}, []
    for original_path in (root / ROUND['observations']).glob('*.json'):
        original, new = read_json(original_path), read_json(output / original_path.name)
        if original_path.name != 'capabilities.json':
            original.pop('semantic_review_receipt', None)
            new.pop('semantic_review_receipt', None)
        require(original == new, 'existing non-review observation bytes changed: ' + original_path.name)
        nonreview_comparisons.append(dict(filename=original_path.name,
            original_envelope_file_sha256=digest(original_path.read_bytes()),
            exported_envelope_file_sha256=digest((output / original_path.name).read_bytes()),
            original_nonreview_canonical_sha256=digest(canonical_bytes(original)),
            exported_nonreview_canonical_sha256=digest(canonical_bytes(new)),
            all_original_receipt_blobs_identical=True))
    for run_id, review in reviews.items():
        envelope = exported.load(run_id)
        value = scoped(envelope['semantic_review_receipt'], 'semantic_review', run_id=run_id,
            session_id=next(b['session_id'] for b in boundaries if b['run_id'] == run_id),
            runtime=runtime, provenance='live_observation')
        require(all(value[k] == v for k, v in review.items()), 'new manual review receipt differs')
        receipt_hashes[run_id] = envelope['semantic_review_receipt']['sha256']
    replay_output = root / 'ac-qa35-replay-r3-semantic-s2'
    require(not replay_output.exists(), 'strict replay output must be NEW')
    report_dir.mkdir(parents=True, exist_ok=True)
    write_new(report_dir / 'reviews-r3.json', reviews, preparation_only=False)
    write_new(report_dir / 'answer-source-audit.json', dict(reviewer=decisions_file['reviewer'], cases=audit), preparation_only=False)
    write_new(report_dir / 'boundary-audit.json', dict(cases=boundaries), preparation_only=False)
    specs_path = report_dir / 'replay-specs.json'
    write_new(specs_path, round_specs, preparation_only=False)
    # Separate interpreter guarantees final strict imports come only from the authorized checkout.
    driver = (
        'import json,socket,sys; from pathlib import Path; from unittest.mock import patch; '
        'from common import read_json; from replay import replay; '
        'socket.socket.connect=lambda *a,**k: (_ for _ in ()).throw(AssertionError("offline replay forbids network")); '
        'socket.create_connection=socket.socket.connect; '
        'result=replay(source=Path(sys.argv[1]),output=Path(sys.argv[2]),runtime=read_json(sys.argv[3]),'
        'observations=Path(sys.argv[4]),live=True,specs=read_json(sys.argv[5])); '
        'print(json.dumps({k:result[k] for k in ("checker_passed","live_passed","acceptance_passed","final_ac_passed","executed_http")},sort_keys=True))'
    )
    env = dict(os.environ, PYTHONPATH=str(strict_root / 'backend') + os.pathsep + str(strict_dir), PYTHONDONTWRITEBYTECODE='1')
    command = [sys.executable, '-c', driver, str(root / ROUND['raw']), str(replay_output),
               str(root / ROUND['runtime']), str(output), str(specs_path)]
    completed = subprocess.run(command, cwd=strict_root, env=env, text=True, capture_output=True, check=False)
    write_new(report_dir / 'strict-replay-driver.json', dict(code=driver, strict_code_commit=strict_commit,
        strict_code_directory=str(strict_dir), returncode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr,
        PYTHONPATH=env['PYTHONPATH'], interpreter=sys.executable), preparation_only=False)
    require(completed.returncode == 0, 'strict replay driver failed; inspect retained driver receipt')
    replay_summary = read_json(replay_output / 'replay-summary.json')
    after = inventory(root)
    require(before == after, 'immutable R3 original input bytes changed')
    require(git('rev-parse', 'HEAD', cwd=strict_root) == strict_commit
            and not git('status', '--porcelain', '--', 'backend', cwd=strict_root), 'strict checkout changed during review')
    write_new(report_dir / 'retained-input-hashes.json', dict(all_original_inputs_unchanged=True, files=before), preparation_only=False)
    result = dict(schema_version=1, generated_at=utc_now(), reviewer=decisions_file['reviewer'],
        collection_complete_message_id=completion_message_id, runtime_integration_commit=runtime['integration_commit'],
        strict_code_commit=strict_commit, strict_code_directory=str(strict_dir),
        strict_code_sha256={name: digest((strict_dir / name).read_bytes()) for name in CODE_FILES},
        helper_sha256=digest(Path(__file__).read_bytes()), exporter_sha256=before['export_observations.py'],
        decisions_sha256=digest(Path(decisions_path).read_bytes()), executed_http=False, executed_model=False,
        original_inputs_unchanged=True, scope_cases=len(raw_paths),
        semantic_counts=dict(Counter(d['verdict'] for d in decisions)), receipt_hashes=receipt_hashes,
        nonreview_export_comparisons=nonreview_comparisons,
        observations_directory=str(output), replay_directory=str(replay_output),
        replay_summary_sha256=digest((replay_output / 'replay-summary.json').read_bytes()),
        strict_results={key: replay_summary[key] for key in ('checker_passed', 'live_passed', 'acceptance_passed', 'final_ac_passed', 'outcomes')})
    write_new(report_dir / 'summary.json', result, preparation_only=False)
    return result


class DecisionTests(unittest.TestCase):
    def fixture(self):
        quote = '设备编号是 EQ-003 [1]。'
        unit = dict(text='设备编号 EQ-003', locator=dict(kind='image', resource='ocr.png'))
        ref = dict(ref_no=1, actual_text=unit['text'])
        context = dict(included=[ref])
        raw = dict(source=dict(units=[unit]), context=context, run=dict(
            id='actual-run', content=quote, run_state='succeeded', source_references=[ref], turn_context=context))
        spec = dict(id='attachment-png', extension='png', answer_required_text=['EQ-003'], source_expectation={})
        checks = {k: dict(verdict='pass', notes='Explicit simulated check, not an actual R3 review') for k in
            ('question_fulfilment', 'source_relationships', 'coverage_limits', 'actual_model_boundary', 'recognized_text_not_caption')}
        decision = dict(case_id=spec['id'], run_id='actual-run', answer_sha256=digest(quote.encode()), verdict='pass',
            notes='Synthetic helper self-test only', manual_checks=checks, fact_support=[dict(
                source_phrase='EQ-003', answer_quote=quote, ref_no=1, source_unit_index=0,
                source_quote=unit['text'], source_locator=unit['locator'], notes='设备编号字段与实际引用一致')])
        return raw, spec, decision

    def test_explicit_supported_decision(self):
        raw, spec, decision = self.fixture()
        self.assertEqual(validate_decision(raw, spec, decision)['id'], 'actual-run')

    def test_forged_contiguous_quote_rejected(self):
        raw, spec, decision = self.fixture()
        decision['fact_support'][0]['answer_quote'] += 'invented'
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_token_only_citation_rejected(self):
        raw, spec, decision = self.fixture()
        decision['fact_support'][0]['answer_quote'] = 'EQ-003'
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_wrong_unit_locator_rejected(self):
        raw, spec, decision = self.fixture()
        decision['fact_support'][0]['source_locator'] = dict(kind='page', page=9)
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_missing_fact_cannot_pass(self):
        raw, spec, decision = self.fixture()
        spec['answer_required_text'].append('GW-01')
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_missing_run_blocked_only(self):
        raw, spec, decision = self.fixture()
        raw['run'] = None
        decision.update(run_id=None, verdict='blocked', fact_support=[])
        self.assertIsNone(validate_decision(raw, spec, decision))
        decision['verdict'] = 'pass'
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_verdict_not_inferred_from_tokens(self):
        raw, spec, decision = self.fixture()
        decision['verdict'] = 'fail'
        validate_decision(raw, spec, decision)
        self.assertEqual(decision['verdict'], 'fail')

    def test_answer_hash_drift_rejected(self):
        raw, spec, decision = self.fixture()
        raw['run']['content'] += 'changed'
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)


    def special_fixture(self, extension, phrase, locator, answer):
        raw, spec, decision = self.fixture()
        spec.update(id='attachment-' + extension, extension=extension, answer_required_text=[phrase])
        raw['source']['units'][0].update(text=phrase, locator=locator)
        raw['run']['source_references'][0]['actual_text'] = phrase
        raw['run']['content'] = answer
        decision.update(case_id=spec['id'], answer_sha256=digest(answer.encode()))
        decision['fact_support'][0].update(source_phrase=phrase, answer_quote=answer,
            source_quote=phrase, source_locator=locator)
        return raw, spec, decision

    def test_pdf_ref_number_is_not_actual_page(self):
        raw, spec, decision = self.special_fixture('pdf', 'A001', dict(kind='page', page=4), '编号为 A001，引用 [1]。')
        decision['manual_checks']['actual_page_citations'] = dict(verdict='pass', notes='Simulated review')
        decision['fact_support'][0]['page_answer_quote'] = '[1]'
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_pdf_actual_page_in_answer(self):
        raw, spec, decision = self.special_fixture('pdf', 'A001', dict(kind='page', page=4), '编号为 A001（第4页）[1]。')
        decision['manual_checks']['actual_page_citations'] = dict(verdict='pass', notes='Simulated source page 4')
        decision['fact_support'][0]['page_answer_quote'] = '第4页'
        validate_decision(raw, spec, decision)

    def test_json_wrong_field_cannot_pass(self):
        raw, spec, decision = self.special_fixture('json', 'MAT-001', dict(kind='json_path', path='$.items[0].id'),
            '第一项物料编号为 MAT-001，字段 $.metadata.id [1]。')
        decision['manual_checks']['json_field_paths'] = dict(verdict='pass', notes='Simulated review')
        with self.assertRaises(InvalidEvidence): validate_decision(raw, spec, decision)

    def test_json_actual_field_in_answer(self):
        raw, spec, decision = self.special_fixture('json', 'MAT-001', dict(kind='json_path', path='$.items[0].id'),
            '第一项物料编号为 MAT-001，字段 $.items[0].id [1]。')
        decision['manual_checks']['json_field_paths'] = dict(verdict='pass', notes='Simulated exact field review')
        validate_decision(raw, spec, decision)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--evidence-root', type=Path)
    parser.add_argument('--report-dir', type=Path)
    parser.add_argument('--decisions', type=Path)
    parser.add_argument('--strict-code-dir', type=Path)
    parser.add_argument('--strict-code-commit')
    parser.add_argument('--collection-complete-message-id')
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(DecisionTests)
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    require(all((args.evidence_root, args.report_dir, args.decisions, args.strict_code_dir,
                 args.strict_code_commit, args.collection_complete_message_id)), 'all R3 execution arguments required')
    result = execute(args.evidence_root, args.report_dir, args.decisions, args.strict_code_dir,
                     args.strict_code_commit, args.collection_complete_message_id)
    print(json.dumps({k: result[k] for k in ('scope_cases', 'semantic_counts', 'strict_results')}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
