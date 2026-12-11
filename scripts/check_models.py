"""Send a one-line prompt to every model in config/llm_models.json.

Catches what a model upgrade or a provider retirement breaks before a user does:
a 404 from a retired model, an API-version change, a missing key, a dead local
service. Also checks the configured embedding engine and flags profile models
that are missing from the registry or retired / retiring soon.

Run it from the project venv:

    .venv\\Scripts\\python scripts/check_models.py                    # every model
    .venv\\Scripts\\python scripts/check_models.py --engine claude-code
    .venv\\Scripts\\python scripts/check_models.py --model gemini-3.8-flash

Exit code 0 when every checked model answered, 1 otherwise. Engines whose local
service is down (Ollama, Antigravity) are reported as SKIP, not FAIL.
"""

import argparse
import concurrent.futures
import io
import os
import sys
import threading
import time
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config_validation import (
    load_models_data,
    model_entry,
    profile_model_slots,
    retirement_note,
)
from app.engine_init import create_llm_engine
from config.settings import load_config, load_profiles
from core.sinks.collect import CollectSink

PROMPT = "Reply with the single word OK and nothing else."


@dataclass
class Result:
    engine: str
    model: str
    status: str  # OK, FAIL, SKIP
    seconds: float
    detail: str


def check_model(engine_type: str, model_id: str, config: dict, timeout: float):
    """Ask one model for "OK"; FAIL on an error, an empty answer or a timeout."""
    start = time.monotonic()
    try:
        engine = create_llm_engine(engine_type, model_id, config, None)
        available, reason = engine.is_available()
        if not available:
            return Result(engine_type, model_id, "SKIP", 0.0, reason)
        cancel = threading.Event()
        timer = threading.Timer(timeout, cancel.set)
        timer.start()
        try:
            answer = engine.generate(
                PROMPT,
                enable_chat_sessions=False,
                sink=CollectSink(),
                is_main=False,
                cancel_event=cancel,
            )
        finally:
            timer.cancel()
    except Exception as e:
        return Result(engine_type, model_id, "FAIL", time.monotonic() - start, str(e))
    seconds = time.monotonic() - start
    if cancel.is_set():
        return Result(
            engine_type, model_id, "FAIL", seconds, f"timed out ({timeout:g}s)"
        )
    if not answer.strip():
        return Result(engine_type, model_id, "FAIL", seconds, "empty answer")
    return Result(engine_type, model_id, "OK", seconds, answer.strip()[:60])


def check_embeddings(config: dict) -> Result:
    """Embed two texts with the configured engine; expect two vectors of its size."""
    from core.llm.embeddings import get_embedding_engine

    start = time.monotonic()
    try:
        engine = get_embedding_engine(config)
        vectors = engine.embed_texts(["first text", "second text"])
        expected = (2, engine.get_dimension())
        if tuple(vectors.shape) != expected:
            raise ValueError(f"shape {tuple(vectors.shape)}, expected {expected}")
        return Result(
            "embeddings", engine.model_id, "OK", time.monotonic() - start, "2 vectors"
        )
    except Exception as e:
        return Result("embeddings", "?", "FAIL", time.monotonic() - start, str(e))


def registry_notes(models_data: dict, profiles: list[dict]) -> list[str]:
    """Retired / retiring models in the registry, and profile models it lacks."""
    notes = []
    for engine, models in models_data.items():
        for m in models:
            note = retirement_note(m)
            if note:
                notes.append(f"{engine}/{m['id']} {note}")
    for profile in profiles:
        for label, engine, model_id in profile_model_slots(profile):
            if model_entry(models_data, engine, model_id) is None:
                notes.append(
                    f"profile '{profile.get('id')}': {label} '{model_id}' is not in "
                    f"llm_models.json under '{engine}'"
                )
    return notes


def _print_table(results: list[Result]) -> None:
    width = max((len(f"{r.engine}/{r.model}") for r in results), default=10)
    for r in results:
        name = f"{r.engine}/{r.model}"
        print(f"{r.status:<4}  {name:<{width}}  {r.seconds:6.1f}s  {r.detail}")


def main(argv: list[str] | None = None) -> int:
    assert __doc__ is not None  # the module docstring above
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--engine", action="append", help="only this engine (repeat)")
    parser.add_argument("--model", action="append", help="only this model id (repeat)")
    parser.add_argument("--timeout", type=float, default=180, help="seconds per model")
    parser.add_argument("--parallel", type=int, default=4, help="models at a time")
    parser.add_argument(
        "--no-embeddings", action="store_true", help="skip the embedding check"
    )
    args = parser.parse_args(argv)

    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    config = load_config()
    import litellm

    litellm.suppress_debug_info = True  # one line per failure in the table
    models_data = load_models_data()

    notes = registry_notes(models_data, load_profiles())
    for note in notes:
        print(f"NOTE  {note}")

    jobs = [
        (engine, m["id"])
        for engine, models in models_data.items()
        if not args.engine or engine in args.engine
        for m in models
        if not args.model or m["id"] in args.model
    ]
    if not jobs:
        print("No models match the filters.")
        return 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.parallel) as pool:
        futures = [
            pool.submit(check_model, engine, model, config, args.timeout)
            for engine, model in jobs
        ]
        results = [f.result() for f in futures]
    if not args.no_embeddings and not args.model and not args.engine:
        results.append(check_embeddings(config))

    _print_table(results)
    failed = [r for r in results if r.status == "FAIL"]
    skipped = sum(r.status == "SKIP" for r in results)
    print(
        f"\n{len(results) - len(failed) - skipped} OK, {len(failed)} failed, "
        f"{skipped} skipped"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
