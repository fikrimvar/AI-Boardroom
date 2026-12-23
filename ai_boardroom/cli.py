"""AI-Boardroom terminal UI and JSON Lines protocol."""
import argparse
from contextlib import contextmanager, redirect_stdout
import json
import logging
import os
import queue
import signal
import sys
import threading

from . import config
from .agent_bridge import AgentBridge
from .cli_session import CliSession, CommandError


logger = logging.getLogger(__name__)


def _error_response(request_id, code, message):
    return {"type": "response", "id": request_id, "ok": False,
            "error": {"code": code, "message": message}}


def _parse_json(line):
    def reject_constant(_):
        raise ValueError("Non-finite JSON number")

    return json.loads(line, parse_constant=reject_constant)


def _execute_request(session, request, seen_ids):
    if not isinstance(request, dict):
        return _error_response(None, "invalid_request", "İstek bir JSON nesnesi olmalı.")
    request_id = request.get("id")
    if not isinstance(request_id, str) or not request_id.strip():
        return _error_response(None, "invalid_id", "Her istekte boş olmayan benzersiz bir id olmalı.")
    if request_id in seen_ids:
        return _error_response(request_id, "duplicate_id", "Bu istek kimliği zaten kullanıldı.")
    seen_ids.add(request_id)
    if set(request) - {"id", "command", "params"}:
        return _error_response(request_id, "invalid_request", "İstek alanları geçersiz.")
    try:
        result = session.execute(request.get("command"), request.get("params", {}))
        return {"type": "response", "id": request_id, "ok": True, "result": result}
    except CommandError as exc:
        return _error_response(request_id, exc.code, str(exc))
    except Exception as exc:
        logger.warning("CLI komutu başarısız (%s).", type(exc).__name__)
        return _error_response(request_id, "internal_error", "Komut tamamlanamadı. Oturum durumunu kontrol edin.")


def _terminal_request(line, request_id):
    command, *rest = line.strip().split(maxsplit=1)
    argument = rest[0] if rest else ""
    command = command.lower()
    if command in ("exit", "quit"):
        command = "shutdown"
    if command in ("question", "objection"):
        return {"id": request_id, "command": "message", "params": {"text": argument, "kind": command}}
    if not argument:
        params = {}
    elif argument.startswith("{"):
        params = _parse_json(argument)
    elif command == "start":
        params = {"project": argument}
    elif command == "message":
        params = {"text": argument}
    elif command == "approve":
        params = {"format_note": argument}
    elif command == "export":
        params = {"format": argument}
    else:
        raise ValueError("Unknown terminal arguments")
    return {"id": request_id, "command": command, "params": params}


def _terminal_output(message):
    if message["type"] == "event":
        event, data = message["event"], message["data"]
        if event == "state_changed":
            return None
        if event == "message":
            return f"\n[Olay message] {data['speaker']}: {data['text']}"
        if event in ("status", "error"):
            return f"[Olay {event}] {data['message']}"
        if event == "routing":
            return f"[Olay routing] {data['event']} {data.get('model', '')}".rstrip()
        if event == "chair_requested":
            agent = data.get("agent", "?")
            chair_request_id = data.get("chair_request_id", "?")
            return (f"[Olay chair_requested] Harici başkan ({agent}) için plan bekleniyor "
                    f"(chair_request_id={chair_request_id}). "
                    "Tam prompt için status, teslim için submit_chair_plan kullanın.")
        if event == "participant_requested":
            agent = data.get("agent", "?")
            speaker = data.get("speaker", "?")
            rnd = data.get("round", "?")
            req_id = data.get("participant_request_id", "?")
            return (f"[Olay participant_requested] Tur {rnd} · {speaker} ({agent}) için yanıt bekleniyor "
                    f"(participant_request_id={req_id}). "
                    "Tam prompt için status, teslim için submit_participant_response kullanın.")
        if event == "finished":
            return f"[Olay finished] Plan hazır ({data['source']}). export komutuyla alın."
        return f"[Olay {event}] {json.dumps(data, ensure_ascii=False)}"
    label = f"[Yanıt {message['id']}]"
    if not message["ok"]:
        error = message["error"]
        return f"{label} HATA ({error['code']}) {error['message']}"
    result = message["result"]
    if result.get("format") == "md":
        return f"{label}\n{result['content']}"
    return f"{label} {json.dumps(result, ensure_ascii=False, indent=2)}"


