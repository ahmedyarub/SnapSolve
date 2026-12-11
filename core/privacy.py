"""Personal data out of prompts sent to cloud models, and back into the answers.

With ``redact_personal_data`` on, every engine that sends data off this
computer (all but Ollama) gets a :class:`Redactor`. Before a request, e-mail
addresses, phone numbers, card numbers (Luhn-checked), IBANs and the names
listed in ``redact_names`` are replaced, in the prompt and in the chat history,
by placeholders such as ``[EMAIL_1]``. The streamed answer has the real values
put back before it reaches the popup, the speech output or the session file.

The same value keeps the same placeholder for the life of the engine, so
follow-up questions and the history stay consistent. Images cannot be
redacted: a screenshot sent to a vision model goes as it is (logged).
"""

import logging
import re
import string
import threading

from core.sinks.base import Sink

logger = logging.getLogger(__name__)

_EMAIL_LOCAL = frozenset(string.ascii_letters + string.digits + "._+-")
_EMAIL_DOMAIN = frozenset(string.ascii_letters + string.digits + ".-")
# Phone numbers need a recognisable shape (+country code, or 3-3-4 digits), so
# number series such as "2 14 26 38" in a quiz are left alone.
_PHONE = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[\s.-]?(?:\(\d{1,4}\)[\s.-]?)?\d{2,4}(?:[\s.-]?\d{2,4}){1,4}"
    r"|\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4})(?!\w)"
)
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
_PLACEHOLDER = re.compile(r"\[(?:EMAIL|PHONE|CARD|IBAN|NAME)_\d+\]")
# Longest placeholder kept back while streaming, waiting for its closing "]".
_MAX_PLACEHOLDER = 16


def _email_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of each e-mail address: a scan outwards from every "@",
    linear in the text (a regex here backtracks on long runs without "@")."""
    spans: list[tuple[int, int]] = []
    floor = 0  # an address never reaches back into the previous one
    at = text.find("@")
    while at != -1:
        start = at
        while start > floor and text[start - 1] in _EMAIL_LOCAL:
            start -= 1
        end = at + 1
        while end < len(text) and text[end] in _EMAIL_DOMAIN:
            end += 1
        domain = text[at + 1 : end].rstrip(".-")
        labels = domain.split(".")
        if start < at and len(labels) >= 2 and all(labels):
            end = at + 1 + len(domain)
            spans.append((start, end))
            floor = end
        else:
            end = at + 1
        at = text.find("@", end)
    return spans


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


class Redactor:
    """Replaces personal data with stable placeholders and restores them."""

    def __init__(self, names: list[str] | None = None):
        cleaned = sorted(
            {n.strip() for n in names or [] if n.strip()}, key=len, reverse=True
        )
        alternatives = "|".join(re.escape(n) for n in cleaned)
        # One group around the alternatives, so \b applies to each name.
        self._names = (
            re.compile(rf"\b({alternatives})\b", re.IGNORECASE) if cleaned else None
        )
        self._by_value: dict[tuple[str, str], str] = {}
        self._by_placeholder: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        self._guard = threading.Lock()

    def _placeholder(self, kind: str, value: str) -> str:
        key = (kind, value.casefold() if kind == "NAME" else value)
        with self._guard:
            if key not in self._by_value:
                self._counts[kind] = self._counts.get(kind, 0) + 1
                placeholder = f"[{kind}_{self._counts[kind]}]"
                self._by_value[key] = placeholder
                self._by_placeholder[placeholder] = value
            return self._by_value[key]

    def redact(self, text: str) -> str:
        if not text:
            return text
        parts, last = [], 0
        for start, end in _email_spans(text):
            parts += [text[last:start], self._placeholder("EMAIL", text[start:end])]
            last = end
        text = "".join([*parts, text[last:]])
        text = _IBAN.sub(lambda m: self._placeholder("IBAN", m.group()), text)

        def card(m: re.Match) -> str:
            digits = re.sub(r"\D", "", m.group())
            if 13 <= len(digits) <= 19 and _luhn_ok(digits):
                return self._placeholder("CARD", m.group())
            return m.group()

        text = _CARD.sub(card, text)
        text = _PHONE.sub(lambda m: self._placeholder("PHONE", m.group()), text)
        if self._names:
            text = self._names.sub(lambda m: self._placeholder("NAME", m.group()), text)
        return text

    def restore(self, text: str) -> str:
        if not text:
            return text
        with self._guard:
            known = dict(self._by_placeholder)
        return _PLACEHOLDER.sub(lambda m: known.get(m.group(), m.group()), text)


class RestoringSink(Sink):
    """Passes chunks on with placeholders restored; a placeholder split across
    chunks is held back until its closing bracket arrives."""

    def __init__(self, inner: Sink, redactor: Redactor):
        super().__init__(inner.cancel_event)
        self._inner = inner
        self._redactor = redactor
        self._pending: dict[bool, str] = {True: "", False: ""}

    def process_chunk(self, chunk: str, is_main: bool = True, replace: bool = False):
        if replace:
            self._pending[is_main] = ""
            self._inner.process_chunk(self._redactor.restore(chunk), is_main, True)
            return
        text = self._pending[is_main] + chunk
        cut = text.rfind("[")
        if cut != -1 and "]" not in text[cut:] and len(text) - cut <= _MAX_PLACEHOLDER:
            text, self._pending[is_main] = text[:cut], text[cut:]
        else:
            self._pending[is_main] = ""
        if text:
            self._inner.process_chunk(self._redactor.restore(text), is_main)

    def flush(self) -> None:
        for is_main, rest in self._pending.items():
            if rest:
                self._inner.process_chunk(self._redactor.restore(rest), is_main)
        self._pending = {True: "", False: ""}

    def __getattr__(self, name):
        # finish(), force_replace() and other sink extras go to the real sink.
        return getattr(self._inner, name)


def redactor_for(config: dict) -> Redactor | None:
    """A new Redactor when ``redact_personal_data`` is on, else None."""
    if not config.get("redact_personal_data", False):
        return None
    names = config.get("redact_names") or []
    if isinstance(names, str):
        names = names.split(",")
    return Redactor(names)
