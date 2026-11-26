"""Authorized notes-removal execution. Dry-run unless --execute and API env gate.

Uses the exact frozen Writer requests and original matcher candidate order.
No search, no edits to the original ladder, one immutable file per response.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
REQUESTS = ROOT / 'runs/ablation/kaia_notes_removal_v1/notes_removal_requests_v2.json'
OUT = ROOT / 'runs/ablation/kaia_notes_removal_v1'


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def validate_job(job):
    if digest(job['prompt']) != job['prompt_sha256']:
        raise ValueError('prompt hash mismatch')
    if job['findings_chars'] != 0:
        raise ValueError('notes must be absent')
    if (len(job['candidate_userids']) != 3 or len(set(job['candidate_userids'])) != 3
            or len(job['matcher_shuffled_order']) != 3
            or set(job['candidate_userids']) != set(job['matcher_shuffled_order'])):
        raise ValueError('invalid candidate order')


def resume_record(record, job):
    for key in ('prompt_sha256', 'source_run_id', 'condition'):
        if record.get(key) != job[key]:
            raise ValueError('resume input mismatch: ' + key)
    return record


def classify_report(report, finish):
    return {'empty': not report.strip(), 'short': len(report.strip()) < 500,
            'output_cap': str(finish).upper() in ('MAX_TOKENS', 'LENGTH')}


def budget_exhausted(spent, cap):
    return spent >= cap


def save_exclusive(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--execute', action='store_true')
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--cost-cap', type=float, default=28)
    ap.add_argument('--matcher-prefix', type=int, choices=[5000], default=None,
                    help='Matcher-only equal-prefix control on already saved Writer responses')
    args = ap.parse_args(argv)
    packet = json.loads(REQUESTS.read_text())
    for job in packet['jobs']:
        validate_job(job)
    # Re-audit original inputs before any API initialization.
    from scripts.kaia_nohuman_followup import load_primary, prepare_requests
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    rows, _ = load_primary(manifest)
    if packet != prepare_requests(manifest, rows):
        raise ValueError('frozen request packet drift')
    jobs = packet['jobs'][:args.limit] if args.limit else packet['jobs']
    if not args.execute:
        print(json.dumps({'external_api_calls': 0, 'jobs': len(jobs), 'output': str(OUT)}))
        return 0
    if os.getenv('DRA_ALLOW_EXTERNAL_API') != '1':
        raise RuntimeError('DRA_ALLOW_EXTERNAL_API=1 required')
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    sys.path.insert(0, str(ROOT / 'open_deep_research/src'))
    from langchain.chat_models import init_chat_model
    from langchain_core.messages import HumanMessage
    from openai import OpenAI
    from scripts.llm_matcher import (SYSTEM_PROMPT, MATCH_TOOL, _build_user_prompt,
                                     _head_tail_truncate, format_persona, load_personas)
    personas = load_personas()
    lock, stop = threading.Lock(), threading.Event()
    OUT.mkdir(parents=True, exist_ok=True)
    ledger_path = OUT / 'api_events.jsonl'
    # Token-rate estimates, not billed cash; official Gemini pricing checked 2026-11-16.
    rates = {'writer': (0.75, 3.75), 'matcher': (0.30, 1.20)}
    spent = 0.0
    if ledger_path.exists():
        spent = sum(json.loads(line).get('estimated_usd', 0) for line in ledger_path.read_text().splitlines())
    if budget_exhausted(spent, args.cost_cap):
        raise RuntimeError('resumed batch has exhausted its cost threshold; no new calls made')

    def event(value):
        nonlocal spent
        value['at_utc'] = datetime.now(timezone.utc).isoformat()
        with lock:
            spent += value.get('estimated_usd', 0)
            with ledger_path.open('a') as f:
                f.write(json.dumps(value) + '\n')
            if budget_exhausted(spent, args.cost_cap):
                stop.set()

    def call_with_retry(kind, job, call):
        for attempt in range(1, 4):
            if stop.is_set():
                raise RuntimeError('batch stopped')
            event({'kind': kind, 'event': 'attempt', 'attempt': attempt,
                   'source_run_id': job['source_run_id'], 'condition': job['condition']})
            if stop.is_set():
                raise RuntimeError('batch stopped before provider call')
            try:
                result = call()
                usage = result['usage']
                price = rates[kind]
                result['estimated_usd'] = (usage['input_tokens'] * price[0] + usage['output_tokens'] * price[1]) / 1e6
                event({'kind': kind, 'event': 'success', 'attempt': attempt,
                       'source_run_id': job['source_run_id'], 'condition': job['condition'],
                       'usage': usage, 'estimated_usd': result['estimated_usd']})
                return result
            except Exception as exc:
                code = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
                event({'kind': kind, 'event': 'error', 'attempt': attempt,
                       'source_run_id': job['source_run_id'], 'condition': job['condition'],
                       'type': type(exc).__name__, 'code': str(code)})
                if code in (400, 401, 403, 404) or attempt == 3:
                    stop.set()
                    raise RuntimeError(f'{kind} failed: {type(exc).__name__}, code={code}') from None
                time.sleep(2 * attempt)

    def run(job):
        rid, cond = job['source_run_id'], job['condition']
        base = {'source_run_id': rid, 'condition': cond, 'prompt_sha256': job['prompt_sha256']}
        dest = OUT / cond / rid
        writer_path = dest / 'writer.json'
        if writer_path.exists():
            writer = resume_record(json.loads(writer_path.read_text()), job)
        else:
            if args.matcher_prefix:
                raise ValueError('prefix control requires an existing Writer response')
            def generate():
                model = init_chat_model(model=job['writer'], temperature=job['temperature'],
                                        max_tokens=job['max_tokens'], max_retries=0)
                response = model.invoke([HumanMessage(content=job['prompt'])])
                text = response.content
                if isinstance(text, list):
                    text = ''.join(b.get('text', '') for b in text if isinstance(b, dict) and b.get('type') == 'text')
                meta, usage = response.response_metadata or {}, response.usage_metadata or {}
                if not usage or not isinstance(text, str):
                    raise ValueError('missing usage or report')
                return {'report': text, 'finish_reason': meta.get('finish_reason'),
                        'requested_model': job['writer'], 'response_model': meta.get('model_name'),
                        'response_id': response.id, 'usage': usage}
            result = call_with_retry('writer', job, generate)
            writer = {**base, **result, 'classification': classify_report(result['report'], result['finish_reason'])}
            save_exclusive(writer_path, writer)
        if writer['classification']['empty']:
            stop.set()
            raise RuntimeError('empty report stored; no silent exclusion')
        match_path = dest / ('match_prefix5000.json' if args.matcher_prefix else 'match.json')
        if match_path.exists():
            record = resume_record(json.loads(match_path.read_text()), job)
            if record['report_sha256'] != digest(writer['report']):
                raise ValueError('resume report mismatch')
        else:
            order = job['matcher_shuffled_order']
            labeled = [(label, format_persona(personas[uid])) for label, uid in zip('ABC', order)]
            excerpt = writer['report'][:5000] if args.matcher_prefix else _head_tail_truncate(writer['report'], 8000)
            prompt = _build_user_prompt('write', excerpt, labeled)
            def match():
                client = OpenAI(api_key=os.environ['UPSTAGE_API_KEY'], base_url='https://api.upstage.ai/v1',
                                max_retries=0, timeout=180)
                try:
                    response = client.chat.completions.create(model=packet['matcher_snapshot'], temperature=0,
                        messages=[{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': prompt}],
                        tools=[MATCH_TOOL], tool_choice={'type': 'function', 'function': {'name': 'submit_attribution'}})
                    message = response.choices[0].message
                    value = json.loads(message.tool_calls[0].function.arguments if message.tool_calls else message.content)
                    if value['predicted_label'] not in 'ABC' or len(value['predicted_label']) != 1:
                        raise ValueError('invalid matcher label')
                    return {**value, 'response_model': response.model, 'response_id': response.id,
                            'usage': {'input_tokens': response.usage.prompt_tokens, 'output_tokens': response.usage.completion_tokens}}
                finally:
                    client.close()
            result = call_with_retry('matcher', job, match)
            uid = re.search(r'_(User\d+)_seed0$', rid).group(1)
            predicted = dict(zip('ABC', order))[result['predicted_label']]
            record = {**base, **result, 'stage': 'write', 'gt_userid': uid, 'predicted_userid': predicted,
                      'correct': predicted == uid, 'candidate_userids': job['candidate_userids'],
                      'shuffled_order': order, 'model': packet['matcher_snapshot'],
                      'report_sha256': digest(writer['report']), 'matcher_input_sha256': digest(SYSTEM_PROMPT + prompt),
                      'view_chars': len(excerpt), 'view': 'prefix5000' if args.matcher_prefix else 'default8000'}
            save_exclusive(match_path, record)
        print(f"completed {cond} {rid} finish={writer['finish_reason']}", flush=True)
        return base

    errors = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run, j): j for j in jobs}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                stop.set()
                errors.append({'source_run_id': futures[future]['source_run_id'],
                               'condition': futures[future]['condition'], 'error_type': type(exc).__name__})
                print('stopped',type(exc).__name__,flush=True)
    print(json.dumps({'jobs_requested': len(jobs), 'errors': errors, 'estimated_usd': spent,
                      'output': str(OUT)}, indent=2))
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
