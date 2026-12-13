"""Run the voice benchmark against one implementation.

Run from the repo root with the venv that matches the backend:
    source "AWS credentials.sh"
    source .venv-sonic25/bin/activate  && python "Testing and Benchmarking/Basic Testing/run_benchmark.py" --backend strands
    source .venv-pipecat/bin/activate  && python "Testing and Benchmarking/Basic Testing/run_benchmark.py" --backend pipecat
Then compare:  python "Testing and Benchmarking/Basic Testing/report.py"

Each scenario is synthesized with the macOS `say` voice, streamed to Nova Sonic in real time as
16 kHz PCM, and scored. Every turn uses a fresh session so earlier turns cannot affect later ones.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "backends"))

import common  # noqa: E402


def make_backend(name, args):
    if name == "strands":
        from backends.strands_backend import StrandsBackend as B
    else:
        from backends.pipecat_backend import PipecatBackend as B
    return B(args.sensitivity, args.voice, args.model_id, args.timeout)


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["strands", "pipecat"], required=True)
    ap.add_argument("--runs", type=int, default=1, help="repetitions per scenario (default 1)")
    ap.add_argument("--only", nargs="*", help="scenario ids to run (default: all)")
    ap.add_argument("--sensitivity", default="LOW", choices=["LOW", "MEDIUM", "HIGH"],
                    help="Nova endpointing sensitivity (the bots use LOW)")
    ap.add_argument("--voice", default="tiffany", help="Nova output voice (the bots use tiffany)")
    ap.add_argument("--model-id", default=None, help="override model id, e.g. amazon.nova-2-sonic-v1:0 for a baseline")
    ap.add_argument("--timeout", type=float, default=40, help="seconds to wait for a response")
    ap.add_argument("--scenarios", type=Path, default=None, help="alternate scenarios.json")
    args = ap.parse_args()

    spec = common.load_scenarios(args.scenarios)
    scenarios = [s for s in spec["scenarios"] if not args.only or s["id"] in args.only]
    backend = make_backend(args.backend, args)
    print(f"Backend: {args.backend}  config: {backend.config()}")
    print(f"{len(scenarios)} scenario(s) x {args.runs} run(s)\n")

    results = []
    for scenario in scenarios:
        pcm = common.synth_pcm(scenario["utterance"], spec.get("voice", "Samantha"))
        for run in range(1, args.runs + 1):
            r = await backend.run_turn(scenario, run, pcm)
            r.score(scenario)
            results.append(r)
            status = "PASS" if r.passed() else "FAIL"
            ttfa = f"{r.ttfa_s:.2f}s" if r.ttfa_s is not None else "n/a"
            print(f"[{status}] {scenario['id']:<13} run {run}  ttfa={ttfa:<7} wer={r.wer}  "
                  f"tools={r.tools_called or '-'}  words={r.response_words}"
                  + (f"  ERROR={r.error}" if r.error else "") + ("  TIMEOUT" if r.timed_out else ""))

    s = common.summarize(results)
    print(f"\nPassed {s['passed']}/{s['turns']}  tool accuracy={s['tool_accuracy']}  mean WER={s['mean_wer']}  "
          f"TTFA p50={s['ttfa_p50_s']}s p95={s['ttfa_p95_s']}s")
    path = common.save_results(args.backend, {**backend.config(), "runs": args.runs}, results)
    print(f"Saved {path}")


if __name__ == "__main__":
    asyncio.run(main())
