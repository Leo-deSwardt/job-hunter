"""Global show/hide hotkey, saved in Job Hunter's settings."""
import keyboard

DEFAULT_HOTKEY = "ctrl+alt+j"

_current = None
_callback = None


def register(callback, saved=None):
    """Register the saved (or default) hotkey. Call once at startup."""
    global _current, _callback
    _callback = callback
    _current = saved or DEFAULT_HOTKEY
    try:
        keyboard.add_hotkey(_current, callback)
    except Exception:
        _current = DEFAULT_HOTKEY
        keyboard.add_hotkey(_current, callback)
    return _current


def current():
    return _current or DEFAULT_HOTKEY


def capture_and_set():
    """Wait for the next key combo and make it the hotkey (Esc cancels).
    Call from a background thread. Returns the active hotkey."""
    global _current
    new_key = keyboard.read_hotkey(suppress=False)
    if new_key in ("esc", _current):
        return _current
    keyboard.add_hotkey(new_key, _callback)  # raises before the old one is removed
    try:
        keyboard.remove_hotkey(_current)
    except Exception:
        pass
    _current = new_key
    return new_key
