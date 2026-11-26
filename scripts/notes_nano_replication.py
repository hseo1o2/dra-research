"""Second-matcher notes-removal replication; report generation is impossible here.

python -m scripts.notes_nano_replication             # validate offline
DRA_ALLOW_EXTERNAL_API=1 ... --execute              # explicitly authorized calls
python -m scripts.notes_nano_replication --analyze  # offline paired analysis
"""
from __future__ import annotations
import argparse
import json
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path

from scripts.run_notes_removal import digest, resume_record, save_exclusive, validate_job

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'runs/ablation/kaia_notes_removal_v1'
OUT=BASE/'nano_replication_v1'
MODEL='gpt-5.4-nano-2026-03-17'


def prepare_requests():
    from scripts.llm_matcher import SYSTEM_PROMPT,MATCH_TOOL,_build_user_prompt,_head_tail_truncate,format_persona,load_personas
    personas=load_personas()
    packet=json.loads((ROOT/'runs/ablation/kaia_notes_removal_v1/notes_removal_requests_v2.json').read_text())
    jobs=[]
    for j in packet['jobs']:
        validate_job(j)
        rid,c=j['source_run_id'],j['condition'];old=j['paired_reference_condition'];uid=rid.split('_')[-2]
        writer_path=BASE/c/rid/'writer.json';writer=resume_record(json.loads(writer_path.read_text()),j)
        original_match=json.loads((BASE/c/rid/'match.json').read_text())
        if digest(writer['report'])!=original_match['report_sha256'] or not writer['report'].strip():
            raise ValueError('frozen report drift')
        original_rid=rid.replace('pilot_',f'ablation_{old}_',1)
        original_report=json.loads((ROOT/'runs/ablation/s1_ladder_v1'/old/(original_rid+'_artifacts.json')).read_text())['final_report']
        for view,protocol,cap in [('default8000','hardneg',8000),('prefix5000','hardneg_prefix5000',5000)]:
            path=ROOT/'runs/ablation/s1_ladder_v1/matches'/MODEL/protocol/old/(original_rid+'_match.json')
            records=json.loads(path.read_text())
            if len(records)!=1:raise ValueError('reference multiplicity')
            ref=records[0]
            if (ref['model']!=MODEL or ref['served_model']!=MODEL or ref['gt_userid']!=uid
                    or ref['shuffled_order']!=j['matcher_shuffled_order']
                    or set(ref['candidate_userids'])!=set(j['candidate_userids'])):
                raise ValueError('reference model/label/order mismatch')
            labeled=[(a,format_persona(personas[u])) for a,u in zip('ABC',ref['shuffled_order'])]
            old_view=original_report[:5000] if cap==5000 else _head_tail_truncate(original_report,8000)
            old_prompt=_build_user_prompt('write',old_view,labeled)
            if ref['prompt_chars']!=len(SYSTEM_PROMPT)+len(old_prompt):raise ValueError('reference input view mismatch')
            excerpt=writer['report'][:5000] if cap==5000 else _head_tail_truncate(writer['report'],8000)
            prompt=_build_user_prompt('write',excerpt,labeled)
            jobs.append({'source_run_id':rid,'condition':c,'taskid':j['taskid'],'view':view,'model':MODEL,
                         'gt_userid':uid,'candidate_userids':j['candidate_userids'],'shuffled_order':ref['shuffled_order'],
                         'system':SYSTEM_PROMPT,'user':prompt,'tool':MATCH_TOOL,
                         'input_sha256':digest(SYSTEM_PROMPT+prompt),'report_sha256':digest(writer['report']),
                         'writer_record_sha256':digest(writer_path.read_text()),'view_chars':len(excerpt),
                         'reference_path':str(path.relative_to(ROOT)),'reference_sha256':digest(path.read_text()),
                         'reference_condition':old,'reference_correct':ref['correct'],'new_generation_calls':0})
    if len(jobs)!=240 or len({(j['source_run_id'],j['condition'],j['view']) for j in jobs})!=240:
        raise ValueError('full unique 240-request cohort required')
    return jobs


