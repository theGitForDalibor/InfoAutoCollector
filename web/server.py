"""Stdlib ThreadingHTTPServer providing channel dashboard, editors, and preview APIs."""

import hashlib
import hmac
import json
import os
import re
import urllib.parse
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

from core.config import (
    CHANNELS,
    PROMPTS_DIR,
    get_channel_paths,
    get_ui_auth_token,
    load_dotenv,
    load_profile,
    load_prompt_text,
    save_profile,
    save_prompt_text,
)
from core.state import SendJournalManager, StateManager
from core.time_utils import now_shanghai
from run import run_channel

_SAFE_PROMPT_RE = re.compile(r"^[a-zA-Z0-9_.-]+\.txt$")
_SAFE_HTML_RE = re.compile(r"^[a-zA-Z0-9_.-]+\.html$")
_SESSION_COOKIE_NAME = "iac_session"


def _compute_session_sig(token: str) -> str:
    return hmac.new(
        token.encode("utf-8"),
        b"info_auto_collector_ui_session_v1",
        hashlib.sha256,
    ).hexdigest()


def _list_html_files(directory: str, limit: int = 20) -> List[str]:
    if not os.path.isdir(directory):
        return []
    files = [f for f in os.listdir(directory) if f.endswith(".html") and _SAFE_HTML_RE.match(f)]
    files.sort(reverse=True)
    return files[:limit]


def build_channels_payload() -> Dict[str, Any]:
    today = now_shanghai().strftime("%Y-%m-%d")
    channels_data = {}
    for ch in CHANNELS:
        profile = load_profile(ch)
        paths = get_channel_paths(ch)
        state_mgr = StateManager(paths["state_file"], paths["history_file"])
        journal = SendJournalManager(paths["send_journal_file"])
        channels_data[ch] = {
            "profile": profile,
            "today_journal": journal.get_run(today),
            "seen_count": len(state_mgr.state.get("seen_item_ids", {})),
            "last_run_at": state_mgr.state.get("last_run_at", ""),
            "recent_history": state_mgr.history[-5:][::-1],
            "drafts": _list_html_files(paths["drafts_dir"]),
            "sent": _list_html_files(paths["sent_dir"]),
        }
    prompts = []
    if os.path.isdir(PROMPTS_DIR):
        prompts = sorted(f for f in os.listdir(PROMPTS_DIR) if _SAFE_PROMPT_RE.match(f))
    return {"channels": channels_data, "prompts": prompts}


class BriefingUIHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the local management console."""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(
        self,
        payload: Any,
        status: int = HTTPStatus.OK,
        extra_headers: Dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _is_authenticated(self) -> bool:
        expected = get_ui_auth_token()
        if not expected:
            return True

        auth_header = (self.headers.get("Authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            candidate = auth_header[7:].strip()
            if hmac.compare_digest(candidate, expected):
                return True

        x_token = (self.headers.get("X-Auth-Token") or "").strip()
        if x_token and hmac.compare_digest(x_token, expected):
            return True

        cookie_header = self.headers.get("Cookie") or ""
        if cookie_header:
            cookie = SimpleCookie()
            try:
                cookie.load(cookie_header)
                morsel = cookie.get(_SESSION_COOKIE_NAME)
                if morsel and hmac.compare_digest(morsel.value, _compute_session_sig(expected)):
                    return True
            except Exception:
                pass
        return False

    def _send_html(
        self,
        html_text: str,
        status: int = HTTPStatus.OK,
        extra_headers: Dict[str, str] | None = None,
    ) -> None:
        body = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 2 * 1024 * 1024:
            raise ValueError("Invalid Content-Length")
        raw = self.rfile.read(length).decode("utf-8")
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            index_path = os.path.join(os.path.dirname(__file__), "index.html")
            with open(index_path, "r", encoding="utf-8") as f:
                return self._send_html(f.read())

        if path == "/api/auth/status":
            expected = get_ui_auth_token()
            return self._send_json(
                {"auth_required": bool(expected), "authenticated": self._is_authenticated()}
            )

        if not self._is_authenticated():
            return self._send_json({"error": "Unauthorized"}, HTTPStatus.UNAUTHORIZED)

        if path == "/api/channels":
            return self._send_json(build_channels_payload())

        if path.startswith("/api/prompts/"):
            name = path[len("/api/prompts/") :]
            if not _SAFE_PROMPT_RE.match(name):
                return self._send_json({"error": "Invalid prompt filename"}, HTTPStatus.BAD_REQUEST)
            try:
                content = load_prompt_text(name)
                return self._send_json({"filename": name, "content": content})
            except FileNotFoundError:
                return self._send_json({"error": "Prompt not found"}, HTTPStatus.NOT_FOUND)

        if path.startswith("/api/preview/"):
            parts = path[len("/api/preview/") :].split("/")
            if len(parts) != 3:
                return self._send_json({"error": "Invalid preview path"}, HTTPStatus.BAD_REQUEST)
            ch, kind, filename = parts
            if ch not in CHANNELS or kind not in ("drafts", "sent") or not _SAFE_HTML_RE.match(filename):
                return self._send_json({"error": "Forbidden preview target"}, HTTPStatus.BAD_REQUEST)
            paths = get_channel_paths(ch)
            target_dir = paths["drafts_dir"] if kind == "drafts" else paths["sent_dir"]
            full_path = os.path.join(target_dir, filename)
            if not os.path.isfile(full_path):
                return self._send_json({"error": "Preview file not found"}, HTTPStatus.NOT_FOUND)
            with open(full_path, "r", encoding="utf-8") as f:
                return self._send_html(
                    f.read(),
                    extra_headers={
                        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src https: http: data:;",
                        "X-Content-Type-Options": "nosniff",
                    },
                )

        return self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/auth/login":
            expected = get_ui_auth_token()
            if not expected:
                return self._send_json({"ok": True, "auth_required": False})
            try:
                body = self._read_json_body()
                candidate = str(body.get("token", "")).strip()
            except Exception:
                return self._send_json({"error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
            if not hmac.compare_digest(candidate, expected):
                return self._send_json({"error": "Token 无效"}, HTTPStatus.UNAUTHORIZED)
            sig = _compute_session_sig(expected)
            cookie_val = f"{_SESSION_COOKIE_NAME}={sig}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"
            return self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie_val})

        if path == "/api/auth/logout":
            cookie_val = f"{_SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            return self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie_val})

        if not self._is_authenticated():
            return self._send_json({"error": "Unauthorized"}, HTTPStatus.UNAUTHORIZED)

        if path.startswith("/api/channels/") and path.endswith("/profile"):
            ch = path[len("/api/channels/") : -len("/profile")]
            if ch not in CHANNELS:
                return self._send_json({"error": "Unknown channel"}, HTTPStatus.BAD_REQUEST)
            try:
                body = self._read_json_body()
                body["channel_id"] = ch
                save_profile(ch, body)
                return self._send_json({"ok": True, "channel": ch})
            except Exception as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        if path.startswith("/api/prompts/"):
            name = path[len("/api/prompts/") :]
            if not _SAFE_PROMPT_RE.match(name):
                return self._send_json({"error": "Invalid prompt filename"}, HTTPStatus.BAD_REQUEST)
            try:
                body = self._read_json_body()
                content = str(body.get("content", ""))
                save_prompt_text(name, content)
                return self._send_json({"ok": True, "filename": name})
            except Exception as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        if path.startswith("/api/run/"):
            ch = path[len("/api/run/") :]
            if ch not in CHANNELS:
                return self._send_json({"error": "Unknown channel"}, HTTPStatus.BAD_REQUEST)
            try:
                body = self._read_json_body() if int(self.headers.get("Content-Length", "0")) > 0 else {}
                mock = bool(body.get("mock", True))
                # UI triggers dry-run only to avoid accidental live SMTP broadcasts
                res = run_channel(ch, dry_run=True, force=True, mock=mock)
                return self._send_json(res)
            except Exception as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        return self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


def start_server(host: str = "127.0.0.1", port: int = 8787) -> None:
    load_dotenv()
    server = ThreadingHTTPServer((host, port), BriefingUIHandler)
    print(f"InfoAutoCollector Web UI running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down UI server...")
    finally:
        server.server_close()
