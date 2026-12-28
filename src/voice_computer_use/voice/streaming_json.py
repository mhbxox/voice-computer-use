"""Incremental parser for streamed assistant action JSON.

Assistant (vision-model) output arrives as arbitrary text deltas.  This
module extracts complete action objects from that stream as soon as they
are complete, without waiting for the surrounding prose / markdown fences
(or, for ``{"actions": [...]}`` batches, for the outer object to close).

Standard library only.
"""

from __future__ import annotations

import json

__all__ = ["ActionStreamParser"]

DEFAULT_ACTIONS: frozenset[str] = frozenset(
    {
        "click",
        "move",
        "drag",
        "type",
        "key",
        "hotkey",
        "scroll",
        "wait",
        "open_url",
        "launch_app",
        "click_ref",
        "type_ref",
        "annotate",
        "clear_annotations",
        "ask",
        "done",
    }
)


class _Incomplete(Exception):
    pass


class _Invalid(Exception):
    pass


class _PrefixChecker:
    """Decides whether a string is a prefix of some valid JSON text.

    ``raw_decode`` alone cannot make this distinction reliably: a number
    truncated at ``0.`` or a ``\\uXXXX`` escape split mid-sequence is
    reported as a hard error well before the end of the input, yet more
    input can still redeem it.
    """

    def __init__(self, text: str) -> None:
        self._s = text
        self._n = len(text)

    def check(self) -> bool:
        try:
            self._value(0)
        except _Incomplete:
            return True
        except (_Invalid, RecursionError):
            return False
        return True  # a complete value parses (raw_decode failed elsewhere)

    def _ws(self, i: int) -> int:
        s, n = self._s, self._n
        while i < n and s[i] in " \t\r\n":
            i += 1
        return i

    def _string(self, i: int) -> int:
        s, n = self._s, self._n
        i += 1  # opening quote
        while True:
            if i >= n:
                raise _Incomplete
            ch = s[i]
            if ch == '"':
                return i + 1
            if ch == "\\":
                if i + 1 >= n:
                    raise _Incomplete
                esc = s[i + 1]
                if esc in '"\\/bfnrt':
                    i += 2
                    continue
                if esc == "u":
                    digits = s[i + 2 : i + 6]
                    if len(digits) < 4:
                        if all(c in "0123456789abcdefABCDEF" for c in digits):
                            raise _Incomplete
                        raise _Invalid
                    if not all(c in "0123456789abcdefABCDEF" for c in digits):
                        raise _Invalid
                    i += 6
                    continue
                raise _Invalid
            if ch < " ":
                raise _Invalid
            i += 1

    def _literal(self, i: int, word: str) -> int:
        s, n = self._s, self._n
        for k, want in enumerate(word):
            if i + k >= n:
                raise _Incomplete
            if s[i + k] != want:
                raise _Invalid
        return i + len(word)

    def _number(self, i: int) -> int:
        s, n = self._s, self._n
        if s[i] == "-":
            i += 1
            if i >= n:
                raise _Incomplete
        # integer part
        if i >= n:
            raise _Incomplete
        if s[i] == "0":
            i += 1
        elif s[i].isdigit():
            while i < n and s[i].isdigit():
                i += 1
        else:
            raise _Invalid
        # fraction part
        if i < n and s[i] == ".":
            i += 1
            if i >= n:
                raise _Incomplete
            if not s[i].isdigit():
                raise _Invalid
            while i < n and s[i].isdigit():
                i += 1
        # exponent part
        if i < n and s[i] in "eE":
            i += 1
            if i < n and s[i] in "+-":
                i += 1
            if i >= n:
                raise _Incomplete
            if not s[i].isdigit():
                raise _Invalid
            while i < n and s[i].isdigit():
                i += 1
        if i >= n:
            raise _Incomplete  # more digits (or a delimiter) may follow
        return i

    def _value(self, i: int) -> int:
        s, n = self._s, self._n
        i = self._ws(i)
        if i >= n:
            raise _Incomplete
        ch = s[i]
        if ch == "{":
            i = self._ws(i + 1)
            if i >= n:
                raise _Incomplete
            if s[i] == "}":
                return i + 1
            while True:
                if i >= n:
                    raise _Incomplete
                if s[i] != '"':
                    raise _Invalid
                i = self._ws(self._string(i))
                if i >= n:
                    raise _Incomplete
                if s[i] != ":":
                    raise _Invalid
                i = self._ws(self._value(i + 1))
                if i >= n:
                    raise _Incomplete
                if s[i] == ",":
                    i = self._ws(i + 1)
                    continue
                if s[i] == "}":
                    return i + 1
                raise _Invalid
        if ch == "[":
            i = self._ws(i + 1)
            if i >= n:
                raise _Incomplete
            if s[i] == "]":
                return i + 1
            while True:
                i = self._ws(self._value(i))
                if i >= n:
                    raise _Incomplete
                if s[i] == ",":
                    i += 1
                    continue
                if s[i] == "]":
                    return i + 1
                raise _Invalid
        if ch == '"':
            return self._string(i)
        if ch == "t":
            return self._literal(i, "true")
        if ch == "f":
            return self._literal(i, "false")
        if ch == "n":
            return self._literal(i, "null")
        if ch == "-" or ch.isdigit():
            return self._number(i)
        raise _Invalid


