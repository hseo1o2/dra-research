"""Offline KAIA follow-up: cluster sensitivity and audited notes-removal requests.

No provider SDK, credentials, or network calls. This prepares requests only.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'runs/ablation/kaia_notes_removal_v1'
STAGES = ('plan', 'search', 'compress', 'write')


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sensitivity(rows: list[dict]) -> dict:
    if not rows:
        raise ValueError('empty cohort')
    if len({r['run_id'] for r in rows}) != len(rows):
        raise ValueError('duplicate run ID')
    if any(type(r[s]) is not bool for r in rows for s in STAGES):
        raise ValueError('correctness must be boolean')

    def stats(rs):
        acc = {s: sum(r[s] for r in rs) / len(rs) for s in STAGES}
        return {'n_reports': len(rs), 'n_task_groups': len({r['taskid'] for r in rs}),
                'acc': acc, 'plan_to_search': acc['search'] - acc['plan'],
                'compress_to_write': acc['write'] - acc['compress']}

    tasks = sorted({r['taskid'] for r in rows})
    if len(tasks) < 2:
        raise ValueError('at least two task groups required')
    loo = [{'excluded_taskid': t, **stats([r for r in rows if r['taskid'] != t])} for t in tasks]
    ranges = {k: [min(r[k] for r in loo), max(r[k] for r in loo)]
              for k in ('plan_to_search', 'compress_to_write')}
    return {'overall': stats(rows), 'leave_one_task_out': loo, 'ranges': ranges,
            'interpretation': 'descriptive sensitivity ranges, not confidence intervals or new independent samples'}


def build_slots(task: dict, userid: str, condition: str) -> dict:
    if condition not in ('profile_no_notes', 'task_no_notes'):
        raise ValueError('unknown condition')
    query = next(e['query'] for e in task['experiments'] if e['gt_userid'] == userid)
    if not query.startswith('User Task:\n' + task['task'].strip()[:40]):
        raise ValueError('task/query mismatch')
    if 'User Persona:' not in query:
        raise ValueError('profile query lacks persona block')
    if condition == 'task_no_notes':
        query = f"User Task:\n{task['task']}\n"
    return {'research_brief': '(No research brief is provided.)',
            'messages': 'Human: ' + query, 'findings': '', 'date': 'Sat Oct 31, 2026'}


def load_primary(manifest: dict) -> tuple[list[dict], list[dict]]:
    expected = {f"pilot_task{t['taskid']}_{e['gt_userid']}_seed{s}": t
                for t in manifest['pdr_bench']['confirmatory']
                for e in t['experiments'] for s in (0, 1)}
    rows, sources = [], []
    for rid, task in sorted(expected.items()):
        path = ROOT / 'runs/confirmatory/matches_hardneg_v1' / f'{rid}_match.json'
        raw = path.read_text()
        records = json.loads(raw)
        if len(records) != 4 or {r['stage'] for r in records} != set(STAGES):
            raise ValueError(f'incomplete/duplicate stages: {rid}')
        if any(r['run_id'] != rid for r in records):
            raise ValueError(f'wrong run ID: {rid}')
        rows.append({'run_id': rid, 'taskid': task['taskid'], 'domain': task['domain'],
                     **{r['stage']: r['correct'] for r in records}})
        sources.append({'path': str(path.relative_to(ROOT)), 'sha256': sha(raw)})
    if len(rows) != 120 or len({r['taskid'] for r in rows}) != 20:
        raise ValueError('expected frozen 120-report, 20-task cohort')
    return rows, sources


def native_template() -> str:
    path = ROOT / 'open_deep_research/src/open_deep_research/prompts.py'
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'final_report_generation_prompt' for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError('native Writer template missing')


def prepare_requests(manifest: dict, rows: list[dict]) -> dict:
    tasks = {t['taskid']: t for t in manifest['pdr_bench']['confirmatory']}
    template = native_template()
    jobs, audits = [], []
    ladder = ROOT / 'runs/ablation/s1_ladder_v1'
    for row in rows:
        rid = row['run_id']
        if not rid.endswith('_seed0'):
            continue
        uid = re.search(r'_(User\d+)_seed0$', rid).group(1)
        task = tasks[row['taskid']]
        artifact_path = ROOT / 'runs/confirmatory' / f'{rid}_artifacts.json'
        artifact = json.loads(artifact_path.read_text())
        findings = '\n'.join(b.get('compressed_research') or '' for b in artifact.get('compressed_research') or []).strip()
        if not findings:
            raise ValueError(f'empty original notes: {rid}')
        experiment = next(e for e in task['experiments'] if e['gt_userid'] == uid)
        for old, new in [('nobrief', 'profile_no_notes'), ('taskonly', 'task_no_notes')]:
            summary_path = ladder / old / (rid.replace('pilot_', f'ablation_{old}_', 1) + '_summary.json')
            summary = json.loads(summary_path.read_text())
            slots = build_slots(task, uid, new)
            with_notes = dict(slots, findings=findings)
            expected_hashes = {'brief_sha256': sha(with_notes['research_brief']),
                               'messages_sha256': sha(with_notes['messages']), 'findings_sha256': sha(findings)}
            for k, value in expected_hashes.items():
                if summary['slots'][k] != value:
                    raise ValueError(f'reference slot mismatch: {rid}/{old}/{k}')
            if sha(template.format(**with_notes)) != summary['prompt_sha256']:
                raise ValueError(f'reference template/prompt mismatch: {rid}/{old}')
            if summary['source_run_id'] != rid or summary['fixed_date'] != slots['date']:
                raise ValueError('reference identity/date mismatch')
            match_path = ladder / 'matches/solar-pro4-260806/hardneg' / old / (rid.replace('pilot_', f'ablation_{old}_', 1) + '_match.json')
            matches = json.loads(match_path.read_text())
            if len(matches) != 1 or matches[0]['stage'] != 'write':
                raise ValueError('expected exactly one Writing match')
            match = matches[0]
            candidates = experiment['attribution_candidate_set_n3']
            if (match['model'] != 'solar-pro4-260806' or match['gt_userid'] != uid
                    or set(match['candidate_userids']) != set(candidates)
                    or len(match['shuffled_order']) != 3 or set(match['shuffled_order']) != set(candidates)):
                raise ValueError('reference matcher/candidate mismatch')
            prompt = template.format(**slots)
            audits.append({'source_run_id': rid, 'reference_condition': old,
                           'reference_summary_sha256': sha(summary_path.read_text()),
                           'reference_prompt_reconstructed': True})
            jobs.append({'source_run_id': rid, 'taskid': row['taskid'], 'condition': new,
                         'paired_reference_condition': old, 'writer': summary['generation']['model'],
                         'max_tokens': summary['max_tokens'], 'temperature': 0,
                         'prompt': prompt, 'prompt_sha256': sha(prompt), 'prompt_chars': len(prompt),
                         'slots_sha256': {k: sha(v) for k, v in slots.items()}, 'findings_chars': 0,
                         'candidate_userids': candidates,
                         'matcher_shuffled_order': match['shuffled_order'],
                         'matcher_artifact_view': match['artifact_view'],
                         'reference_match_sha256': sha(match_path.read_text()),
                         'source_artifact_sha256': sha(artifact_path.read_text())})
    if len(jobs) != 120 or len({j['writer'] for j in jobs}) != 1:
        raise ValueError('request count/model mismatch')
    return {'status': 'prepared_not_executed', 'external_api_calls': 0,
            'execution_authorized': False, 'jobs_count': len(jobs), 'new_search_calls': 0,
            'planned_writer_calls': 120, 'planned_primary_matcher_calls': 120,
            'matcher_snapshot': 'solar-pro4-260806',
            'note': 'Provider availability and current prices unverified. No generation or matching code is executed here. Notes-removal also removes research evidence; it does not measure report quality.',
            'reference_audits': audits, 'jobs': jobs}


def main():
    if OUT.exists():
        raise FileExistsError(f'preserve existing outputs: {OUT}')
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    rows, sources = load_primary(manifest)
    result = sensitivity(rows)
    requests = prepare_requests(manifest, rows)
    # All input validation succeeds before writing outputs.
    result.update(external_api_calls=0, sources=sources, schema='kaia-task-sensitivity-v1')
    OUT.mkdir(parents=True)
    (OUT / 'task_sensitivity.json').write_text(json.dumps(result, indent=2))
    (OUT / 'notes_removal_requests.json').write_text(json.dumps(requests, ensure_ascii=False, indent=2))
    print(json.dumps({'output': str(OUT), 'n_reports': len(rows), 'ranges': result['ranges'],
                      'reference_prompt_audits': len(requests['reference_audits']),
                      'requests_prepared': requests['jobs_count'], 'external_api_calls': 0}, indent=2))


if __name__ == '__main__':
    main()
