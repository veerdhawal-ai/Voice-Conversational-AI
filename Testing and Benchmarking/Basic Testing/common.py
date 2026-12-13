"""Shared pieces for the voice benchmark harness: scenarios, TTS, scoring, results."""
import asyncio
import hashlib
import json
import re
import statistics
import subprocess
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = Path(__file__).parent
REPO_ROOT = HERE.parent.parent  # <repo>/Testing and Benchmarking/Basic Testing -> <repo>
BASIC_DIR = REPO_ROOT / "Basic Integration"
CACHE_DIR = HERE / ".audio_cache"
RESULTS_DIR = HERE / "results"

SAMPLE_RATE_IN = 16000
SAMPLE_RATE_OUT = 24000
CHUNK_MS = 100
SILENCE_TAIL_S = 2.0  # silence after the utterance so server-side endpointing can fire


def load_scenarios(path: Path | None = None) -> dict:
    return json.loads((path or HERE / "scenarios.json").read_text())


def synth_pcm(text: str, voice: str) -> bytes:
    """Synthesize 16 kHz mono 16-bit PCM using the macOS `say` command (cached)."""
    CACHE_DIR.mkdir(exist_ok=True)
    key = hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()[:16]
    wav_path = CACHE_DIR / f"{key}.wav"
    if not wav_path.exists():
        subprocess.run(
            ["say", "-v", voice, "-o", str(wav_path), f"--data-format=LEI16@{SAMPLE_RATE_IN}", text],
            check=True,
        )
    with wave.open(str(wav_path)) as w:
        return w.readframes(w.getnframes())


def pcm_chunks(pcm: bytes, chunk_ms: int = CHUNK_MS):
    step = SAMPLE_RATE_IN * 2 * chunk_ms // 1000
    for i in range(0, len(pcm), step):
        yield pcm[i:i + step]


async def stream_realtime(send, pcm: bytes) -> None:
    """Send PCM in real time (one chunk per CHUNK_MS) through the async callable `send`."""
    for chunk in pcm_chunks(pcm):
        await send(chunk)
        await asyncio.sleep(CHUNK_MS / 1000)


def normalize(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)] / len(ref)


def count_sentences(text: str) -> int:
    return len([s for s in re.split(r"[.!?]+", text) if s.strip()])


@dataclass
class TurnResult:
    backend: str
    scenario: str
    run: int
    utterance: str
    user_transcript: str = ""
    wer: float | None = None
    tools_called: list = field(default_factory=list)
    expect_tool: str | None = None
    tool_ok: bool | None = None
    response_text: str = ""
    response_words: int = 0
    response_sentences: int = 0
    content_ok: bool | None = None
    brevity_ok: bool | None = None
    ttfa_s: float | None = None          # end of user speech -> first audio byte out
    first_tool_s: float | None = None    # end of user speech -> tool call seen
    response_audio_s: float = 0.0
    timed_out: bool = False
    error: str | None = None

    def score(self, scenario: dict) -> None:
        self.wer = round(word_error_rate(self.utterance, self.user_transcript), 3)
        self.tool_ok = (self.expect_tool in self.tools_called) if self.expect_tool else (not self.tools_called)
        self.response_words = len(normalize(self.response_text))
        self.response_sentences = count_sentences(self.response_text)
        needles = scenario.get("expect_contains")
        if needles:
            low = self.response_text.lower()
            self.content_ok = all(n.lower() in low for n in needles)
        if scenario.get("max_sentences"):
            self.brevity_ok = self.response_sentences <= scenario["max_sentences"]

    def passed(self) -> bool:
        checks = [self.tool_ok, self.content_ok, self.brevity_ok]
        return not self.error and not self.timed_out and self.ttfa_s is not None and all(c is not False for c in checks)


def pct(values, p):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def summarize(results: list[TurnResult]) -> dict:
    ttfa = [r.ttfa_s for r in results if r.ttfa_s is not None]
    wers = [r.wer for r in results if r.wer is not None]
    tool_checks = [r.tool_ok for r in results if r.tool_ok is not None]
    return {
        "turns": len(results),
        "passed": sum(r.passed() for r in results),
        "errors": sum(1 for r in results if r.error or r.timed_out),
        "tool_accuracy": round(sum(tool_checks) / len(tool_checks), 3) if tool_checks else None,
        "mean_wer": round(statistics.mean(wers), 3) if wers else None,
        "ttfa_p50_s": round(pct(ttfa, 50), 2) if ttfa else None,
        "ttfa_p95_s": round(pct(ttfa, 95), 2) if ttfa else None,
        "ttfa_mean_s": round(statistics.mean(ttfa), 2) if ttfa else None,
        "mean_response_words": round(statistics.mean(r.response_words for r in results), 1) if results else None,
    }


def save_results(backend: str, config: dict, results: list[TurnResult]) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{backend}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(
        {"backend": backend, "config": config, "summary": summarize(results),
         "turns": [asdict(r) for r in results]}, indent=2))
    return path
