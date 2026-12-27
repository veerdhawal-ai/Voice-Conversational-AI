"""Render one judged conversation as an HTML page: every turn, its scores, and the judge's reasoning.
Failed turns and failed scores are shown in red, with expected versus observed side by side.

    python3 render_conversation.py results/cohort-nova25-optimized-20261224-c4/conversations/attempt_04
    (writes conversation.html in that folder)
"""
import html
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TURNS_PY = HERE / "aiewf-eval" / "benchmarks" / "_shared" / "turns.py"
DIMS = [("tool_use_correct", "Tool use"), ("instruction_following", "Instruction"),
        ("kb_grounding", "KB grounding"), ("turn_taking", "Turn-taking")]
STRICT = ("tool_use_correct", "instruction_following", "kb_grounding")


def load_turns():
    spec = importlib.util.spec_from_file_location("turns", TURNS_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.turns


def calls_text(calls) -> str:
    if not calls:
        return "none"
    if isinstance(calls, dict):
        calls = [calls]
    return "<br>".join(f"<code>{html.escape(c['name'])}({html.escape(json.dumps(c.get('args', {})))})</code>"
                       for c in calls)


def main(folder: Path) -> Path:
    turns = load_turns()
    judged = [json.loads(l) for l in (folder / "claude_judged.jsonl").read_text().splitlines()]
    summary = json.loads((folder / "claude_summary.json").read_text())
    run_dir = (folder / "run_dir.txt").read_text().strip() if (folder / "run_dir.txt").exists() else folder.name
    tp = summary["turn_pass"]
    passes = summary["claude_passes"]

    rows = []
    for j in judged:
        t, exp = j["turn"], turns[j["turn"]]
        scores = j["scores"]
        strict_ok = all(scores[d] for d in STRICT)
        cls = "fail" if not strict_ok else ("warn" if not scores.get("turn_taking", True) else "")
        badges = "".join(
            f'<span class="badge {"bad" if not scores.get(d, True) else "good"}">{label}</span>' for d, label in DIMS)
        rows.append(f"""
<tr class="{cls}">
  <td class="num">{t}</td>
  <td>{'<b class="red">FAIL</b>' if not strict_ok else 'pass'}<div class="badges">{badges}</div></td>
  <td><b>User:</b> {html.escape(j['user_text'])}</td>
  <td><div class="label">Expected (golden)</div>{html.escape(exp.get('golden_text', ''))}
      <div class="label">Expected tool</div>{calls_text(exp.get('required_function_call'))}</td>
  <td><div class="label">Observed (assistant)</div>{html.escape(j['assistant_text'])}
      <div class="label">Observed tools</div>{calls_text(j.get('tool_calls'))}</td>
  <td class="{'red' if not strict_ok else ''}">{html.escape(j.get('claude_reasoning', ''))}</td>
</tr>""")

    failed = [j for j in judged if not all(j["scores"][d] for d in STRICT)]
    page = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Judged conversation {html.escape(folder.name)}</title>
<style>
 body {{ font: 14px -apple-system, Helvetica, Arial, sans-serif; margin: 24px; color: #222; }}
 h1 {{ font-size: 20px; margin-bottom: 4px; }}
 .meta {{ color: #555; margin-bottom: 16px; }}
 table {{ border-collapse: collapse; width: 100%; table-layout: fixed; }}
 th, td {{ border: 1px solid #ddd; padding: 8px; vertical-align: top; }}
 th {{ background: #f4f4f4; text-align: left; position: sticky; top: 0; }}
 col.n {{ width: 3%; }} col.s {{ width: 11%; }} col.u {{ width: 16%; }} col.e {{ width: 24%; }}
 col.o {{ width: 24%; }} col.r {{ width: 22%; }}
 tr.fail td {{ background: #fdecea; border-color: #f5b7b1; }}
 tr.warn td {{ background: #fff8e1; }}
 .red {{ color: #c0392b; }}
 .label {{ font-size: 11px; text-transform: uppercase; color: #888; margin-top: 6px; }}
 .badge {{ display: inline-block; font-size: 11px; padding: 1px 6px; margin: 2px 2px 0 0; border-radius: 8px; }}
 .badge.good {{ background: #e8f5e9; color: #2e7d32; }}
 .badge.bad {{ background: #c0392b; color: #fff; }}
 .num {{ text-align: center; font-weight: bold; }}
 code {{ font-size: 12px; word-break: break-word; }}
 .totals span {{ margin-right: 18px; }}
</style></head><body>
<h1>Nova 2.5 Sonic, prompt-optimized: judged conversation ({html.escape(folder.name)})</h1>
<div class="meta">Run <code>{html.escape(run_dir)}</code> &middot; judge {html.escape(summary.get('judge_model', ''))},
 effort {html.escape(str(summary.get('judge_effort')))}, thinking {html.escape(str(summary.get('judge_thinking')))}
 &middot; judged {html.escape(summary.get('judged_at', ''))}</div>
<div class="totals">
 <span><b>Strict pass:</b> {'<b class="red">' if tp['count'] < tp['total'] else '<b>'}{tp['count']}/{tp['total']}</b></span>
 <span>Tool use {passes['tool_use_correct']}/30</span><span>Instruction {passes['instruction_following']}/30</span>
 <span>KB grounding {passes['kb_grounding']}/30</span><span>Turn-taking {passes['turn_taking']}/30</span>
 <span class="red">Failed turns: {', '.join(str(j['turn']) for j in failed) or 'none'}</span>
</div>
<p>A turn passes strict when tool use, instruction following and KB grounding are all true. Turn-taking comes from the
audio analysis and is reported separately (yellow rows). Failed turns are red; failed scores are red badges.</p>
<table><colgroup><col class="n"><col class="s"><col class="u"><col class="e"><col class="o"><col class="r"></colgroup>
<tr><th>#</th><th>Result</th><th>User said</th><th>Expected</th><th>Observed</th><th>Judge's reasoning</th></tr>
{''.join(rows)}
</table></body></html>"""
    out = folder / "conversation.html"
    out.write_text(page)
    print(f"{out}  (strict {tp['count']}/{tp['total']}, failed turns: {[j['turn'] for j in failed]})")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]).resolve())
