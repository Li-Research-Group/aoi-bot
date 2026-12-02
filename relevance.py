"""
Scores each candidate paper against the group's topic list using the
Claude API, so the Slack digest only carries genuinely relevant papers
instead of everything a broad keyword search turns up.
"""

import json
import os

from config import JOURNALS, JOURNAL_ISSNS, TOPICS

MODEL = "claude-haiku-5-5"
EFFORT = "low"

# Papers from a tracked journal with no abstract (Elsevier releases none) are
# still scored -- on the title alone. Papers from anywhere else with no
# abstract are dropped: title-only scoring of the whole OpenAlex firehose is
# too noisy.
_TRACKED_JOURNALS = set(JOURNALS) | set(JOURNAL_ISSNS)

def _topic_line(name: str, cfg: dict) -> str:
    keywords = ", ".join(cfg["keywords"])
    if cfg.get("description"):
        # Free text takes priority -- it can express inclusion/exclusion
        # nuance a bare keyword list can't -- but keywords are still shown
        # as examples.
        return f"- {name}: {cfg['description']} (example terms: {keywords})"
    return f"- {name}: {keywords}"


_TOPIC_DESCRIPTIONS = "\n".join(_topic_line(name, cfg) for name, cfg in TOPICS.items())

_SYSTEM_PROMPT = f"""You screen research paper abstracts for a research group's weekly \
literature digest. The group's topics are:

{_TOPIC_DESCRIPTIONS}

For the given paper, decide which of these topics (if any) it is genuinely \
relevant to -- not just superficially keyword-adjacent. A paper can match \
zero, one, or more than one topic. Respond with ONLY a JSON object, no \
other text, in this exact shape:

{{"relevant": true/false, "topics": ["<topic name>", ...], "reason": "<one short sentence>"}}

If "relevant" is false, "topics" should be an empty list.

Only papers written in English qualify. If the title is not in English, mark \
the paper not relevant regardless of topic, with the reason "not in English" \
-- even when the abstract is in English (some repositories attach an English \
abstract to a French, Vietnamese, etc. paper). The same goes for a non-English \
abstract under an English title.

Some papers have no abstract (the publisher does not release one). For those, \
judge from the title and journal alone and be conservative -- only mark it \
relevant if the title clearly and specifically points to one of the topics.
"""


def _extract_json(text: str) -> dict | None:
    """Parse the model's reply as a JSON object. Tolerates a code fence or a
    sentence of prose around the object (some models add one); returns None
    if no JSON object can be recovered."""
    text = text.strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            result = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict):
            return result
    return None


def score_paper(client, paper: dict) -> tuple[dict, tuple[int, int]]:
    """Returns ({"relevant": bool, "topics": [...], "reason": str},
    (input_tokens, output_tokens)) -- the token counts feed the run stats."""
    abstract = (paper.get("abstract") or "").strip()
    body = (
        f"Abstract: {abstract}"
        if abstract
        else "Abstract: (none available -- judge from the title and journal, conservatively)"
    )
    user_content = f"Title: {paper['title']}\nJournal: {paper.get('journal', '')}\n{body}"
    response = client.messages.create(
        model=MODEL,
        # Headroom for the JSON; effort stays low, the setting that was tested
        # (see compare_models.py).
        max_tokens=1000,
        output_config={"effort": EFFORT},
        system=_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_content}],
    )
    usage = getattr(response, "usage", None)
    tokens = (getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0)
    text = "".join(block.text for block in response.content if block.type == "text")
    result = _extract_json(text)
    if result is None:
        print(f"[warn] could not parse relevance response for '{paper['title'][:60]}': {text[:200]}")
        return {"relevant": False, "topics": [], "reason": "parse error"}, tokens
    return result, tokens


def filter_relevant(papers: list[dict], client=None) -> tuple[list[dict], dict]:
    """Runs score_paper over every candidate and attaches the result.

    Returns (kept, accounting) where kept is the papers judged relevant
    (each with "topics"/"reason"/"title_only" added) and accounting is
    {"scored", "skipped_no_abstract", "input_tokens", "output_tokens"}
    for the run stats record. `client` is injected in tests; production
    callers omit it and a real Anthropic client is built here."""
    if client is None:
        import anthropic
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    kept = []
    scored = skipped_no_abstract = in_tokens = out_tokens = 0
    for paper in papers:
        has_abstract = bool((paper.get("abstract") or "").strip())
        # No abstract + not a tracked journal -> skip (see _TRACKED_JOURNALS).
        if not has_abstract and paper.get("journal", "") not in _TRACKED_JOURNALS:
            skipped_no_abstract += 1
            continue
        result, (ti, to) = score_paper(client, paper)
        scored += 1
        in_tokens += ti
        out_tokens += to
        if result.get("relevant") and result.get("topics"):
            paper["topics"] = result["topics"]
            paper["reason"] = result.get("reason", "")
            paper["title_only"] = not has_abstract
            kept.append(paper)
    acct = {
        "scored": scored,
        "skipped_no_abstract": skipped_no_abstract,
        "input_tokens": in_tokens,
        "output_tokens": out_tokens,
    }
    return kept, acct


# Lowercased keyword -> topic name, for the offline heuristic below.
_KEYWORD_TOPIC = {
    kw.lower(): name
    for name, cfg in TOPICS.items()
    for kw in cfg["keywords"]
}


def heuristic_filter(papers: list[dict]) -> tuple[list[dict], dict]:
    """Offline stand-in for filter_relevant used by DRY_RUN: matches each
    topic's keywords as substrings of the title + abstract. Same
    (kept, accounting) contract, but spends zero Claude tokens. The
    grouping is crude -- it exists to exercise the digest/stats path in
    the dry-run workflow, not to replace real relevance scoring."""
    kept = []
    scored = skipped_no_abstract = 0
    for paper in papers:
        has_abstract = bool((paper.get("abstract") or "").strip())
        if not has_abstract and paper.get("journal", "") not in _TRACKED_JOURNALS:
            skipped_no_abstract += 1
            continue
        scored += 1
        haystack = f"{paper.get('title', '')} {paper.get('abstract', '')}".lower()
        topics = sorted({
            topic for kw, topic in _KEYWORD_TOPIC.items() if kw in haystack
        })
        if topics:
            paper["topics"] = topics
            paper["reason"] = "keyword match (dry run -- not Claude-scored)"
            paper["title_only"] = not has_abstract
            kept.append(paper)
    acct = {"scored": scored, "skipped_no_abstract": skipped_no_abstract,
            "input_tokens": 0, "output_tokens": 0}
    return kept, acct