class MessageOutput:
    """One writer for replies and events; engine callbacks never wait on the terminal."""

    def __init__(self, stream, jsonl):
        self.stream = stream
        self.jsonl = jsonl
        self.messages = queue.SimpleQueue()
        self.failed = threading.Event()
        self.thread = threading.Thread(target=self._write, name="boardroom-output")
        self.thread.start()

    def send(self, message):
        if not self.failed.is_set():
            self.messages.put(message)

    def _json(self, message):
        try:
            return json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError):
            if message["type"] == "response":
                fallback = _error_response(message["id"], "serialization_error", "Yanıt JSON olarak oluşturulamadı.")
            else:
                fallback = {**message, "event": "serialization_error", "data": {}}
            return json.dumps(fallback, ensure_ascii=True, allow_nan=False)

    def _write(self):
        while True:
            message = self.messages.get()
            if message is None:
                return
            try:
                line = self._json(message) if self.jsonl else _terminal_output(message)
                if line is not None:
                    self.stream.write(line + "\n")
                    self.stream.flush()
            except (OSError, ValueError):
                self.failed.set()
                return

    def close(self):
        self.messages.put(None)
        self.thread.join()


@contextmanager
def _protocol_stdout():
    """Reserve the original stdout for JSON; redirect other output to stderr."""
    stdout = sys.stdout
    stdout.flush()
    with os.fdopen(os.dup(stdout.fileno()), "w", encoding="utf-8", newline="\n", buffering=1) as stream:
        os.dup2(sys.stderr.fileno(), stdout.fileno())
        try:
            with redirect_stdout(sys.stderr):
                yield stream
        finally:
            stdout.flush()
            os.dup2(stream.fileno(), stdout.fileno())


@contextmanager
def _command_input(jsonl):
    """Keep terminal commands private to the CLI, including when SDK children spawn."""
    stdin = sys.stdin
    options = {} if jsonl else {"encoding": stdin.encoding or "utf-8"}
    with os.fdopen(os.dup(stdin.fileno()), "rb" if jsonl else "r", **options) as stream:
        with open(os.devnull, "rb") as disconnected:
            os.dup2(disconnected.fileno(), stdin.fileno())
            try:
                yield stream
            finally:
                os.dup2(stream.fileno(), stdin.fileno())


def _serve(*, jsonl, stream, input_stream, config_loader, sessions_dir, engine_kwargs, agent_bridge=None):
    output = MessageOutput(stream, jsonl)
    bridge = (
        AgentBridge(custom_cli_loader=lambda: config.custom_cli_agents_map(config_loader()))
        if agent_bridge is None
        else agent_bridge
    )
    session = CliSession(output.send, config_loader=config_loader,
                         sessions_dir=sessions_dir, engine_kwargs=engine_kwargs,
                         agent_bridge=bridge)
    seen_ids = set()
    terminal_number = 0
    exit_code = 0
    if not jsonl:
        sys.stderr.write("AI-Boardroom CLI — help ile komutları listeleyin.\n")
        sys.stderr.flush()
    try:
        while not output.failed.is_set():
            if not jsonl and input_stream.isatty():
                sys.stderr.write("boardroom> ")
                sys.stderr.flush()
            line = input_stream.readline()
            if not line:
                break
            request_id = None
            if not jsonl:
                if not line.strip():
                    continue
                terminal_number += 1
                request_id = f"terminal-{terminal_number}"
            try:
                request = _parse_json(line.decode("utf-8")) if jsonl else _terminal_request(line, request_id)
            except (ValueError, RecursionError):
                output.send(_error_response(request_id, "invalid_json" if jsonl else "invalid_params",
                                            "Geçersiz JSON isteği." if jsonl else "Geçersiz komut parametreleri."))
                continue
            response = _execute_request(session, request, seen_ids)
            output.send(response)
            if response["ok"] and request["command"] == "shutdown":
                break
    except KeyboardInterrupt:
        exit_code = 130
    finally:
        try:
            session.close()
        finally:
            output.close()
    return exit_code


def main(argv=None, *, config_loader=config.load_config, sessions_dir=None, engine_kwargs=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description="AI-Boardroom terminal oturumu")
    parser.add_argument("--jsonl", action="store_true", help="UTF-8 JSON Lines giriş/çıkışı")
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

    def interrupted(_signum, _frame):
        raise KeyboardInterrupt

    old_handler = signal.signal(signal.SIGTERM, interrupted)
    try:
        options = {"config_loader": config_loader, "sessions_dir": sessions_dir, "engine_kwargs": engine_kwargs}
        if "--jsonl" in argv:
            with _protocol_stdout() as output, _command_input(True) as input_stream:
                args = parser.parse_args(argv)
                return _serve(jsonl=args.jsonl, stream=output, input_stream=input_stream, **options)
        args = parser.parse_args(argv)
        with _command_input(False) as input_stream:
            return _serve(jsonl=args.jsonl, stream=sys.stdout, input_stream=input_stream, **options)
    finally:
        signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    sys.exit(main())
