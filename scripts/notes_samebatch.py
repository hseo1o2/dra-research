"""Same-batch profile-free notes experiment: 120 Writer + 480 matcher calls.

Offline: python -m scripts.notes_samebatch
Authorized execution: DRA_ALLOW_EXTERNAL_API=1 ... --execute --phase writer|matcher
Offline analysis: python -m scripts.notes_samebatch --analyze
"""
from __future__ import annotations
import argparse
import json
import math
import os
import random
import re
import threading
import time
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path

from scripts.run_notes_removal import digest,save_exclusive,classify_report
from scripts.kaia_nohuman_followup import build_slots,native_template

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'runs/ablation/kaia_notes_samebatch_v1'
SEED=2026111602
MODELS={'solar':'solar-pro4-260806','nano':'gpt-5.4-nano-2026-03-17'}


def prepare_writer_jobs():
    packet=json.loads((ROOT/'runs/ablation/kaia_notes_removal_v1/notes_removal_requests_v2.json').read_text())
    manifest=json.loads((ROOT/'manifest.json').read_text())
    tasks={t['taskid']:t for t in manifest['pdr_bench']['confirmatory']}
    jobs=[];template=native_template()
    for old in packet['jobs']:
        if old['condition']!='task_no_notes':continue
        rid=old['source_run_id'];uid=rid.split('_')[-2]
        path=ROOT/'runs/confirmatory'/(rid+'_artifacts.json');text=path.read_text()
        if digest(text)!=old['source_artifact_sha256']:raise ValueError('source artifact drift')
        notes='\n'.join(b.get('compressed_research') or '' for b in json.loads(text).get('compressed_research') or []).strip()
        if not notes:raise ValueError('missing original notes')
        slots=build_slots(tasks[old['taskid']],uid,'task_no_notes')
        if template.format(**slots)!=old['prompt']:raise ValueError('native prompt/reference mismatch')
        for condition,findings in [('with_notes',notes),('without_notes','')]:
            prompt=template.format(**dict(slots,findings=findings))
            if condition=='with_notes':
                reference=ROOT/'runs/ablation/s1_ladder_v1/taskonly'/(rid.replace('pilot_','ablation_taskonly_',1)+'_summary.json')
                if digest(prompt)!=json.loads(reference.read_text())['prompt_sha256']:raise ValueError('notes-present reference mismatch')
            jobs.append({'source_run_id':rid,'taskid':old['taskid'],'condition':condition,
                         'model':old['writer'],'temperature':0,'max_tokens':8192,'prompt':prompt,
                         'input_sha256':digest(prompt),'messages_sha256':digest(slots['messages']),
                         'findings_chars':len(findings),'findings_sha256':digest(findings),
                         'source_artifact_sha256':digest(text),'gt_userid':uid,
                         'candidate_userids':old['candidate_userids'],'shuffled_order':old['matcher_shuffled_order']})
    if len(jobs)!=120 or len({j['source_run_id'] for j in jobs})!=60:raise ValueError('cohort mismatch')
    random.Random(SEED).shuffle(jobs)
    return jobs


def job_hash(job):return digest(json.dumps(job,sort_keys=True,ensure_ascii=False))


def safe_error(exc):
    message=str(exc)
    for key,value in os.environ.items():
        if any(token in key.upper() for token in ['KEY','TOKEN','SECRET','PASSWORD','CREDENTIAL']) and len(value)>5:
            message=message.replace(value,'[REDACTED]')
    message=re.sub(r'AIza[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]+','[REDACTED]',message)
    return message[:1200]


def provider_error_code(exc):
    value=getattr(exc,'status_code',None) or getattr(exc,'code',None)
    if isinstance(value,int):return value
    # LangChain can wrap Google's numeric status in a message-only exception.
    match=re.search(r'\b(400|401|402|403|404|408|429|500|502|503|504)\b',str(exc))
    return int(match.group(1)) if match else None


def response_path(job,phase):
    base=OUT/job['condition']/job['source_run_id']
    return base/('writer.json' if phase=='writer' else job['matcher']+'_'+job['view']+'.json')


