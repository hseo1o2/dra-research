import pytest
from scripts.analyze_notes_removal import paired_analysis, validate_served_models


def test_paired_contrasts_and_bootstrap_resample_groups():
    rows = [dict(taskid=t, run_id=str(t), nobrief=True, taskonly=True,
                 profile_no_notes=False, task_no_notes=False) for t in (1, 2, 3)]
    out = paired_analysis(rows, reps=200)
    assert out['contrasts']['profile_no_notes_minus_nobrief']['value'] == -1
    assert out['contrasts']['profile_no_notes_minus_nobrief']['ci975'] == [-1, -1]
    assert out['contrasts']['taskonly_minus_task_no_notes']['value'] == 1
    assert out['conditions']['taskonly']['accuracy'] == 1


def test_reject_duplicate_or_incomplete_paired_cohorts():
    row = dict(taskid=1,run_id='a',nobrief=True,taskonly=True,profile_no_notes=False,task_no_notes=False)
    with pytest.raises(ValueError):
        paired_analysis([row, row])
    with pytest.raises(ValueError):
        paired_analysis([dict(row, taskonly=None), dict(row, run_id='b',taskid=2)])


def test_actual_served_model_mismatch_is_rejected():
    job = {'writer':'google_genai:gemini-3.6-flash'}
    writer = {'requested_model':job['writer'],'response_model':'gemini-3.6-flash'}
    match = {'model':'solar-pro4-260806','response_model':'solar-pro4-260806'}
    validate_served_models(job,writer,match,'solar-pro4-260806')
    with pytest.raises(ValueError,match='served'):
        validate_served_models(job,writer,dict(match,response_model='other'),'solar-pro4-260806')
    with pytest.raises(ValueError,match='served'):
        validate_served_models(job,dict(writer,response_model='other'),match,'solar-pro4-260806')
