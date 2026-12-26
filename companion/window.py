"""The PugLogs app window: the live page shown in a native window (no browser, no address bar).

Uses pywebview, which draws with the system's own web engine (Edge WebView2 on Windows,
WebKit on macOS). Falls back to the default browser if pywebview isn't available.
"""
import json
import os
import sys
import threading
import webbrowser

try:
    import webview
except ImportError:  # running from source without pywebview
    webview = None

SETTINGS_FILE = os.path.expanduser("~/.config/puglogs/settings.json")
_window = None
_url = None


def _load():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(settings):
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f)


def self_test():
    """Loads this system's window engine without opening a window (for automated build checks)."""
    import importlib
    backend = {"win32": "webview.platforms.edgechromium", "darwin": "webview.platforms.cocoa"}.get(sys.platform)
    if webview is None:
        raise RuntimeError("pywebview is missing")
    if backend:
        importlib.import_module(backend)
    return backend


def get_setting(key, default=None):
    return _load().get(key, default)


def set_setting(key, value):
    settings = _load()
    settings[key] = value
    _save(settings)


def available():
    return webview is not None


def is_on_top():
    return bool(_load().get("onTop"))


def set_on_top(on):
    settings = _load()
    settings["onTop"] = bool(on)
    _save(settings)
    if _window is not None:
        _window.on_top = bool(on)


# Windows: only the modern Edge WebView2 engine. pywebview would otherwise fall back to the
# old Internet Explorer engine, which can't run the PugLogs page (an empty window).
_GUI = "edgechromium" if sys.platform == "win32" else None

LOGO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "images", "logo.png")


def _start_options():
    """Running from source on a Mac (companion/run.sh, or the PugLogs app that tools/make_mac_app.sh
    makes), macOS sees Python, not PugLogs: name the menus PugLogs ("Quit PugLogs") and show the logo
    in the Dock. The packaged app has its own name and icon."""
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return {}
    try:
        from Foundation import NSBundle
        bundle = NSBundle.mainBundle()
        info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
        if info is not None and not info.get("CFBundleName"):
            info["CFBundleName"] = "PugLogs"
    except Exception:
        pass
    return {"icon": LOGO} if os.path.isfile(LOGO) else {}


def show(url, log=print, on_close=None):
    """Opens the PugLogs window and returns True when the user closes it. If the window
    can't be shown, opens the page in the default web browser instead and returns False.
    on_close runs when the window closes, also when PugLogs quits from its menu or the Dock."""
    global _window, _url
    _url = url
    if webview is None:
        webbrowser.open(url)
        return False
    shown = threading.Event()
    try:
        _window = webview.create_window(
            "PugLogs", url, width=980, height=760, min_size=(420, 320),
            on_top=is_on_top(), background_color="#111317", text_select=True,
        )
        _window.events.shown += shown.set
        if on_close is not None:
            # On a Mac, Quit (menu, Dock, logging out) ends the program right after this event,
            # without Python's atexit.
            _window.events.closing += on_close
        webview.start(gui=_GUI, **_start_options())
    except Exception as e:
        log(f"The PugLogs window couldn't open ({type(e).__name__}: {e}) - "
            "opening it in your web browser instead.")
        _window = None
        webbrowser.open(url)
        return False
    if not shown.is_set():
        log("The PugLogs window never appeared - opening it in your web browser instead.")
        _window = None
        webbrowser.open(url)
        return False
    return True


def choose_folder(title="Choose your World of Warcraft folder"):
    """Opens the system folder picker from the PugLogs window; returns the path or None."""
    if _window is None or webview is None:
        return None
    kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
    if kind is None:
        kind = getattr(webview, "FOLDER_DIALOG", 20)
    try:
        result = _window.create_file_dialog(kind, directory=os.path.expanduser("~"))
    except Exception:
        return None
    if isinstance(result, (list, tuple)):
        result = result[0] if result else None
    return result or None


def bring_to_front():
    """Shows the PugLogs window above other windows (or the page in the browser). False if
    there's nothing to show (PugLogs runs without a window)."""
    if _window is None:
        if _url:
            webbrowser.open(_url)
            return True
        return False
    try:
        _window.restore()
        _window.show()
        if not is_on_top():  # briefly on top so it appears over WoW
            _window.on_top = True
            threading.Timer(3, lambda: setattr(_window, "on_top", False)).start()
    except Exception:
        return False
    return True


def _native_message(title, message):
    """A plain system dialog, which works even when the window engine doesn't."""
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
            return True
        if sys.platform == "darwin":
            import subprocess
            script = 'display dialog (item 1 of argv) with title (item 2 of argv) buttons {"OK"} with icon stop'
            subprocess.run(["osascript", "-e", f"on run argv\n{script}\nend run", message, title], check=False)
            return True
    except Exception:
        pass
    return False


def show_error(message):
    """Shows a fatal startup problem (the packaged app has no console)."""
    return _native_message("PugLogs can't start", message)
