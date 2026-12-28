import json

import pytest

from voice_computer_use.voice.streaming_json import ActionStreamParser

CLICK = {"action": "click", "x": 1, "y": 2}
TYPE_DOT = {"action": "type", "text": "."}
DONE = {"action": "done", "reply": "تمام شد"}


def feed_chars(parser, text):
    out = []
    for ch in text:
        out.extend(parser.feed(ch))
    return out


def feed_chunks(parser, text, size):
    out = []
    for i in range(0, len(text), size):
        out.extend(parser.feed(text[i : i + size]))
    return out


# -- single objects ---------------------------------------------------------


def test_single_object_char_by_char():
    p = ActionStreamParser()
    s = json.dumps(CLICK)
    for ch in s[:-1]:
        assert p.feed(ch) == []
    assert p.feed(s[-1]) == [CLICK]
    assert p.feed("") == []
    assert p.text == s


def test_single_object_every_two_way_split():
    s = json.dumps({"action": "wait", "seconds": 0.5})
    for cut in range(len(s) + 1):
        p = ActionStreamParser()
        out = p.feed(s[:cut]) + p.feed(s[cut:])
        assert out == [{"action": "wait", "seconds": 0.5}], cut


def test_multiple_single_objects_in_one_feed_in_order():
    p = ActionStreamParser()
    s = json.dumps(CLICK) + "\n" + json.dumps(TYPE_DOT) + json.dumps(DONE)
    assert p.feed(s) == [CLICK, TYPE_DOT, DONE]


def test_split_inside_unicode_escape_and_escaped_quote():
    action = {"action": "type", "text": 'say "hi" سلام'}
    s = json.dumps(action)  # ensure_ascii: Persian becomes \uXXXX
    assert "\\u" in s
    assert feed_chars(ActionStreamParser(), s) == [action]


# -- batches ------------------------------------------------------------------


BATCH = {"actions": [CLICK, TYPE_DOT, DONE], "why": "send"}


def test_batch_char_by_char():
    s = json.dumps(BATCH)
    assert feed_chars(ActionStreamParser(), s) == [CLICK, TYPE_DOT, DONE]


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 16])
def test_batch_many_chunk_sizes(size):
    s = json.dumps(BATCH)
    assert feed_chunks(ActionStreamParser(), s, size) == [CLICK, TYPE_DOT, DONE]


def test_batch_every_two_way_split():
    s = json.dumps(BATCH)
    for cut in range(len(s) + 1):
        p = ActionStreamParser()
        out = p.feed(s[:cut]) + p.feed(s[cut:])
        assert out == [CLICK, TYPE_DOT, DONE], cut


def test_batch_inner_emitted_before_outer_closes():
    s = json.dumps(BATCH)
    p = ActionStreamParser()
    # Everything up to and including the first inner object's closing brace.
    cut = s.index("}") + 1
    assert p.feed(s[:cut]) == [CLICK]
    # Second inner action complete, outer array/object still open.
    cut2 = s.index("}", cut) + 1
    assert p.feed(s[cut:cut2]) == [TYPE_DOT]
    # Rest of the stream: only the final inner action, wrapper never emitted.
    assert p.feed(s[cut2:]) == [DONE]
    assert p.feed("trailing prose") == []


def test_batch_wrapper_never_emitted_as_action():
    p = ActionStreamParser()
    out = p.feed(json.dumps(BATCH))
    assert out == [CLICK, TYPE_DOT, DONE]
    assert all(a.get("action") for a in out)


def test_batch_why_key_before_actions():
    s = '{"why": "plan", "actions": [%s, %s]}' % (
        json.dumps(CLICK),
        json.dumps(TYPE_DOT),
    )
    assert feed_chars(ActionStreamParser(), s) == [CLICK, TYPE_DOT]


def test_batch_inner_emitted_before_outer_closes_why_first():
    inner = json.dumps(CLICK)
    s = '{"why": "plan", "actions": [%s, %s]}' % (inner, json.dumps(TYPE_DOT))
    p = ActionStreamParser()
    cut = s.index("}", s.index("[")) + 1
    assert p.feed(s[:cut]) == [CLICK]
    assert p.feed(s[cut:]) == [TYPE_DOT]


def test_action_after_batch_in_same_stream():
    s = json.dumps(BATCH) + " " + json.dumps({"action": "key", "key": "enter"})
    p = ActionStreamParser()
    out = feed_chunks(p, s, 3)
    assert out == [CLICK, TYPE_DOT, DONE, {"action": "key", "key": "enter"}]


# -- fences and prose -----------------------------------------------------------


def test_markdown_fence_and_prose():
    s = (
        "Let me do that.\n```json\n"
        + json.dumps(CLICK)
        + "\n```\nDone thinking."
    )
    assert feed_chars(ActionStreamParser(), s) == [CLICK]


def test_fence_without_language_and_prose_around_batch():
    s = "باشه:\n```\n" + json.dumps(BATCH) + "\n```\n"
    assert feed_chunks(ActionStreamParser(), s, 4) == [CLICK, TYPE_DOT, DONE]


