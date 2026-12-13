"""Pipecat backend. Run with .venv-pipecat (pipecat-ai >= 1.13)."""
import asyncio
import importlib.util
import re
import time

import common
from common import TurnResult
from loguru import logger

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    LLMRunFrame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    LLMTextFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.aws.nova_sonic.llm import AWSNovaSonicLLMService

logger.remove()  # keep benchmark output clean


def _load_impl():
    spec = importlib.util.spec_from_file_location("pipecat_impl", common.BASIC_DIR / "PipecatSonicIntegration.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Probe(FrameProcessor):
    """Pass-through processor that reports every frame (with a timestamp) to a callback."""

    def __init__(self, on_frame):
        super().__init__()
        self._on_frame = on_frame

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        self._on_frame(frame, direction, time.monotonic())
        await self.push_frame(frame, direction)


class PipecatBackend:
    name = "pipecat"
    QUIET_S = 2.5  # response is complete after this long with no output audio

    def __init__(self, sensitivity: str, voice: str, model_id: str | None, timeout_s: float):
        self.impl = _load_impl()
        self.sensitivity = sensitivity
        self.voice = voice
        self.model_id = model_id or self.impl.NOVA_2_5_SONIC_MODEL_ID
        self.timeout_s = timeout_s

    def config(self) -> dict:
        return {"model_id": self.model_id, "voice": self.voice, "endpointing_sensitivity": self.sensitivity}

    def _build_llm(self, on_tool):
        impl = self.impl
        import os
        llm = AWSNovaSonicLLMService(
            access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
            secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
            session_token=os.getenv("AWS_SESSION_TOKEN"),
            region=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
            settings=AWSNovaSonicLLMService.Settings(
                model=self.model_id, voice=self.voice, system_instruction=impl.SYSTEM_PROMPT,
                temperature=0.7, max_tokens=1024, top_p=0.95, endpointing_sensitivity=self.sensitivity,
            ),
        )

        def wrap(handler, name):
            async def wrapped(params):
                on_tool(name)
                if name == "end_conversation":  # record only; do not stop the pipeline
                    await params.result_callback({"status": "Conversation will end shortly."})
                else:
                    await handler(params)
            return wrapped

        for h in (impl.get_current_time, impl.tell_joke, impl.get_fun_fact, impl.end_conversation):
            llm.register_function(h.__name__, wrap(h, h.__name__), cancel_on_interruption=False)
        return llm

    async def run_turn(self, scenario: dict, run: int, pcm: bytes) -> TurnResult:
        impl = self.impl
        res = TurnResult(self.name, scenario["id"], run, scenario["utterance"], expect_tool=scenario["expect_tool"])
        state = {"t_end": None, "first_audio": None, "last_audio": None, "audio_bytes": 0, "assistant": [], "user": []}

        def on_tool(name):
            res.tools_called.append(name)
            if res.first_tool_s is None and state["t_end"] is not None:
                res.first_tool_s = round(time.monotonic() - state["t_end"], 3)

        def on_user_side(frame, direction, now):
            if isinstance(frame, TranscriptionFrame) and frame.text.strip() and state["t_end"] is not None:
                state["user"].append(frame.text.strip())

        def on_output(frame, direction, now):
            is_audio = isinstance(frame, OutputAudioRawFrame)
            # LLMTextFrame carries each text chunk once (TTSTextFrame would duplicate it).
            is_text = isinstance(frame, LLMTextFrame) and frame.text.strip()
            if is_audio or is_text:
                state["last_audio"] = now  # any output activity postpones "response complete"
            if state["t_end"] is None:
                return  # still in the greeting; discard
            if is_audio:
                if state["first_audio"] is None:
                    state["first_audio"] = now
                state["audio_bytes"] += len(frame.audio)
            elif is_text:
                state["assistant"].append(frame.text.strip())

        llm = self._build_llm(on_tool)
        context = LLMContext(tools=impl.TOOLS)
        user_agg, assistant_agg = LLMContextAggregatorPair(context)
        pipeline = Pipeline([Probe(lambda *a: None), user_agg, Probe(on_user_side), llm, Probe(on_output), assistant_agg])
        task = PipelineTask(pipeline)
        runner = asyncio.create_task(PipelineRunner(handle_sigint=False).run(task))

        async def wait_quiet(max_s: float, require_audio: bool):
            start = time.monotonic()
            while time.monotonic() - start < max_s:
                await asyncio.sleep(0.25)
                la = state["last_audio"]
                if la is not None and time.monotonic() - la > self.QUIET_S:
                    return True
                if not require_audio and la is None and time.monotonic() - start > max_s:
                    break
            return False

        try:
            await asyncio.sleep(2)  # let the Nova session connect
            # Nova Sonic needs an initial text turn to start. Use a fixed one-word reply: Pipecat releases
            # Nova's text late (it can land in the next turn's text), so the word is stripped from the
            # response text below instead of being separated by timing.
            context.add_message({"role": "user", "content": "Say only the single word Ready, and nothing else."})
            await task.queue_frames([LLMRunFrame()])
            await wait_quiet(25, True)
            res.tools_called.clear()

            async def send(chunk):
                await task.queue_frame(InputAudioRawFrame(audio=chunk, sample_rate=common.SAMPLE_RATE_IN, num_channels=1))

            state["last_audio"] = None
            await common.stream_realtime(send, pcm)
            state["t_end"] = time.monotonic()
            await common.stream_realtime(send, b"\x00" * (common.SAMPLE_RATE_IN * 2 * int(common.SILENCE_TAIL_S)))
            if not await wait_quiet(self.timeout_s, True):
                res.timed_out = state["first_audio"] is None
        except Exception as e:  # noqa: BLE001
            res.error = f"{type(e).__name__}: {e}"[:300]
        finally:
            try:
                await task.cancel()
                await asyncio.gather(runner, return_exceptions=True)
            except Exception:  # noqa: BLE001
                pass

        if state["first_audio"] is not None and state["t_end"] is not None:
            res.ttfa_s = round(state["first_audio"] - state["t_end"], 3)
        res.user_transcript = " ".join(state["user"])
        res.response_text = re.sub(r"^\W*ready\b\W*", "", " ".join(state["assistant"]), flags=re.I)
        res.response_audio_s = round(state["audio_bytes"] / (common.SAMPLE_RATE_OUT * 2), 2)
        return res
