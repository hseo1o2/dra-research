# DRA-PULSE: Tracing Persona Recoverability Across Stages of a Deep Research Agent

**Does a personalized report imply a personalized research process?**
DRA-PULSE instruments a multi-stage deep research agent (Planning → Search → Compression → Writing) and asks, at every stage, whether a separate LLM can still tell *which user* the intermediate artifact was produced for. It then regenerates only the final report with the upstream notes held fixed, to separate two routes by which a report can look personalized: notes carried from earlier stages, and the profile handed directly to the Writer.

Presented at the **KAIA 2026 Fall Conference** (Korean Artificial Intelligence Association), full-paper track. Single author: Hyeonseo Jang.

![Pipeline and the two routes into the Writer](docs/figures/pipeline_overview.png)

## Key results

**1. Persona signal drops at Search and returns at Writing.** On 120 reports (20 PDR-Bench query groups × 3 personas × 2 seeds), a matcher choosing among three personas with similar preferences reaches 0.808 → 0.550 → 0.592 → 0.800 (Acc@1, chance 0.333). Of the 32 runs matched at Planning but missed at Search, 24 are matched again at Writing. The shape replicates with a second matcher, random or task-shared candidate sets, 2 or 5 candidates, and a newer matcher snapshot.

![Stage-wise attribution](docs/figures/stage_trajectory.png)

**2. The Writer's direct profile input drives the final attribution.** Regenerating only the final report (60 runs, notes frozen):
- Notes alone, with no brief or profile, still give 0.683, above chance under both matchers after Bonferroni adjustment.
- Giving the Writer *another* persona's profile shifts attribution to that persona: 0.600 to the profile donor vs. 0.217 to the source persona (difference +0.383, Bonferroni-adjusted 98.3% CI [0.150, 0.600]).
- Both effects hold with a second writer model (gpt-4.1-mini). Hypotheses were fixed before generation.

![Writer-input conditions](docs/figures/writer_input_accuracy.png)
![Attribution under a conflicting profile](docs/figures/conflicting_profile_shares.png)

**3. Why Search loses the persona.** Executed search queries keep few persona tokens: overlap with the profile falls from 0.068 in Planning briefs to 0.008 in queries, across identity, interests, goals/constraints, and decision style.

![Persona features in briefs vs. queries](docs/figures/search_feature_retention.png)

**4. Notes do carry signal when no profile is given.** In an interleaved rerun without any profile, task + notes vs. task alone: Solar Pro 4 0.667 vs. 0.350 (+0.317, 98.75% CI [0.150, 0.483]); GPT-5.4-nano 0.633 vs. 0.383 (+0.250, [0.067, 0.433]). With the profile present, removing notes shows no reliable change.

Attribution here is a **diagnostic of input dependence, not a validated measure of personalization quality**.

## What this repository implements

- **Stage instrumentation (DRATracer)** for LangChain `open_deep_research`: captures all four stage artifacts from one run, resolves concurrent researcher subgraphs, and records prompt hashes plus a query/source ledger.
- **Controlled search adapter** (Serper): per-report query and URL caps, failure/rejection ledger, global hard stop.
- **N-way LLM matcher** (Solar Pro / Solar Pro 4 snapshot, GPT-5.4-nano) with deterministic candidate shuffling and **hard-negative candidate construction** by preference similarity.
- **Shortcut controls**: BM25 and embedding baselines, artifact-, candidate-, and dual-side identity masking, shuffled-preference intervention, prompt ablation, candidate-set size and protocol sensitivity.
- **Writer-only regeneration** from frozen notes with brief/profile slots removed or swapped (`write_only_ladder.py`), plus notes-removal and same-batch reruns.
- **Analysis**: paired, task-cluster bootstrap intervals (10,000 resamples over query groups), Bonferroni families, leave-one-group-out sensitivity, cost and token accounting for every run.

Scale: 120 full agent runs (≈128k input / 28k output tokens and 7 searches per run), 480 stage-level matcher decisions per matcher, and several hundred additional Writer regenerations and matcher calls for the interventions.

## Repository structure

