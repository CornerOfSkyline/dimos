"""REWORK-02 tests for the static-capture acceptance rule.

These prove the tool cannot pass on invisible color checks, a missing send
audit, missing negative-swap evidence or a wrong requested count.  No live
run is involved.
"""

from __future__ import annotations

from typing import Any

from static_capture import acceptance_failures


def _summary() -> dict[str, Any]:
    return {
        "envelopes_accepted": 3,
        "rejections": 0,
        "rejections_by_reason": {},
        "frame_types_sent": ["hello"],
        "color_checks": [
            {
                "observation_seq": seq,
                "checks": {
                    name: {"visible": True, "dominant": True}
                    for name in ("red", "blue", "magenta")
                },
                "negative_swapped": {
                    name: {"visible": True, "dominant": False}
                    for name in ("red", "blue")
                },
            }
            for seq in range(3)
        ],
    }


def test_acceptance_passes_only_complete_evidence() -> None:
    assert acceptance_failures(_summary(), requested=3, save_frames=3) == []


def test_acceptance_fails_when_all_colors_invisible() -> None:
    summary = _summary()
    for item in summary["color_checks"]:
        for name in ("red", "blue", "magenta"):
            item["checks"][name] = {"visible": False, "dominant": False}
        for name in ("red", "blue"):
            item["negative_swapped"][name] = {
                "visible": False, "dominant": False}
    failures = acceptance_failures(summary, requested=3, save_frames=3)
    assert any("color_not_visible" in f for f in failures)
    assert any("negative_not_visible" in f for f in failures)


def test_acceptance_fails_without_send_audit() -> None:
    summary = _summary()
    summary.pop("frame_types_sent")
    failures = acceptance_failures(summary, requested=3, save_frames=3)
    assert any("send audit" in f for f in failures)


def test_acceptance_fails_when_negative_swap_is_not_detected() -> None:
    summary = _summary()
    summary["color_checks"][0]["negative_swapped"]["red"] = {
        "visible": True, "dominant": True}
    failures = acceptance_failures(summary, requested=3, save_frames=3)
    assert any("negative_swap_not_detected" in f for f in failures)


def test_acceptance_fails_on_count_rejects_or_missing_checks() -> None:
    summary = _summary()
    summary["envelopes_accepted"] = 2
    summary["rejections"] = 1
    summary["rejections_by_reason"] = {"stale": 1}
    summary["color_checks"] = summary["color_checks"][:1]
    failures = acceptance_failures(summary, requested=3, save_frames=3)
    assert any("requested 3" in f for f in failures)
    assert any("unexpected rejections" in f for f in failures)
    assert any("color-checked frames" in f for f in failures)