def test_prose_with_braces_before_json():
    s = 'use {curly} braces, then {"action": "key", "key": "tab"} ok'
    p = ActionStreamParser()
    out = feed_chars(p, s)
    assert out == [{"action": "key", "key": "tab"}]


# -- non-actions and strings ----------------------------------------------------


def test_non_action_json_never_emitted():
    p = ActionStreamParser()
    assert p.feed('{"foo": 1, "bar": {"action": "click"}}') == []
    assert p.feed('{"action": "explode", "x": 1}') == []
    assert p.feed('{"actions": "not-a-list"}') == []
    assert p.feed('{"actions": [{"nope": true}, {"action": "unknown"}]}') == []
    assert p.feed(json.dumps(CLICK)) == [CLICK]


def test_json_looking_string_inside_text_not_emitted():
    inner = '{"action":"click","x":0,"y":0}'
    action = {"action": "type", "text": inner}
    s = json.dumps(action)
    assert feed_chars(ActionStreamParser(), s) == [action]


def test_escaped_quotes_and_braces_in_strings():
    action = {
        "action": "type",
        "text": 'a "quoted" {brace} and }{"nested": true} end',
    }
    s = json.dumps(action)
    assert feed_chars(ActionStreamParser(), s) == [action]
    # Followed by a real action, which is still found.
    p = ActionStreamParser()
    assert p.feed(s + json.dumps(CLICK)) == [action, CLICK]


def test_persian_text():
    action = {"action": "done", "reply": "سلام! کار تمام شد ✅"}
    s = json.dumps(action, ensure_ascii=False)
    assert feed_chars(ActionStreamParser(), s) == [action]
    s_ascii = json.dumps(action)  # \uXXXX escapes, split everywhere
    assert feed_chars(ActionStreamParser(), s_ascii) == [action]


# -- nested structures ----------------------------------------------------------


def test_annotate_with_nested_marks():
    action = {
        "action": "annotate",
        "marks": [
            {"x": 10, "y": 20, "label": "دکمهٔ ارسال"},
            {"x": 30, "y": 40, "label": "{"},
        ],
        "why": "mark targets",
    }
    s = json.dumps(action, ensure_ascii=False)
    p = ActionStreamParser()
    out = feed_chars(p, s)
    assert out == [action]  # exactly once; marks are not actions


def test_annotate_inside_batch():
    action = {
        "action": "annotate",
        "marks": [{"x": 1, "y": 2}],
    }
    s = json.dumps({"actions": [action, CLICK]})
    assert feed_chunks(ActionStreamParser(), s, 5) == [action, CLICK]


# -- duplicates / reset / allowed set -------------------------------------------


def test_no_duplicate_emissions_across_feeds():
    p = ActionStreamParser()
    s = json.dumps(CLICK)
    assert p.feed(s) == [CLICK]
    assert p.feed("") == []
    assert p.feed(" some prose ") == []
    assert p.feed(json.dumps(TYPE_DOT)) == [TYPE_DOT]
    assert p.feed("") == []


def test_no_duplicates_char_by_char_then_remainder():
    p = ActionStreamParser()
    s = json.dumps(BATCH)
    out = []
    for ch in s:
        out.extend(p.feed(ch))
    out.extend(p.feed(""))  # "remaining text" style extra calls emit nothing
    out.extend(p.feed("done."))
    assert out == [CLICK, TYPE_DOT, DONE]


def test_reset_clears_text_and_pending_partial():
    p = ActionStreamParser()
    p.feed('{"action": "click", "x":')
    assert p.text == '{"action": "click", "x":'
    p.reset()
    assert p.text == ""
    # The discarded partial must not combine with new input.
    assert p.feed(json.dumps(TYPE_DOT)) == [TYPE_DOT]
    p.reset()
    assert feed_chars(p, json.dumps(CLICK)) == [CLICK]


def test_custom_allowed_actions():
    p = ActionStreamParser(allowed_actions={"click"})
    assert p.feed(json.dumps(TYPE_DOT)) == []
    s = json.dumps({"actions": [TYPE_DOT, CLICK, DONE]})
    assert feed_chars(p, s) == [CLICK]


def test_custom_allowed_actions_empty_set():
    p = ActionStreamParser(allowed_actions=set())
    assert p.feed(json.dumps(BATCH)) == []


def test_default_allowed_set_covers_required_names():
    p = ActionStreamParser()
    names = [
        "click", "move", "drag", "type", "key", "hotkey", "scroll", "wait",
        "open_url", "launch_app", "click_ref", "type_ref", "annotate",
        "clear_annotations", "ask", "done",
    ]
    for name in names:
        assert p.feed(json.dumps({"action": name})) == [{"action": name}], name


def test_text_accumulates_raw_input():
    p = ActionStreamParser()
    p.feed("ab")
    p.feed("cd")
    assert p.text == "abcd"


def test_incomplete_object_emits_nothing_until_complete():
    p = ActionStreamParser()
    assert p.feed('{"action": "scroll", "direction": "down", "am') == []
    assert p.feed('ount": 3}') == [
        {"action": "scroll", "direction": "down", "amount": 3}
    ]
