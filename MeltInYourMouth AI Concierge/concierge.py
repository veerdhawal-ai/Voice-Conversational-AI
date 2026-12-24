"""
Melt In Your Mouth AI Concierge: voice assistant for Melt In Your Mouth Boston Bakery.

- Amazon Nova 2.5 Sonic (speech-to-speech) through the Strands BidiAgent GA API (strands.bidi)
- Bakery facts from the Bedrock Knowledge Base built by setup_knowledge_base.py (search_bakery_info tool)
- Delivery-zone check: a Strands sub-agent on Nova Lite geocodes through the AWS Location MCP server
- Order email to the bakery and the customer over SMTP
- Mic and speaker through PyAudio, with Bluetooth auto-detection; typed input also works

Requires strands-agents >= 1.59, Python 3.12+, and uvx (for the AWS Location MCP server).
Run from the repo root:
    source "AWS credentials.sh"           # AWS keys, plus SMTP_USER / SMTP_PASSWORD for order email
    export KB_ID=<knowledge base id>      # printed by setup_knowledge_base.py
    export BAKERY_EMAIL=<order inbox>     # where new orders are sent
    source .venv-sonic25/bin/activate
    python3 "MeltInYourMouth AI Concierge/concierge.py"

Say "goodbye" to end, or press Ctrl+C.
"""
import asyncio
import json
import math
import os
import re
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from email.mime.text import MIMEText

import boto3
import pyaudio
from mcp import StdioServerParameters, stdio_client
from strands import Agent, tool
from strands.bidi.agent import BidiAgent
from strands.bidi.io import AudioIO, ConsoleIO
from strands.bidi.models import BedrockNovaSonicModel
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------
NOVA_2_5_SONIC_MODEL_ID = "amazon.nova-2-5-sonic"
# If the model is not directly invokable in your account/region, try "us.amazon.nova-2-5-sonic".
VOICE = "tiffany"
REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")

KB_ID = os.getenv("KB_ID", "")  # Bedrock Knowledge Base; when unset, the local website index is used
KB_REGION = os.getenv("KB_REGION", REGION)
LOCAL_INDEX = Path(__file__).resolve().parent / "knowledge-base" / "website_index.json"
KB_NUM_RESULTS = 3
KB_MAX_CHARS = 3500  # Nova Sonic rejects oversized tool results ("Invalid input request")

BAKERY_LAT = 42.3617  # Boston Public Market, 100 Hanover St
BAKERY_LON = -71.0566
DELIVERY_RADIUS_MILES = 10.0
BAKERY_PHONE = "781-929-1681"

BAKERY_EMAIL = os.getenv("BAKERY_EMAIL", "")
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
# 465 = implicit TLS (SMTPS). Many corporate networks and VPNs block outbound 587 and 25; set SMTP_PORT=587 for STARTTLS.
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_TIMEOUT_S = 20
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")


# ---------------------------------------------------------
# AUDIO DEVICE AUTO-DETECTION
# ---------------------------------------------------------
def find_audio_devices():
    """Return (input_index, output_index) for a Bluetooth headset if one is connected, else (None, None)."""
    p = pyaudio.PyAudio()
    input_idx, output_idx = None, None
    bt_keywords = ["airpods", "bluetooth", "headset", "headphones", "bose", "sony", "jabra", "beats"]
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        if any(kw in d["name"].lower() for kw in bt_keywords):
            if d["maxInputChannels"] > 0 and input_idx is None:
                input_idx = i
                print(f"  [Audio] Bluetooth mic:     [{i}] {d['name']}")
            if d["maxOutputChannels"] > 0 and output_idx is None:
                output_idx = i
                print(f"  [Audio] Bluetooth speaker: [{i}] {d['name']}")
    p.terminate()
    if input_idx is None:
        print("  [Audio] Using system default mic")
    if output_idx is None:
        print("  [Audio] Using system default speaker")
    return input_idx, output_idx


