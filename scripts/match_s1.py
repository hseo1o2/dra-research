"""Parallel, fail-stop attribution matching for EXP-024 (S1) and the matcher bridge.

Reuses llm_matcher.match_one_stage (same prompts, serialization and paired
candidate order). Adds: worker pool, the provider-reported served model per
decision, a cost cap, and an optional `group` candidate protocol (the task's
three-person `personas_n3`, which always contains the donor).

Any decision that fails after the matcher's retries, or returns a label outside
the candidate set, stops the batch.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.write_only_nobrief import _load_env_fallback  # noqa: E402
from scripts import llm_matcher as lm  # noqa: E402

PRICES = {  # USD per 1M tokens (input, output); Upstage +10% VAT
    "solar-pro4-260806": (0.30 * 1.1, 1.20 * 1.1),
    "solar-pro": (0.30 * 1.1, 1.20 * 1.1),
    "gpt-5.4-nano-2026-03-17": (0.20, 1.25),
    "gpt-4.1-mini-2025-04-14": (0.40, 1.60),
}
_served = threading.local()


class RecordingMatcher(lm.SolarMatcher):
    """SolarMatcher that remembers the provider-reported model of its last call."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        create = self.client.chat.completions.create

        def wrapped(*args, **kwargs):
            resp = create(*args, **kwargs)
            _served.model = getattr(resp, "model", None)
            return resp

        self.client.chat.completions.create = wrapped


def _group_candidates(run_id: str, manifest: dict) -> tuple[str, list[str]]:
    from scripts.candidate_protocol import parse_pdr_run_id

    taskid, gt = parse_pdr_run_id(run_id)
    task = next(t for t in manifest["pdr_bench"]["confirmatory"] if int(t["taskid"]) == taskid)
    group = list(task["personas_n3"])
    assert gt in group
    return gt, group


def _random_candidates(run_id: str, personas: dict) -> tuple[str, list[str]]:
    """EXP-025 B1: GT plus two distractors drawn uniformly from the rest of the pool,
    fixed per (task, GT) so the set is shared across stages and seeds."""
    import hashlib
    import random as _random
    from scripts.candidate_protocol import parse_pdr_run_id

    taskid, gt = parse_pdr_run_id(run_id)
    seed = int(hashlib.sha256(f"random-cands-v1:{taskid}:{gt}".encode()).hexdigest()[:16], 16)
    pool = sorted(u for u in personas if u != gt)
    return gt, [gt] + _random.Random(seed).sample(pool, 2)


def match_run(path: Path, *, stages, protocol, matcher, manifest, personas, stop,
              prefix_chars: int | None = None) -> list[dict]:
    run_id = path.name.replace("_artifacts.json", "")
    artifacts = json.loads(path.read_text(encoding="utf-8"))
    if prefix_chars is not None:
        # Equal-prefix view: identical report position for every condition.
        artifacts["final_report"] = (artifacts.get("final_report") or "")[:prefix_chars]
    if protocol == "group":
        gt, cands = _group_candidates(run_id, manifest)
    elif protocol == "random":
        gt, cands = _random_candidates(run_id, personas)
    else:
        gt, cands = lm._lookup_manifest(run_id, manifest)
    rows = []
    for stage in stages:
        if stop.is_set():
            raise RuntimeError("stopped")
        if not lm.serialize_artifact(artifacts, stage).strip():
            raise RuntimeError(f"{run_id}/{stage}: empty artifact")
        _served.model = None
        res = lm.match_one_stage(
            run_id=run_id, stage=stage, artifacts=artifacts, gt_userid=gt,
            candidate_userids=cands, personas_by_id=personas, matcher=matcher,
        )
        if res.predicted_userid not in cands:
            raise RuntimeError(f"{run_id}/{stage}: label {res.predicted_label!r} outside candidates")
        row = asdict(res)
        row.update(served_model=_served.model, candidate_protocol=protocol, prefix_chars=prefix_chars)
        rows.append(row)
    return rows


def main() -> int:
    _load_env_fallback()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-dir", type=Path, required=True)
    ap.add_argument("--glob", default="*_artifacts.json")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--stage", choices=lm.STAGES + ["all"], default="write")
    ap.add_argument("--protocol", choices=["hardneg", "group", "random"], default="hardneg")
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", default=lm.UPSTAGE_BASE_URL)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--cost-cap", type=float, required=True)
    ap.add_argument("--prefix-chars", type=int, default=None,
                    help="Cut final_report to its first N chars before matching (sensitivity view)")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()

    paths = sorted(args.batch_dir.glob(args.glob))
    if args.seed is not None:
        paths = [p for p in paths if p.name.endswith(f"_seed{args.seed}_artifacts.json")]
    stages = lm.STAGES if args.stage == "all" else [args.stage]
    print(f"{len(paths)} artifacts × {len(stages)} stages, model={args.model}, protocol={args.protocol}", flush=True)
    if not args.execute:
        return 0
    if os.environ.get("DRA_ALLOW_EXTERNAL_API") != "1":
        raise RuntimeError("Set DRA_ALLOW_EXTERNAL_API=1")

    manifest = json.loads(lm.MANIFEST_PATH.read_text())
    personas = lm.load_personas()
    matcher = RecordingMatcher(model=args.model, base_url=args.base_url)
    pin, pout = PRICES[args.model]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    lock = threading.Lock()
    tally = {"decisions": 0, "cost": 0.0, "served": {}}
    stop_reason = None

    def job(p: Path):
        out = args.output_dir / p.name.replace("_artifacts.json", "_match.json")
        if out.exists():
            return "skipped"
        rows = match_run(p, stages=stages, protocol=args.protocol, matcher=matcher,
                         manifest=manifest, personas=personas, stop=stop,
                         prefix_chars=args.prefix_chars)
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2))
        with lock:
            for r in rows:
                tally["decisions"] += 1
                tally["cost"] += ((r["input_tokens"] or 0) * pin + (r["output_tokens"] or 0) * pout) / 1e6
                tally["served"][r["served_model"]] = tally["served"].get(r["served_model"], 0) + 1
            if tally["cost"] > args.cost_cap:
                raise RuntimeError(f"cost cap exceeded ${tally['cost']:.2f}")
        return "done"

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(job, p): p for p in paths}
        for f in as_completed(futs):
            try:
                f.result()
            except Exception as e:
                if not stop.is_set():
                    stop_reason = f"{futs[f].name}: {e}"
                    print(f"STOP {stop_reason}", flush=True)
                stop.set()

    summary = {"model": args.model, "protocol": args.protocol, "stages": stages,
               "prefix_chars": args.prefix_chars,
               "artifacts": len(paths), "stopped": stop.is_set(), "stop_reason": stop_reason,
               "decisions_this_run": tally["decisions"], "est_cost_usd": round(tally["cost"], 4),
               "served_models": tally["served"], "finished_at_utc": datetime.now(timezone.utc).isoformat()}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (args.output_dir / f"batch_{stamp}.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 1 if stop.is_set() else 0


if __name__ == "__main__":
    raise SystemExit(main())
