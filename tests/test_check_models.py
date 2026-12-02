"""Tests for check_models.build_report -- pure, no network."""

from check_models import build_report

MODELS = [
    {"id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6", "created_at": "2026-02-01T00:00:00Z"},
    {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "created_at": "2026-10-01T00:00:00Z"},
    {"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5", "created_at": "2026-11-01T00:00:00Z"},
]
PRICING = {"claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}


def test_lists_only_models_newer_than_current():
    report = build_report(MODELS, "claude-sonnet-5-5", PRICING, "2026-12-01")
    assert report.splitlines()[0] == "# Model review 2026-12: 1 model(s) newer than claude-sonnet-5-5"
    assert "`claude-haiku-5-5`" in report
    assert "`claude-sonnet-4-6`" not in report
    assert "$2.00 / $10.00" in report


def test_candidate_price_compared_with_current():
    report = build_report(MODELS, "claude-sonnet-5-5", PRICING, "2026-12-01")
    assert "$0.10 / $0.50" in report
    assert "0.05x in, 0.05x out" in report


def test_newer_model_without_price_is_flagged():
    report = build_report(MODELS, "claude-sonnet-5-5", {"claude-sonnet-5-5": (2.0, 10.0)}, "2026-12-01")
    assert "No price recorded yet for:** `claude-haiku-5-5`" in report


def test_no_newer_models():
    report = build_report(MODELS[:2], "claude-sonnet-5-5", PRICING, "2026-12-01")
    assert report.splitlines()[0].endswith("no newer models than claude-sonnet-5-5")
    assert "No newer models are listed." in report


def test_current_model_missing_from_api_is_flagged():
    report = build_report(MODELS[:1], "claude-sonnet-5-5", PRICING, "2026-12-01")
    assert "no longer listed" in report.splitlines()[0]
    assert "may be retired" in report
