import pytest
from scripts.notes_nano_replication import prepare_requests, validate_result, validate_frozen_requests


def test_all_requests_reuse_frozen_reports_and_nano_candidate_orders():
    jobs=prepare_requests()
    assert len(jobs)==240
    assert {j['view'] for j in jobs}=={'default8000','prefix5000'}
    assert len({j['source_run_id'] for j in jobs})==60
    assert all(j['model']=='gpt-5.4-nano-2026-03-17' for j in jobs)
    assert all(j['new_generation_calls']==0 for j in jobs)
    assert all(len(j['shuffled_order'])==3 for j in jobs)


def test_result_must_bind_model_input_and_candidate_label():
    job={'input_sha256':'a','model':'gpt-5.4-nano-2026-03-17','shuffled_order':['User1','User2','User3']}
    r={'input_sha256':'a','response_model':job['model'],'predicted_label':'A','predicted_userid':'User1'}
    validate_result(job,r)
    for change in [dict(response_model='other'),dict(input_sha256='b'),dict(predicted_label='D'),dict(predicted_userid='User3')]:
        with pytest.raises(ValueError):validate_result(job,dict(r,**change))


def test_reference_drift_cannot_redefine_frozen_analysis_baseline(tmp_path):
    import json
    p=tmp_path/'requests.json';jobs=[{'reference_correct':True,'reference_sha256':'frozen'}]
    p.write_text(json.dumps({'requests':jobs}))
    validate_frozen_requests(jobs,p)
    with pytest.raises(ValueError,match='frozen'):
        validate_frozen_requests([{'reference_correct':False,'reference_sha256':'edited'}],p)