def validate_response(job,r,phase):
    if r['job_sha256']!=job_hash(job) or r['response_model']!=job['model'].split(':',1)[-1]:
        raise ValueError('request or served model mismatch')
    if any(r[k]!=job[k] for k in ['source_run_id','condition','input_sha256']):raise ValueError('identity/input mismatch')
    if phase=='writer':
        if not r['report'].strip() or r['classification']!=classify_report(r['report'],r['finish_reason']):raise ValueError('empty or invalid report')
    else:
        label=r['predicted_label'];uid=dict(zip('ABC',job['shuffled_order'])).get(label)
        if label not in ['A','B','C'] or r['predicted_userid']!=uid or r['correct']!=(uid==job['gt_userid']):raise ValueError('label mismatch')


def prepare_match_jobs(writer_jobs):
    from scripts.llm_matcher import SYSTEM_PROMPT,MATCH_TOOL,_build_user_prompt,_head_tail_truncate,format_persona,load_personas
    personas=load_personas();jobs=[]
    for j in writer_jobs:
        path=response_path(j,'writer');r=json.loads(path.read_text());validate_response(j,r,'writer')
        labeled=[(a,format_persona(personas[u])) for a,u in zip('ABC',j['shuffled_order'])]
        for matcher,model in MODELS.items():
            for view in ['default8000','prefix5000']:
                excerpt=r['report'][:5000] if view=='prefix5000' else _head_tail_truncate(r['report'],8000)
                prompt=_build_user_prompt('write',excerpt,labeled)
                jobs.append({k:j[k] for k in ['source_run_id','taskid','condition','gt_userid','candidate_userids','shuffled_order']} |
                            {'matcher':matcher,'model':model,'view':view,'system':SYSTEM_PROMPT,'user':prompt,'tool':MATCH_TOOL,
                             'input_sha256':digest(SYSTEM_PROMPT+prompt),'writer_record_sha256':digest(path.read_text()),
                             'report_sha256':digest(r['report']),'view_chars':len(excerpt)})
    if len(jobs)!=480:raise ValueError('incomplete matcher cohort')
    random.Random(SEED+1).shuffle(jobs);return jobs


def paired_effect(rows,reps=10000):
    if not rows or len({r['run_id'] for r in rows})!=len(rows):raise ValueError('empty/duplicate cohort')
    if any(type(r.get(c)) is not bool for r in rows for c in ['with_notes','without_notes']):raise ValueError('incomplete paired data')
    groups=defaultdict(list)
    for r in rows:groups[r['taskid']].append(r)
    if len(groups)<2:raise ValueError('at least two groups required')
    def stat(rs):return sum(int(r['with_notes'])-int(r['without_notes']) for r in rs)/len(rs)
    rng=random.Random(SEED);tasks=sorted(groups)
    values=sorted(stat([r for t in (rng.choice(tasks) for _ in tasks) for r in groups[t]]) for _ in range(reps))
    def ci(level):
        a=(1-level)/2;return [values[int(a*reps)],values[min(reps-1,math.ceil((1-a)*reps)-1)]]
    return {'n':len(rows),'task_groups':len(groups),'value':stat(rows),
            'with_notes':sum(r['with_notes'] for r in rows)/len(rows),
            'without_notes':sum(r['without_notes'] for r in rows)/len(rows),
            'ci95':ci(.95),'ci9875':ci(.9875),'bootstrap_reps':reps,'seed':SEED}


def freeze(path,data,require=False):
    if path.exists():
        if json.loads(path.read_text())!=data:raise ValueError('frozen protocol/provenance drift')
    elif require:raise ValueError('missing frozen protocol')
    else:save_exclusive(path,data)


