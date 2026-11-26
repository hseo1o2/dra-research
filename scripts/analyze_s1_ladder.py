"""EXP-024 analysis: Writing-input ladder accuracies, paired task-cluster bootstrap,
donor-prediction rates (group protocol), MAX_TOKENS rates, and S4 stratification
by original Compression-stage correctness. No API calls.

Layout: <ladder>/matches/<model>/<protocol>/<condition>/*_match.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.candidate_protocol import parse_pdr_run_id  # noqa: E402

KEY = re.compile(r"_task(\d+_User\d+_seed\d+)$")
CONDS = ["full_control", "nobrief", "otherbrief", "taskonly", "donorprofile"]


def load_matches(d: Path) -> dict[str, dict]:
    out = {}
    for p in d.glob("*_match.json"):
        for r in json.loads(p.read_text()):
            if r["stage"] == "write":
                key = KEY.search(r["run_id"]).group(1)  # "2_User2_seed0"
                out[key] = r
    return out


def boot(keys_by_task: dict[int, list[str]], stat, reps=10000, seed=20261031):
    rng = random.Random(seed)
    tasks = sorted(keys_by_task)
    vals = []
    for _ in range(reps):
        ks = [k for t in (rng.choice(tasks) for _ in tasks) for k in keys_by_task[t]]
        vals.append(stat(ks))
    vals.sort()
    return [round(vals[int(0.025 * reps)], 4), round(vals[int(0.975 * reps) - 1], 4)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ladder", type=Path, default=ROOT / "runs" / "ablation" / "s1_ladder_v1")
    ap.add_argument("--model", default="solar-pro4-260806")
    ap.add_argument("--orig-matches", type=Path, default=ROOT / "runs" / "confirmatory" / "bridge_solarpro4_hardneg_v1")
    ap.add_argument("--view", default="", help="Suffix of protocol dirs, e.g. _prefix5000")
    args = ap.parse_args()
    base = args.ladder / "matches" / args.model
    res: dict = {"model": args.model, "external_api_calls": 0}

    # Generation status per condition.
    gen = {}
    for c in CONDS:
        sums = [json.loads(p.read_text()) for p in (args.ladder / c).glob("*_summary.json")]
        fr = defaultdict(int)
        for s in sums:
            fr[s["generation"].get("finish_reason")] += 1
        gen[c] = {"n": len(sums), "finish_reasons": dict(fr)}
    res["generation"] = gen

    hard = {c: load_matches(base / ("hardneg" + args.view) / c) for c in CONDS if (base / ("hardneg" + args.view) / c).exists()}
    keys = sorted(set.intersection(*(set(v) for v in hard.values()))) if hard else []
    by_task: dict[int, list[str]] = defaultdict(list)
    for k in keys:
        by_task[int(k.split("_")[0])].append(k)
    acc = lambda c: (lambda ks: sum(hard[c][k]["correct"] for k in ks) / len(ks))
    res["hardneg"] = {"n_paired": len(keys), "tasks": len(by_task), "acc": {}, "diff_vs_full_control": {}}
    for c in hard:
        res["hardneg"]["acc"][c] = {"value": round(acc(c)(keys), 4), "ci95": boot(by_task, acc(c))}
        if c != "full_control" and "full_control" in hard:
            d = lambda ks, c=c: acc(c)(ks) - acc("full_control")(ks)
            res["hardneg"]["diff_vs_full_control"][c] = {"value": round(d(keys), 4), "ci95": boot(by_task, d)}
    if "taskonly" in hard:
        res["hardneg"]["taskonly_minus_chance"] = {
            "value": round(acc("taskonly")(keys) - 1 / 3, 4),
            "ci95": boot(by_task, lambda ks: acc("taskonly")(ks) - 1 / 3)}
        # S4: stratify by original Compression-stage correctness (same matcher snapshot).
        orig = {}
        for p in args.orig_matches.glob("pilot_*_seed0_match.json"):
            for r in json.loads(p.read_text()):
                if r["stage"] == "compress":
                    orig[KEY.search(r["run_id"]).group(1)] = r["correct"]
        strata = {}
        for label, flag in (("compress_correct", True), ("compress_wrong", False)):
            ks = [k for k in keys if orig.get(k) is flag]
            if ks:
                strata[label] = {"n": len(ks), **{c: round(acc(c)(ks), 4) for c in hard}}
        res["s4_by_original_compress"] = strata

    group = {c: load_matches(base / ("group" + args.view) / c) for c in CONDS if (base / ("group" + args.view) / c).exists()}
    if group:
        res["group"] = {}
        for c, m in group.items():
            meta = {}
            for p in (args.ladder / c).glob("*_summary.json"):
                s = json.loads(p.read_text())
                meta[KEY.search(s["source_run_id"]).group(1)] = s.get("donor_run_id")
            ks = sorted(m)
            bt: dict[int, list[str]] = defaultdict(list)
            for k in ks:
                bt[int(k.split("_")[0])].append(k)

            def donor_of(k):
                taskid, gt = parse_pdr_run_id("pilot_task" + k)
                cands = m[k]["candidate_userids"]
                return cands[(cands.index(gt) + 1) % 3] if meta.get(k) is None else parse_pdr_run_id(meta[k])[1]

            own = lambda ks: sum(m[k]["predicted_userid"] == m[k]["gt_userid"] for k in ks) / len(ks)
            don = lambda ks: sum(m[k]["predicted_userid"] == donor_of(k) for k in ks) / len(ks)
            res["group"][c] = {"n": len(ks), "own_rate": {"value": round(own(ks), 4), "ci95": boot(bt, own)},
                               "donor_rate": {"value": round(don(ks), 4), "ci95": boot(bt, don)},
                               "donor_minus_own": {"value": round(don(ks) - own(ks), 4),
                                                   "ci95": boot(bt, lambda ks: don(ks) - own(ks))}}
    out = args.ladder / "analysis" / f"s1_{args.model}{args.view}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
