import pytest

from scripts.run_notes_removal import validate_job, resume_record, classify_report, budget_exhausted


def test_request_tampering_is_rejected():
    import hashlib
    job = {'prompt': 'frozen', 'prompt_sha256': hashlib.sha256(b'frozen').hexdigest(),
           'findings_chars': 0, 'candidate_userids': ['User1', 'User2', 'User3'],
           'matcher_shuffled_order': ['User3', 'User1', 'User2']}
    validate_job(job)
    with pytest.raises(ValueError, match='prompt hash'):
        validate_job(dict(job, prompt='changed'))
    with pytest.raises(ValueError, match='candidate'):
        validate_job(dict(job, matcher_shuffled_order=['User1'] * 3))


def test_resume_requires_exact_input_binding():
    job = {'prompt_sha256': 'frozen', 'source_run_id': 'pilot_task1_User1_seed0', 'condition': 'profile_no_notes'}
    record = dict(job, report='result')
    assert resume_record(record, job) == record
    with pytest.raises(ValueError, match='resume'):
        resume_record(dict(record, prompt_sha256='stale'), job)


def test_short_outputs_are_not_silently_discarded_or_called_normal():
    assert classify_report('', 'SAFETY')['empty']
    assert classify_report('Cannot answer without evidence.', 'STOP')['short']
    assert classify_report('x' * 1000, 'MAX_TOKENS')['output_cap']


def test_resumed_exhausted_budget_blocks_new_calls():
    assert budget_exhausted(28, 28)
    assert budget_exhausted(29, 28)
    assert not budget_exhausted(1, 28)


def test_execute_without_explicit_environment_gate_stops_before_clients(monkeypatch):
    from scripts.run_notes_removal import main
    monkeypatch.delenv('DRA_ALLOW_EXTERNAL_API',raising=False)
    with pytest.raises(RuntimeError,match='DRA_ALLOW_EXTERNAL_API=1 required'):
        main(['--execute','--limit','1'])
