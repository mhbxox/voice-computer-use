import pytest

from voice_computer_use.voice import wake_phrase as wp


@pytest.mark.parametrize("text", [
    "hey jarvis",
    "Hey Jarvis!",
    "هی جارویس",
    "حی‌جارویس،",
    "هی جارویس!",
    "هیجان نیست.",
    "هیجانی نیست",
    "حیجان نیست",
    "پیجابیس",
    "هی جابیس",
    "hey jarvis, hey jarvis",
])
def test_wake_only_variants_are_silent(text):
    assert wp.is_wake_only(text) is True
    matched, rem = wp.strip_wake_phrase(text)
    assert matched is True and rem == ""


@pytest.mark.parametrize("text,expected", [
    ("Hey Jarvis, تلگرام رو ببند.", "تلگرام رو ببند."),
    ("هیجان نیست و تلگرام رو ببند", "تلگرام رو ببند"),
    ("حیجارویس، تلگرام رو باز کن", "تلگرام رو باز کن"),
    ("هی جارویس تلگرام رو ببند", "تلگرام رو ببند"),
    ("hey jarvis and open telegram", "open telegram"),
])
def test_wake_prefix_is_stripped_from_command(text, expected):
    matched, rem = wp.strip_wake_phrase(text)
    assert matched is True
    assert rem == expected
    assert wp.is_wake_only(text) is False


@pytest.mark.parametrize("text", [
    "تلگرام رو ببند",
    "سلام خوبی",
    "هیچی",
    "open telegram",
    "",
])
def test_non_wake_phrases_left_untouched(text):
    matched, rem = wp.strip_wake_phrase(text)
    assert matched is False and rem == text
    assert wp.is_wake_only(text) is False


def test_custom_configured_phrase_and_model_aliases():
    settings = {"wake_word": {"model": "alexa", "phrase": "سلام رفیق"}}
    assert wp.is_wake_only("سلام رفیق!", settings=settings) is True
    assert wp.is_wake_only("الکسا", settings=settings) is True
    matched, rem = wp.strip_wake_phrase("سلام رفیق، تلگرام رو باز کن", settings=settings)
    assert matched and rem == "تلگرام رو باز کن"
    # hey_jarvis aliases are not active for alexa config
    assert wp.is_wake_only("هیجان نیست", settings=settings) is False


def test_fold_and_compact_normalize_orthography():
    assert wp.compact_text("هی‌جارویس") == wp.compact_text("هی جارویس")
    assert wp.compact_text("علي") == wp.compact_text("علی")
    assert wp.compact_text("كيف") == wp.compact_text("کیف")
