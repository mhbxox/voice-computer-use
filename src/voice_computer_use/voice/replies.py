"""Centralized English reply templates (reply_language = en)."""
from __future__ import annotations

REPLIES = {
    "ready": "Ready",
    "listening": "Listening…",
    "processing": "Processing…",
    "stopped": "Stopped.",
    "mic_error": "Microphone error",
    "stt_error": "STT error",
    "heard_nothing": "I didn't hear anything.",
    "unknown": "I didn't catch a command in that. Try saying it another way.",
    "open_failed": "Could not open {key}: {code}",
    "activated": "Brought {key} to the front.",
    "launched": "Opened {key}.",
    "closed_one": "Closed {key}.",
    "closed_many": "Closed {n} windows of {key}.",
    "window_not_open": "No open window found for {key}.",
    "close_failed": "Could not close {key}: {code}",
    "maximized": "Maximized {label}.",
    "minimized": "Minimized {label}.",
    "restored": "Restored {label} to normal.",
    "fullscreen": "Put {label} in fullscreen.",
    "unfullscreen": "Removed {label} from fullscreen.",
    "window_changed": "Updated {label}.",
    "window_not_found": "No matching window found.",
    "snap_left": "Moved {label} to the left half.",
    "snap_right": "Moved {label} to the right half.",
    "split": "Arranged {left} on the left and {right} on the right.",
    "split_failed": "Could not complete split screen: {code}",
    "no_second_window": "I couldn't find a second window to split the screen with.",
    "web_search": "Searching Brave for “{query}”.",
    "web_search_failed": "Could not open Brave: {code}",
    "file_created": "Created file: {path}",
    "file_failed": "Could not create file: {code}",
    "note_created": "Created note “{title}”.",
    "note_failed": "Could not create note: {code}",
    "stt_no_text": "I didn't hear any speech.",
    "preview_prompt": "Preview: {summary}\nApprove or cancel (say yes / no or approve / cancel).",
    "preview_approved": "Approved.",
    "preview_cancelled": "Cancelled.",
    "preview_expired": "Preview expired (cancelled).",
    "preview_pending": "A preview is waiting for approval. Say yes/approve or no/cancel first.",
    "settings_updated": "Updated: {what}.",
    "brain_switched": "Switched brain to {label}.",
    "memory_cleared": "Conversation memory cleared.",
    "doctor_saved": "Doctor report saved to {path}: {ok} ok, {warn} warn, {fail} fail.",
    "mouse_clicked": "Clicked ({button}).",
    "mouse_scrolled": "Scrolled ({direction}).",
    "mouse_moved": "Moved the pointer to {where}.",
    "text_typed": "Typed the text.",
    "key_pressed": "Pressed {key}.",
    "key_combo": "Pressed {combo}.",
    "input_failed": "Input action failed: {code}",
}


def R(_key: str, **kwargs) -> str:
    tpl = REPLIES.get(_key, _key)
    try:
        return tpl.format(**kwargs)
    except Exception:
        return tpl