def analyze(writer_jobs,jobs):
    results={};evidence=[]
    for matcher in MODELS:
        results[matcher]={}
        for view in ['default8000','prefix5000']:
            rows={}
            for j in jobs:
                if j['matcher']!=matcher or j['view']!=view:continue
                path=response_path(j,'matcher');r=json.loads(path.read_text());validate_response(j,r,'matcher')
                rows.setdefault(j['source_run_id'],{'run_id':j['source_run_id'],'taskid':j['taskid']})[j['condition']]=r['correct']
                evidence.append({'path':str(path.relative_to(ROOT)),'sha256':digest(path.read_text())})
            if len(rows)!=60 or len({r['taskid'] for r in rows.values()})!=20:raise ValueError('incomplete cohort')
            results[matcher][view]=paired_effect(list(rows.values()))|{'paired_rows':list(rows.values())}
    writers=[json.loads(response_path(j,'writer').read_text()) for j in writer_jobs]
    results['qc']={c:{'n':sum(w['condition']==c for w in writers),
                      'finish_reasons':dict(Counter(w['finish_reason'] for w in writers if w['condition']==c)),
                      'short':sum(w['classification']['short'] for w in writers if w['condition']==c),
                      'under5000':sum(len(w['report'])<5000 for w in writers if w['condition']==c)} for c in ['with_notes','without_notes']}
    events=[json.loads(l) for l in (OUT/'events.jsonl').read_text().splitlines()]
    results['execution']={'attempts':dict(Counter(e['kind'] for e in events if e['event']=='attempt')),
                          'successes':dict(Counter(e['kind'] for e in events if e['event']=='success')),
                          'errors':[e for e in events if e['event']=='error'],
                          'estimated_usd':sum(e.get('estimated_usd',0) for e in events),
                          'token_usage':{kind:{k:sum(e.get(k,0) for e in events if e['event']=='success' and e['kind']==kind)
                                               for k in ['input_tokens','output_tokens']} for kind in ['writer','solar','nano']}}
    results['evidence']=evidence
    results['interpretation']='Supplementary same-batch check; four model/view contrasts receive family-wise 98.75% Bonferroni intervals. No human/quality claims.'
    save_exclusive(OUT/'analysis.json',results)
    print(json.dumps({m:{v:{k:x for k,x in r.items() if k!='paired_rows'} for v,r in results[m].items()} for m in MODELS},indent=2))
    print(json.dumps(results['execution']))


