"""Personal data redaction before cloud calls, restored in the answers."""

import pytest

from app.engine_init import create_llm_engine
from core.llm.base import LLMEngine
from core.privacy import Redactor, RestoringSink, redactor_for
from core.sinks.collect import CollectSink


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("mail jane.doe+cv@example.co.uk now", "EMAIL"),
        ("call +44 20 7946 0958", "PHONE"),
        ("call +1 (555) 123-4567", "PHONE"),
        ("call (555) 123-4567", "PHONE"),
        ("call 555-123-4567", "PHONE"),
        ("card 4111 1111 1111 1111", "CARD"),
        ("card 4111-1111-1111-1111", "CARD"),
        ("iban DE89 3704 0044 0532 0130 00", "IBAN"),
        ("iban GB82WEST12345698765432", "IBAN"),
    ],
)
def test_personal_data_is_replaced(text, kind):
    redacted = Redactor().redact(text)
    assert f"[{kind}_1]" in redacted
    assert Redactor().restore(redacted) == redacted  # another redactor knows nothing


@pytest.mark.parametrize(
    "text",
    [
        "Number series: 2 14 26 38 50 ?",
        "Which number follows 3, 9, 27, 81?",
        "Order 1234567890123 is not a card (bad checksum)",
        "Version 2026.12.11 and port 3031",
        "def f(x): return x + 12 * 34",
    ],
)
def test_ordinary_numbers_are_kept(text):
    assert Redactor().redact(text) == text


def test_placeholders_are_stable_and_restore():
    r = Redactor(["Jane Doe", "Acme"])
    first = r.redact("Jane Doe of ACME wrote jane@acme.io")
    second = r.redact("ask jane doe again, cc jane@acme.io")
    assert first == "[NAME_1] of [NAME_2] wrote [EMAIL_1]"
    assert second == "ask [NAME_1] again, cc [EMAIL_1]"
    assert r.restore("Reply to [NAME_1] at [EMAIL_1]; [NAME_9] stays") == (
        "Reply to Jane Doe at jane@acme.io; [NAME_9] stays"
    )


def test_restoring_sink_handles_placeholders_split_across_chunks():
    r = Redactor()
    r.redact("x@y.com")
    inner = CollectSink()
    sink = RestoringSink(inner, r)
    for chunk in ["Write to [EM", "AIL_", "1] today. [not a", " placeholder"]:
        sink.process_chunk(chunk)
    sink.flush()
    assert inner.text == "Write to x@y.com today. [not a placeholder"


class _Echo(LLMEngine):
    """Streams back what it received, history first."""

    @property
    def supports_images(self):
        return False

    def warmup(self, status_callback=None):
        return True

    def process_text(
        self,
        prompt,
        status_callback=None,
        enable_chat_sessions=True,
        sink=None,
        is_main=True,
        cancel_event=None,
    ):
        history = " | ".join(u + " / " + a for u, a in self.history_turns(True))
        self.sent = f"{history} || {prompt}"
        assert sink is not None  # the tests stream into a CollectSink
        for piece in (self.sent[i : i + 5] for i in range(0, len(self.sent), 5)):
            sink.process_chunk(piece)
        return self.sent

    def process_image(self, *args, **kwargs):
        raise NotImplementedError


class _Manager:
    def get_context_config(self):
        return {}

    def get_history(self):
        return [{"prompt": "my mail is a@b.org", "response": "noted a@b.org"}]


def test_generate_redacts_prompt_and_history_and_restores_the_answer():
    engine = _Echo("m", session_manager=_Manager())
    engine.redactor = Redactor(["Jane"])
    sink = CollectSink()
    answer = engine.generate("Jane's number is 555-123-4567", sink=sink)

    assert "a@b.org" not in engine.sent and "Jane" not in engine.sent
    assert "555-123-4567" not in engine.sent
    assert "[EMAIL_1]" in engine.sent and "[PHONE_1]" in engine.sent
    expected = "my mail is a@b.org / noted a@b.org || Jane's number is 555-123-4567"
    assert answer == expected
    assert sink.text == expected


def test_only_engines_that_send_data_offsite_get_a_redactor():
    config = {"redact_personal_data": True, "redact_names": "Jane, Acme"}
    cloud = create_llm_engine("google-genai", "gemini-3.8-flash", config, None)
    local = create_llm_engine("ollama", "qwen3", config, None)
    remote = create_llm_engine(
        "ollama", "qwen3", {**config, "ollama_url": "http://gpu-box:11434"}, None
    )
    via_litellm = create_llm_engine("litellm", "ollama/qwen3", config, None)
    assert cloud.redactor is not None
    assert local.redactor is None
    assert remote.redactor is not None
    assert via_litellm.redactor is None
    assert redactor_for({}) is None
    assert cloud.redactor.redact("Acme") == "[NAME_1]"


def test_email_scan_numbers_in_reading_order_and_skips_malformed():
    text = "a@x.com then b@y.org; not a@b, @x.com, me@host. or q@@w.org"
    assert Redactor().redact(text) == (
        "[EMAIL_1] then [EMAIL_2]; not a@b, @x.com, me@host. or q@@w.org"
    )
