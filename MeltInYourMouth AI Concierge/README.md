# Melt In Your Mouth AI Concierge

Voice concierge for Melt In Your Mouth Boston Bakery. It answers questions from the bakery's website, checks
delivery addresses and takes orders in a spoken conversation.

It runs on **Nova 2.5 Sonic** (`amazon.nova-2-5-sonic`) through the **Strands BidiAgent GA API** (`strands.bidi`).
It was migrated from `cupcakestore_order_VoiceBot_StrandsBidi.py`, which used Nova 2 Sonic and `strands.experimental.bidi`.

## Files
| File | What it is |
|---|---|
| `concierge.py` | The voice bot |
| `requirements.txt` | Python dependencies |
| `knowledge-base/fetch_website.py` | Downloads the pages in https://www.meltinyourmouthboston.com/sitemap.xml and saves their text |
| `knowledge-base/website/*.txt` | The page text: home, menu, FAQ, place an order, contact, our story, events and catering, holiday, seasonal events, terms, and the Facebook story page (privacy policy skipped) |
| `knowledge-base/build_local_index.py` | Splits the pages into 62 chunks and embeds them with Titan Text Embeddings v2 |
| `knowledge-base/website_index.json` | The resulting search index, which the bot uses by default |
| `knowledge-base/build_knowledge_base.py` | Optional: builds a Bedrock Knowledge Base on S3 Vectors from the same pages. See "Knowledge base" below |

## Tools the bot uses
| Tool | What it does |
|---|---|
| `search_bakery_info` | Returns the 3 closest website passages, capped at 3,500 characters because Nova Sonic rejects oversized tool results. Uses the local index, or a Bedrock Knowledge Base when `KB_ID` is set |
| `check_delivery` | Geocodes the address with a Strands sub-agent on Nova Lite and the AWS Location MCP server, then checks the 10-mile zone around Boston Public Market |
| `send_order` | Emails the order to `BAKERY_EMAIL` and a confirmation to the customer over SMTP |
| `end_conversation` | Stops the session 3 seconds after the goodbye |

## Delivery rules
These are in the system prompt because the website doesn't describe the owner's delivery:
- **Owner delivery:** The owner delivers orders placed through the concierge within 10 miles of Boston Public Market, for a $5 fee. `check_delivery` confirms the zone.
- **Delivery apps:** DoorDash and Grubhub deliver orders placed on those apps.
- **Outside the zone:** The bot offers DoorDash, Grubhub, or pickup at Boston Public Market or Walpole.

## Knowledge base
The knowledge comes from the website. To refresh it after the site changes:
```
cd "MeltInYourMouth AI Concierge/knowledge-base"
python3 fetch_website.py      # respects robots.txt, 1 s between requests
python3 build_local_index.py  # about 10 s and well under a cent of Titan embeddings
```

**Why a local index rather than a Bedrock Knowledge Base:** The IAM user `pveer` (account 154959837837) isn't
allowed `bedrock:CreateKnowledgeBase`. It also can't use S3 Vectors beyond creating a bucket.
`build_knowledge_base.py` builds a Bedrock KB on S3 Vectors from the same pages once those permissions exist.
It was only run as far as creating the S3 bucket `meltinyourmouth-concierge-kb-154959837837` and uploading the
pages. The concierge switches to the Bedrock KB when `KB_ID` is set.

**Hours on the website:** The site is inconsistent about hours. Only the Place an Order page lists the full week
(Sun and Tue 11am-6pm, Wed and Thu 11am-7pm, Fri and Sat 10am-8pm), while other pages show only Fri and Sat in
their footer. The index builder keeps the complete block as its own "Store hours and locations" chunk and drops
the partial copies.

## Run
From the repo root:
```
source "AWS credentials.sh"               # AWS keys, plus SMTP_USER / SMTP_PASSWORD for order email
export BAKERY_EMAIL=<order inbox>
source .venv-sonic25/bin/activate         # strands-agents >= 1.59, Python 3.12+
python3 "MeltInYourMouth AI Concierge/concierge.py"
```
You also need `uvx` on your PATH for the AWS Location MCP server. Wear headphones, because echo cancellation is off.
Without SMTP settings or `BAKERY_EMAIL`, the bot asks the customer to call to place the order.

Order email uses Gmail SMTP on **port 465** (implicit TLS) by default, with a 20 s timeout. Many corporate networks
and VPNs block outbound port 587. On this Mac's VPN, 587 timed out while 465 connected in 0.06 s. Set
`SMTP_PORT=587` to use STARTTLS instead. Each order prints `[Order] Emailed ...` or `[Order] Email failed: ...`
in the terminal.

## What changed in the migration
- **Model:** Nova 2 Sonic is now Nova 2.5 Sonic. The voice is `tiffany` instead of `matthew`, and endpointing stays `MEDIUM`.
- **API:** `strands.experimental.bidi` is now `strands.bidi`, and `BidiNovaSonicModel` is now `BedrockNovaSonicModel`. `BidiAudioIO` and `BidiTextIO` became `AudioIO` and `ConsoleIO`, and `end_conversation` replaces the removed `stop_conversation`.
- **Bakery facts:** They come from the website through `search_bakery_info`. The old prompt's hard-coded hours and prices were wrong, for example cupcakes at $3.50 where the site says $4.
- **Prompt:** It's rewritten for Nova 2.5 Sonic: positive rules, one header style and a final check before speaking.
- **Bakery inbox:** The address comes from `BAKERY_EMAIL` instead of being hard-coded.
- **Sessions:** They restart automatically before Nova 2.5 Sonic's 8-minute limit.

## Tested (2026-12-24, headless against Bedrock, spoken audio from macOS `say`)
**Retrieval, 7 of 7 checks found the right facts:** cupcake prices, Sunday hours, gluten-free options, custom-order
notice, Kesar Pista, holiday gift box, and delivery apps.

**Voice conversation:**
| Customer says | Bot did | Bot said |
|---|---|---|
| What are your hours at Boston Public Market on Sunday? | `search_bakery_info` | Open 11am to 6pm on Sundays |
| Do you deliver? | (prompt rules) | Owner delivers within 10 miles for $5, also on DoorDash and Grubhub |
| How much is a dozen specialty cupcakes? | `search_bakery_info` | $52 |
| Goodbye | `end_conversation` | Goodbye, then the session ended |

An earlier run checked `check_delivery` with "one Kendall Square, Cambridge", which is inside the zone.

**Live mic tests:**
- **First call:** A full order (name, spelled email, pickup time, items, read-back, `send_order`) ran end to end. The program then crashed after the goodbye. `end_conversation` had called `agent.stop()` while the mic was still sending audio. It now signals `main()`, which cancels the run so cleanup stops the audio and the connection in order. A headless goodbye test shut down cleanly.
- **Second call:** The order email failed with `[Errno 65] No route to host`, because port 587 is blocked (see Run). It's fixed by the 465 default. An SMTP login check on 465 was accepted. A full order email after that fix is not tested yet.

## Open issue
The bot offers to take an order after every answer. Two prompt changes didn't stop it: "once per call" in the
order rules, and a final-check item. The "once per call" rule is still in the prompt.