def execute(jobs,phase,args):
    if os.getenv('DRA_ALLOW_EXTERNAL_API')!='1':raise RuntimeError('explicit API environment gate required')
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    from openai import OpenAI
    sys_path=str(ROOT/'open_deep_research/src')
    import sys
    if sys_path not in sys.path:sys.path.insert(0,sys_path)
    if phase=='writer':
        from langchain.chat_models import init_chat_model
        from langchain_core.messages import HumanMessage
    OUT.mkdir(parents=True,exist_ok=True);ledger=OUT/'events.jsonl';lock=threading.Lock();stop=threading.Event()
    spent=sum(json.loads(l).get('estimated_usd',0) for l in ledger.read_text().splitlines()) if ledger.exists() else 0
    if spent>=args.cost_cap:raise RuntimeError('cost threshold already reached')
    rates={'writer':(.75,3.75),'solar':(.30,1.20),'nano':(.20,1.25)}
    def event(e):
        nonlocal spent
        e['timestamp_utc']=datetime.now(timezone.utc).isoformat()
        with lock:
            spent+=e.get('estimated_usd',0)
            with ledger.open('a') as f:f.write(json.dumps(e)+'\n')
            if spent>=args.cost_cap:stop.set()
    def run(j):
        path=response_path(j,phase)
        if path.exists():validate_response(j,json.loads(path.read_text()),phase);return
        kind='writer' if phase=='writer' else j['matcher']
        meta={k:j[k] for k in ['source_run_id','condition']};meta.update(kind=kind,view=j.get('view'))
        for attempt in range(1,4):
            if stop.is_set():raise RuntimeError('batch stopped')
            event(meta|{'event':'attempt','attempt':attempt})
            if stop.is_set():raise RuntimeError('threshold stop before dispatch')
            try:
                record={k:j[k] for k in ['source_run_id','condition','input_sha256']}
                record['job_sha256']=job_hash(j)
                if phase=='writer':
                    model=init_chat_model(model=j['model'],temperature=0,max_tokens=8192,max_retries=0)
                    r=model.invoke([HumanMessage(content=j['prompt'])]);text=r.content
                    if isinstance(text,list):text=''.join(b.get('text','') for b in text if isinstance(b,dict) and b.get('type')=='text')
                    u=r.usage_metadata or {};finish=(r.response_metadata or {}).get('finish_reason')
                    if not u:raise ValueError('missing usage')
                    record.update(report=text,finish_reason=finish,response_model=r.response_metadata.get('model_name'),
                                  response_id=r.id,classification=classify_report(text,finish))
                    pin,pout=u['input_tokens'],u['output_tokens']
                else:
                    kwargs={'api_key':os.environ['UPSTAGE_API_KEY'],'base_url':'https://api.upstage.ai/v1'} if kind=='solar' else {'api_key':os.environ['OPENAI_API_KEY']}
                    with OpenAI(**kwargs,max_retries=0,timeout=180) as client:
                        r=client.chat.completions.create(model=j['model'],temperature=0,
                            messages=[{'role':'system','content':j['system']},{'role':'user','content':j['user']}],
                            tools=[j['tool']],tool_choice={'type':'function','function':{'name':'submit_attribution'}})
                    message=r.choices[0].message;value=json.loads(message.tool_calls[0].function.arguments if message.tool_calls else message.content)
                    uid=dict(zip('ABC',j['shuffled_order'])).get(value['predicted_label'])
                    record.update(value);record.update(response_model=r.model,response_id=r.id,predicted_userid=uid,correct=uid==j['gt_userid'])
                    pin,pout=r.usage.prompt_tokens,r.usage.completion_tokens
                cost=(pin*rates[kind][0]+pout*rates[kind][1])/1e6
                record.update(input_tokens=pin,output_tokens=pout,estimated_usd=cost)
                event(meta|{'event':'success','attempt':attempt,'input_tokens':pin,'output_tokens':pout,'estimated_usd':cost})
                save_exclusive(path,record);validate_response(j,record,phase)
                print('completed',kind,j['condition'],j['source_run_id'],j.get('view',''),flush=True);return
            except Exception as exc:
                code=provider_error_code(exc)
                event(meta|{'event':'error','attempt':attempt,'type':type(exc).__name__,'code':str(code),'detail':safe_error(exc)})
                if code in [400,401,402,403,404] or attempt==3 or path.exists():stop.set();raise RuntimeError('API or validation failure') from None
                time.sleep(2*attempt)
    errors=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        fs=[pool.submit(run,j) for j in (jobs[:args.limit] if args.limit else jobs)]
        for f in as_completed(fs):
            try:f.result()
            except Exception as exc:stop.set();errors.append(type(exc).__name__)
    print(json.dumps({'phase':phase,'errors':errors,'cumulative_estimated_usd':spent}));return int(bool(errors))


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--execute',action='store_true');ap.add_argument('--analyze',action='store_true')
    ap.add_argument('--phase',choices=['writer','matcher'],default='writer');ap.add_argument('--workers',type=int,default=8)
    ap.add_argument('--limit',type=int);ap.add_argument('--cost-cap',type=float,default=28);args=ap.parse_args(argv)
    if args.execute and args.analyze:raise ValueError('choose execute or analyze')
    writers=prepare_writer_jobs()
    protocol={'writer_jobs':writers,'schedule_seed':SEED,'authorization':'User approved same-batch 120 Writer/480 matcher calls and motivation/future-work revision',
              'analysis_family':'four supplementary model/view paired notes contrasts, Bonferroni 98.75% intervals, 10000 task-cluster bootstrap resamples',
              'new_search_calls':0,'models':MODELS,'planned_writer_calls':120,'planned_matcher_calls':480}
    if args.execute or args.analyze:freeze(OUT/'protocol.json',protocol,require=args.analyze or args.phase=='matcher')
    else:print(json.dumps({'writer_jobs':120,'matcher_jobs':480,'external_api_calls':0}));return 0
    jobs=prepare_match_jobs(writers) if args.analyze or args.phase=='matcher' else writers
    if args.analyze or args.phase=='matcher':freeze(OUT/'matcher_requests.json',jobs,require=args.analyze)
    if args.analyze:analyze(writers,jobs);return 0
    return execute(jobs,args.phase,args)


if __name__=='__main__':raise SystemExit(main())