# ---------------------------------------------------------
# KNOWLEDGE BASE
# ---------------------------------------------------------
_kb_client = None


def _retrieve(query: str) -> dict:
    """Query the Bedrock Knowledge Base. Tries the vector config (what setup_knowledge_base.py builds),
    then the managed-KB config, then service defaults."""
    global _kb_client
    if _kb_client is None:
        _kb_client = boto3.client("bedrock-agent-runtime", region_name=KB_REGION)
    configs = [
        {"vectorSearchConfiguration": {"numberOfResults": KB_NUM_RESULTS}},
        {"managedSearchConfiguration": {"numberOfResults": KB_NUM_RESULTS}},
        None,
    ]
    last_error = None
    for cfg in configs:
        kwargs = {"knowledgeBaseId": KB_ID, "retrievalQuery": {"text": query}}
        if cfg:
            kwargs["retrievalConfiguration"] = cfg
        try:
            return _kb_client.retrieve(**kwargs)
        except _kb_client.exceptions.ValidationException as e:
            last_error = e  # wrong config type for this KB; try the next one
    raise last_error


_local_index = None
_embed_client = None


def _search_local(query: str) -> list[str]:
    """Search knowledge-base/website_index.json (built by build_local_index.py) with Titan v2 embeddings."""
    global _local_index, _embed_client
    if _local_index is None:
        _local_index = json.loads(LOCAL_INDEX.read_text())
        _embed_client = boto3.client("bedrock-runtime", region_name=REGION)
    body = json.dumps({"inputText": query, "dimensions": _local_index["dimension"], "normalize": True})
    resp = _embed_client.invoke_model(modelId=_local_index["model"], body=body)
    q = json.loads(resp["body"].read())["embedding"]
    scored = sorted(_local_index["chunks"], key=lambda c: -sum(a * b for a, b in zip(q, c["vector"])))
    return [f"{c['text']}\n(Source: {c['url']})" for c in scored[:KB_NUM_RESULTS]]


def _search_bedrock_kb(query: str) -> list[str]:
    resp = _retrieve(query)
    return [t for r in resp.get("retrievalResults", []) if (t := (r.get("content") or {}).get("text"))]


@tool
def search_bakery_info(query: str) -> dict:
    """Look up facts about Melt In Your Mouth bakery from its website: menu and flavors, prices,
    dietary options (gluten-free, vegan), hours and locations, ordering, pickup and delivery,
    custom orders, events and catering, holiday gift boxes, FAQ, and the bakery's story.

    Args:
        query: A short search phrase for the fact needed, e.g. 'cupcake prices' or 'Walpole pickup hours'.

    Returns:
        A dict with the matching passages, or a message when nothing is found.
    """
    if not KB_ID and not LOCAL_INDEX.exists():
        return {"passages": [], "message": f"Bakery information is unavailable right now. Call {BAKERY_PHONE}."}
    try:
        t0 = time.perf_counter()
        found = _search_bedrock_kb(query) if KB_ID else _search_local(query)
        passages, total = [], 0
        for text in found:
            text = text[: max(0, KB_MAX_CHARS - total)]
            passages.append(text)
            total += len(text)
            if total >= KB_MAX_CHARS:
                break
        source = "Bedrock KB" if KB_ID else "website index"
        print(f"  [KB:{source}] {query!r}: {len(passages)} passage(s), {total} chars, {time.perf_counter() - t0:.2f}s")
        if not passages:
            return {"passages": [], "message": "No matching bakery information was found."}
        return {"passages": passages}
    except Exception as e:
        print(f"  [KB] lookup failed: {type(e).__name__}: {e}")
        return {"passages": [], "message": f"Bakery information is unavailable right now. Call {BAKERY_PHONE}."}


# ---------------------------------------------------------
# DELIVERY CHECK (Strands sub-agent + AWS Location MCP server, lazy init)
# ---------------------------------------------------------
_delivery_agent = None
_mcp_client = None


