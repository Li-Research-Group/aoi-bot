"""
Monthly model review. Run by .github/workflows/model-review.yml; also usable
by hand:

    python check_models.py --out model_review.md

Asks the Anthropic Models API what exists, compares it with the model the
pipeline uses (relevance.MODEL), and writes a markdown report. The first line
is "# <title>" and the rest is the issue body; the workflow turns that into a
GitHub issue so you get a notification.

What it can and can't tell you: the Models API lists models and their release
dates but NOT prices, so pricing is a manual check -- the report shows the
price recorded in stats.py next to a link to the live pricing page.
"""

import argparse
import os
from datetime import datetime, timezone

from relevance import MODEL
from stats import MODEL_PRICING

PRICING_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
MODELS_URL = "https://platform.claude.com/docs/en/about-claude/models/overview"


def _price_txt(price) -> str:
    return f"${price[0]:.2f} / ${price[1]:.2f}" if price else "not recorded"


def _vs_current(price, cur_price) -> str:
    if not price or not cur_price:
        return "?"
    r_in, r_out = price[0] / cur_price[0], price[1] / cur_price[1]
    return f"{r_in:.2f}x in, {r_out:.2f}x out"


def build_report(models: list[dict], current: str, pricing: dict, today: str) -> str:
    """models: [{"id", "display_name", "created_at"}] as returned by the
    Models API (created_at is an ISO string). Pure function -- no network."""
    by_id = {m["id"]: m for m in models}
    cur_price = pricing.get(current)
    cur = by_id.get(current)
    if cur is None:
        newer = []
    else:
        newer = sorted(
            (m for m in models if m["created_at"] > cur["created_at"]),
            key=lambda m: m["created_at"],
            reverse=True,
        )

    if cur is None:
        title = f"Model review {today[:7]}: `{current}` is no longer listed by the API"
    elif newer:
        title = f"Model review {today[:7]}: {len(newer)} model(s) newer than {current}"
    else:
        title = f"Model review {today[:7]}: no newer models than {current}"

    lines = [f"# {title}", ""]
    if cur is None:
        lines += [
            f"**`{current}` was not in the Models API listing** -- it may be retired "
            "or renamed. The weekly run will fail once it stops being served; "
            "pick a replacement now.",
            "",
        ]
    else:
        lines += [f"Current model: `{current}` (released {cur['created_at'][:10]}).", ""]

    if newer:
        lines += [
            "## Models released since", "",
            "| Model | ID | Released | Price in / out per 1M | vs current (per token) |",
            "|---|---|---|---|---|",
        ]
        for m in newer:
            lines.append(
                f"| {m['display_name']} | `{m['id']}` | {m['created_at'][:10]} "
                f"| {_price_txt(pricing.get(m['id']))} | {_vs_current(pricing.get(m['id']), cur_price)} |"
            )
        lines += [
            "",
            "Per-token price is not per-run cost: models differ in how many tokens the "
            "same text takes and how much they write. Sonnet 5.5 was cheaper per token "
            "than 4.6 but cost ~8% more on 60 real papers. Judge a candidate by "
            "`compare_models.py`, which prints token totals.",
            "",
        ]
    elif cur is not None:
        lines += ["No newer models are listed.", ""]

    unpriced = [m["id"] for m in newer if m["id"] not in pricing]
    lines += [
        "## Pricing (manual check)",
        "",
        f"Recorded in `stats.py` for `{current}`: {_price_txt(cur_price)}.",
        f"The API does not return prices -- verify the table against the live page: {PRICING_URL}",
    ]
    if unpriced:
        lines += [
            "",
            "**No price recorded yet for:** " + ", ".join(f"`{i}`" for i in unpriced)
            + " -- add them to `MODEL_PRICING` in `stats.py`.",
        ]
    lines += [
        "",
        "## Checklist",
        "",
        f"- [ ] Read the model list / deprecations: {MODELS_URL}",
        "- [ ] `MODEL_PRICING` in `stats.py` still matches the pricing page (update the table, "
        "and its \"as of\" date)",
        "- [ ] If a candidate looks worth it, compare it on real papers "
        f"(`python compare_models.py --a {current} --b <candidate-id>`)",
        "- [ ] To switch: change `MODEL` in `relevance.py` and update the tests that name the model",
        "- [ ] Close this issue (the next monthly run opens a fresh one)",
        "",
        "_Opened automatically by the model-review workflow._",
    ]
    return "\n".join(lines) + "\n"


def fetch_models(client) -> list[dict]:
    out = []
    for m in client.models.list(limit=100):  # auto-paginates
        created = m.created_at
        if not isinstance(created, str):
            created = created.astimezone(timezone.utc).isoformat()
        out.append({"id": m.id, "display_name": m.display_name, "created_at": created})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="model_review.md")
    args = ap.parse_args()

    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    today = datetime.now(timezone.utc).date().isoformat()
    report = build_report(fetch_models(client), MODEL, MODEL_PRICING, today)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(report)
    print(report)


if __name__ == "__main__":
    main()
