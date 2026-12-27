"""Judge, analyze and aggregate a cohort produced by run_cohort.py.

For every complete attempt in cohorts/<campaign>/attempts.tsv:
  1. Judge it with the repo's own judge on Bedrock (judge_on_bedrock.py), unless already judged.
  2. Run the repo's waveform analyzer (scripts/analyze_turn_metrics.py --json), unless already done.
Then aggregate the way the PR #20 report does: pooled turns, a 95% conversation-bootstrap interval
(20,000 draws, seed 20261018), and waveform latency pooled over turns.

Usage (from "PipeCat Benchmarks/"):
    python3 score_cohort.py --campaign <name> [--judge-concurrency 4]
"""
import argparse
import asyncio
import csv
import json
import os
import random
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE / "aiewf-eval"
DIMS = ["tool_use_correct", "instruction_following", "kb_grounding", "turn_taking"]
CA = REPO / ".venv/lib/python3.13/site-packages/certifi/cacert.pem"


def complete_runs(cohort: Path) -> list[dict]:
    with (cohort / "attempts.tsv").open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    return rows


async def judge(run_dir: str, sem: asyncio.Semaphore, logs: Path) -> None:
    if (REPO / run_dir / "claude_summary.json").exists():
        return
    async with sem:
        log = logs / f"judge_{Path(run_dir).name}.log"
        with log.open("w") as fh:
            p = await asyncio.create_subprocess_exec(
                sys.executable, str(HERE / "judge_on_bedrock.py"), run_dir, cwd=HERE, stdout=fh, stderr=fh)
            code = await p.wait()
        ok = (REPO / run_dir / "claude_summary.json").exists()
        print(f"judged {Path(run_dir).name}: {'ok' if ok else f'FAILED (exit {code}), see {log.name}'}", flush=True)


def analyze(run_dir: str) -> dict | None:
    out = REPO / run_dir / "turn_metrics.json"
    if not out.exists():
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
        env["SSL_CERT_FILE"] = str(CA)
        r = subprocess.run(["uv", "run", "python", "scripts/analyze_turn_metrics.py", run_dir, "--json"],
                           cwd=REPO, env=env, capture_output=True, text=True)
        start = r.stdout.find("{")
        if r.returncode != 0 or start < 0:
            print(f"analysis FAILED for {Path(run_dir).name}: {r.stderr.strip()[-300:]}", flush=True)
            return None
        out.write_text(r.stdout[start:])
    return json.loads(out.read_text())


def pct(values: list[float], p: float) -> float:
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def bootstrap(convs: list[tuple[int, int]], draws: int = 20000, seed: int = 20261018) -> tuple[float, float]:
    rng = random.Random(seed)
    rates = []
    for _ in range(draws):
        sample = [convs[rng.randrange(len(convs))] for _ in convs]
        rates.append(100 * sum(s[0] for s in sample) / sum(s[1] for s in sample))
    return pct(rates, 2.5), pct(rates, 97.5)


def aggregate(cohort: Path, rows: list[dict]) -> dict:
    complete = [r for r in rows if r["status"] == "complete"]
    convs, dims = [], {d: 0 for d in DIMS}
    per_conv, failing = [], []
    non_tool, tool, all_v2v, pads = [], [], [], []
    judge_cost, analysis_missing = 0.0, []
    for r in complete:
        rd = REPO / r["run_dir"]
        s = json.loads((rd / "claude_summary.json").read_text())
        tp = s["turn_pass"]
        convs.append((tp["count"], tp["total"]))
        for d in DIMS:
            dims[d] += s["claude_passes"][d]
        judge_cost += s.get("judge_cost_usd") or 0
        per_conv.append({"attempt": int(r["attempt"]), "run_dir": r["run_dir"], "strict": f"{tp['count']}/{tp['total']}"})
        for line in (rd / "claude_judged.jsonl").read_text().splitlines():
            j = json.loads(line)
            bad = [k for k, v in j["scores"].items() if v is False]
            if bad:
                failing.append({"attempt": int(r["attempt"]), "turn": j["turn"], "failed": bad,
                                "reason": j.get("claude_reasoning", "")[:400]})
        tm = rd / "turn_metrics.json"
        if not tm.exists():
            analysis_missing.append(r["run_dir"])
            continue
        for t in json.loads(tm.read_text())["turns"]:
            v = t.get("wav_v2v_ms")
            if v is None:
                continue
            all_v2v.append(v)
            (tool if t["has_tool_call"] else non_tool).append(v)
            if t.get("silent_pad_silero_ms") is not None:
                pads.append(t["silent_pad_silero_ms"])
    passes, total = sum(c[0] for c in convs), sum(c[1] for c in convs)
    lo, hi = bootstrap(convs) if convs else (None, None)
    return {
        "attempts": len(rows), "complete": len(complete),
        "failed_attempts": [r for r in rows if r["status"] != "complete"],
        "strict_passes": passes, "turns": total, "strict_rate": round(100 * passes / total, 2) if total else None,
        "ci95": [round(lo, 1), round(hi, 1)] if convs else None,
        "dimension_passes": dims,
        "latency_ms": {
            "samples": len(all_v2v),
            "all_p50": pct(all_v2v, 50) if all_v2v else None, "all_p95": pct(all_v2v, 95) if all_v2v else None,
            "non_tool_median": statistics.median(non_tool) if non_tool else None,
            "non_tool_max": max(non_tool) if non_tool else None, "non_tool_n": len(non_tool),
            "tool_mean": round(statistics.mean(tool)) if tool else None, "tool_n": len(tool),
            "silence_pad_mean": round(statistics.mean(pads)) if pads else None,
        },
        "analysis_missing": analysis_missing,
        "judge_cost_usd": round(judge_cost, 4),
        "conversations": per_conv, "failing_turns": failing,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--judge-concurrency", type=int, default=4)
    a = ap.parse_args()
    cohort = HERE / "cohorts" / a.campaign
    rows = complete_runs(cohort)
    done = [r["run_dir"] for r in rows if r["status"] == "complete"]
    logs = cohort / "judge-logs"
    logs.mkdir(exist_ok=True)
    sem = asyncio.Semaphore(a.judge_concurrency)
    await asyncio.gather(*(judge(rd, sem, logs) for rd in done))
    for rd in done:
        analyze(rd)
    unjudged = [rd for rd in done if not (REPO / rd / "claude_summary.json").exists()]
    if unjudged:
        raise SystemExit(f"{len(unjudged)} runs could not be judged: {unjudged}")
    agg = aggregate(cohort, rows)
    (cohort / "aggregate.json").write_text(json.dumps(agg, indent=2))
    print(json.dumps({k: v for k, v in agg.items() if k not in ("conversations", "failing_turns")}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
