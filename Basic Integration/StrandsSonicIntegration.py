"""
StrandsSonicIntegration.py
Voice chatbot using:
- Amazon Nova 2.5 Sonic (speech-to-speech) via Strands BidiAgent (GA API, strands.bidi)
- Strands tools for basic chit-chat
- PyAudio for mic input and speaker output
Requires strands-agents >= 1.59 and Python 3.12+. Use the dedicated venv:
    source "AWS credentials.sh"
    source .venv-sonic25/bin/activate
    python3 "Basic Integration/StrandsSonicIntegration.py"
(run from the repo root)
Nova 2.5 Sonic is available in us-east-1, us-west-2, eu-north-1, ap-northeast-1.
Press Ctrl+C to end the conversation.
"""
import asyncio
import os
import pyaudio
from strands import tool
from strands.bidi.agent import BidiAgent
from strands.bidi.io import AudioIO, ConsoleIO
from strands.bidi.models import BedrockNovaSonicModel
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
    input_idx  = None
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
        print(f"\n  Using system default mic")
    if output_idx is not None:
        print(f"  Using Bluetooth speaker: device [{output_idx}]")
    else:
        print(f"  Using system default speaker")

    return input_idx, output_idx

# ---------------------------------------------------------
# CUSTOM TOOLS FOR CHIT-CHAT
# ---------------------------------------------------------

@tool
def get_current_time() -> str:
    """Get the current date and time.

    Returns the current date and time in a human-readable format.
    """
    from datetime import datetime
    now = datetime.now()
    return now.strftime("Today is %A, %B %d %Y. The time is %I:%M %p.")

@tool
def tell_joke() -> str:
    """Tell a fun joke to lighten the mood.

    Returns a short, friendly joke.
    """
    import random
    jokes = [
        "Why don't scientists trust atoms? Because they make up everything!",
        "Why did the scarecrow win an award? Because he was outstanding in his field!",
        "What do you call a fish without eyes? A fsh!",
        "Why can't you give Elsa a balloon? Because she'll let it go!",
        "I told my wife she was drawing her eyebrows too high. She looked surprised.",
    ]
    return random.choice(jokes)

@tool
def get_fun_fact() -> str:
    """Share an interesting fun fact.

    Returns a random interesting fact.
    """
    import random
    facts = [
        "Honey never spoils. Archaeologists have found 3000-year-old honey in Egyptian tombs that was still edible.",
        "A group of flamingos is called a flamboyance.",
        "Octopuses have three hearts and blue blood.",
        "The shortest war in history lasted 38 to 45 minutes — between Britain and Zanzibar in 1896.",
        "Bananas are berries, but strawberries are not.",
    ]
    return random.choice(facts)

# Set in main(); lets the end_conversation tool stop the agent.
_agent: BidiAgent | None = None
@tool
async def end_conversation() -> str:
    """End the voice conversation. Call this after the user says goodbye, bye, or asks to stop."""
    if _agent is not None:
        asyncio.get_running_loop().call_later(3, lambda: asyncio.ensure_future(_agent.stop()))
    return "Conversation will end shortly."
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
# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------

async def main():
    global _agent
    print("=" * 55)
    print("  Nova 2.5 Sonic + Strands — Voice Chit-Chat Bot")
    print("=" * 55)
    input_idx, output_idx = find_audio_devices()
    model = BedrockNovaSonicModel(
        model_id=NOVA_2_5_SONIC_MODEL_ID,
        region=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
        voice="tiffany",
        audio={
            "input":  {"sample_rate": 16000},
            "output": {"sample_rate": 24000},
        },
        # params are sent as the Nova sessionStart event
        params={
            "inferenceConfiguration": {
                "maxTokens":   1024,
                "temperature": 0.7,
                "topP":        0.95,
            },
            "turnDetectionConfiguration": {
                "endpointingSensitivity": "LOW"  # HIGH, MEDIUM, LOW
            },
        },
    )
    # One shared console for audio transcripts and typed input
    console = ConsoleIO(placeholder="You: ")
    audio_config = {"console": console}
    if input_idx is not None:
        audio_config["input_device_index"] = input_idx
    if output_idx is not None:
        audio_config["output_device_index"] = output_idx
    audio_io = AudioIO(**audio_config)
    _agent = BidiAgent(
        model=model,
        system_prompt=SYSTEM_PROMPT,
        tools=[get_current_time, tell_joke, get_fun_fact, end_conversation],
    )
    print("\nReady! You can speak into your mic OR type and press Enter.")
    print("Say 'goodbye' to end the conversation.\n")
    await _agent.run(
        inputs=[audio_io.input(), console.input()],
        outputs=[audio_io.output(), console.output()],
    )
    print("\nConversation ended.")
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped by user.")
