"""Strands BidiAgent backend. Run with .venv-sonic25 (strands-agents >= 1.59)."""
import asyncio
import importlib.util
import os
import time

import common
from common import TurnResult

from strands.bidi.agent import BidiAgent
from strands.bidi.models import BedrockNovaSonicModel
from strands.bidi.types.media import AudioDelta


def _load_impl():
    spec = importlib.util.spec_from_file_location("strands_impl", common.BASIC_DIR / "StrandsSonicIntegration.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class StrandsBackend:
    name = "strands"

    def __init__(self, sensitivity: str, voice: str, model_id: str | None, timeout_s: float):
        self.impl = _load_impl()
        self.sensitivity = sensitivity
        self.voice = voice
        self.model_id = model_id or self.impl.NOVA_2_5_SONIC_MODEL_ID
        self.timeout_s = timeout_s

    def config(self) -> dict:
        return {"model_id": self.model_id, "voice": self.voice, "endpointing_sensitivity": self.sensitivity,
                "region": os.getenv("AWS_DEFAULT_REGION", "us-east-1")}

    async def run_turn(self, scenario: dict, run: int, pcm: bytes) -> TurnResult:
        impl = self.impl
        res = TurnResult(self.name, scenario["id"], run, scenario["utterance"], expect_tool=scenario["expect_tool"])
        model = BedrockNovaSonicModel(
            model_id=self.model_id, region=self.config()["region"], voice=self.voice,
            params={
                "inferenceConfiguration": {"maxTokens": 1024, "temperature": 0.7, "topP": 0.95},
                "turnDetectionConfiguration": {"endpointingSensitivity": self.sensitivity},
            },
        )
        agent = BidiAgent(
            model=model, system_prompt=impl.SYSTEM_PROMPT,
            tools=[impl.get_current_time, impl.tell_joke, impl.get_fun_fact, impl.end_conversation],
        )
        t_end = None
        first_audio = None
        audio_bytes = 0
        texts = {"user": [], "assistant": []}
        done = asyncio.Event()

        async def reader():
            nonlocal first_audio, audio_bytes
            async for ev in agent.receive():
                now = time.monotonic()
                kind = type(ev).__name__
                if kind == "BidiAudioDeltaEvent":
                    if first_audio is None and t_end is not None:
                        first_audio = now
                    audio_bytes += len(ev["audio"]) * 3 // 4  # base64 -> raw bytes
                elif kind == "BidiToolUseBlocksEvent":
                    for tu in ev["tool_uses"]:
                        res.tools_called.append(tu["name"])
                        if res.first_tool_s is None and t_end is not None:
                            res.first_tool_s = round(now - t_end, 3)
                elif kind == "BidiTranscriptBlockEvent":
                    texts[ev["role"]].append(ev["transcript"])
                elif kind == "BidiResponseStopEvent" and t_end is not None:
                    done.set()
                    return

        try:
            await agent.start()
            reader_task = asyncio.create_task(reader())

            async def send(chunk):
                await agent.send(AudioDelta(format="pcm", source={"bytes": chunk}))

            await common.stream_realtime(send, pcm)
            t_end = time.monotonic()
            await common.stream_realtime(send, b"\x00" * (common.SAMPLE_RATE_IN * 2 * int(common.SILENCE_TAIL_S)))
            try:
                await asyncio.wait_for(done.wait(), self.timeout_s)
            except asyncio.TimeoutError:
                res.timed_out = True
            reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)
        except Exception as e:  # noqa: BLE001 - report any backend failure per turn
            res.error = f"{type(e).__name__}: {e}"[:300]
        finally:
            try:
                await agent.stop()
            except Exception:  # noqa: BLE001
                pass

        if first_audio is not None and t_end is not None:
            res.ttfa_s = round(first_audio - t_end, 3)
        res.response_audio_s = round(audio_bytes / (common.SAMPLE_RATE_OUT * 2), 2)
        res.user_transcript = " ".join(texts["user"])
        res.response_text = " ".join(texts["assistant"])
        return res
