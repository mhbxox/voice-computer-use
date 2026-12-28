import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_computer_use.ui.annotation_overlay import (
    ALLOWED_MARK_TYPES,
    AnnotationOverlay,
    normalize_marks,
    parse_annotations_json,
)


# ---------------- normalize_marks ----------------

def test_allowed_types():
    assert ALLOWED_MARK_TYPES == {"circle", "arrow", "highlight", "label"}


def test_normalize_circle_clamps_and_strips():
    marks = normalize_marks(
        [{"type": "circle", "x": -50, "y": 99999, "r": 9999, "junk": 1, "color": "red"}],
        800, 600,
    )
    assert marks == [{"type": "circle", "x": 0, "y": 599, "r": 600}]


def test_normalize_circle_radius_minimum():
    marks = normalize_marks([{"type": "circle", "x": 10, "y": 10, "r": 1}], 800, 600)
    assert marks[0]["r"] == 4


def test_normalize_arrow_clamps():
    marks = normalize_marks(
        [{"type": "arrow", "x1": -1, "y1": 0, "x2": 801, "y2": 600}], 800, 600
    )
    assert marks == [{"type": "arrow", "x1": 0, "y1": 0, "x2": 799, "y2": 599}]


def test_normalize_highlight_normalizes_order():
    marks = normalize_marks(
        [{"type": "highlight", "x1": 100, "y1": 50, "x2": 10, "y2": 5}], 800, 600
    )
    assert marks == [{"type": "highlight", "x1": 10, "y1": 5, "x2": 100, "y2": 50}]


def test_normalize_label_truncates_and_strips():
    marks = normalize_marks(
        [{"type": "label", "x": 5, "y": 5, "text": "  " + "a" * 120 + "  "}], 800, 600
    )
    assert marks[0]["text"] == "a" * 80
    assert normalize_marks([{"type": "label", "x": 5, "y": 5, "text": "   "}], 800, 600) == []


def test_normalize_rejects_unknown_nan_inf_and_bad():
    bad = [
        {"type": "scribble", "x": 1, "y": 1},
        {"type": "circle", "x": float("nan"), "y": 1, "r": 5},
        {"type": "circle", "x": 1, "y": float("inf"), "r": 5},
        {"type": "arrow", "x1": 0, "y1": 0, "x2": "nope", "y2": 1},
        {"type": "circle", "x": 1, "y": 1},  # missing r
        {"x": 1, "y": 1},
        "not-a-dict",
        None,
        {"type": "label", "x": True, "y": 1, "text": "x"},  # bool coord
        {"type": "label", "x": 1, "y": 1, "text": 42},
    ]
    assert normalize_marks(bad, 800, 600) == []


def test_normalize_accepts_containers_and_json_string():
    raw = {"marks": [{"type": "circle", "x": 1, "y": 2, "r": 10}]}
    assert normalize_marks(raw, 800, 600)[0]["x"] == 1
    assert normalize_marks(json.dumps(raw), 800, 600)[0]["x"] == 1
    assert normalize_marks(json.dumps(raw["marks"]), 800, 600)[0]["x"] == 1
    assert normalize_marks("not json", 800, 600) == []
    assert normalize_marks(None, 800, 600) == []
    assert normalize_marks([], 0, 600) == []
    assert normalize_marks([], 800, -1) == []


def test_normalize_max_marks_cap():
    many = [{"type": "circle", "x": i, "y": i, "r": 5} for i in range(30)]
    assert len(normalize_marks(many, 800, 600)) == 12
    assert len(normalize_marks(many, 800, 600, max_marks=3)) == 3
    assert normalize_marks(many, 800, 600, max_marks=0) == []


def test_normalize_unicode_label_and_rounding():
    marks = normalize_marks(
        [{"type": "label", "x": 10.6, "y": 20.4, "text": "اینجا کلیک کن 👈"}], 800, 600
    )
    assert marks == [{"type": "label", "x": 11, "y": 20, "text": "اینجا کلیک کن 👈"}]
    # NaN inside JSON string (json.loads accepts NaN literal)
    assert normalize_marks('[{"type":"circle","x":NaN,"y":1,"r":5}]', 800, 600) == []
    assert math.isnan(float("nan"))  # sanity no-op


