import pytest
import json

from scripts.kaia_nohuman_followup import ROOT, sensitivity, build_slots, load_primary, prepare_requests


def test_leave_one_group_uses_whole_clusters_and_paired_changes():
    rows = [
        {'taskid': 1, 'run_id': 'a', 'plan': True, 'search': False, 'compress': False, 'write': True},
        {'taskid': 1, 'run_id': 'b', 'plan': True, 'search': False, 'compress': False, 'write': True},
        {'taskid': 2, 'run_id': 'c', 'plan': True, 'search': True, 'compress': True, 'write': True},
    ]
    out = sensitivity(rows)
    assert out['overall']['plan_to_search'] == pytest.approx(-2 / 3)
    assert out['leave_one_task_out'][0]['excluded_taskid'] == 1
    assert out['leave_one_task_out'][0]['n_reports'] == 1
    assert out['leave_one_task_out'][0]['plan_to_search'] == 0
    assert out['leave_one_task_out'][1]['plan_to_search'] == -1
    assert out['leave_one_task_out'][1]['compress_to_write'] == 1


def test_duplicate_and_nonboolean_rows_are_rejected():
    row = {'taskid': 1, 'run_id': 'a', 'plan': True, 'search': False, 'compress': False, 'write': True}
    with pytest.raises(ValueError, match='duplicate'):
        sensitivity([row, row])
    with pytest.raises(ValueError, match='boolean'):
        sensitivity([dict(row, plan='false')])


def test_notes_removal_changes_only_findings_and_intended_profile_slot():
    task = {'task': 'Choose a programme.', 'experiments': [
        {'gt_userid': 'User1', 'query': 'User Task:\nChoose a programme.\nUser Persona:\nPROFILE_SENTINEL'}]}
    profile = build_slots(task, 'User1', 'profile_no_notes')
    baseline = build_slots(task, 'User1', 'task_no_notes')
    assert profile['findings'] == baseline['findings'] == ''
    assert profile['research_brief'] == baseline['research_brief'] == '(No research brief is provided.)'
    assert profile['date'] == baseline['date'] == 'Sat Oct 31, 2026'
    assert profile['messages'].startswith('Human: User Task:\nChoose a programme.')
    assert 'PROFILE_SENTINEL' in profile['messages']
    assert 'PROFILE_SENTINEL' not in baseline['messages']
    with pytest.raises(ValueError):
        build_slots(task, 'User1', 'unknown')


def test_frozen_requests_reconstruct_all_reference_prompts_without_api(monkeypatch):
    import socket
    def blocked(*args, **kwargs):
        raise AssertionError('network forbidden in offline preparation')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    rows, sources = load_primary(manifest)
    out = prepare_requests(manifest, rows)
    assert len(rows) == len(sources) == 120
    assert out['execution_authorized'] is False
    assert out['external_api_calls'] == 0
    assert len(out['reference_audits']) == len(out['jobs']) == 120
    assert all(j['findings_chars'] == 0 for j in out['jobs'])
    assert {j['condition'] for j in out['jobs']} == {'profile_no_notes', 'task_no_notes'}
    for j in out['jobs']:
        assert '<Findings>\n\n</Findings>' in j['prompt']
        assert set(j['matcher_shuffled_order']) == set(j['candidate_userids'])
        # Remove-profile requests must not contain the explicit persona block.
        assert ('User Persona:' in j['prompt']) == (j['condition'] == 'profile_no_notes')


def test_template_drift_is_rejected_before_request_preparation(monkeypatch):
    import scripts.kaia_nohuman_followup as module
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    rows, _ = load_primary(manifest)
    original = module.native_template()
    monkeypatch.setattr(module, 'native_template', lambda: original + '\nchanged')
    with pytest.raises(ValueError, match='template/prompt mismatch'):
        prepare_requests(manifest, rows)
