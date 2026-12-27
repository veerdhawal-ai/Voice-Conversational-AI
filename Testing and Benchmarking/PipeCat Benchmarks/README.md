# PipeCat Benchmarks

A reproduction of [kwindla/aiewf-eval PR #20](https://github.com/kwindla/aiewf-eval/pull/20), which benchmarks
**Nova 2.5 Sonic** (`amazon.nova-2-5-sonic`) with a prompt-optimized policy on the AI Engineer World's Fair
speech-to-speech benchmark. The harness runs Sonic through Pipecat.

**Latest result** (`REPORT_20261227T010552Z.md`), 25 conversations:

| | This run | PR #20 |
|---|---|---|
| Strict pass | 96.7% (725/750), 95% interval 95.6–97.7% | 97.7% (733/750), 96.5–98.8% |

The intervals overlap, so strict quality reproduces.

**Worked example:** [`attempt_04/conversation.html`](results/cohort-nova25-optimized-20261224-c4/conversations/attempt_04/conversation.html)
shows one judged conversation: all 30 turns with expected versus observed answers and tool calls, the four
scores, and the judge's reasoning. Failed turns (4, 24 and 29) are in red.

**[Open the example in your browser](https://raw.githack.com/veerdhawal-ai/Voice-Conversational-AI/main/Testing%20and%20Benchmarking/PipeCat%20Benchmarks/results/cohort-nova25-optimized-20261224-c4/conversations/attempt_04/conversation.html)**

GitHub shows HTML files as source, so that link goes through raw.githack, which serves the page as a web page.
[htmlpreview](https://htmlpreview.github.io/?https://github.com/veerdhawal-ai/Voice-Conversational-AI/blob/main/Testing%20and%20Benchmarking/PipeCat%20Benchmarks/results/cohort-nova25-optimized-20261224-c4/conversations/attempt_04/conversation.html)
is an alternative. To render another conversation:
`python3 render_conversation.py results/cohort-nova25-optimized-20261224-c4/conversations/attempt_NN`.

## Files
| File | What it is |
|---|---|
| `REPORT_*.md` | Timestamped reports. `REPORT_20261227T010552Z.md` is the full cohort; the earlier ones cover the first single conversation |
| `results/` | Per-conversation transcripts, judge scores and reasoning, waveform metrics, and the cohort aggregate |
| `run_cohort.py` | Runs N complete conversations with bounded concurrency, following the PR's protocol |
| `score_cohort.py` | Judges every conversation, runs the waveform analysis, and aggregates with a conversation-bootstrap interval |
| `judge_on_bedrock.py` | Runs the repo's own judge against Opus 5.5 on Amazon Bedrock instead of the Anthropic API |
| `render_conversation.py` | Renders one judged conversation as an HTML page, with failed turns in red |
| `run_pr20_benchmark.sh` | Clones the repo at the PR head and runs one conversation |

The `aiewf-eval/` clone, the recordings (`conversation.wav`, about 46 MB each), run logs and scratch files are git-ignored.

## Run
From this folder:
```
source "../../AWS credentials.sh"                                     # Bedrock access to amazon.nova-2-5-sonic
python3 run_cohort.py --campaign <name> --target 25 --concurrency 3   # about 8 min per conversation
python3 score_cohort.py --campaign <name>                             # judge, analyze, aggregate
```
Judging uses the Claude Code Bedrock credentials on this Mac. See `judge_on_bedrock.py` for why it needs a wrapper.

---

# How the test works

## The test script
Every conversation runs the same fixed 30-turn script. A user named Jennifer Smith calls the voice assistant for
the AI Engineer World's Fair. Each turn in `benchmarks/_shared/turns.py` has four fields:
- `input`: what the user says, as text.
- `audio_file`: a pre-recorded clip of the user saying it.
- `golden_text`: an example of a good answer.
- `required_function_call`: the tool call the turn needs, if any. Six turns need one, for example
  `vote_for_session` on turn 24.

## Speech in, per turn
1. The harness streams that turn's clip into Nova 2.5 Sonic at real-time speed, as 16 kHz audio. Silence is sent
   between clips, the way a phone line carries silence.
2. It waits for the clip's length plus half a second, then signals the response trigger. Nova 2.5 Sonic decides
   for itself when the user has finished, using its own endpointing (set to `HIGH`).
3. There's no microphone, room noise or interruption. The audio is the same clean clips every run.

## Speech out, per turn
- **Audio:** Sonic's spoken reply streams back and is written into one recording per conversation,
  `conversation.wav`. It's stereo at 24 kHz, with the user on the left channel and the bot on the right, aligned
  to the wall clock.
- **Text:** Sonic also sends a text version of what it said, which is saved as `assistant_text`.
- **Tools:** Any tool calls are recorded with their arguments, and the harness returns a result. No real system
  is involved.
- **End of turn:** When the bot has been silent for 2 seconds, the turn is complete and the next clip starts.
  Turns are strictly one after another.

## Across multiple turns
- All 30 turns happen in one Sonic session, so context builds up the way it would on a real call. Turn 24 only
  makes sense because of turns 21 to 23.
- The assistant's policy goes in the system prompt, and the event knowledge base goes in as user content.
- If Sonic's 8-minute session limit cuts a turn off, the harness can reconnect. Our conversations took about
  8 minutes and needed no reconnections.
- After each turn, a line is written to `transcript.jsonl` with the user text, assistant text, tool calls, tool
  results and timings.

## How the judging works
Judging has two separate parts: a mechanical audio analysis, then an LLM judge that reads only text.

### 1. Audio analysis, with no LLM (`scripts/analyze_turn_metrics.py`)
- Silero voice detection and timing markers locate the user's and the bot's speech in `conversation.wav`.
- From that it measures latency, from the end of the user's speech to the start of the bot's.
- It flags turn-taking problems on each turn:
  - no user speech found
  - the bot starting before the user finished
  - timing drift between the log and the recording
  - bot audio missing from the recording
  - unusually long silence before the reply
  - overlapping speech
  - an empty reply
- Each turn gets `turn_taking` true or false, worked out before the LLM judge runs.

### 2. The Opus 5.5 judge, reading text only
- **One request per conversation:** It judges all 30 turns at once, so it can follow the conversation. For
  example, it knows the user's name was given on turn 11, so asking for it again on turn 24 is a mistake.
- **What it gets as instructions:** The scoring rubric, the assistant's full policy and the full knowledge base.
- **What it gets as the case to grade:**
  - The turn-taking failures from step 1.
  - The list of expected tool calls.
  - For each turn: the user's text, the assistant's text, the golden answer, the expected tool call and the
    actual tool calls.
- **What it returns:** Four true-or-false scores per turn, each with a reason.

| Score | What it checks |
|---|---|
| `tool_use_correct` | The right tool was called with the right arguments, or no tool when none was needed. If a call came one turn early or late, the judge can still give credit, and it records the shift in `function_tracking`. |
| `instruction_following` | The reply answers the question or moves the task forward, and follows the policy. It fails when words and actions disagree. |
| `kb_grounding` | No factual contradiction with the knowledge base, such as a wrong date, time, room or speaker. |
| `turn_taking` | Copied from the audio analysis. The judge doesn't decide it. |

A turn counts as a **strict pass** only when tool use, instruction following and knowledge-base grounding are all
true. Turn-taking is reported separately and isn't part of the strict pass. That's why attempt 14 in our cohort
scored 30/30 strict with 15/30 on turn-taking.

**How turn 24 gets caught:** The judge reads assistant text saying "your vote has been recorded" next to
"Actual Functions: none". The rubric marks that as a mismatch between words and actions, which fails both tool use
and instruction following.

## What this setup doesn't measure
- **How it sounds:** The judge never hears audio. Voice quality, pronunciation and naturalness aren't scored.
- **How well Sonic hears:** The `user_text` the judge reads is the script, not what Sonic heard. A mishearing
  shows up only if it leads to a wrong answer.
- **Whether the audio matches the text:** The judge grades Sonic's own text version of its reply. It isn't a
  transcription of the recording, so a gap between what Sonic said and what it wrote would go unnoticed.
- **Real-call conditions:** Interruptions, noise, accents and phone-quality audio aren't tested.
- **Turn-taking is only as good as the analyzer:** In our cohort, the analyzer lost track of the user's speech
  partway through 9 recordings and flagged correct replies as overlaps.
- **Judge variance:** The judge is an LLM. Scores near the line can change between runs, and the golden answers
  are examples to compare against, not required wording.