def test_normalize_rejects_nan_via_values():
    marks = normalize_marks(
        [
            {"type": "arrow", "x1": 0, "y1": 0, "x2": float("nan"), "y2": 0},
            {"type": "circle", "x": 1, "y": 2, "r": 5},
        ],
        100, 100,
    )
    assert len(marks) == 1 and marks[0]["type"] == "circle"


# ---------------- parse_annotations_json ----------------

def test_parse_plain_and_fenced():
    payload = {"reply": "look here", "marks": [{"type": "circle", "x": 1, "y": 2, "r": 9}]}
    assert parse_annotations_json(json.dumps(payload)) == ("look here", payload["marks"])
    fenced = "```json\n" + json.dumps(payload) + "\n```"
    assert parse_annotations_json(fenced) == ("look here", payload["marks"])
    bare_fence = "```\n" + json.dumps(payload) + "\n```"
    assert parse_annotations_json(bare_fence) == ("look here", payload["marks"])


def test_parse_prose_and_invalid_return_none():
    assert parse_annotations_json("Just a normal sentence.") is None
    assert parse_annotations_json("") is None
    assert parse_annotations_json("{not valid json") is None
    assert parse_annotations_json('{"unrelated": 1}') is None
    assert parse_annotations_json("```json\n{bad}\n```") is None


def test_parse_reply_only_and_missing_reply():
    assert parse_annotations_json('{"reply": "hi"}') == ("hi", [])
    assert parse_annotations_json('{"marks": []}') == ("", [])


def test_parse_then_normalize_roundtrip():
    text = '```json\n{"reply":"ok","marks":[{"type":"highlight","x1":90,"y1":90,"x2":10,"y2":10,"extra":1}]}\n```'
    parsed = parse_annotations_json(text)
    assert parsed is not None
    reply, marks = parsed
    assert reply == "ok"
    assert normalize_marks(marks, 100, 100) == [
        {"type": "highlight", "x1": 10, "y1": 10, "x2": 90, "y2": 90}
    ]


# ---------------- GUI (skipped without display) ----------------

def _gui_available():
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk

        return Gdk.Display.get_default() is not None
    except Exception:
        return False


@pytest.mark.skipif(not _gui_available(), reason="no GTK display")
def test_overlay_window_creation_without_map():
    overlay = AnnotationOverlay(layer=False)
    try:
        assert overlay._ensure_window() is True
        assert overlay.win is not None
        # Not shown/active yet.
        assert overlay.is_active() is False
        overlay._marks = normalize_marks(
            [{"type": "circle", "x": 1, "y": 1, "r": 5}], 100, 100
        )
        assert overlay._set_empty_input_region(overlay.win) in (True, False)
        overlay.clear()
        assert overlay._marks == []
        assert overlay.is_active() is False
    finally:
        overlay.shutdown()
    assert overlay.win is None


@pytest.mark.skipif(not _gui_available(), reason="no GTK display")
def test_overlay_show_with_zero_duration_then_clear():
    overlay = AnnotationOverlay(layer=False)
    try:
        ok = overlay.show_marks(
            [{"type": "label", "x": 5, "y": 5, "text": "hi"}], 200, 100, duration_s=0
        )
        assert ok is True
        assert overlay.is_active() is True
        overlay.clear()
        assert overlay.is_active() is False
        # Empty marks -> False, no crash.
        assert overlay.show_marks([], 200, 100) is False
    finally:
        overlay.shutdown()


def test_overlay_no_display_safe_construction():
    overlay = AnnotationOverlay(layer=False)
    # Construction must not crash regardless of display; clear/shutdown safe.
    overlay.clear()
    overlay.shutdown()
    assert overlay.is_active() is False
    assert overlay.win is None