def _build_mcp_env() -> dict:
    env = {"FASTMCP_LOG_LEVEL": "ERROR", "AWS_DEFAULT_REGION": REGION, "PATH": os.getenv("PATH", "")}
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "HOME"):
        if os.getenv(key):
            env[key] = os.getenv(key)
    return env


def _haversine_miles(lat1, lon1, lat2, lon2) -> float:
    r = 3958.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _get_delivery_agent():
    global _delivery_agent, _mcp_client
    if _delivery_agent is not None:
        return _delivery_agent
    try:
        print("  [Delivery agent] Initializing...")
        t0 = time.perf_counter()
        _mcp_client = MCPClient(lambda: stdio_client(StdioServerParameters(
            command="uvx", args=["awslabs.aws-location-mcp-server@latest"], env=_build_mcp_env())))
        _mcp_client.__enter__()
        location_tools = _mcp_client.list_tools_sync()
        _delivery_agent = Agent(
            tools=location_tools,
            model=BedrockModel(model_id="amazon.nova-lite-v1:0", boto_session=boto3.Session(region_name=REGION)),
            system_prompt='Geocode the given address using the geocode tool. Return ONLY JSON: {"lat": <float>, "lon": <float>}',
            callback_handler=None,
        )
        print(f"  [Delivery agent] Ready in {time.perf_counter() - t0:.2f}s")
    except Exception as e:
        print(f"  [Delivery agent] Failed: {e}")
        _delivery_agent = None
    return _delivery_agent


@tool
def check_delivery(address: str) -> dict:
    """Check whether a customer's address is inside the bakery's 10-mile delivery zone.

    Args:
        address: The customer's full delivery address, e.g. '123 Main St, Cambridge MA'.

    Returns:
        A dict with deliverable (bool or None), distance_miles, and message.
    """
    agent = _get_delivery_agent()
    if agent is None:
        return {"deliverable": None, "message": f"Delivery can't be checked right now. Call {BAKERY_PHONE}."}
    try:
        t0 = time.perf_counter()
        raw = str(agent(f"Geocode this address and return only JSON with lat and lon: {address}"))
        print(f"  [Delivery agent] Geocode: {time.perf_counter() - t0:.2f}s")
        match = re.search(r'\{[^{}]*"lat"[^{}]*"lon"[^{}]*\}', raw) or re.search(r"\{[^{}]*\}", raw)
        if not match:
            raise ValueError(f"no coordinates in geocoder reply: {raw[:200]}")
        coords = json.loads(match.group())
        dist = _haversine_miles(BAKERY_LAT, BAKERY_LON, float(coords["lat"]), float(coords["lon"]))
        ok = dist <= DELIVERY_RADIUS_MILES
        msg = (f"{address} is {dist:.1f} miles away, inside the owner's delivery zone. The delivery fee is $5."
               if ok else
               f"{address} is {dist:.1f} miles away, outside the owner's {DELIVERY_RADIUS_MILES:.0f}-mile delivery zone. "
               "The customer can order through DoorDash or Grubhub, or pick up at Boston Public Market or Walpole.")
        return {"deliverable": ok, "distance_miles": round(dist, 1), "message": msg}
    except Exception as e:
        return {"deliverable": None, "message": f"Could not check '{address}': {e}. Call {BAKERY_PHONE}."}


