"""Job Hunter entry point. Launch with pythonw.exe for no console window:
    .venv\\Scripts\\pythonw.exe app.pyw

Only one copy runs at a time: a second launch (for example the Desktop
shortcut while the Startup copy is already running) just brings the
existing window to the front and exits.
"""
import logging
import os
import socket
import sys
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from hunter import config  # noqa: E402

SINGLE_INSTANCE_PORT = 47823


def already_running():
    """Ask a running copy to show itself. True if one answered."""
    try:
        with socket.create_connection(("127.0.0.1", SINGLE_INSTANCE_PORT), timeout=1) as s:
            s.sendall(b"show")
        return True
    except OSError:
        return False


def listen_for_show(callback):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
    server.listen(2)

    def serve():
        while True:
            conn, _ = server.accept()
            with conn:
                if conn.recv(16) == b"show":
                    callback()
    threading.Thread(target=serve, daemon=True).start()


def make_icon_image():
    from PIL import Image
    return Image.open(os.path.join(BASE_DIR, "web", "icon.png"))


def main():
    if already_running():
        return
    config.ensure_dirs()
    logging.basicConfig(filename=str(config.LOG_PATH), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    import pystray
    import webview

    import hotkey
    from window import MainWindow, WINDOW_TITLE

    # The Startup shortcut passes --tray so Job Hunter waits quietly in the tray
    win = MainWindow(start_hidden="--tray" in sys.argv)
    listen_for_show(win.show)

    menu = pystray.Menu(
        pystray.MenuItem(f"Show {WINDOW_TITLE}", lambda: win.show(), default=True),
        pystray.MenuItem("Find new jobs now", lambda: win.hunter.refresh_jobs(force_remote=True)),
        pystray.MenuItem("Check email now", lambda: win.hunter.check_mail()),
        pystray.MenuItem("Quit", lambda: win.quit_app()),
    )
    icon = pystray.Icon("job_hunter", make_icon_image(), WINDOW_TITLE, menu)
    win.tray_icon = icon

    try:
        hotkey.register(win.toggle, win.hunter.settings.get("hotkey"))
    except Exception:
        logging.exception("hotkey registration failed")

    threading.Thread(target=icon.run, daemon=True).start()
    win.hunter.start_timers()
    webview.start()


if __name__ == "__main__":
    main()
