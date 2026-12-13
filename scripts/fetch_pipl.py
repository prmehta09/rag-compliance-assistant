"""Downloads the English translation of China's Personal Information Protection
Law (PIPL) and saves it as one file per article in data/rulebooks/pipl/, in the
same format as the GDPR files, so src/ingest.py can index it.

Why a script instead of committing the files: the translation is published by
Stanford's DigiChina project with a copyright notice and no reuse licence, so
the legal text stays on your own machine (data/rulebooks/pipl/ is gitignored)
and only this script lives in the repo.

Usage:
    venv\\Scripts\\python.exe scripts\\fetch_pipl.py
    venv\\Scripts\\python.exe scripts\\fetch_pipl.py --html saved_page.html

Use --html if the download is blocked: open the page in your browser, save it
("Save page as... > Webpage, HTML only"), and pass the saved file instead.

Important: this is an UNOFFICIAL translation. Only the Chinese text is legally
binding, so every PIPL citation Veritas makes is a citation of a translation.
"""

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import requests

SOURCE_URL = (
    "https://digichina.stanford.edu/work/"
    "translation-personal-information-protection-law-of-the-peoples-republic-of-china-effective-nov-1-2021/"
)
# The same article, served by the site's WordPress REST API. The page itself
# advertises this address in its HTML <link rel="alternate" type="application/json">
# header. We prefer it because asking for the plain page currently makes the
# server dribble out a few KB and then drop the connection, while the API
# returns the whole article in ~2 seconds - it skips rendering the page theme
# and just hands back the article body. Same server, same text, less work.
SOURCE_API_URL = "https://digichina.stanford.edu/wp-json/wp/v2/news/1508"
HTTP_TIMEOUT = 60

OUT_DIR = Path("data/rulebooks/pipl")
EXPECTED_ARTICLES = 74  # PIPL has 74 articles in 8 chapters

# Tags whose text should start on a new line when we flatten the page to text.
BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}
SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript"}

CHAPTER_RE = re.compile(r"^Chapter\s+([IVXLC]+)\b[\s:.\-–—]*(.*)$", re.IGNORECASE)
ARTICLE_RE = re.compile(r"^Article\s+(\d+)\b[\s:.：]*(.*)$", re.IGNORECASE)


class TextExtractor(HTMLParser):
    """Turns an HTML page into plain text, one block element per line,
    skipping scripts, styles and page navigation."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip_depth += 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)


def html_to_lines(html: str) -> list[str]:
    """Flatten the page to a list of non-empty, whitespace-tidied text lines."""
    extractor = TextExtractor()
    extractor.feed(html)
    text = "".join(extractor.parts)
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return [line for line in lines if line]


def split_into_articles(lines: list[str]) -> list[dict]:
    """Walk the lines in order and group them into articles.

    A line starting "Chapter <roman numeral>" sets the current chapter name; a
    line starting "Article <number>" starts a new article. Every other line is
    added to whichever article is open. Anything before Article 1 (page intro,
    translator's notes) is ignored.
    """
    articles: list[dict] = []
    chapter = ""
    current = None

    for line in lines:
        chapter_match = CHAPTER_RE.match(line)
        article_match = ARTICLE_RE.match(line)

        if chapter_match:
            title = chapter_match.group(2).strip()
            chapter = f"Chapter {chapter_match.group(1).upper()}" + (f": {title}" if title else "")
            continue

        if article_match:
            number = int(article_match.group(1))
            # Only accept the next article in sequence, so a sentence that happens
            # to start with "Article 5 ..." (a cross-reference) isn't mistaken for
            # a new article.
            expected = (articles[-1]["number"] + 1) if articles else 1
            if number == expected:
                current = {"number": number, "chapter": chapter, "paragraphs": []}
                articles.append(current)
                first_text = article_match.group(2).strip()
                if first_text:
                    current["paragraphs"].append(first_text)
                continue

        if current is not None:
            current["paragraphs"].append(line)

    # The last article is followed by the rest of the web page (footer, links),
    # so keep only its first paragraph. Article 74 is one sentence long.
    if articles and articles[-1]["number"] == EXPECTED_ARTICLES:
        articles[-1]["paragraphs"] = articles[-1]["paragraphs"][:1]
    return articles


def article_to_markdown(article: dict) -> str:
    """Format one article in the same layout as the GDPR rulebook files:
    a "# <citation>" title line, Source/Citation lines, then the text."""
    citation = f"Art. {article['number']} PIPL"
    title = f"{citation} — {article['chapter']}" if article["chapter"] else citation
    body = "\n\n".join(article["paragraphs"])
    return (
        f"# {title}\n"
        f"Source: {SOURCE_URL}\n"
        f"Citation: {citation} (unofficial English translation by DigiChina, Stanford University)\n\n"
        f"{body}\n"
    )


def fetch_from_api() -> str:
    """Download the article through the site's WordPress REST API.

    The reply is JSON; the article's HTML sits in content.rendered, which we
    hand back so the parser below sees the same kind of HTML either way.
    """
    print(f"Downloading {SOURCE_API_URL} ...")
    response = requests.get(SOURCE_API_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    return response.json()["content"]["rendered"]


def fetch_from_page() -> str:
    """Download the normal web page (the fallback if the API ever moves)."""
    print(f"Downloading {SOURCE_URL} ...")
    response = requests.get(SOURCE_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    return response.text


def load_html(argv: list[str]) -> str:
    """Get the article's HTML: from a saved file, the API, or the page itself.

    Order matters. A file passed with --html always wins. Otherwise we try the
    REST API first because the plain page is unreliable (see SOURCE_API_URL),
    and only fall back to the page if the API fails - so the script still works
    if either one of the two routes is down, rather than neither.
    """
    if "--html" in argv:
        path = Path(argv[argv.index("--html") + 1])
        print(f"Reading saved page from {path}...")
        return path.read_text(encoding="utf-8", errors="ignore")

    try:
        return fetch_from_api()
    except Exception as error:  # network error, timeout, or unexpected JSON
        print(f"  API route failed ({type(error).__name__}: {error}).")
        print("  Falling back to the full web page - this one is often very slow.")

    try:
        return fetch_from_page()
    except Exception as error:
        sys.exit(f"Could not download PIPL ({type(error).__name__}: {error}).\n"
                 f"Open {SOURCE_URL} in your browser, save it as HTML, and run again "
                 f"with --html <saved file>.")


def main():
    html = load_html(sys.argv[1:])
    articles = split_into_articles(html_to_lines(html))

    if not articles:
        sys.exit("Found no articles. The page layout may have changed: save the page "
                 "in your browser and run again with --html <file>.")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for article in articles:
        out_path = OUT_DIR / f"art_{article['number']:02d}.md"
        out_path.write_text(article_to_markdown(article), encoding="utf-8")

    print(f"Saved {len(articles)} articles to {OUT_DIR}/")
    if len(articles) != EXPECTED_ARTICLES:
        print(f"WARNING: expected {EXPECTED_ARTICLES} articles but found {len(articles)}. "
              f"Open a few files in {OUT_DIR}/ and check them before ingesting.")
    else:
        print("All 74 articles found. Spot-check art_38.md and art_74.md, then run src/ingest.py.")


if __name__ == "__main__":
    main()
