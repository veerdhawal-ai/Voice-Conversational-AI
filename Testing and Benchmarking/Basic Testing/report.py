"""Compare the latest benchmark result for each backend and write results/report.md.

    python "Testing and Benchmarking/Basic Testing/report.py"            # latest result per backend
    python "Testing and Benchmarking/Basic Testing/report.py" a.json b.json   # specific result files
"""
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).parent / "results"


def latest(backend):
    files = sorted(RESULTS.glob(f"{backend}_*.json"))
    return files[-1] if files else None


def fmt(v, suffix=""):
    return "n/a" if v is None else f"{v}{suffix}"


def main():
    files = [Path(a) for a in sys.argv[1:]] or [f for f in (latest("strands"), latest("pipecat")) if f]
    if not files:
        sys.exit("No result files found. Run run_benchmark.py first.")
    runs = [json.loads(f.read_text()) for f in files]
    names = [f"{r['backend']} ({r['config'].get('model_id')})" for r in runs]

    lines = ["# Voice benchmark report", "", "Result files: " + ", ".join(f"`{f.name}`" for f in files), ""]
    lines += ["## Summary", "", "| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(runs)]
    rows = [
        ("Turns passed", lambda s: f"{s['passed']}/{s['turns']}"),
        ("Errors / timeouts", lambda s: s["errors"]),
        ("Tool-call accuracy", lambda s: fmt(s["tool_accuracy"])),
        ("Mean word error rate", lambda s: fmt(s["mean_wer"])),
        ("Time to first audio p50", lambda s: fmt(s["ttfa_p50_s"], " s")),
        ("Time to first audio p95", lambda s: fmt(s["ttfa_p95_s"], " s")),
        ("Mean response length (words)", lambda s: fmt(s["mean_response_words"])),
    ]
    for label, fn in rows:
        lines.append(f"| {label} | " + " | ".join(str(fn(r["summary"])) for r in runs) + " |")

    lines += ["", "## Per scenario", "", "| Scenario | Backend | Pass | TTFA | WER | Tools called | Words | Response |", "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        for t in r["turns"]:
            ok = "yes" if (t["tool_ok"] is not False and t["content_ok"] is not False and t["brevity_ok"] is not False
                           and not t["error"] and not t["timed_out"] and t["ttfa_s"] is not None) else "NO"
            resp = t["response_text"].replace("|", "/")[:90]
            lines.append(f"| {t['scenario']} | {t['backend']} | {ok} | {fmt(t['ttfa_s'], ' s')} | {fmt(t['wer'])} | "
                         f"{', '.join(t['tools_called']) or '-'} | {t['response_words']} | {resp} |")
    out = RESULTS / "report.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