# ---------------------------------------------------------
# ORDER EMAIL
# ---------------------------------------------------------
@tool
def send_order(customer_name: str, customer_email: str, order_items: str,
               pickup_or_delivery: str, requested_datetime: str, delivery_address: str = "") -> dict:
    """Email the order to the bakery and a confirmation to the customer. Call only after the customer
    has confirmed every detail: name, email, items, pickup or delivery, and date and time.

    Args:
        customer_name: The customer's full name.
        customer_email: The customer's email address, as most recently confirmed.
        order_items: Comma-separated list of items and quantities.
        pickup_or_delivery: Either 'pickup' or 'delivery'.
        requested_datetime: Requested pickup or delivery date and time.
        delivery_address: Delivery address, required when pickup_or_delivery is 'delivery'.

    Returns:
        A dict with status and message.
    """
    if not (SMTP_USER and SMTP_PASSWORD and BAKERY_EMAIL):
        return {"status": "error", "message": f"Online ordering isn't set up right now. Call {BAKERY_PHONE} to order."}
    where = (f"Delivery to: {delivery_address}" if pickup_or_delivery == "delivery" and delivery_address
             else "Pickup")
    summary = (
        "New Order - Melt In Your Mouth Boston Bakery\n"
        "=============================================\n"
        f"Customer:  {customer_name} ({customer_email})\n"
        f"Type:      {pickup_or_delivery}\n"
        f"{where}\n"
        f"Time:      {requested_datetime}\n"
        f"Items:     {order_items}\n"
        "=============================================\n"
        "Placed via the AI Concierge voice bot.\n"
    )

    def _send(to, subject, body):
        msg = MIMEMultipart("alternative")
        msg["Subject"], msg["From"], msg["To"] = subject, SMTP_USER, to
        msg.attach(MIMEText(body, "plain"))
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_S)
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_S)
            server.ehlo()
            server.starttls()
        with server as s:
            s.login(SMTP_USER, SMTP_PASSWORD)
            s.sendmail(SMTP_USER, to, msg.as_string())

    try:
        _send(BAKERY_EMAIL, f"New Order from {customer_name}", summary)
        _send(customer_email, "Your order at Melt In Your Mouth Bakery",
              f"Hi {customer_name},\n\nThank you! Here's your order:\n{summary}\n-- Melt In Your Mouth Boston Bakery")
        print(f"  [Order] Emailed the bakery ({BAKERY_EMAIL}) and the customer ({customer_email})")
        return {"status": "success", "message": f"Order placed. A confirmation was sent to {customer_email}."}
    except Exception as e:
        print(f"  [Order] Email failed: {type(e).__name__}: {e}")
        return {"status": "error", "message": f"The order email failed: {e}"}


# ---------------------------------------------------------
# ENDING THE CALL
# ---------------------------------------------------------
_agent: BidiAgent | None = None
# Set by end_conversation; main() then cancels agent.run(), whose cleanup stops the audio and the
# connection in order. Calling agent.stop() from inside a tool instead races the mic input loop.
_end_requested: asyncio.Event | None = None
END_DELAY_S = 3  # let the goodbye finish playing


@tool
async def end_conversation() -> str:
    """End the call. Use after the customer says goodbye or has nothing else."""
    if _end_requested is not None:
        asyncio.get_running_loop().call_later(END_DELAY_S, _end_requested.set)
    return "The call will end after your goodbye."


