"""AC-S3: package one explicit independent R4 PDF review, never infer a verdict.

Self-tests use synthetic values only and never inspect runtime evidence. Actual
execution requires the coordinator collection-complete message and writes only
NEW review/export/replay artifacts. All network connections are denied.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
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

from common import (HERE, InvalidEvidence, canonical_bytes, digest, read_json,
                    require, utc_now, validate_no_credentials, write_new)
from observations import DirectoryObservations, scoped
from semantic_round import audit_boundary, validate_decision

ROUND = dict(raw='ac-qa35-raw-r4', observations='observations-r4',
             observer='observations-raw-r4', runtime='ac-runtime-r4.json',
             output='observations-r4-semantic-s3', replay='ac-qa35-replay-r4-semantic-s3')
AUTHORITY = 'msg_34bdc9d83972'


def git(*args, cwd):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


@contextmanager
def offline():
    def denied(*args, **kwargs):
        raise AssertionError('AC-S3 offline audit forbids network')
    with ExitStack() as stack:
        for owner, attribute in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'),
                                 (socket.socket, 'sendto'), (socket, 'create_connection'),
                                 (socket, 'getaddrinfo')):
            stack.enter_context(patch.object(owner, attribute, side_effect=denied))
        yield


def inventory(root):
    """Enumerate only completed R4 inputs and the retained exporter."""
    paths = [root / ROUND['runtime'], root / 'export_observations.py']
    for key in ('raw', 'observations', 'observer'):
        directory = root / ROUND[key]
        require(directory.is_dir() and not directory.is_symlink(), 'R4 input directory unavailable: ' + key)
        paths.extend(p for p in directory.rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    require(all(p.is_file() and not p.is_symlink() for p in paths), 'R4 input file unavailable or symlink')
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in sorted(set(paths))}


def code_hashes(directory):
    return {p.name: digest(p.read_bytes()) for p in sorted(directory.iterdir())
            if p.is_file() and p.suffix in ('.py', '.json')}


def validate_pdf(raw, spec, decision):
    require(spec['id'] == 'attachment-pdf' and spec['extension'] == 'pdf', 'exactly the PDF case is authorized')
    require(isinstance(raw.get('run'), dict), 'actual PDF run unavailable: wait for coordinator collection completion')
    run = validate_decision(raw, spec, decision)
    if decision['verdict'] == 'pass':
        checks = decision['manual_checks']
        require({'partial_omissions', 'no_invented_merge'} <= set(checks), 'explicit omission and merged-cell reviews required')
        for fact in decision['fact_support']:
            index = fact['source_unit_index']
            unit = raw['source']['units'][index]
            candidates = [r for r in raw['context']['included'] if r['ref_no'] == fact['ref_no']]
            require(len(candidates) == 1, 'review reference is not uniquely adopted')
            ref = candidates[0]
            require(fact['source_quote'] in ref['actual_text'], 'source quote absent from adopted reference')
            require(unit.get('source_id') is not None and any(
                loc.get('source_id') == unit['source_id'] and
                (loc.get('locator', loc)).get('page') == unit['locator'].get('page')
                for loc in ref.get('source_locations', [])), 'adopted reference does not anchor this source unit/page')
    return run


def execute(root, report_dir, decisions_path, strict_dir, strict_commit, completion_id):
    require(completion_id and re.fullmatch(r'msg_[0-9a-f]+', completion_id), 'actual collection completion authority required')
    require(re.fullmatch('[0-9a-f]{40}', strict_commit or ''), 'exact strict HEAD required')
    root, report_dir, strict_dir = (Path(p).resolve() for p in (root, report_dir, strict_dir))
    strict_root = strict_dir.parents[3]
    require(git('branch', '--show-current', cwd=strict_root) == 'feat/chat-upload-35', 'coordinator integration path required')
    require(git('rev-parse', 'HEAD', cwd=strict_root) == strict_commit, 'strict HEAD changed before audit')
    require(not git('status', '--porcelain', '--', 'backend', cwd=strict_root), 'strict backend must be clean')
    strict_hashes = code_hashes(strict_dir)
    before = inventory(root)
    runtime = read_json(root / ROUND['runtime'])
    require(runtime['coordinator_message_id'] == AUTHORITY, 'original runtime authority must be preserved')
    require((strict_dir / 'questions.json').read_bytes() == (HERE / 'questions.json').read_bytes(), 'fixed question manifest differs')
    paths = sorted((root / ROUND['raw']).glob('attachment-*.raw.json'))
    require([p.name for p in paths] == ['attachment-pdf.raw.json'], 'exactly ONE new actual PDF required')
    raw_path = paths[0]
    raw = read_json(raw_path)
    decisions = read_json(decisions_path)
    validate_no_credentials(decisions)
    require(decisions.get('reviewer') and decisions.get('reviewed_on'), 'named reviewer and review time required')
    require(decisions.get('collection_complete_message_id') == completion_id, 'completion authority mismatch')
    require(decisions.get('integration_commit') == runtime['integration_commit'], 'actual runtime commit mismatch')
    require(len(decisions.get('decisions', [])) == 1, 'exactly one manual decision required')
    decision = decisions['decisions'][0]
    require(digest(raw_path.read_bytes()) == decision.get('raw_sha256'), 'actual raw bytes changed')
    spec = next(s for s in read_json(HERE / 'questions.json')['cases'] if s['id'] == 'attachment-pdf')
    require(raw['question']['question'] == spec['question'], 'actual submitted question differs from fixed author question')
    run = validate_pdf(raw, spec, decision)
    original = DirectoryObservations(root / ROUND['observations'])
    original.preflight(runtime)
    envelope = original.load(run['id'])
    boundary = audit_boundary(raw, envelope, runtime)
    require(all(v == 0 for v in boundary['retrieval_counts'].values()), 'actual retrieval counters must explicitly be zero')
    require(boundary['database_before'] == boundary['database_after'], 'actual database document/hiddenKB sets changed')
    review = dict(verdict=decision['verdict'], reviewer=decisions['reviewer'],
        notes=decisions['reviewed_on'] + ' offline actual R4 independent PDF review: ' + decision['notes'],
        fact_support=deepcopy(decision['fact_support']))
    output, replay_output = root / ROUND['output'], root / ROUND['replay']
    require(not output.exists() and not replay_output.exists(), 'export and replay outputs must be NEW')
    names = ('reviews-r4.json', 'answer-source-audit.json', 'boundary-audit.json', 'replay-specs.json',
             'strict-replay-driver.json', 'retained-input-hashes.json', 'semantic-receipts.json', 'summary.json')
    require(all(not (report_dir / n).exists() for n in names), 'report artifacts must be NEW')
    module_spec = importlib.util.spec_from_file_location('s3_retained_exporter', root / 'export_observations.py')
    exporter = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(exporter)
    exporter.export(root / ROUND['observer'], output, runtime, {run['id']: review})
    exported = DirectoryObservations(output)
    exported.preflight(runtime)
    comparisons = []
    original_names = {p.name for p in (root / ROUND['observations']).glob('*.json')}
    require({p.name for p in output.glob('*.json')} == original_names, 'export run set changed')
    for name in sorted(original_names):
        old, new = read_json(root / ROUND['observations'] / name), read_json(output / name)
        if name != 'capabilities.json':
            old.pop('semantic_review_receipt', None)
            new.pop('semantic_review_receipt', None)
        require(old == new, 'non-review receipt content changed: ' + name)
        comparisons.append(dict(filename=name, nonreview_canonical_sha256=digest(canonical_bytes(old)),
            original_file_sha256=before[ROUND['observations'] + '/' + name],
            new_file_sha256=digest((output / name).read_bytes()), original_receipt_blobs_identical=True))
    new_envelope = exported.load(run['id'])
    receipt = scoped(new_envelope['semantic_review_receipt'], 'semantic_review', run_id=run['id'],
        session_id=raw['session']['id'], runtime=runtime, provenance='live_observation')
    require(all(receipt[k] == v for k, v in review.items()), 'new semantic receipt differs from manual decision')
    report_dir.mkdir(parents=True, exist_ok=True)
    write_new(report_dir / 'reviews-r4.json', {run['id']: review}, preparation_only=False)
    write_new(report_dir / 'answer-source-audit.json', dict(reviewer=decisions['reviewer'],
        decision=decision, actual_question=raw['question'], author_spec=spec, answer=run['content'],
        source=raw['source'], adopted_refs=raw['context']['included'], coverage=raw['context']['coverage']), preparation_only=False)
    write_new(report_dir / 'boundary-audit.json', boundary, preparation_only=False)
    write_new(report_dir / 'semantic-receipts.json', {run['id']: new_envelope['semantic_review_receipt']}, preparation_only=False)
    write_new(report_dir / 'replay-specs.json', [spec], preparation_only=False)
    driver = '''import hashlib,json,socket,sys
from pathlib import Path
def deny(*args,**kwargs): raise AssertionError("AC-S3 offline replay forbids network")
socket.socket.connect=deny
socket.socket.connect_ex=deny
socket.socket.sendto=deny
socket.create_connection=deny
socket.getaddrinfo=deny
from common import read_json
from replay import replay
result=replay(source=Path(sys.argv[1]),output=Path(sys.argv[2]),runtime=read_json(sys.argv[3]),observations=Path(sys.argv[4]),live=True,specs=read_json(sys.argv[5]))
base=Path.cwd().resolve()
imports={}
for module in list(sys.modules.values()):
    file=getattr(module,"__file__",None)
    if file and Path(file).is_file() and Path(file).resolve().is_relative_to(base/"backend"):
        path=Path(file).resolve()
        imports[path.relative_to(base).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
print(json.dumps(dict(result={k:result[k] for k in ("checker_passed","live_passed","acceptance_passed","final_ac_passed","executed_http")},imported_code_sha256=imports),sort_keys=True))
'''
    env = dict(os.environ, PYTHONPATH=str(strict_root / 'backend') + os.pathsep + str(strict_dir), PYTHONDONTWRITEBYTECODE='1')
    command = [sys.executable, '-B', '-c', driver, str(root / ROUND['raw']), str(replay_output),
               str(root / ROUND['runtime']), str(output), str(report_dir / 'replay-specs.json')]
    # Exact coordinator HEAD and module hashes are captured immediately before replay.
    replay_head = git('rev-parse', 'HEAD', cwd=strict_root)
    require(replay_head == strict_commit and code_hashes(strict_dir) == strict_hashes, 'strict code changed before replay')
    require(not git('status', '--porcelain', '--', 'backend', cwd=strict_root), 'strict backend changed before replay')
    completed = subprocess.run(command, cwd=strict_root, env=env, capture_output=True, text=True, check=False)
    write_new(report_dir / 'strict-replay-driver.json', dict(code=driver, strict_code_commit=replay_head,
        strict_code_directory=str(strict_dir), strict_code_sha256_before=strict_hashes,
        interpreter=sys.executable, PYTHONPATH=env['PYTHONPATH'], returncode=completed.returncode,
        stdout=completed.stdout, stderr=completed.stderr), preparation_only=False)
    require(completed.returncode == 0, 'strict replay process failed: inspect retained driver')
    replay_summary = read_json(replay_output / 'replay-summary.json')
    after = inventory(root)
    require(before == after, 'original R4 input bytes changed')
    after_code = code_hashes(strict_dir)
    after_head = git('rev-parse', 'HEAD', cwd=strict_root)
    require(after_code == strict_hashes and after_head == replay_head, 'strict checkout changed during replay')
    require(not git('status', '--porcelain', '--', 'backend', cwd=strict_root), 'strict backend changed during replay')
    write_new(report_dir / 'retained-input-hashes.json', dict(before=before, after=after,
        all_original_inputs_unchanged=True), preparation_only=False)
    result = dict(schema_version=1, generated_at=utc_now(), reviewer=decisions['reviewer'],
        collection_complete_message_id=completion_id, original_authority=AUTHORITY,
        runtime_integration_commit=runtime['integration_commit'], strict_code_commit=replay_head,
        strict_code_commit_after=after_head, strict_code_directory=str(strict_dir),
        strict_code_sha256_before=strict_hashes, strict_code_sha256_after=after_code,
        imported_replay_code_sha256=json.loads(completed.stdout)['imported_code_sha256'],
        helper_sha256=digest(Path(__file__).read_bytes()), exporter_sha256=before['export_observations.py'],
        decisions_sha256=digest(Path(decisions_path).read_bytes()), raw_sha256=decision['raw_sha256'],
        answer_sha256=decision['answer_sha256'], receipt_sha256=new_envelope['semantic_review_receipt']['sha256'],
        original_inputs_unchanged=True, input_file_count=len(before), scope_cases=1,
        semantic_verdict=decision['verdict'], executed_http=False, executed_model=False,
        executed_database=False, network_denied=True, nonreview_export_comparisons=comparisons,
        observations_directory=str(output), replay_directory=str(replay_output),
        replay_summary_sha256=digest((replay_output / 'replay-summary.json').read_bytes()),
        strict_results={k: replay_summary[k] for k in ('checker_passed', 'live_passed', 'acceptance_passed', 'final_ac_passed', 'outcomes')})
    write_new(report_dir / 'summary.json', result, preparation_only=False)
    return result


class PdfTests(unittest.TestCase):
    def fixture(self):
        text = '首项编号 A001，合计 26,296.00 元。'
        answer = '首项编号为 A001，原文第1页 [8]。'
        loc = dict(kind='page', page=1)
        unit = dict(text=text, source_id='synthetic-unit', locator=loc)
        ref = dict(ref_no=8, actual_text=text, source_locations=[dict(source_id='synthetic-unit', page=1)])
        context = dict(included=[ref])
        raw = dict(source=dict(units=[unit]), context=context, run=dict(id='synthetic-run', content=answer,
            run_state='succeeded', source_references=[ref], turn_context=context))
        spec = dict(id='attachment-pdf', extension='pdf', answer_required_text=['A001'], source_expectation={})
        checks = {k: dict(verdict='pass', notes='Synthetic self-test only') for k in (
            'question_fulfilment', 'source_relationships', 'coverage_limits', 'actual_model_boundary',
            'actual_page_citations', 'partial_omissions', 'no_invented_merge')}
        decision = dict(case_id=spec['id'], run_id='synthetic-run', answer_sha256=digest(answer.encode()),
            verdict='pass', notes='Synthetic self-test only', manual_checks=checks, fact_support=[dict(
                source_phrase='A001', answer_quote=answer, ref_no=8, source_unit_index=0,
                source_quote=text, source_locator=loc, page_answer_quote='第1页', notes='Synthetic relationship review')])
        return raw, spec, decision

    def test_exact_page_not_ref_number(self):
        validate_pdf(*self.fixture())

    def test_ref_number_cannot_replace_page(self):
        raw, spec, decision = self.fixture()
        raw['run']['content'] = decision['fact_support'][0]['answer_quote'] = '首项编号为 A001 [8]。'
        decision['answer_sha256'] = digest(raw['run']['content'].encode())
        decision['fact_support'][0]['page_answer_quote'] = '[8]'
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_page_elsewhere_cannot_support_fact(self):
        raw, spec, decision = self.fixture()
        decision['fact_support'][0]['answer_quote'] = '首项编号为 A001'
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_wrong_actual_page_rejected(self):
        raw, spec, decision = self.fixture()
        raw['source']['units'][0]['locator']['page'] = 4
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_wrong_adopted_unit_rejected(self):
        raw, spec, decision = self.fixture()
        raw['context']['included'][0]['source_locations'][0]['source_id'] = 'different-unit'
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_forged_source_quote_rejected(self):
        raw, spec, decision = self.fixture()
        decision['fact_support'][0]['source_quote'] += 'fabricated'
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_missing_fact_rejected(self):
        raw, spec, decision = self.fixture()
        spec['answer_required_text'].append('26,296')
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_no_run_is_unavailable_not_a_verdict(self):
        raw, spec, decision = self.fixture()
        raw['run'] = None
        decision.update(verdict='blocked', run_id=None, fact_support=[])
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_tokens_do_not_change_manual_verdict(self):
        raw, spec, decision = self.fixture()
        decision['verdict'] = 'blocked'
        validate_pdf(raw, spec, decision)
        self.assertEqual(decision['verdict'], 'blocked')

    def test_explicit_omission_review_required(self):
        raw, spec, decision = self.fixture()
        del decision['manual_checks']['partial_omissions']
        with self.assertRaises(InvalidEvidence): validate_pdf(raw, spec, decision)

    def test_network_denied(self):
        with offline(), self.assertRaises(AssertionError):
            socket.create_connection(('127.0.0.1', 9))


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
    with offline():
        if args.self_test:
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(PdfTests)
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        require(all((args.evidence_root, args.report_dir, args.decisions, args.strict_code_dir,
                     args.strict_code_commit, args.collection_complete_message_id)), 'all execution arguments required')
        result = execute(args.evidence_root, args.report_dir, args.decisions, args.strict_code_dir,
                         args.strict_code_commit, args.collection_complete_message_id)
    print(json.dumps({k: result[k] for k in ('semantic_verdict', 'strict_results')}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
