"""Profile validation: known engines, and a way to read images (vision model or OCR)."""

import datetime
import json
import logging
import os

from app.context import DEFAULT_MODEL_NAME, model_or_none

logger = logging.getLogger(__name__)

DEFAULT_LLM_ENGINE = "claude-code"
OCR_ENGINES = ("none", "paddleocr", "remote_paddle")

_MODELS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config",
    "llm_models.json",
)


def load_models_data() -> dict:
    """The LLM model registry (config/llm_models.json): engine -> list of models."""
    try:
        with open(_MODELS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Could not load llm_models.json: %s", e)
        return {}


# How long before a model's ``retires`` date the app starts warning about it.
RETIREMENT_NOTICE_DAYS = 30


def model_entry(models_data: dict, engine: str, model_id: str) -> dict | None:
    """The registry entry for ``model_id`` under ``engine``, or None if unlisted."""
    return next(
        (m for m in models_data.get(engine, []) if m.get("id") == model_id), None
    )


def retirement_date(entry: dict | None) -> datetime.date | None:
    """The model's ``retires`` date (ISO, from llm_models.json), if it has one."""
    entry = entry or {}
    value = entry.get("retires")
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        logger.warning("Bad retires date %r for model %s", value, entry.get("id"))
        return None


def retirement_note(entry: dict | None, today: datetime.date | None = None) -> str:
    """Say when the model retired or soon retires; empty when that is not near."""
    retires = retirement_date(entry)
    if retires is None:
        return ""
    today = today or datetime.date.today()
    if retires <= today:
        return f"retired on {retires.isoformat()}"
    if (retires - today).days <= RETIREMENT_NOTICE_DAYS:
        return f"retires on {retires.isoformat()}"
    return ""


def profile_model_slots(profile: dict) -> list[tuple[str, str, str]]:
    """``(label, engine, model_id)`` for every model the profile uses."""
    engine = profile.get("llm_engine", DEFAULT_LLM_ENGINE)
    slots = [("Model", engine, profile.get("model", DEFAULT_MODEL_NAME))]
    fallback = model_or_none(profile.get("fallback_model"))
    if fallback:
        slots.append(("Fallback model", fallback_engine_type(profile), fallback))
    correction = model_or_none(profile.get("correction_model"))
    if correction:
        # The correction model runs on the profile's main engine.
        slots.append(("Correction model", engine, correction))
    return slots


def profile_warnings(
    profile: dict,
    models_data: dict | None = None,
    today: datetime.date | None = None,
) -> list[str]:
    """Models of this profile that are retired or retire soon (they still load)."""
    if models_data is None:
        models_data = load_models_data()
    warnings = []
    for label, engine, model_id in profile_model_slots(profile):
        note = retirement_note(model_entry(models_data, engine, model_id), today)
        if note:
            warnings.append(
                f"{label} '{model_id}' {note}. Pick another model in Settings."
            )
    return warnings


def fallback_engine_type(profile: dict) -> str:
    """The fallback model's engine: its own ``fallback_llm_engine``, else the main one."""
    return profile.get("fallback_llm_engine") or profile.get(
        "llm_engine", DEFAULT_LLM_ENGINE
    )


def _has_vision(models_data: dict, engine: str, model_id: str) -> bool:
    # "supports_ocr" in llm_models.json means the model reads images itself.
    return any(
        m.get("id") == model_id and m.get("supports_ocr", False)
        for m in models_data.get(engine, [])
    )


def profile_problems(profile: dict, models_data: dict | None = None) -> list[str]:
    """Everything that stops this profile from working; empty when it is usable."""
    from app.engine_init import LLM_ENGINE_TYPES

    if models_data is None:
        models_data = load_models_data()
    problems = []
    ocr_type = profile.get("ocr_engine", "none")
    if ocr_type not in OCR_ENGINES:
        problems.append(f"Unknown ocr_engine '{ocr_type}' (use one of {OCR_ENGINES}).")

    checks = [
        (
            "Model",
            profile.get("llm_engine", DEFAULT_LLM_ENGINE),
            profile.get("model", DEFAULT_MODEL_NAME),
        )
    ]
    fallback = model_or_none(profile.get("fallback_model"))
    if fallback:
        checks.append(("Fallback model", fallback_engine_type(profile), fallback))

    for label, engine, model_id in checks:
        if engine not in LLM_ENGINE_TYPES:
            problems.append(
                f"{label} '{model_id}': unknown engine '{engine}' "
                f"(use one of {sorted(LLM_ENGINE_TYPES)})."
            )
        elif ocr_type == "none" and not _has_vision(models_data, engine, model_id):
            problems.append(
                f"{label} '{model_id}' cannot read images and the profile has no "
                "OCR engine. Set ocr_engine, or pick a model that supports images."
            )
    return problems
