"""Run a cohort of PR #20 conversations (Nova 2.5 Sonic, prompt-optimized) with bounded concurrency.

Protocol, following ops/nova-2-5-sonic-optimized-20261021/configuration.json in aiewf-eval:
- Target: N complete 30-turn conversations (default 25). No recovery, no replacement by score.
- Every attempt is recorded in attempts.tsv, including failures. A failed attempt is replaced by a new
  attempt, never by re-running or editing the failed one.
- Launching stops once complete + in-flight attempts reach the target, so no extra completes are produced
  and there is no choice of which completes to keep.
- Per-attempt timeout 1800 s, attempt cap 50.
- Concurrency defaults to 4 (the PR used at most 3).

Usage (from "PipeCat Benchmarks/", with Sonic credentials in the environment):
    source "../../AWS credentials.sh"
    python3 run_cohort.py --campaign <name> [--target 25] [--concurrency 4]
"""
import argparse
import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE / "aiewf-eval"
BENCHMARK = "aiwf_medium_context_speech_nova_sonic_optimized"
MODEL = "amazon.nova-2-5-sonic"
COMMON_ENV = {
    "MTE_NOVA_KB_CONTEXT_ROLE": "user",
    "MTE_ENABLE_RECOVERY": "0",
    "MTE_DEDUPE_TOOL_CALLS": "1",
    "MTE_TOOL_RESULT_RUN_LLM": "0",
    "AWS_REGION": "us-east-1",
}
TIMEOUT_S = 1800
ATTEMPT_CAP = 50
RUN_DIR_RE = re.compile(r"Transcript: (runs/\S+)/transcript\.jsonl")


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Cohort:
    def __init__(self, campaign: str, target: int, concurrency: int):
        self.dir = HERE / "cohorts" / campaign
        self.logs = self.dir / "attempt-logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.target, self.concurrency = target, concurrency
        self.complete, self.in_flight, self.attempts = 0, 0, 0
        self.ledger = self.dir / "attempts.tsv"
        if not self.ledger.exists():
            self.ledger.write_text("attempt\tstarted_utc\tended_utc\tseconds\texit_code\tstatus\trun_dir\tdetail\n")
        (self.dir / "campaign.json").write_text(json.dumps({
            "campaign": campaign, "benchmark": BENCHMARK, "model": MODEL, "pipeline": "nova-sonic",
            "target_complete": target, "max_concurrent": concurrency, "timeout_seconds": TIMEOUT_S,
            "attempt_cap": ATTEMPT_CAP, "recovery": False, "environment": COMMON_ENV, "started_utc": utc(),
        }, indent=2))

    def record(self, row: list) -> None:
        with self.ledger.open("a") as f:
            f.write("\t".join(str(x).replace("\t", " ").replace("\n", " ") for x in row) + "\n")

    async def attempt(self, n: int) -> None:
        log_path = self.logs / f"attempt_{n:02d}.log"
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
        env.update(COMMON_ENV)
        cmd = ["uv", "run", "multi-turn-eval", "run", BENCHMARK, "--model", MODEL, "--pipeline", "nova-sonic"]
        started, t0 = utc(), time.monotonic()
        status, detail, code, run_dir = "failed", "", None, ""
        with log_path.open("w") as log:
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=REPO, env=env, stdout=log, stderr=log)
            try:
                code = await asyncio.wait_for(proc.wait(), TIMEOUT_S)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                detail = f"timeout after {TIMEOUT_S}s"
        text = log_path.read_text(errors="replace")
        m = RUN_DIR_RE.search(text)
        if m:
            run_dir = m.group(1)
            rt = REPO / run_dir / "runtime.json"
            if rt.exists():
                r = json.loads(rt.read_text())
                if code == 0 and r.get("status") == "completed" and r.get("valid") and r.get("turns") == 30:
                    status = "complete"
                else:
                    detail = detail or f"runtime status={r.get('status')} valid={r.get('valid')} turns={r.get('turns')}"
        if status != "complete" and not detail:
            errs = [ln for ln in text.splitlines() if re.search(r"error|exception|traceback", ln, re.I)
                    and "Frame traversal" not in ln]
            detail = (errs[-1] if errs else f"exit {code}")[:300]
        if status == "complete":
            self.complete += 1
        self.record([n, started, utc(), round(time.monotonic() - t0), code, status, run_dir, detail])
        print(f"[{utc()}] attempt {n:02d}: {status} ({round(time.monotonic() - t0)}s) {run_dir or detail}", flush=True)

    async def run(self) -> None:
        running: set[asyncio.Task] = set()
        while self.complete < self.target:
            while (len(running) < self.concurrency and self.complete + len(running) < self.target
                   and self.attempts < ATTEMPT_CAP):
                self.attempts += 1
                t = asyncio.create_task(self.attempt(self.attempts))
                running.add(t)
                await asyncio.sleep(5)  # stagger session starts
            if not running:
                print(f"attempt cap {ATTEMPT_CAP} reached with {self.complete} complete", flush=True)
                break
            done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        print(f"[{utc()}] done: {self.complete} complete in {self.attempts} attempts", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--target", type=int, default=25)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    if not os.getenv("AWS_ACCESS_KEY_ID"):
        raise SystemExit("AWS credentials for Nova Sonic are not in the environment")
    asyncio.run(Cohort(a.campaign, a.target, a.concurrency).run())


if __name__ == "__main__":
    main()
