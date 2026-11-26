"""S3: deterministic provenance of persona-specific phrasing (no API calls).

For each run, persona-specific word 3-grams are those in the GT persona block
but not in the task text or the other two personas of the task group. We then
ask, per artifact, which of them appear, and whether a Writing-stage hit was
also present in the compressed findings (evidence channel) or only in the
profile/brief (re-access channel). Lexical overlap is a conservative proxy:
paraphrased persona signal is invisible to it.

Usage:
  python scripts/analyze_s3_provenance.py --out runs/confirmatory/analysis_s3_provenance
  python scripts/analyze_s3_provenance.py --ladder runs/ablation/s1_ladder_v1 --out ...
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORD = re.compile(r"[a-z0-9]+")


def grams(text: str, n: int = 3) -> set[tuple[str, ...]]:
    w = WORD.findall(text.lower())
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def persona_block(query: str) -> str:
    return query.split("User Persona:", 1)[1] if "User Persona:" in query else ""


def findings_text(art: dict) -> str:
    return "\n".join(b.get("compressed_research") or "" for b in art.get("compressed_research") or [])


def specific_grams(task: dict, userid: str) -> set:
    q = {e["gt_userid"]: e["query"] for e in task["experiments"]}
    own = grams(persona_block(q[userid]))
    others = set().union(*(grams(persona_block(q[u])) for u in task["personas_n3"] if u != userid))
    return own - grams(task["task"]) - others


def analyze(art: dict, task: dict, gt: str, donor: str | None) -> dict:
    own = specific_grams(task, gt)
    rep, fin, brief = grams(art.get("final_report") or ""), grams(findings_text(art)), grams(art.get("research_brief") or "")
    hits = own & rep
    row = {
        "own_specific_grams": len(own),
        "brief_hits": len(own & brief),
        "findings_hits": len(own & fin),
        "report_hits": len(hits),
        "report_hits_in_findings": len(hits & fin),
        "report_hits_profile_only": len(hits - fin - brief),
        "report_hits_brief_not_findings": len((hits & brief) - fin),
    }
    if donor:
        d = specific_grams(task, donor)
        row["donor_report_hits"] = len(d & rep)
        row["donor_findings_hits"] = len(d & fin)
    return row


def main() -> int:
    from scripts.candidate_protocol import parse_pdr_run_id

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ladder", type=Path, default=None, help="EXP-024 output root; default analyzes originals")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    manifest = json.loads((ROOT / "manifest.json").read_text())
    tasks = {int(t["taskid"]): t for t in manifest["pdr_bench"]["confirmatory"]}

    if args.ladder:
        paths = sorted(args.ladder.glob("*/ablation_*_artifacts.json"))
    else:
        paths = sorted((ROOT / "runs" / "confirmatory").glob("pilot_*_artifacts.json"))
    rows = []
    for p in paths:
        art = json.loads(p.read_text())
        run_id = p.name.replace("_artifacts.json", "")
        taskid, gt = parse_pdr_run_id(run_id)
        meta = art.get("write_only_meta") or {}
        cond = meta.get("condition", "original")
        donor = None
        if meta.get("donor_run_id"):
            donor = parse_pdr_run_id(meta["donor_run_id"])[1]
        elif cond == "original":
            g = tasks[taskid]["personas_n3"]
            donor = g[(g.index(gt) + 1) % 3]
        rows.append({"run_id": run_id, "condition": cond, "taskid": taskid, "gt": gt,
                     **analyze(art, tasks[taskid], gt, donor)})

    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "s3_rows.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
        w.writeheader()
        w.writerows(rows)

    summary = {"external_api_calls": 0, "proxy": "persona-specific word 3-gram overlap", "by_condition": {}}
    for cond in sorted({r["condition"] for r in rows}):
        rs = [r for r in rows if r["condition"] == cond]
        tot_hits = sum(r["report_hits"] for r in rs)
        summary["by_condition"][cond] = {
            "n": len(rs),
            "mean_specific_grams": round(st.mean(r["own_specific_grams"] for r in rs), 1),
            "share_runs_with_report_hit": round(sum(r["report_hits"] > 0 for r in rs) / len(rs), 3),
            "share_runs_with_findings_hit": round(sum(r["findings_hits"] > 0 for r in rs) / len(rs), 3),
            "share_runs_with_brief_hit": round(sum(r["brief_hits"] > 0 for r in rs) / len(rs), 3),
            "mean_report_hits": round(st.mean(r["report_hits"] for r in rs), 2),
            "pooled_report_hits": tot_hits,
            "pooled_share_report_hits_in_findings": round(sum(r["report_hits_in_findings"] for r in rs) / tot_hits, 3) if tot_hits else None,
            "pooled_share_report_hits_profile_only": round(sum(r["report_hits_profile_only"] for r in rs) / tot_hits, 3) if tot_hits else None,
            "mean_donor_report_hits": round(st.mean(r.get("donor_report_hits", 0) for r in rs), 2),
        }
    (args.out / "s3_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
