# Cekura Benchmarking

Status: **prepared, not run.** No benchmark has been run and there are no results in this folder.

Goal: score the Nova 2.5 Sonic Pipecat bot (`../../Basic Integration/PipecatSonicIntegration.py`) with Cekura's
real-caller speech-to-speech benchmark, `s2s-human-bench`.

## What is set up
| Item | State |
|---|---|
| `cekura-bench/` clone | Cloned at `ed47d59` (git-ignored; re-create with `git clone https://github.com/cekura-ai/cekura-bench.git`) |
| `s2s-human-bench` environment | `uv sync --locked` done (Python 3.13, uv) |
| `s2s-human-bench` tests | `uv run --locked pytest`: 140 passed |
| Node.js (for the top-level Cekura runner) | Installed |

## What `s2s-human-bench` does
It does not call models. Cekura's platform runs the calls (recorded human callers, banking and healthcare
scenarios, 3 runs per model) and judges them. `s2s-human-bench site-export` then scores the **exported runs** and writes
the leaderboard data. Its config (`config/human-bench.json`) lists 24 models, including *Amazon Nova 2 Sonic*.
Nova 2.5 Sonic is not a row yet. Adding it means a new `models` entry whose `runs` names match the exported run folders.

## Still needed before anything can run
1. `CEKURA_API_KEY`, `projectId` and `catalogAgentId` for a project that holds the benchmark scenarios.
   Export the key in your terminal. Never commit it (`.env` is git-ignored).
2. Confirmation that the project has the real-caller (human recording) scenarios. The public README does not say
   how to launch them on your own agent.
3. A reachable bot. Cekura starts a session on a **Pipecat Cloud** deployment and both sides join a Daily room.
   That needs a Pipecat Cloud account, a Daily account, and a Daily-transport version of the bot (not written yet).
   Bedrock credentials would go in as a Pipecat Cloud secret.
4. The private `--tasks` and `--entities` files from Cekura. Without them, task and entity scoring are skipped.
5. Agreement on cost and time: roughly 1.5 to 3 hours per suite, using Cekura credits, Pipecat Cloud minutes
   and Bedrock tokens.

## Planned steps once unblocked
1. Build and deploy the Daily-transport bot to Pipecat Cloud.
2. Write `benchmark.config.json` and run `npm run benchmark -- --config benchmark.config.json` (dry run), review, then `--execute`.
3. Export the runs from Cekura, then `uv run --locked s2s-human-bench site-export --runs <dir> --public-s2s <website checkout> --out <dir>`.
4. Run `caller-check` to find calls where the test, not the model, failed.
5. Write a timestamped report with the date, model ID, voice, prompt text and hash, and Cekura config.
   Call transcripts and the private task and entity files stay out of git.
