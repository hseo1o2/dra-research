"""Paired, task-cluster analysis of all four notes/profile cells. No APIs."""
from __future__ import annotations
import hashlib
import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'runs/ablation/kaia_notes_removal_v1'
CONDITIONS = ('nobrief', 'taskonly', 'profile_no_notes', 'task_no_notes')


def paired_analysis(rows, reps=10000):
    if not rows or len({r['run_id'] for r in rows}) != len(rows):
        raise ValueError('empty or duplicate cohort')
    if any(type(r.get(c)) is not bool for r in rows for c in CONDITIONS):
        raise ValueError('incomplete or nonboolean paired data')
    groups = defaultdict(list)
    for r in rows:
        groups[r['taskid']].append(r)
    if len(groups) < 2:
        raise ValueError('at least two independent task groups required')
    def values(rs):
        a = {c: sum(r[c] for r in rs) / len(rs) for c in CONDITIONS}
        return {**a, 'profile_no_notes_minus_nobrief': a['profile_no_notes'] - a['nobrief'],
                'taskonly_minus_task_no_notes': a['taskonly'] - a['task_no_notes']}
    observed = values(rows)
    boot = defaultdict(list)
    rng = random.Random(20261116)
    tasks = sorted(groups)
    for _ in range(reps):
        sampled = [r for t in (rng.choice(tasks) for _ in tasks) for r in groups[t]]
        for k, v in values(sampled).items():
            boot[k].append(v)
    def ci(k, level):
        vals = sorted(boot[k]);alpha = (1-level)/2
        return [vals[int(alpha*reps)], vals[min(reps-1, math.ceil((1-alpha)*reps)-1)]]
    return {'n': len(rows), 'n_task_groups': len(groups), 'bootstrap_reps': reps,
            'bootstrap_seed': 20261116, 'bootstrap_unit': 'task group; all personas resampled together',
            'conditions': {c: {'correct': sum(r[c] for r in rows), 'accuracy': observed[c],
                               'ci95': ci(c,.95)} for c in CONDITIONS},
            'contrasts': {k: {'value': observed[k], 'ci95': ci(k,.95), 'ci975': ci(k,.975)}
                          for k in ('profile_no_notes_minus_nobrief','taskonly_minus_task_no_notes')},
            'interpretation': 'Supplementary two-contrast family; 97.5% intervals apply Bonferroni to two comparisons. Neither attribution nor notes removal measures report quality.'}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def validate_served_models(job, writer, match, matcher_snapshot):
    if (writer['requested_model'] != job['writer']
            or writer['response_model'] != job['writer'].split(':',1)[-1]
            or match['model'] != matcher_snapshot or match['response_model'] != matcher_snapshot):
        raise ValueError('served model differs from frozen requested model')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--prefix5000',action='store_true')
    args = ap.parse_args(argv)
    # Import only formatting routines; no client is instantiated or API invoked.
    from scripts.llm_matcher import (SYSTEM_PROMPT, _build_user_prompt, _head_tail_truncate,
                                    format_persona, load_personas)
    personas = load_personas()
    packet = json.loads((ROOT/'runs/ablation/kaia_notes_removal_v1/notes_removal_requests_v2.json').read_text())
    expected = {j['source_run_id'] for j in packet['jobs']}
    values, qc, evidence = {}, defaultdict(list), []
    for job in packet['jobs']:
        rid, c = job['source_run_id'], job['condition']
        writer_path = OUT/c/rid/'writer.json'
        match_path = OUT/c/rid/('match_prefix5000.json' if args.prefix5000 else 'match.json')
        writer, match = json.loads(writer_path.read_text()), json.loads(match_path.read_text())
        validate_served_models(job,writer,match,packet['matcher_snapshot'])
        for record in (writer,match):
            if any(record.get(k)!=job[k] for k in ('source_run_id','condition','prompt_sha256')):
                raise ValueError('input binding mismatch')
        if match['report_sha256'] != digest(writer['report']) or not writer['report'].strip():
            raise ValueError('empty/unbound report')
        if match['shuffled_order'] != job['matcher_shuffled_order'] or match['model'] != packet['matcher_snapshot']:
            raise ValueError('matcher/order mismatch')
        excerpt = writer['report'][:5000] if args.prefix5000 else _head_tail_truncate(writer['report'],8000)
        prompt = _build_user_prompt('write',excerpt,[(label,format_persona(personas[uid]))
                                                  for label,uid in zip('ABC',job['matcher_shuffled_order'])])
        if match['matcher_input_sha256'] != digest(SYSTEM_PROMPT+prompt) or match['view_chars'] != len(excerpt):
            raise ValueError('matcher prompt/view hash mismatch')
        uid = rid.split('_')[-2]
        predicted = dict(zip('ABC',match['shuffled_order']))[match['predicted_label']]
        if match['gt_userid'] != uid or match['predicted_userid'] != predicted or match['correct'] != (predicted == uid):
            raise ValueError('incorrect label mapping')
        values.setdefault(rid,{'run_id':rid,'taskid':job['taskid']})[c] = match['correct']
        qc[c].append({'run_id':rid,'chars':len(writer['report']),'finish':writer['finish_reason'],
                      'response_model':writer['response_model'],**writer['classification']})
        for path in (writer_path,match_path):
            evidence.append({'path':str(path.relative_to(ROOT)),'sha256':digest(path.read_text())})
        old = job['paired_reference_condition']
        reference_root = ROOT/'runs/ablation/s1_ladder_v1'
        reference_name = rid.replace('pilot_',f'ablation_{old}_',1)
        full_path = reference_root/'matches/solar-pro4-260806/hardneg'/old/(reference_name+'_match.json')
        if digest(full_path.read_text()) != job['reference_match_sha256']:
            raise ValueError('reference match drift')
        path = reference_root/'matches/solar-pro4-260806'/('hardneg_prefix5000' if args.prefix5000 else 'hardneg')/old/(reference_name+'_match.json')
        records = json.loads(path.read_text())
        if len(records) != 1:
            raise ValueError('reference match multiplicity')
        reference = records[0]
        if reference['shuffled_order'] != job['matcher_shuffled_order'] or reference['gt_userid'] != uid or reference['model'] != packet['matcher_snapshot']:
            raise ValueError('reference model/label/order mismatch')
        original_report = json.loads((reference_root/old/(reference_name+'_artifacts.json')).read_text())['final_report']
        original_view = original_report[:5000] if args.prefix5000 else _head_tail_truncate(original_report,8000)
        original_prompt = _build_user_prompt('write',original_view,[(label,format_persona(personas[userid])) for label,userid in zip('ABC',job['matcher_shuffled_order'])])
        if reference['prompt_chars'] != len(SYSTEM_PROMPT)+len(original_prompt):
            raise ValueError('reference matcher view/prompt length mismatch')
        evidence.append({'path':str(path.relative_to(ROOT)),'sha256':digest(path.read_text())})
        values[rid][old] = records[0]['correct']
    if set(values) != expected or len(values) != 60 or len({r['taskid'] for r in values.values()}) != 20:
        raise ValueError('not the full frozen 60-report, 20-task paired cohort')
    result = paired_analysis(list(values.values()))
    result['matcher_view'] = 'prefix5000' if args.prefix5000 else 'default8000'
    result['execution_accounting_scope'] = 'cumulative complete execution ledger, including default and prefix matcher calls; not view-specific cost'
    events = [json.loads(l) for l in (OUT/'api_events.jsonl').read_text().splitlines()]
    result['api_attempts'] = dict(Counter(e['kind'] for e in events if e['event']=='attempt'))
    result['api_successes'] = dict(Counter(e['kind'] for e in events if e['event']=='success'))
    result['api_errors'] = [e for e in events if e['event']=='error']
    result['estimated_usd'] = sum(e.get('estimated_usd',0) for e in events)
    result['token_usage'] = {kind:{k:sum(e['usage'][k] for e in events if e['event']=='success' and e['kind']==kind)
                                      for k in ('input_tokens','output_tokens')} for kind in ('writer','matcher')}
    result['qc'] = {c:{'finish_reasons':dict(Counter(r['finish'] for r in records)),
                       'empty':sum(r['empty'] for r in records),'short':sum(r['short'] for r in records),
                       'output_cap':sum(r['output_cap'] for r in records),
                       'response_models':dict(Counter(r['response_model'] for r in records)), 'rows':records}
                    for c,records in qc.items()}
    result['evidence'] = evidence
    result['external_api_calls_in_analysis'] = 0
    result['paired_rows'] = list(values.values())
    with (OUT/('analysis_prefix5000.json' if args.prefix5000 else 'analysis.json')).open('x') as f:
        json.dump(result,f,indent=2)
    print(json.dumps({k:result[k] for k in ('n','conditions','contrasts','api_attempts','estimated_usd','token_usage')},indent=2))


if __name__=='__main__':
    main()
