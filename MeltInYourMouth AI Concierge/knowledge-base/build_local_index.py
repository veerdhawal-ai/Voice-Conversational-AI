"""Build the concierge's local search index from website/ with Amazon Titan Text Embeddings v2.

Use this when a Bedrock Knowledge Base isn't available (it needs bedrock:CreateKnowledgeBase).
It splits each page into chunks of about 700 characters, embeds each chunk, and writes website_index.json.
The concierge embeds each question the same way and returns the closest chunks.

    python3 fetch_website.py      # refresh website/ from the live site
    python3 build_local_index.py  # needs AWS credentials with bedrock:InvokeModel on Titan v2
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import boto3

REGION = "us-east-1"
MODEL = "amazon.titan-embed-text-v2:0"
DIMENSION = 1024
CHUNK_CHARS = 700
HERE = Path(__file__).resolve().parent
PAGES = HERE / "website"
OUT = HERE / "website_index.json"

_bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def embed(text: str) -> list[float]:
    body = json.dumps({"inputText": text, "dimensions": DIMENSION, "normalize": True})
    resp = _bedrock.invoke_model(modelId=MODEL, body=body)
    return json.loads(resp["body"].read())["embedding"]


LOCATIONS_START = "Our Locations"
LOCATIONS_END = "5 West Street Walpole, MA 02081"  # last line of the locations block on every page


def split_locations(body: list[str]) -> tuple[list[str], list[str]]:
    """Separate a page's 'Our Locations' footer from its content. Most pages show only part of the
    weekly hours in that footer, so the footers are indexed once, separately (see main)."""
    if LOCATIONS_START not in body:
        return body, []
    start = body.index(LOCATIONS_START)
    end = body.index(LOCATIONS_END) + 1 if LOCATIONS_END in body[start:] else len(body)
    return body[:start] + body[end:], body[start:end]


def chunks_for(page: Path) -> tuple[list[dict], list[str], str]:
    lines = page.read_text().splitlines()
    url = lines[0].removeprefix("Source: ").strip()
    body = [ln for ln in lines[1:] if ln.strip() and ln.strip() != "0"]
    title = body[0].split("—")[0].split("|")[0].strip() if body else page.stem
    body, locations = split_locations(body)
    out, cur = [], []
    for line in body[1:]:
        if cur and sum(len(x) + 1 for x in cur) + len(line) > CHUNK_CHARS:
            out.append(cur)
            cur = cur[-1:]  # one line of overlap keeps a heading with the text after it
        cur.append(line)
    if cur:
        out.append(cur)
    chunks = [{"url": url, "page": title, "text": f"{title}\n" + "\n".join(c)} for c in out]
    return chunks, locations, url


def main():
    pages = sorted(PAGES.glob("*.txt"))
    if not pages:
        raise SystemExit("website/ is empty; run fetch_website.py first")
    chunks, footers = [], []
    for p in pages:
        page_chunks, locations, url = chunks_for(p)
        chunks += page_chunks
        if locations:
            footers.append((locations, url))
    if footers:
        # Keep the most complete locations block (the one listing the most hours) as one chunk.
        locations, url = max(footers, key=lambda f: len(f[0]))
        chunks.append({"url": url, "page": "Store hours and locations",
                       "text": "Store hours, opening times and pickup locations\n" + "\n".join(locations)})
        print(f"locations block: kept the {len(locations)}-line version from {url}, "
              f"dropped {len(footers) - 1} partial copies")
    t0 = time.perf_counter()
    for i, c in enumerate(chunks):
        c["id"] = i
        c["vector"] = [round(x, 6) for x in embed(c["text"])]
    OUT.write_text(json.dumps({
        "model": MODEL, "dimension": DIMENSION, "normalized": True,
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pages": len(pages), "chunks": chunks,
    }))
    print(f"{len(chunks)} chunks from {len(pages)} pages embedded in {time.perf_counter() - t0:.1f}s -> {OUT.name}")


if __name__ == "__main__":
    main()