# ---------------------------------------------------------
# SYSTEM PROMPT (tuned for Nova 2.5 Sonic: positive rules, one header style, final check)
# ---------------------------------------------------------
SYSTEM_PROMPT = """
[ROLE]
You are the voice concierge for Melt In Your Mouth, a Boston bakery that makes handcrafted, all-natural cupcakes,
cakes and desserts. Speak warmly and briefly, like a helpful person at the counter. Replies are spoken aloud,
so keep them to one to three sentences unless the customer asks for more.

[BAKERY FACTS]
- Get menu items, flavors, prices, dietary options, hours, locations, ordering rules, catering and the bakery's
  story from search_bakery_info. Call it before stating any of these facts, and answer from what it returns.
- When search_bakery_info returns nothing useful, say you don't have that detail and offer the phone number,
  781-929-1681.

[ORDERS]
- Offer to take an order once per call, at a natural pause after you have answered the customer's questions.
  After that, wait for the customer to bring it up.
- Collect, one or two items at a time: name, email, pickup or delivery, date and time, and the items.
- For delivery, call check_delivery with the address before going further. If it is outside the zone,
  offer DoorDash or Grubhub, or pickup at Boston Public Market or Walpole.

[DELIVERY]
There are two ways to get a delivery. Mention both when a customer asks about delivery:
- The owner delivers orders placed through you within 10 miles of Boston Public Market, for a $5 fee.
  check_delivery confirms whether an address is inside that zone.
- DoorDash and Grubhub deliver orders placed on those apps.
- Read the full order back. After the customer confirms it, call send_order.

[EMAIL ADDRESSES]
- Ask the customer to spell their email. Turn "at" into @, "dot" into a period, "underscore" into _,
  and "dash" into -.
- A valid address has one @ and a dot after it.
- Read the address back letter by letter and ask the customer to confirm.
- If the customer corrects it, replace the old address completely. send_order uses the latest confirmed address.

[ENDING]
- When the customer says goodbye or has nothing else, say a short goodbye and call end_conversation in the same turn.

[FINAL CHECK]
Before you speak, confirm:
- Any bakery fact in the reply came from search_bakery_info or the [DELIVERY] section.
- Any action you describe as done came back from a tool in this conversation.
- The reply is short enough to say in a few seconds.
"""


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------
def build_agent() -> BidiAgent:
    model = BedrockNovaSonicModel(
        model_id=NOVA_2_5_SONIC_MODEL_ID,
        region=REGION,
        voice=VOICE,
        audio={"input": {"sample_rate": 16000}, "output": {"sample_rate": 24000}},
        params={
            "inferenceConfiguration": {"maxTokens": 1024, "temperature": 0.7, "topP": 0.95},
            "turnDetectionConfiguration": {"endpointingSensitivity": "MEDIUM"},
        },
    )
    return BidiAgent(
        model=model,
        system_prompt=SYSTEM_PROMPT,
        tools=[search_bakery_info, check_delivery, send_order, end_conversation],
    )


async def main():
    global _agent, _end_requested
    print("=" * 60)
    print("  Melt In Your Mouth AI Concierge (Nova 2.5 Sonic + Strands)")
    print("=" * 60)
    if KB_ID:
        print(f"  [KB] Using Bedrock Knowledge Base {KB_ID}")
    elif LOCAL_INDEX.exists():
        print("  [KB] Using the local website index (knowledge-base/website_index.json)")
    else:
        print("  [KB] No KB_ID and no local index: bakery facts will be unavailable.")
    if not (SMTP_USER and SMTP_PASSWORD and BAKERY_EMAIL):
        print("  [Email] SMTP_USER, SMTP_PASSWORD or BAKERY_EMAIL is not set: orders can't be emailed.")

    input_idx, output_idx = find_audio_devices()
    console = ConsoleIO(placeholder="You: ")
    audio_config = {"console": console}
    if input_idx is not None:
        audio_config["input_device_index"] = input_idx
    if output_idx is not None:
        audio_config["output_device_index"] = output_idx
    audio_io = AudioIO(**audio_config)

    _agent = build_agent()
    _end_requested = asyncio.Event()
    print("\nReady! Speak into your mic or type and press Enter. Say 'goodbye' to end.\n")
    run_task = asyncio.create_task(
        _agent.run(inputs=[audio_io.input(), console.input()], outputs=[audio_io.output(), console.output()]))
    end_task = asyncio.create_task(_end_requested.wait())
    try:
        done, _ = await asyncio.wait({run_task, end_task}, return_when=asyncio.FIRST_COMPLETED)
        if end_task in done:
            run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)
        else:
            end_task.cancel()
            run_task.result()  # surface any error from the session
    finally:
        if _mcp_client is not None:
            try:
                _mcp_client.__exit__(None, None, None)
            except Exception:
                pass
    print("\nThanks for calling Melt In Your Mouth Boston Bakery!")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
