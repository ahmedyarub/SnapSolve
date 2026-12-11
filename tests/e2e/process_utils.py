import os
import re
import subprocess
import sys
import threading
import time
from typing import TextIO, cast

import psutil

# Colour codes loguru adds around console lines.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# When the app last logged a subtitle change (time.monotonic()).
_last_subtitle = 0.0

# The app's log lines with when they arrived (time.monotonic()), newest last.
_app_log: list[tuple[float, str]] = []


def wait_for_app_log(text, since, timeout=60.0):
    """Wait until the app logs a line containing `text` after `since`."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(at >= since and text in line for at, line in reversed(_app_log)):
            return True
        time.sleep(0.2)
    return False


def wait_for_subtitles_to_settle(quiet=3.0, timeout=20.0):
    """Wait until the app's subtitles have not changed for `quiet` seconds.

    WhisperLive shows a segment while it is still hearing it and corrects it
    a few seconds after the speech ends; submitting earlier sends half a
    question.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if time.monotonic() - _last_subtitle >= quiet:
            return True
        time.sleep(0.2)
    return False


def show_test_ui(ui_data):
    import json

    json_data = json.dumps(ui_data)

    print("Launching the UI script...")

    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "display_ui.py")
    command = [sys.executable, script, "--data", json_data]
    return subprocess.Popen(command)


def init_tests(
    launch_service_func,
    launch_app_func,
    check_port_in_use_func,
):
    if check_port_in_use_func("127.0.0.1", 8000):
        print("OCR service is already running. Using existing instance.")
        service_process = None
    else:
        service_process = launch_service_func()

    app_process = launch_app_func()

    return app_process, service_process


def _kill_tree(process):
    """Kill a process and every process it started.

    Killing the app alone leaves the servers it started (WhisperLive)
    running: it never gets to shut them down.
    """
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        children = []
    process.kill()
    process.wait()
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(children, timeout=5)


def cleanup(main_app, service_process):
    if main_app is not None:
        print("\nCleaning up: Terminating the background process...")
        _kill_tree(main_app)
        print("Background process safely closed.")

    if service_process is not None:
        print("\nCleaning up: Terminating the service process...")
        service_process.kill()
        service_process.wait()
        print("Service process safely closed.")


def launch_service(service_script_path, working_dir, python=sys.executable):
    print(f"Launching '{service_script_path}' in the background...")
    try:
        if not os.path.exists(working_dir):
            print(f"Error: The directory '{working_dir}' does not exist.")
            return None

        command_list = [python, service_script_path]

        env = os.environ.copy()
        env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

        launched_process = subprocess.Popen(
            command_list,
            cwd=working_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        print("Service script launched.")

        # stdout=PIPE above, so it is never None.
        stdout = cast(TextIO, launched_process.stdout)

        def read_output():
            for line in iter(stdout.readline, ""):
                print(f"[OCR Service] {line}", end="")

        threading.Thread(target=read_output, daemon=True).start()

        return launched_process
    except Exception as e:
        print(f"Failed to launch the service script: {e}")
        return None


def launch_app(
    main_script_path,
    main_script_args,
    working_dir,
    python=sys.executable,
    ready_line="Ready.",
    timeout=180,
):
    print(f"Launching '{main_script_path}' in the background...")
    try:
        if not os.path.exists(working_dir):
            print(f"Error: The directory '{working_dir}' does not exist.")
            return None

        command_list = [python, main_script_path, *main_script_args]

        launched_process = subprocess.Popen(
            command_list,
            cwd=working_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        print(f"App launched. Waiting up to {timeout}s for '{ready_line}'...")
        started = time.perf_counter()

        is_initialized = threading.Event()

        # stdout=PIPE above, so it is never None.
        stdout = cast(TextIO, launched_process.stdout)

        def read_output():
            global _last_subtitle
            for line in iter(stdout.readline, ""):
                print(line, end="")
                plain = _ANSI.sub("", line).rstrip()
                _app_log.append((time.monotonic(), plain))
                if plain.endswith(ready_line):
                    is_initialized.set()
                elif "_subtitle completed" in plain:
                    _last_subtitle = time.monotonic()

        threading.Thread(target=read_output, daemon=True).start()

        if is_initialized.wait(timeout=timeout):
            print(f"App is ready after {time.perf_counter() - started:.1f}s.")
            return launched_process
        else:
            print("Error: App initialization timed out.")
            launched_process.kill()
            return None

    except Exception as e:
        print(f"Failed to launch the second script: {e}")
        return None