```
scripts/
  batch_runner.py, dry_run.py       # DRATracer artifact generation (open_deep_research)
  serper_adapter.py                 # Capped, logged Serper search adapter
  candidate_protocol.py             # Hard-negative candidate set construction
  llm_matcher.py                    # N-way matcher (Solar Pro / GPT-5.4-nano)
  baseline_matcher.py               # BM25, embedding, random baselines
  run_*.py                          # Shortcut-control experiments
  write_only_ladder.py, match_s1.py, analyze_s1_ladder.py
                                    # Writer-input intervention: generation, matching, analysis
  run_notes_removal.py, notes_nano_replication.py, notes_samebatch.py, analyze_notes_removal.py
                                    # Notes-removal experiments (initial, 2nd matcher, interleaved rerun)
  kaia_nohuman_followup.py          # Leave-one-group-out sensitivity, audited request preparation
  analyze_*.py, compute_ablation_cis.py
                                    # Offline analyses and bootstrap intervals
  plot_*.py                         # Figures
runs/
  confirmatory/                     # 120 main runs, matches, baselines, controls, bridge, random candidates
  ablation/                         # Shortcut controls, Writer-input ladder, notes-removal runs
docs/figures/                       # README figures
tests/                              # Offline unit tests (no API calls)
```

## Reproducing

```bash
pip install openai upstage tiktoken numpy scipy scikit-learn rank-bm25 spacy matplotlib
python -m spacy download en_core_web_sm
```

Put the PDR-Bench release under `data/pdr-bench/` (persona file: `data/pdr-bench/persona_data/personas_en.jsonl`) and the pinned `open_deep_research` checkout under `open_deep_research/`; both are git-ignored.

All committed results can be re-analyzed **without API calls**. Analysis outputs such as `runs/ablation/*/analysis.json` are already committed and written exclusively, so move an existing file aside before recomputing it.

```bash
python scripts/analyze_matches.py --match-dir runs/confirmatory/matches_hardneg_v1 \
  --run-dir runs/confirmatory --output-dir /tmp/dra_analysis      # stage-wise Acc@1 with bootstrap CIs
python scripts/analyze_s1_ladder.py --ladder runs/ablation/s1_ladder_v1   # Writer-input intervention
python -m scripts.notes_samebatch --analyze                                # interleaved notes rerun
python -m pytest -q                                                        # offline tests
```

**Paid API calls.** Agent generation (`batch_runner.py`) and the intervention scripts (`write_only_ladder.py`, `match_s1.py`, `run_notes_removal.py`, `notes_*.py`) are dry-run by default and only call providers with an explicit `--execute` flag (some also require `DRA_ALLOW_EXTERNAL_API=1`). The original matcher scripts (`llm_matcher.py`, `run_*_masked.py`) call the matcher API directly when keys are set. Keys go in `.env`:

```
UPSTAGE_API_KEY=...   # Solar Pro matcher
OPENAI_API_KEY=...    # GPT-5.4-nano matcher, gpt-4.1-mini writer
SERPER_API_KEY=...    # web search
GEMINI_API_KEY=...    # agent backbone (Gemini 3.6 Flash)
```

The agent is LangChain `open_deep_research` pinned at commit `9fe9713feeb39029e0955d410bcebcb8b0285944` (the upstream repository was archived in August 2026). Install it separately under `open_deep_research/`.

## Limitations

One agent pipeline and 20 query groups; seeds are not independent tasks. The hard-negative construction carries a candidate-only prior (0.450), so analyses focus on paired stage changes. 74 of the 120 original reports end before a Sources section because of the 8,192-token output budget, and many regenerated reports also hit the cap; a first-5,000-character view is reported alongside. Personalization quality was not evaluated by humans, and raw search pages were not stored, so Compression could not be replayed from its original evidence.

## Data and license

- Code: MIT (see `LICENSE`).
- Task specifications and persona profiles come from [PDR-Bench](https://github.com/OPPO-PersonalAI/PersonalizedDeepResearchBench) (Apache-2.0); please cite it if you use them.
- Generated artifacts and analysis outputs in `runs/`: CC BY 4.0.

## Citation

```
Hyeonseo Jang. DRA-PULSE: Tracing Persona Recoverability Across Stages of a Deep Research Agent.
KAIA 2026 Fall Conference, Korean Artificial Intelligence Association, 2026.
```
