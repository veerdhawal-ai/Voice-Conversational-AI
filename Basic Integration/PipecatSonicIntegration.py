"""
PipecatSonicIntegration.py
Voice chatbot using:
- Amazon Nova 2.5 Sonic (speech-to-speech) via Pipecat's AWSNovaSonicLLMService
- Pipecat function calling for basic chit-chat tools
- PyAudio (Pipecat LocalAudioTransport) for mic input and speaker output

Requires pipecat-ai >= 1.13.0 (default model is amazon.nova-2-5-sonic) and Python 3.12+.
Use the dedicated venv, run from the repo root:
    source "AWS credentials.sh"
    source .venv-pipecat/bin/activate
    python3 "Basic Integration/PipecatSonicIntegration.py"

Nova 2.5 Sonic is available in us-east-1, us-west-2, eu-north-1, ap-northeast-1.
Press Ctrl+C to end the conversation.
"""
import asyncio
import os
import random
from datetime import datetime

import pyaudio
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import EndTaskFrame, Frame, LLMRunFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.aws.nova_sonic.llm import AWSNovaSonicLLMService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.local.audio import (
    LocalAudioTransport,
    LocalAudioTransportParams,
)

NOVA_2_5_SONIC_MODEL_ID = "amazon.nova-2-5-sonic"
# If the model is not directly invokable in your account/region, try the
# cross-region inference profile instead: "us.amazon.nova-2-5-sonic"


# ---------------------------------------------------------
# AUDIO DEVICE AUTO-DETECTION
# Finds Bluetooth/AirPods if connected, falls back to default
# ---------------------------------------------------------
def find_audio_devices():
    """Auto-detect Bluetooth headset device indices."""
    p = pyaudio.PyAudio()
    input_idx = None
    output_idx = None
    bt_keywords = ["airpods", "bluetooth", "headset", "headphones", "bose", "sony", "jabra", "beats"]
    print("Available audio devices:")
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        print(f"  [{i}] {d['name']} | in:{d['maxInputChannels']} out:{d['maxOutputChannels']}")
        name_lower = d["name"].lower()
        if any(kw in name_lower for kw in bt_keywords):
            if d["maxInputChannels"] > 0 and input_idx is None:
                input_idx = i
            if d["maxOutputChannels"] > 0 and output_idx is None:
                output_idx = i
    p.terminate()
    if input_idx is not None:
        print(f"\n  Using Bluetooth mic:     device [{input_idx}]")
    else:
        print("\n  Using system default mic")
    if output_idx is not None:
        print(f"  Using Bluetooth speaker: device [{output_idx}]")
    else:
        print("  Using system default speaker")
    return input_idx, output_idx


# ---------------------------------------------------------
# SYSTEM PROMPT
# Nova 2.5 Sonic follows instructions more literally than Nova 2 Sonic,
# so the prompt states the desired behavior positively and avoids heavy
# "never/always" phrasing.
# ---------------------------------------------------------
SYSTEM_PROMPT = """
You are a friendly, warm, and witty conversational assistant.
Chat naturally with the user. Replies are spoken aloud, so keep them to one to three sentences
unless the user asks for more detail.
Use tools like this:
- tell_joke: when the user asks for a joke.
- get_fun_fact: when the user asks for a fun fact or something interesting.
- get_current_time: when the user asks for the current date or time.
- end_conversation: after the user says goodbye or asks to stop. Say a short goodbye first.
Topics include everyday life, hobbies, weather, and general knowledge.
"""

JOKES = [
    "Why don't scientists trust atoms? Because they make up everything!",
    "Why did the scarecrow win an award? Because he was outstanding in his field!",
    "What do you call a fish without eyes? A fsh!",
    "Why can't you give Elsa a balloon? Because she'll let it go!",
    "I told my wife she was drawing her eyebrows too high. She looked surprised.",
]

FACTS = [
    "Honey never spoils. Archaeologists have found 3000-year-old honey in Egyptian tombs that was still edible.",
    "A group of flamingos is called a flamboyance.",
    "Octopuses have three hearts and blue blood.",
    "The shortest war in history lasted 38 to 45 minutes, between Britain and Zanzibar in 1896.",
    "Bananas are berries, but strawberries are not.",
]


