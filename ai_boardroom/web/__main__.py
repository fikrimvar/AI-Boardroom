"""Entry point for AI-Boardroom modern Web / pywebview desktop application."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from .. import config
from ..process_console import DEFAULT_CONSOLE
from ..storage import atomic_write
from .app import BoardroomWebApp


WINDOW_STATE_FILE = config.CONFIG_DIR / "web_window.json"
APP_ICON = Path(__file__).resolve().parents[1] / "assets" / "ai-boardroom.ico"
WINDOWS_APP_ID = "FikrimVar.AIBoardroom"


def _ensure_stdio_for_pythonw() -> None:
    """Under pythonw.exe on Windows, sys.stdout/stderr can be None; guard Uvicorn & logging."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    except Exception:
        pass


def _load_window_geometry(screens=None) -> dict:
    default = {"width": 1360, "height": 860, "x": None, "y": None}
    try:
        raw = json.loads(WINDOW_STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        width = max(860, min(int(raw.get("width", default["width"])), 3840))
        height = max(580, min(int(raw.get("height", default["height"])), 2160))
        x = raw.get("x")
        y = raw.get("y")
        x = int(x) if isinstance(x, (int, float)) else None
        y = int(y) if isinstance(y, (int, float)) else None
        if screens:
            # Clamp to real connected screens so disconnected monitors never trap windows offscreen.
            on_any = False
            for s in screens:
                sx = int(getattr(s, "x", 0) or 0)
                sy = int(getattr(s, "y", 0) or 0)
                sw = int(getattr(s, "width", 1920) or 1920)
                sh = int(getattr(s, "height", 1080) or 1080)
                if x is not None and y is not None:
                    if sx - 100 <= x <= sx + sw - 200 and sy <= y <= sy + sh - 150:
                        width = min(width, sw)
                        height = min(height, sh)
                        on_any = True
                        break
            if not on_any:
                x, y = None, None
                primary = screens[0]
                width = min(width, max(860, int(getattr(primary, "width", 1360)) - 48))
                height = min(height, max(580, int(getattr(primary, "height", 860)) - 80))
        return {"width": width, "height": height, "x": x, "y": y}
    except Exception:
        return default


def _save_window_geometry(width: int, height: int, x: int | None, y: int | None) -> None:
    try:
        if width < 640 or height < 480:
            return
        WINDOW_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {"width": int(width), "height": int(height), "x": x, "y": y}
        atomic_write(WINDOW_STATE_FILE, json.dumps(payload, indent=2))
    except Exception:
        pass


def _bind_loopback_socket(host: str = "127.0.0.1", port: int = 0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(64)
    return sock


def _wait_for_uvicorn(server: uvicorn.Server, thread: threading.Thread, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.started:
            return True
        if not thread.is_alive():
            return False
        time.sleep(0.05)
    return bool(server.started)


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio_for_pythonw()
    parser = argparse.ArgumentParser(description="AI-Boardroom modern masaüstü/web arayüzü")
    parser.add_argument("--browser", action="store_true", help="Varsayılan tarayıcıda aç (pywebview yerine).")
    parser.add_argument("--no-open", action="store_true", help="Tarayıcı veya pencere açmadan yalnızca yerel sunucuyu başlat.")
    parser.add_argument("--console", action="store_true", help="Hata ayıklama için konsol çıktısıyla çalıştır.")
    parser.add_argument("--port", type=int, default=0, help="Sabit 127.0.0.1 portu (0: otomatik boş port).")
    args = parser.parse_args(argv)

    host = "127.0.0.1"
    try:
        bound_socket = _bind_loopback_socket(host, args.port)
    except OSError as exc:
        print(f"Yerel 127.0.0.1 portu bağlanamadı ({exc}).", file=sys.stderr)
        return 1
    port = int(bound_socket.getsockname()[1])
    url = f"http://{host}:{port}/"

    window_ref: dict[str, object] = {}

    def pick_directory(initial: str = "") -> str | None:
        win = window_ref.get("window")
        if win is not None:
            try:
                import webview
                result = win.create_file_dialog(webview.FOLDER_DIALOG, directory=initial or "")
                if result and len(result) > 0:
                    return str(result[0])
                return None
            except Exception:
                pass
        return None

    web_app = BoardroomWebApp(directory_picker=pick_directory if not args.browser and not args.no_open else None)
    uv_config = uvicorn.Config(
        web_app.app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None,
        use_colors=False,
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    server_thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [bound_socket]},
        name="boardroom-web-server",
        daemon=True,
    )
    server_thread.start()

    if not _wait_for_uvicorn(server, server_thread):
        print("Yerel web sunucusu başlatılamadı.", file=sys.stderr)
        bound_socket.close()
        web_app.close()
        return 1

    try:
        if args.no_open:
            print(f"AI-Boardroom Web API hazır: {url}", flush=True)
            while server_thread.is_alive():
                time.sleep(0.5)
            return 0

        if args.browser:
            print(f"AI-Boardroom tarayıcıda açılıyor: {url}", flush=True)
            webbrowser.open(url)
            while server_thread.is_alive():
                time.sleep(0.5)
            return 0

        try:
            import webview
        except ImportError:
            print(f"pywebview bulunamadı; tarayıcıda açılıyor: {url}", flush=True)
            webbrowser.open(url)
            while server_thread.is_alive():
                time.sleep(0.5)
            return 0

        _set_windows_app_id()
        DEFAULT_CONSOLE.record("info", "web", f"Yerel arayüz sunucusu başlatıldı (127.0.0.1:{port}).")
        webview.settings["ALLOW_DOWNLOADS"] = True
        try:
            screens = list(webview.screens)
        except Exception:
            screens = None
        geom = _load_window_geometry(screens=screens)
        win_kwargs = {
            "url": url,
            "width": geom["width"],
            "height": geom["height"],
            "min_size": (860, 580),
            "resizable": True,
        }
        if geom["x"] is not None and geom["y"] is not None:
            win_kwargs["x"] = geom["x"]
            win_kwargs["y"] = geom["y"]

        win = webview.create_window("AI-Boardroom — İnsan denetimli müzakere", **win_kwargs)
        window_ref["window"] = win

        def _on_closing():
            try:
                _save_window_geometry(win.width, win.height, getattr(win, "x", None), getattr(win, "y", None))
            except Exception:
                pass

        try:
            win.events.closing += _on_closing
        except Exception:
            pass

        icon_path = str(APP_ICON) if APP_ICON.is_file() else None
        webview.start(gui="edgechromium", icon=icon_path)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        server.should_exit = True
        web_app.close()
        server_thread.join(timeout=5.0)
        try:
            bound_socket.close()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
