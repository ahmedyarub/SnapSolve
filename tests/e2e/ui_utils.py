import ctypes
import time
from ctypes import wintypes

import psutil
import pyautogui
import pyperclip

from config import CYCLE_SOURCE, ERROR_RESPONSES

# Whether mouse_down_button is holding the left button down.
_mouse_held = False

# The launched app's process id (set_app_process); see app_window_at.
_app_pid: int | None = None

_user32 = ctypes.WinDLL("user32")
_user32.WindowFromPoint.restype = wintypes.HWND
_user32.WindowFromPoint.argtypes = [wintypes.POINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]


def set_app_process(pid: int) -> None:
    global _app_pid
    _app_pid = pid


def app_window_at(x: int, y: int) -> str:
    """ "" if the app's window is at (x, y), else the title of what is there.

    Clicks and key presses at fixed positions go to whatever window is there;
    when the app's widget is missing, that can be another app's window.
    """
    hwnd = _user32.WindowFromPoint(wintypes.POINT(x, y))
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        process = psutil.Process(pid.value)
        # The venv's python.exe runs the app as its child process.
        if _app_pid in [process.pid] + [p.pid for p in process.parents()]:
            return ""
    except psutil.Error:
        pass
    title = ctypes.create_unicode_buffer(200)
    _user32.GetWindowTextW(_user32.GetAncestor(hwnd, 2), title, 200)  # GA_ROOT
    return title.value or "the desktop"


def click_in_app(x: int, y: int, double: bool = False) -> bool:
    """Click (x, y) only if the app's window is there."""
    other = app_window_at(x, y)
    if other:
        print(f"Not clicking ({x}, {y}): '{other}' is there, not the app.")
        return False
    if double:
        pyautogui.doubleClick(x=x, y=y)
    else:
        pyautogui.click(x=x, y=y)
    return True


def cycle_until(target_button):
    while True:
        try:
            if (
                pyautogui.locateCenterOnScreen(target_button, confidence=0.8)
                is not None
            ):
                return
        except pyautogui.ImageNotFoundException:
            pass

        click_button(CYCLE_SOURCE)
        time.sleep(1)


def poll_button(image_path, visible=True, timeout=10, interval=0.5):
    """
    Polls until an image appears or disappears from the screen.

    Args:
        image_path: Path to the image to search for.
        visible: If True, polls until the image is found. If False, polls until the image is NOT found.
        timeout: Maximum time to wait in seconds.
        interval: Time to wait between checks.

    Returns:
        The (x,y) coordinates of the image if found (and visible=True), or True if visible=False and image disappeared.
        Returns None or False if the condition is not met within the timeout.
    """
    print(
        f"Polling for image '{image_path}' to be {'visible' if visible else 'hidden'}..."
    )
    start_time = time.time()

    while time.time() - start_time < timeout:
        try:
            location = pyautogui.locateCenterOnScreen(image_path, confidence=0.8)
            if visible and location is not None:
                print(f"Image '{image_path}' found at {location}.")
                return location
            elif not visible and location is None:
                print(f"Image '{image_path}' is no longer visible.")
                return True
        except pyautogui.ImageNotFoundException:
            if not visible:
                print(f"Image '{image_path}' is no longer visible.")
                return True

        time.sleep(interval)

    print(
        f"Timeout reached while waiting for '{image_path}' to be {'visible' if visible else 'hidden'}."
    )
    return None if visible else False


def find_text(text, popup_x, popup_y):
    retries = 0
    while retries < 10:
        print(f"Clicking second text box at ({popup_x}, {popup_y})...")
        if not click_in_app(popup_x, popup_y):
            # No popup (yet): never select and copy in another app's window.
            retries += 1
            time.sleep(1)
            continue

        print("Selecting and copying text...")
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.5)
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.5)

        copied_text = pyperclip.paste()
        print(f"\n--- Copied Text ---\n{copied_text}\n-------------------")

        if text.lower() in copied_text.lower():
            return True
        elif copied_text in ERROR_RESPONSES:
            print(f"\n❌ FAILURE: {text}")
            break
        else:
            print(f"\n❌ FAILURE: The word '{text}' was NOT found. Retrying")
            retries += 1

    return False


def find_button(image, timeout=10, check_once=False):
    """
    Finds a button on screen using image recognition with optional polling.

    Args:
        image: Path to the button image to search for.
        timeout: Maximum time to wait in seconds (only used if check_once=False).
        check_once: If True, only checks once without polling.

    Returns:
        The (x,y) coordinates of the button if found, None otherwise.
    """
    if check_once:
        try:
            button_location = pyautogui.locateCenterOnScreen(image, confidence=0.8)
            if button_location is None:
                print(
                    f"Could not find the button '{image}' on the screen (checked once)."
                )
                return None
        except pyautogui.ImageNotFoundException:
            print(f"Could not find the button '{image}' on the screen (checked once).")
            return None
    else:
        button_location = poll_button(image, visible=True, timeout=timeout)

        if button_location is None:
            print(f"Could not find the button '{image}' on the screen.")
            return None

    return button_location


def click_button(image, timeout=10, check_once=False):
    button_location = find_button(image, timeout=timeout, check_once=check_once)

    if button_location is None:
        return False

    print("Button found! Clicking...")
    pyautogui.click(button_location)

    return True


def mouse_down_button(image, timeout=10, check_once=False):
    """
    Performs a mouse down action on a button (press and hold).

    Args:
        image: Path to the button image to search for.
        timeout: Maximum time to wait in seconds (only used if check_once=False).
        check_once: If True, only checks once without polling.

    Returns:
        True if the button was found and mouse down was performed, False otherwise.
    """
    button_location = find_button(image, timeout=timeout, check_once=check_once)

    if button_location is None:
        return False

    global _mouse_held
    print("Button found! Performing mouse down...")
    pyautogui.mouseDown(button_location)
    _mouse_held = True

    return True


def mouse_up_button():
    """
    Performs a mouse up action (release).
    """

    global _mouse_held
    print("Button found! Performing mouse up...")
    pyautogui.mouseUp()
    _mouse_held = False


def release_mouse():
    """Let go of a button a stopped run was still holding down."""
    global _mouse_held
    if _mouse_held:
        pyautogui.mouseUp()
        _mouse_held = False