# ---------------------------------------------------------
# TOOL HANDLERS
# ---------------------------------------------------------
async def get_current_time(params: FunctionCallParams):
    now = datetime.now()
    await params.result_callback({"time": now.strftime("Today is %A, %B %d %Y. The time is %I:%M %p.")})


async def tell_joke(params: FunctionCallParams):
    await params.result_callback({"joke": random.choice(JOKES)})


async def get_fun_fact(params: FunctionCallParams):
    await params.result_callback({"fact": random.choice(FACTS)})


async def end_conversation(params: FunctionCallParams):
    """Stop the pipeline a few seconds later so the goodbye can finish playing."""
    await params.result_callback({"status": "Conversation will end shortly."})

    async def _end():
        await asyncio.sleep(3)
        await params.llm.push_frame(EndTaskFrame(), FrameDirection.UPSTREAM)

    asyncio.create_task(_end())


TOOLS = ToolsSchema(
    standard_tools=[
        FunctionSchema(
            name="get_current_time",
            description="Get the current date and time.",
            properties={},
            required=[],
        ),
        FunctionSchema(
            name="tell_joke",
            description="Tell a short, friendly joke.",
            properties={},
            required=[],
        ),
        FunctionSchema(
            name="get_fun_fact",
            description="Share an interesting fun fact.",
            properties={},
            required=[],
        ),
        FunctionSchema(
            name="end_conversation",
            description="End the voice conversation after the user says goodbye or asks to stop.",
            properties={},
            required=[],
        ),
    ]
)


class UserTranscriptPrinter(FrameProcessor):
    """Prints the user's speech transcript.

    Nova Sonic sends the transcript upstream as a TranscriptionFrame after the turn
    ends, which can be after the local VAD turn has already closed, so aggregator
    turn events miss it. Place this processor directly before the LLM service (upstream frames flow toward the mic).
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            print(f"You: {frame.text.strip()}", flush=True)
        await self.push_frame(frame, direction)


def build_llm() -> AWSNovaSonicLLMService:
    """Create the Nova 2.5 Sonic service with tools registered."""
    llm = AWSNovaSonicLLMService(
        access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        session_token=os.getenv("AWS_SESSION_TOKEN"),
        region=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
        settings=AWSNovaSonicLLMService.Settings(
            model=NOVA_2_5_SONIC_MODEL_ID,
            voice="tiffany",
            system_instruction=SYSTEM_PROMPT,
            temperature=0.7,
            max_tokens=1024,
            top_p=0.95,
            endpointing_sensitivity="LOW",  # HIGH, MEDIUM, LOW
        ),
    )
    for handler in (get_current_time, tell_joke, get_fun_fact, end_conversation):
        llm.register_function(handler.__name__, handler, cancel_on_interruption=False)
    return llm


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------
async def main():
    print("=" * 55)
    print("  Nova 2.5 Sonic + Pipecat — Voice Chit-Chat Bot")
    print("=" * 55)

    input_idx, output_idx = find_audio_devices()

    transport = LocalAudioTransport(
        LocalAudioTransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=16000,
            audio_out_sample_rate=24000,
            input_device_index=input_idx,
            output_device_index=output_idx,
        )
    )

    llm = build_llm()
    context = LLMContext(tools=TOOLS)
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        # Local VAD produces turn frames for transcripts; Nova still decides turns server-side.
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            user_aggregator,
            UserTranscriptPrinter(),
            llm,
            transport.output(),
            assistant_aggregator,
        ]
    )
    task = PipelineTask(pipeline, params=PipelineParams(enable_metrics=True, enable_usage_metrics=True))

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        print(f"Assistant: {message.content}")

    print("\nReady! Speak into your mic. Say 'goodbye' to end the conversation.\n")
    # Nova Sonic needs a first user turn to start; ask for a greeting.
    context.add_message({"role": "user", "content": "Please greet the user warmly and ask how you can help."})
    await task.queue_frames([LLMRunFrame()])

    await PipelineRunner().run(task)
    print("\nConversation ended.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped by user.")