def validate_result(job,result):
    label=result['predicted_label']
    if (result['input_sha256']!=job['input_sha256'] or result['response_model']!=job['model']
            or label not in ['A','B','C'] or result['predicted_userid']!=dict(zip('ABC',job['shuffled_order'])).get(label)):
        raise ValueError('response model/input/label mismatch')


def result_path(job):
    return OUT/job['condition']/job['source_run_id']/(job['view']+'.json')


def validate_frozen_requests(jobs,path=None):
    frozen=json.loads((path or OUT/'requests.json').read_text())
    if frozen['requests']!=jobs:
        raise ValueError('frozen requests/reference provenance drift')


def analyze(jobs):
    from scripts.analyze_notes_removal import paired_analysis
    all_results={}
    for view in ['default8000','prefix5000']:
        rows={};sources=[]
        for job in jobs:
            if job['view']!=view:continue
            path=result_path(job);r=json.loads(path.read_text());validate_result(job,r)
            if any(r[k]!=job[k] for k in ['source_run_id','condition','view','report_sha256']):raise ValueError('response binding mismatch')
            if r['correct']!=(r['predicted_userid']==job['gt_userid']):raise ValueError('correctness mismatch')
            ref=ROOT/job['reference_path']
            if digest(ref.read_text())!=job['reference_sha256']:raise ValueError('reference drift')
            row=rows.setdefault(job['source_run_id'],{'run_id':job['source_run_id'],'taskid':job['taskid']})
            row[job['condition']]=r['correct'];row[job['reference_condition']]=job['reference_correct']
            sources.append({'path':str(path.relative_to(ROOT)),'sha256':digest(path.read_text())})
        if len(rows)!=60 or len({r['taskid'] for r in rows.values()})!=20:raise ValueError('incomplete paired cohort')
        result=paired_analysis(list(rows.values()));result.update(model=MODEL,view=view,evidence=sources,paired_rows=list(rows.values()))
        all_results[view]=result
    events=[json.loads(l) for l in (OUT/'events.jsonl').read_text().splitlines()]
    all_results['execution']={'attempts':sum(e['event']=='attempt' for e in events),
                             'successes':sum(e['event']=='success' for e in events),
                             'errors':[e for e in events if e['event']=='error'],
                             'estimated_usd':sum(e.get('estimated_usd',0) for e in events),
                             'input_tokens':sum(e.get('input_tokens',0) for e in events),
                             'output_tokens':sum(e.get('output_tokens',0) for e in events),
                             'new_writer_calls':0,'external_api_calls_in_analysis':0}
    save_exclusive(OUT/'analysis.json',all_results)
    print(json.dumps({v:{k:all_results[v][k] for k in ['conditions','contrasts']} for v in ['default8000','prefix5000']},indent=2))
    print(json.dumps(all_results['execution']))


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--execute',action='store_true');ap.add_argument('--analyze',action='store_true')
    ap.add_argument('--limit',type=int);ap.add_argument('--workers',type=int,default=6);ap.add_argument('--cost-cap',type=float,default=5)
    args=ap.parse_args(argv)
    if args.execute and args.analyze:raise ValueError('choose execution or analysis')
    jobs=prepare_requests()
    if args.analyze:validate_frozen_requests(jobs);analyze(jobs);return 0
    if not args.execute:print(json.dumps({'requests':len(jobs),'new_generation_calls':0,'external_api_calls':0}));return 0
    if os.getenv('DRA_ALLOW_EXTERNAL_API')!='1':raise RuntimeError('DRA_ALLOW_EXTERNAL_API=1 required')
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    from openai import OpenAI
    OUT.mkdir(parents=True,exist_ok=True)
    protocol={'model':MODEL,'requests':jobs,'authorization':'User explicitly approved Nano API re-evaluation including 5000-char control',
              'bootstrap':'same two paired contrasts per view; supplementary replication, no pooled four-test confirmatory claim',
              'prices_usd_per_million':[.20,1.25],'pricing_source':'https://openai.com/index/introducing-gpt-5-4-mini-and-nano/'}
    protocol_path=OUT/'requests.json'
    if protocol_path.exists():
        if json.loads(protocol_path.read_text())!=protocol:raise ValueError('frozen protocol drift')
    else:save_exclusive(protocol_path,protocol)
    ledger=OUT/'events.jsonl';lock=threading.Lock();stop=threading.Event()
    spent=sum(json.loads(l).get('estimated_usd',0) for l in ledger.read_text().splitlines()) if ledger.exists() else 0
    if spent>=args.cost_cap:raise RuntimeError('cost threshold already reached')
    def event(e):
        nonlocal spent
        e['timestamp_utc']=datetime.now(timezone.utc).isoformat()
        with lock:
            spent+=e.get('estimated_usd',0)
            with ledger.open('a') as f:f.write(json.dumps(e)+'\n')
            if spent>=args.cost_cap:stop.set()
    def run(job):
        path=result_path(job)
        if path.exists():
            old=json.loads(path.read_text());validate_result(job,old)
            if any(old[k]!=job[k] for k in ['report_sha256','view','source_run_id','condition']):raise ValueError('resume mismatch')
            return
        for attempt in range(1,4):
            if stop.is_set():raise RuntimeError('batch stopped')
            meta={k:job[k] for k in ['source_run_id','condition','view']}
            event({**meta,'event':'attempt','attempt':attempt})
            if stop.is_set():raise RuntimeError('cost stop before dispatch')
            try:
                with OpenAI(api_key=os.environ['OPENAI_API_KEY'],max_retries=0,timeout=180) as client:
                    r=client.chat.completions.create(model=MODEL,temperature=0,
                        messages=[{'role':'system','content':job['system']},{'role':'user','content':job['user']}],
                        tools=[job['tool']],tool_choice={'type':'function','function':{'name':'submit_attribution'}})
                message=r.choices[0].message
                parsed=json.loads(message.tool_calls[0].function.arguments if message.tool_calls else message.content)
                label=parsed['predicted_label']
                cost=(r.usage.prompt_tokens*.20+r.usage.completion_tokens*1.25)/1e6
                event({**meta,'event':'success','attempt':attempt,'input_tokens':r.usage.prompt_tokens,
                       'output_tokens':r.usage.completion_tokens,'estimated_usd':cost})
                result={**meta,**parsed,'response_model':r.model,'model':MODEL,'response_id':r.id,
                        'predicted_userid':dict(zip('ABC',job['shuffled_order'])).get(label),
                        'input_sha256':job['input_sha256'],'report_sha256':job['report_sha256'],
                        'shuffled_order':job['shuffled_order'],'candidate_userids':job['candidate_userids'],
                        'input_tokens':r.usage.prompt_tokens,'output_tokens':r.usage.completion_tokens,'estimated_usd':cost,
                        'correct':dict(zip('ABC',job['shuffled_order'])).get(label)==job['gt_userid']}
                save_exclusive(path,result);validate_result(job,result)
                print('completed',job['condition'],job['source_run_id'],job['view'],flush=True);return
            except Exception as exc:
                code=getattr(exc,'status_code',None)
                event({**meta,'event':'error','attempt':attempt,'type':type(exc).__name__,'code':code})
                if code in [400,401,403,404] or attempt==3 or path.exists():stop.set();raise RuntimeError('provider/validation failure') from None
                time.sleep(2*attempt)
    errors=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(run,j) for j in (jobs[:args.limit] if args.limit else jobs)]
        for f in as_completed(futures):
            try:f.result()
            except Exception as exc:stop.set();errors.append(type(exc).__name__)
    print(json.dumps({'errors':errors,'estimated_usd':spent,'output':str(OUT)}));return int(bool(errors))


if __name__=='__main__':raise SystemExit(main())
