"""Download the pages listed in meltinyourmouthboston.com's sitemap and save their visible text.

Output: knowledge-base/website/<page>.txt, one file per page, each starting with its source URL.
These files are what build_knowledge_base.py uploads to the Bedrock Knowledge Base.

    python3 fetch_website.py

Respects robots.txt (all fetched pages are allowed for generic crawlers) and waits 1 s between requests.
"""
import re
import ssl
import time
import urllib.request
import urllib.robotparser
from html.parser import HTMLParser
from pathlib import Path

import certifi

SITE = "https://www.meltinyourmouthboston.com"
SKIP = {"privacy-policy"}  # legal boilerplate with no bakery facts
OUT = Path(__file__).resolve().parent / "website"
UA = "MeltInYourMouth-AI-Concierge-KB-builder/1.0"
CTX = ssl.create_default_context(cafile=certifi.where())


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, context=CTX, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


class TextExtractor(HTMLParser):
    """Collect visible text, one block per line, skipping scripts, styles, navigation and footers."""

    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section", "article", "td", "th"}
    # <button> is kept: Squarespace FAQ accordions put each question inside one.
    HIDDEN = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}

    def __init__(self):
        super().__init__()
        self.lines, self.buf, self.hidden = [], [], 0

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text:
            self.lines.append(text)
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        if tag in self.BLOCK:
            self.flush()

    def handle_endtag(self, tag):
        if tag in self.HIDDEN and self.hidden:
            self.hidden -= 1
        if tag in self.BLOCK:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            self.buf.append(data)


def page_text(html: str) -> str:
    p = TextExtractor()
    p.feed(html)
    p.flush()
    seen, lines = set(), []
    for line in p.lines:  # drop repeated lines (Squarespace repeats blocks for mobile layouts)
        if line not in seen:
            seen.add(line)
            lines.append(line)
    return "\n".join(lines)


def main():
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(get(f"{SITE}/robots.txt").splitlines())
    urls = re.findall(r"<loc>(https://www\.meltinyourmouthboston\.com/[^<]+)</loc>", get(f"{SITE}/sitemap.xml"))
    OUT.mkdir(exist_ok=True)
    for url in urls:
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if slug in SKIP:
            continue
        if not robots.can_fetch(UA, url):
            print(f"skip (robots.txt): {url}")
            continue
        text = page_text(get(url))
        (OUT / f"{slug}.txt").write_text(f"Source: {url}\n\n{text}\n")
        print(f"{slug}: {len(text):,} chars")
        time.sleep(1)


if __name__ == "__main__":
    main()
