"""EXP-024 Writing-input ladder (S1).

Re-generate Writing from frozen confirmatory seed-0 artifacts with one shared
native `final_report_generation_prompt`, varying only the brief/messages slots:

  full_control  own brief    + own query (task + own persona)
  nobrief       empty brief  + own query
  otherbrief    donor brief  + own query
  taskonly      empty brief  + task text only
  donorprofile  empty brief  + donor query (task + donor persona)

Findings are the native `"\\n".join(compressed_research)`. No search calls.
Any call that still fails after retries, an empty report, or exceeding the
cost cap stops the whole batch; partial outputs are kept but never treated as
a completed run.

Usage:
  open_deep_research/.venv/bin/python scripts/write_only_ladder.py            # plan only
  DRA_ALLOW_EXTERNAL_API=1 open_deep_research/.venv/bin/python \
    scripts/write_only_ladder.py --execute --resume
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "open_deep_research" / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from scripts.write_only_nobrief import (  # noqa: E402
    ALLOW_ENV,
    MANIFEST_PATH,
    MODEL_NAME,
    _find_source_artifact,
    _load_env_fallback,
    _select_run_ids,
)

CONDITIONS = ["full_control", "nobrief", "otherbrief", "taskonly", "donorprofile"]
DEFAULT_OUT = ROOT / "runs" / "ablation" / "s1_ladder_v1"
FIXED_DATE = "Sat Oct 31, 2026"
EMPTY_BRIEF = "(No research brief is provided.)"
MAX_TOKENS = 8192  # same as batch_runner final_report_model_max_tokens
PRICE_IN, PRICE_OUT = 0.75, 3.75  # USD per 1M tokens, gemini-3.6-flash standard
COST_CAP_USD = 28.0
WRITER = MODEL_NAME  # EXP-025 B2 overrides with --writer


def _parse(run_id: str) -> tuple[int, str, int]:
    import re

    m = re.match(r"pilot_task(\d+)_(User\d+)_seed(\d+)$", run_id)
    if not m:
        raise ValueError(run_id)
    return int(m.group(1)), m.group(2), int(m.group(3))


def _task_entry(manifest: dict[str, Any], taskid: int) -> dict[str, Any]:
    return next(t for t in manifest["pdr_bench"]["confirmatory"] if int(t["taskid"]) == taskid)


def _query(task: dict[str, Any], userid: str) -> str:
    return next(e["query"] for e in task["experiments"] if e["gt_userid"] == userid)


def _donor(task: dict[str, Any], userid: str) -> str:
    group = list(task["personas_n3"])
    return group[(group.index(userid) + 1) % len(group)]


def build_prompt(run_id: str, condition: str, manifest: dict[str, Any]) -> dict[str, Any]:
    from langchain_core.messages import HumanMessage, get_buffer_string
    from open_deep_research.prompts import final_report_generation_prompt

    taskid, gt, seed = _parse(run_id)
    task = _task_entry(manifest, taskid)
    source_path = _find_source_artifact(run_id)
    source = json.loads(source_path.read_text(encoding="utf-8"))
    findings = "\n".join(
        b.get("compressed_research") or "" for b in source.get("compressed_research") or []
    ).strip()
    if not findings:
        raise ValueError(f"empty findings for {run_id}")

    donor = _donor(task, gt)
    donor_run = f"pilot_task{taskid}_{donor}_seed{seed}"
    own_query = _query(task, gt)
    if condition in ("full_control", "otherbrief", "nobrief"):
        query = own_query
    elif condition == "taskonly":
        query = f"User Task:\n{task['task']}\n"
    elif condition == "donorprofile":
        query = _query(task, donor)
    else:
        raise ValueError(condition)

    if condition == "full_control":
        brief = source.get("research_brief") or ""
    elif condition == "otherbrief":
        donor_art = json.loads(_find_source_artifact(donor_run).read_text(encoding="utf-8"))
        brief = donor_art.get("research_brief") or ""
    else:
        brief = EMPTY_BRIEF
    if not brief.strip():
        raise ValueError(f"empty brief slot for {run_id}/{condition}")

    # Slot checks: the manipulation must be exactly what the condition says.
    if condition == "taskonly" and "User Persona:" in query:
        raise ValueError("taskonly query leaks persona block")
    if condition == "donorprofile" and (query == own_query or "User Persona:" not in query):
        raise ValueError("donorprofile query is not a donor persona query")
    if not query.lstrip().startswith("User Task:\n" + task["task"].strip()[:40]):
        raise ValueError(f"query does not start with task text for {run_id}/{condition}")

    messages = get_buffer_string([HumanMessage(content=query)])
    prompt = final_report_generation_prompt.format(
        research_brief=brief, messages=messages, findings=findings, date=FIXED_DATE
    )
    return {
        "prompt": prompt,
        "source": source,
        "source_path": str(source_path),
        "donor_run_id": donor_run if condition in ("otherbrief", "donorprofile") else None,
        "slots": {
            "brief_kind": {"full_control": "own", "otherbrief": "donor"}.get(condition, "empty"),
            "messages_kind": {"taskonly": "task_only", "donorprofile": "donor_query"}.get(condition, "own_query"),
            "brief_sha256": hashlib.sha256(brief.encode()).hexdigest(),
            "messages_sha256": hashlib.sha256(messages.encode()).hexdigest(),
            "findings_sha256": hashlib.sha256(findings.encode()).hexdigest(),
            "messages_chars": len(messages),
            "findings_chars": len(findings),
        },
    }


def _generate(prompt: str) -> tuple[str, dict[str, Any]]:
    from langchain.chat_models import init_chat_model
    from langchain_core.messages import HumanMessage

    model = init_chat_model(model=WRITER, temperature=0, max_tokens=MAX_TOKENS)
    t0 = time.monotonic()
    resp = model.invoke([HumanMessage(content=prompt)])
    latency = time.monotonic() - t0
    content = resp.content
    if isinstance(content, list):
        content = "".join(
            b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else ""
            for b in content
        )
    meta = getattr(resp, "response_metadata", None) or {}
    usage = dict(getattr(resp, "usage_metadata", None) or {})
    return str(content), {
        "latency_sec": round(latency, 3),
        "usage_metadata": usage,
        "finish_reason": meta.get("finish_reason"),
        "model_name": meta.get("model_name"),
        "model": WRITER,
    }


def _cost(usage: dict[str, Any]) -> float:
    return ((usage.get("input_tokens") or 0) * PRICE_IN + (usage.get("output_tokens") or 0) * PRICE_OUT) / 1e6


class Stop(Exception):
    pass


def run_one(run_id: str, condition: str, manifest: dict[str, Any], out_dir: Path,
            stop: threading.Event, ledger: dict[str, Any], lock: threading.Lock) -> dict[str, Any]:
    out_run_id = run_id.replace("pilot_", f"ablation_{condition}_", 1)
    cond_dir = out_dir / condition
    art_path = cond_dir / f"{out_run_id}_artifacts.json"
    sum_path = cond_dir / f"{out_run_id}_summary.json"
    if art_path.exists() and sum_path.exists():
        return {"status": "skipped_exists", "out_run_id": out_run_id}
    if stop.is_set():
        return {"status": "not_started_after_stop", "out_run_id": out_run_id}

    built = build_prompt(run_id, condition, manifest)
    prompt = built["prompt"]
    last_err: Exception | None = None
    for attempt in range(3):
        if stop.is_set():
            return {"status": "not_started_after_stop", "out_run_id": out_run_id}
        try:
            report, gen = _generate(prompt)
            break
        except Exception as e:  # provider/network errors
            last_err = e
            time.sleep(10 * (attempt + 1))
    else:
        raise Stop(f"{out_run_id}: call failed after 3 attempts: {type(last_err).__name__}: {str(last_err)[:300]}")

    cost = _cost(gen["usage_metadata"])
    with lock:
        ledger["calls"] += 1
        ledger["cost_usd"] += cost
        over = ledger["cost_usd"] > COST_CAP_USD
    if len(report.strip()) < 500:
        raise Stop(f"{out_run_id}: empty/short report ({len(report.strip())} chars), finish={gen['finish_reason']}")

    source = built["source"]
    artifact = dict(source)
    artifact["run_id"] = out_run_id
    artifact["final_report"] = report
    artifact["write_only_meta"] = {
        "experiment": "EXP-024",
        "condition": condition,
        "source_run_id": run_id,
        "donor_run_id": built["donor_run_id"],
        "slots": built["slots"],
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt_chars": len(prompt),
        "fixed_date": FIXED_DATE,
        "max_tokens": MAX_TOKENS,
        "generation": gen,
        "est_cost_usd": round(cost, 6),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    cond_dir.mkdir(parents=True, exist_ok=True)
    art_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: v for k, v in artifact["write_only_meta"].items()}
    summary.update(status="completed", out_run_id=out_run_id, new_report_chars=len(report))
    sum_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    if over:
        raise Stop(f"cost cap exceeded: ${ledger['cost_usd']:.2f} > ${COST_CAP_USD}")
    return {"status": "completed", "out_run_id": out_run_id, "finish": gen["finish_reason"],
            "cost": cost, "latency": gen["latency_sec"]}


def main(argv: list[str] | None = None) -> int:
    _load_env_fallback()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--conditions", nargs="*", default=CONDITIONS, choices=CONDITIONS)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--limit", type=int, default=None, help="Only the first k jobs (smoke test)")
    ap.add_argument("--writer", default=None, help="Writer model id (EXP-025 B2), e.g. openai:gpt-4.1-mini-2025-04-14")
    ap.add_argument("--price-in", type=float, default=None)
    ap.add_argument("--price-out", type=float, default=None)
    ap.add_argument("--cost-cap", type=float, default=None)
    args = ap.parse_args(argv)
    global WRITER, PRICE_IN, PRICE_OUT, COST_CAP_USD
    if args.writer:
        WRITER = args.writer
    if args.price_in is not None:
        PRICE_IN, PRICE_OUT = args.price_in, args.price_out
    if args.cost_cap is not None:
        COST_CAP_USD = args.cost_cap

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    run_ids = _select_run_ids(args.n, seed=0)
    jobs = [(r, c) for c in args.conditions for r in run_ids]
    if args.limit:
        jobs = jobs[: args.limit]

    if not args.execute:
        rows = []
        for r, c in jobs:
            b = build_prompt(r, c, manifest)
            rows.append({"run_id": r, "condition": c, "prompt_chars": len(b["prompt"]), **b["slots"]})
        by = {c: [x for x in rows if x["condition"] == c] for c in args.conditions}
        print(json.dumps({
            "external_api_calls": 0, "jobs": len(rows), "unique_runs": len(set(run_ids)),
            "tasks": len({_parse(r)[0] for r in run_ids}),
            "prompt_chars_mean_by_condition": {c: round(sum(x["prompt_chars"] for x in v) / max(len(v), 1)) for c, v in by.items()},
            "messages_chars_mean_by_condition": {c: round(sum(x["messages_chars"] for x in v) / max(len(v), 1)) for c, v in by.items()},
        }, indent=2))
        return 0

    if os.environ.get(ALLOW_ENV) != "1":
        raise RuntimeError(f"Set {ALLOW_ENV}=1 to execute external Gemini calls")

    stop = threading.Event()
    lock = threading.Lock()
    ledger = {"calls": 0, "cost_usd": 0.0}
    results: list[dict[str, Any]] = []
    stop_reason = None
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(run_one, r, c, manifest, args.output_dir, stop, ledger, lock): (r, c) for r, c in jobs}
        for fut in as_completed(futs):
            r, c = futs[fut]
            try:
                row = fut.result()
            except Exception as e:
                stop.set()
                stop_reason = stop_reason or f"{type(e).__name__}: {e}"
                row = {"status": "error", "run_id": r, "condition": c, "error": str(e)[:500]}
                print(f"STOP  {c} {r}: {str(e)[:300]}", flush=True)
            results.append(row)
            if row["status"] == "completed":
                print(f"ok    {row['out_run_id']} finish={row['finish']} {row['latency']}s "
                      f"cum=${ledger['cost_usd']:.2f} ({ledger['calls']} calls)", flush=True)

    counts: dict[str, int] = {}
    for row in results:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    batch = {"experiment": "EXP-024", "stopped": stop.is_set(), "stop_reason": stop_reason,
             "status_counts": counts, "calls": ledger["calls"], "est_cost_usd": round(ledger["cost_usd"], 4),
             "finished_at_utc": datetime.now(timezone.utc).isoformat(), "results": results}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (args.output_dir / f"batch_{stamp}.json").write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: batch[k] for k in ("stopped", "stop_reason", "status_counts", "calls", "est_cost_usd")}, indent=2))
    return 1 if stop.is_set() else 0


if __name__ == "__main__":
    raise SystemExit(main())
