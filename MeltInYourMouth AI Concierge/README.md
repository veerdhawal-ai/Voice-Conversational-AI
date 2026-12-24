# Melt In Your Mouth AI Concierge

Voice concierge for Melt In Your Mouth Boston Bakery. It answers questions about the bakery, checks delivery
addresses and takes orders by phone-style voice conversation.

Migrated from `cupcakestore_order_VoiceBot_StrandsBidi.py` (Nova 2 Sonic, `strands.experimental.bidi`) to
**Nova 2.5 Sonic** (`amazon.nova-2-5-sonic`) on the **Strands BidiAgent GA API** (`strands.bidi`), with the
Bedrock Knowledge Base wired in.

## Files
| File | What it is |
|---|---|
| `concierge.py` | The voice bot |
| `requirements.txt` | Python dependencies |
| `knowledge-base/meltinyourmouth_*.jsonl` | Bakery data: menu, FAQ, homepage, story, ordering, events and catering (279 records) |
| `knowledge-base/setup_knowledge_base.py` | Creates the S3 bucket, IAM role, OpenSearch Serverless vector KB (`meltinyourmouth-kb`, Titan Embed v2) and runs ingestion |

## Tools the bot uses
| Tool | What it does |
|---|---|
| `search_bakery_info` | Retrieves passages from the Bedrock Knowledge Base (`KB_ID`). Up to 3 passages, capped at 3,500 characters, because Nova Sonic rejects oversized tool results |
| `check_delivery` | Geocodes the address with a Strands sub-agent on Nova Lite and the AWS Location MCP server, then checks a 10-mile radius from Boston Public Market |
| `send_order` | Emails the order to `BAKERY_EMAIL` and a confirmation to the customer over SMTP |
| `end_conversation` | Stops the session 3 seconds after the goodbye |

## What changed in the migration
- **Model:** Nova 2 Sonic (library default) is now `amazon.nova-2-5-sonic`. The voice is `tiffany` instead of `matthew`, and endpointing stays `MEDIUM`.
- **API:** `strands.experimental.bidi` is now `strands.bidi`. `BidiNovaSonicModel` became `BedrockNovaSonicModel`, and `BidiAudioIO` / `BidiTextIO` became `AudioIO` / `ConsoleIO`. The GA library dropped `stop_conversation`, so `end_conversation` replaces it.
- **Knowledge base:** The prompt's hard-coded hours, menu and prices are removed. They contradicted the knowledge base: for example, cupcakes were listed at $3.50 against $4 in the KB, and the hours were Mon-Fri 7am-7pm against Wed-Thu 11am-7pm and Fri-Sat 10am-8pm. All bakery facts now come from `search_bakery_info`.
- **Prompt:** It's rewritten for Nova 2.5 Sonic's stricter instruction following. It uses positive rules, one header style and a final check before speaking, following the Nova 2.5 Sonic prompting guide.
- **Bakery inbox:** The address is no longer hard-coded. It comes from `BAKERY_EMAIL`.
- **Sessions:** They restart automatically before Nova 2.5 Sonic's 8-minute limit.

## Run
From the repo root:
```
source "AWS credentials.sh"               # AWS keys, plus SMTP_USER / SMTP_PASSWORD for order email
export KB_ID=<knowledge base id>          # printed by setup_knowledge_base.py
export BAKERY_EMAIL=<order inbox>
source .venv-sonic25/bin/activate         # strands-agents >= 1.59, Python 3.12+
python3 "MeltInYourMouth AI Concierge/concierge.py"
```
You also need `uvx` on your PATH for the AWS Location MCP server. Wear headphones, because echo cancellation is off.
Without `KB_ID`, the bot says it can't look up bakery details and gives the phone number. Without SMTP settings
or `BAKERY_EMAIL`, it asks the customer to call to place the order.

To build the knowledge base (it creates AWS resources; run it once):
```
cd "MeltInYourMouth AI Concierge/knowledge-base"
python3 setup_knowledge_base.py
```

## Tested
I tested it headless against Bedrock on 2026-12-24 with spoken audio from macOS `say`, without `KB_ID` and without email:
- **Menu question:** "What cupcake flavors do you have?" called `search_bakery_info("cupcake flavors")`. With no KB, the bot gave the phone number instead of inventing flavors.
- **Delivery question:** "Can you deliver to one Kendall Square, Cambridge?" called `check_delivery`. The MCP server started in 10 s and geocoded in 2 s, and the bot said the address is inside the zone.
- **Goodbye:** It called `end_conversation`, and the session ended.

Not tested yet: answers with a real `KB_ID`, a full order with email, and the live mic path.

## Open issue
The knowledge base says delivery is "through third-party platforms such as DoorDash and Grubhub". The bot's own
10-mile zone and $5 fee come from the original script. One of them needs to change.