def _is_incomplete(text: str) -> bool:
    """True if ``text`` could still become valid JSON with more input."""
    return _PrefixChecker(text).check()


class ActionStreamParser:
    """Extract action dicts from streamed text, exactly once each, in order."""

    def __init__(self, allowed_actions: set[str] | None = None) -> None:
        self._allowed: frozenset[str] = (
            DEFAULT_ACTIONS if allowed_actions is None else frozenset(allowed_actions)
        )
        self._decoder = json.JSONDecoder()
        self._text = ""
        # Everything before _pos has been fully processed (emitted or
        # skipped); scanning resumes here so nothing is emitted twice.
        self._pos = 0

    @property
    def text(self) -> str:
        """Accumulated raw text fed since construction / last reset."""
        return self._text

    def reset(self) -> None:
        self._text = ""
        self._pos = 0

    # -- main entry point --------------------------------------------------

    def feed(self, delta: str) -> list[dict]:
        if not delta:
            return []
        self._text += delta
        text = self._text
        out: list[dict] = []

        while True:
            start = text.find("{", self._pos)
            if start == -1:
                self._pos = len(text)
                break
            try:
                obj, end_rel = self._decoder.raw_decode(text[start:])
            except json.JSONDecodeError as exc:
                if not _is_incomplete(text[start:]):
                    # Definitively not JSON here (e.g. a "{" in prose);
                    # skip this brace and keep looking.
                    self._pos = start + 1
                    continue
                # Incomplete object: it may be a batch whose first inner
                # actions are already complete.  Emit those now.
                array_start = self._batch_array_start(text, start)
                if array_start is None:
                    self._pos = start
                    break
                status = self._drain_batch(text, array_start, out)
                if status != "array_closed":
                    break  # pending inner object, or current text exhausted
                continue  # resume main scan after the batch array
            self._pos = start + end_rel
            out.extend(self._collect(obj))

        return out

    # -- helpers ------------------------------------------------------------

    def _collect(self, obj: object) -> list[dict]:
        """Actions contained in a complete decoded object (never the wrapper)."""
        if not isinstance(obj, dict):
            return []
        if obj.get("action") in self._allowed:
            return [obj]
        actions = obj.get("actions")
        if isinstance(actions, list):
            collected: list[dict] = []
            for item in actions:
                collected.extend(self._collect(item))
            return collected
        return []

    def _batch_array_start(self, text: str, start: int) -> int | None:
        """Index of the ``[`` of an ``"actions"`` array in the object at
        ``start``, or None if not (yet) identifiable as a batch.

        Parses the outer object's header key-by-key with ``raw_decode`` so
        string values containing braces/quotes are skipped correctly and a
        ``"why"`` key before ``"actions"`` also works.
        """
        pos = start + 1
        n = len(text)
        while True:
            pos = self._skip_ws(text, pos)
            if pos >= n or text[pos] != '"':
                return None
            try:
                key, end_rel = self._decoder.raw_decode(text[pos:])
            except json.JSONDecodeError:
                return None
            if not isinstance(key, str):
                return None
            pos = self._skip_ws(text, pos + end_rel)
            if pos >= n or text[pos] != ":":
                return None
            pos = self._skip_ws(text, pos + 1)
            if pos >= n:
                return None
            if key == "actions":
                return pos if text[pos] == "[" else None
            try:
                _value, end_rel = self._decoder.raw_decode(text[pos:])
            except json.JSONDecodeError:
                return None
            pos = self._skip_ws(text, pos + end_rel)
            if pos < n and text[pos] == ",":
                pos += 1
                continue
            return None

    def _drain_batch(self, text: str, array_start: int, out: list[dict]) -> str:
        """Emit every complete inner action in the batch array at
        ``array_start``.  Returns "pending" when an inner object is
        incomplete (``_pos`` left at its start), "exhausted" when the
        current text runs out, or "array_closed" when the array's ``]``
        was passed (``_pos`` left just after it).
        """
        n = len(text)
        pos = array_start + 1
        while True:
            found = self._find_brace_skipping_strings(text, pos)
            if found is None:
                # Unterminated string: nothing more can be extracted from
                # the text received so far.  Resume after the array
                # contents already handled.
                self._pos = self._resume_after_array(text, array_start)
                return "exhausted"
            kind, nxt = found
            if kind == "eof":
                self._pos = n
                return "exhausted"
            if kind == "array_closed":
                self._pos = nxt + 1
                return "array_closed"
            try:
                obj, end_rel = self._decoder.raw_decode(text[nxt:])
            except json.JSONDecodeError as exc:
                if _is_incomplete(text[nxt:]):
                    self._pos = nxt
                    return "pending"
                pos = nxt + 1  # garbage "{" inside the array; skip it
                continue
            out.extend(self._collect(obj))
            pos = nxt + end_rel
            self._pos = pos

    def _resume_after_array(self, text: str, array_start: int) -> int:
        """Where to resume scanning after a batch array's handled elements.

        ``_pos`` is either already past the last emitted inner object, or
        still at the (incomplete) outer object start.  In the latter case
        (no inner object completed yet) resume just inside the ``[`` so a
        later feed re-enters the batch without rescanning the header --
        and without ever re-emitting an inner object.
        """
        if self._pos > array_start:
            return self._pos
        return max(self._pos, array_start + 1)

    # -- low-level scanning ---------------------------------------------------

    @staticmethod
    def _skip_ws(text: str, pos: int) -> int:
        n = len(text)
        while pos < n and text[pos] in " \t\r\n":
            pos += 1
        return pos

    @staticmethod
    def _skip_string(text: str, pos: int) -> int | None:
        """Index just past the string starting at ``pos`` (a ``"``), or None
        if it is unterminated in the current text."""
        i = pos + 1
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                return i + 1
            i += 1
        return None

    def _find_brace_skipping_strings(
        self, text: str, pos: int
    ) -> tuple[str, int] | None:
        """Next ``{`` at/after ``pos`` outside any string, as
        ``("brace", index)``; ``("array_closed", index_of_])`` at the
        array's closing bracket; ``("eof", len)`` at end of text; or None
        inside an unterminated string."""
        i = pos
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == '"':
                nxt = self._skip_string(text, i)
                if nxt is None:
                    return None
                i = nxt
                continue
            if ch == "{":
                return ("brace", i)
            if ch == "]":
                return ("array_closed", i)
            i += 1
        return ("eof", n)
