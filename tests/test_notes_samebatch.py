import pytest
from scripts.notes_samebatch import prepare_writer_jobs, paired_effect, provider_error_code


def test_randomized_full_cohort_has_only_findings_changed_within_pair():
    jobs=prepare_writer_jobs()
    assert len(jobs)==120 and len({j['source_run_id'] for j in jobs})==60
    assert len({j['taskid'] for j in jobs})==20
    pairs={}
    for j in jobs:pairs.setdefault(j['source_run_id'],{})[j['condition']]=j
    for pair in pairs.values():
        yes,no=pair['with_notes'],pair['without_notes']
        assert yes['messages_sha256']==no['messages_sha256']
        assert yes['findings_chars']>0 and no['findings_chars']==0
        yes_message=yes['prompt'].split('<Messages>\n',1)[1].split('\n</Messages>',1)[0]
        no_message=no['prompt'].split('<Messages>\n',1)[1].split('\n</Messages>',1)[0]
        assert yes_message==no_message and '\nUser Persona:\n' not in yes_message
    assert [j['condition'] for j in jobs]!=sorted(j['condition'] for j in jobs)
    assert jobs==prepare_writer_jobs()


def test_effect_is_paired_and_rejects_missing_or_duplicate_data():
    rows=[{'run_id':str(i),'taskid':i,'with_notes':True,'without_notes':False} for i in range(3)]
    x=paired_effect(rows,reps=200)
    assert x['value']==1 and x['ci9875']==[1,1]
    with pytest.raises(ValueError):paired_effect(rows+[rows[0]])
    with pytest.raises(ValueError):paired_effect([dict(r,with_notes=None) for r in rows])


def test_wrapped_prepaid_billing_error_is_terminal():
    e=RuntimeError("Error calling model (RESOURCE_EXHAUSTED): 402 RESOURCE_EXHAUSTED. Your prepayment credits are depleted.")
    assert provider_error_code(e)==402
