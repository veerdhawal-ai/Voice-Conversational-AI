# Basic Testing

Headless test harness for the two Nova 2.5 Sonic voice bots in `../Basic Integration/`
(`StrandsSonicIntegration.py` and `PipecatSonicIntegration.py`). No mic or speakers needed.

## How it works
1. Each utterance in `scenarios.json` is synthesized with the macOS `say` voice (cached in `.audio_cache/`).
2. The audio streams to Nova Sonic in real time as 16 kHz PCM, followed by 2 s of silence so endpointing fires.
3. The harness records the user transcript, tool calls, assistant text and audio timing, then scores the turn.
4. Every turn uses a fresh session, so one turn cannot affect another.

The harness imports the system prompt, tools and model ID straight from the two scripts, so it tests the
code you ship. Inference settings (temperature 0.7, top_p 0.95, max tokens 1024) and the voice are rebuilt
in the harness to match the scripts. Change them there if you change the scripts.

## Run
From the repo root:
```
source "AWS credentials.sh"

source .venv-sonic25/bin/activate
python "Testing and Benchmarking/Basic Testing/run_benchmark.py" --backend strands --runs 3

source .venv-pipecat/bin/activate
python "Testing and Benchmarking/Basic Testing/run_benchmark.py" --backend pipecat --runs 3

python "Testing and Benchmarking/Basic Testing/report.py"      # side-by-side table -> results/report.md
```
Useful flags: `--only tool_joke brevity`, `--sensitivity HIGH`, `--voice matthew`,
`--model-id amazon.nova-2-sonic-v1:0` (Nova 2 baseline), `--scenarios my_scenarios.json`.

## Metrics
| Metric | Meaning |
|---|---|
| TTFA | Time from the end of the user's speech to the first output audio. It includes the server's endpointing delay, so it depends on `--sensitivity`. |
| WER | Word error rate of Sonic's transcript against the spoken text. |
| Tool accuracy | The expected tool was called, or no tool was called when none is expected. |
| content / brevity | Optional per-scenario checks: `expect_contains` words and `max_sentences`. |

## Adding scenarios
Add an entry to `scenarios.json`: `id`, `utterance`, `expect_tool` (tool name or `null`), and optionally
`expect_contains` (list of lowercase words) and `max_sentences`.

## Caveats
- The user audio is synthetic speech, so WER is near zero. It says nothing about accents or noisy audio.
- `end_conversation` is recorded but does not stop the session.
- Pipecat needs an initial turn to start. The harness primes it with "Say only the single word Ready" and
  strips that word from the first response, because Pipecat delivers Nova's text one turn late.
- Pipecat marks a response complete after 2.5 s without output; Strands uses Sonic's response-stop event.
- `results/` holds the published benchmark runs (JSON per run plus `report.md`); `.audio_cache/` is git-ignored.
- Requires macOS (`say`) and AWS credentials with Bedrock access to `amazon.nova-2-5-sonic`.
