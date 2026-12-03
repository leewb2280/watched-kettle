"""Open an Antigravity conversation in VS Code or bring Antigravity forward."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import unquote, urlsplit

from watched_kettle.integrations.launcher_links import (
    ACTION_LABELS,
    CWD_SCAN_BYTES,
    OPEN_APP,
    OPEN_FOLDER,
    OPEN_LIST,
    folder_url,
    is_local_drive_path,
)
from watched_kettle.integrations.vscode_launcher import installed_vscode
from watched_kettle.integrations.windows_apps import (
    AppInstallation,
    WindowsApps,
    open_app,
)
from watched_kettle.localization import t


ANTIGRAVITY_APP_NAME = "Antigravity"
ANTIGRAVITY_PROTOCOL = "antigravity"
MAX_TITLE_LENGTH = 120
_BRAIN_PARENTS = ("antigravity-cli", "antigravity-ide", "antigravity", "")
_SESSION_ID = re.compile(r"^[A-Za-z0-9._:-]{4,120}$")
_CWD_RE = re.compile(r"Command Working Directory:\s*(.+)")
_WORKSPACE_RE = re.compile(r"Active Workspaces:\s*\n-\s*(.+)")


def gemini_config_dir():
    """Return the user's Gemini/Antigravity config root directory."""
    value = os.environ.get("GEMINI_CONFIG_DIR", "").strip()
    return Path(value).expanduser() if value else Path.home() / ".gemini"


def _valid_session_id(session_id):
    return (
        isinstance(session_id, str)
        and bool(_SESSION_ID.match(session_id))
        and ".." not in session_id
        and "/" not in session_id
        and "\\" not in session_id
    )


def extract_workspace(content):
    """Extract the workspace folder path from Antigravity prompt metadata."""
    if not isinstance(content, str):
        return ""
    for pattern in (_CWD_RE, _WORKSPACE_RE):
        match = pattern.search(content)
        if match:
            candidate = match.group(1).strip()
            if candidate:
                return candidate
    return ""


def _uri_to_local_path(uri):
    if not isinstance(uri, str) or not uri.strip():
        return ""
    parsed = urlsplit(uri.strip())
    if parsed.scheme.lower() != "file" or parsed.netloc:
        return ""
    path = unquote(parsed.path)
    if len(path) >= 3 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path if is_local_drive_path(path) else ""


def _workspace_from_uris(raw_uris):
    if not isinstance(raw_uris, str) or not raw_uris.strip():
        return ""
    try:
        decoded = json.loads(raw_uris)
    except ValueError:
        return _uri_to_local_path(raw_uris)
    if isinstance(decoded, list):
        for item in decoded:
            local = _uri_to_local_path(item)
            if local:
                return local
    elif isinstance(decoded, str):
        return _uri_to_local_path(decoded)
    return ""


def _clean_title_line(text):
    for raw_line in str(text or "").splitlines():
        cleaned = " ".join(
            "".join(
                " " if ord(c) < 32 or 127 <= ord(c) < 160 else c for c in raw_line
            ).split()
        )
        if not cleaned:
            continue
        # Strip leading slash commands like "/plan " when followed by text.
        if cleaned.startswith("/"):
            parts = cleaned.split(maxsplit=1)
            if len(parts) == 2 and parts[1]:
                cleaned = parts[1]
        if cleaned:
            return cleaned[:MAX_TITLE_LENGTH]
    return ""


def _summary_db_candidates(config_dir=None, transcript_path=None):
    seen = []
    if transcript_path is not None:
        parts = Path(transcript_path).parts
        for idx, part in enumerate(parts):
            if part == "brain" and idx > 0:
                candidate = Path(*parts[:idx]) / "conversation_summaries.db"
                seen.append(candidate)
                break
    root = Path(config_dir) if config_dir else gemini_config_dir()
    for surface in _BRAIN_PARENTS:
        base = root / surface if surface else root
        candidate = base / "conversation_summaries.db"
        if candidate not in seen:
            seen.append(candidate)
    return tuple(seen)


def _fetch_summary_row(db_path: Path, query: str, session_id: str) -> tuple | None:
    try:
        if not db_path.is_file():
            return None
        conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=0.05)
        try:
            return conn.execute(query, (session_id,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error, OSError, ValueError:
        return None


def summary_metadata(session_id, config_dir=None, transcript_path=None):
    """Return ``(title, workspace_path)`` from ``conversation_summaries.db``."""
    if not _valid_session_id(session_id):
        return "", ""
    query = (
        "SELECT title, preview, workspace_uris "
        "FROM conversation_summaries WHERE conversation_id = ? LIMIT 1"
    )
    for db_path in _summary_db_candidates(config_dir, transcript_path):
        row = _fetch_summary_row(db_path, query, session_id)
        if not row:
            continue
        title = _clean_title_line(row[0]) or _clean_title_line(row[1])
        workspace = _workspace_from_uris(row[2])
        if title or workspace:
            return title, workspace
    return "", ""


def summary_scope(
    session_id: str,
    config_dir: str | Path | None = None,
    transcript_path: str | Path | None = None,
) -> tuple[str, int]:
    """Return ``(parent_conversation_id, nesting_depth)`` from summary DB."""
    if not _valid_session_id(session_id):
        return "", 0
    query = (
        "SELECT parent_conversation_id, nesting_depth "
        "FROM conversation_summaries WHERE conversation_id = ? LIMIT 1"
    )
    for db_path in _summary_db_candidates(config_dir, transcript_path):
        row = _fetch_summary_row(db_path, query, session_id)
        if not row:
            continue
        raw_parent = row[0]
        parent_id = raw_parent.strip() if isinstance(raw_parent, str) else ""
        try:
            depth = (
                int(row[1])
                if row[1] is not None and not isinstance(row[1], bool)
                else 0
            )
        except TypeError, ValueError:
            depth = 0
        return parent_id, max(0, depth)
    return "", 0


def summary_title(session_id, config_dir=None, transcript_path=None):
    """Return the session title from ``conversation_summaries.db``, or empty string."""
    return summary_metadata(session_id, config_dir, transcript_path)[0]


def summary_workspace(session_id, config_dir=None, transcript_path=None):
    """Return the local workspace folder from ``conversation_summaries.db``."""
    return summary_metadata(session_id, config_dir, transcript_path)[1]


def locate_transcript(session_id, config_dir=None):
    """Locate a session's ``transcript.jsonl`` under the Gemini brain folders."""
    if not _valid_session_id(session_id):
        return None
    root = Path(config_dir) if config_dir else gemini_config_dir()
    for surface in _BRAIN_PARENTS:
        base = root / surface if surface else root
        candidate = (
            base
            / "brain"
            / session_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def installed_antigravity(backend=None):
    """Whether an Antigravity desktop app install was found; errors count as absent."""
    try:
        if backend is None:
            if os.name != "nt":
                return False
            backend = WindowsAntigravityLauncher()
        return bool(backend.installations())
    except OSError, ValueError, AttributeError:
        return False


def open_antigravity(backend=None):
    return open_app(ANTIGRAVITY_APP_NAME, WindowsAntigravityLauncher, backend)


class WindowsAntigravityLauncher(WindowsApps):
    """Registered antigravity handler first, then the standard per-user install."""

    PROTOCOL = ANTIGRAVITY_PROTOCOL

    def installations(self):
        found: list[AppInstallation] = []
        executable = self.registered_executable(self.PROTOCOL)
        if executable:
            found.append(AppInstallation(executable))
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidate = Path(local) / "Programs" / "antigravity" / "Antigravity.exe"
            try:
                if candidate.is_file() and not any(
                    os.path.normcase(str(candidate))
                    == os.path.normcase(str(item.executable))
                    for item in found
                ):
                    found.append(AppInstallation(candidate))
            except OSError:
                pass
        return tuple(found)


def transcript_cwd(session_id, config_dir=None):
    """The workspace folder for an Antigravity session, or None."""
    path = locate_transcript(session_id, config_dir)
    if path is not None:
        try:
            with open(path, "rb") as file:
                head = file.read(CWD_SCAN_BYTES)
        except OSError:
            head = b""
        for line in head.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if (
                entry.get("type") != "USER_INPUT"
                and entry.get("source") != "USER_EXPLICIT"
            ):
                continue
            cwd = extract_workspace(entry.get("content"))
            if cwd:
                return cwd
    return summary_workspace(session_id, config_dir, path) or None


class AntigravityLauncher:
    """Pick and open an Antigravity row's target from where its session runs."""

    def __init__(
        self,
        app_opener=open_antigravity,
        available=None,
        url_opener=None,
        vscode_available=None,
        cwd_reader=transcript_cwd,
    ):
        self.app_opener = app_opener
        self._available = available
        self.url_opener = url_opener
        self._vscode_available = vscode_available
        self.cwd_reader = cwd_reader

    @property
    def available(self):
        if self._available is None:
            self._available = installed_antigravity()
        return self._available

    @property
    def vscode_available(self):
        if self._vscode_available is None:
            self._vscode_available = installed_vscode()
        return self._vscode_available

    def action(self, client):
        if client == "vscode-terminal":
            return OPEN_FOLDER if self.vscode_available else OPEN_LIST
        if client in {"app", "ide"} and self.available:
            # The app only comes forward, so its row says "open app".
            return OPEN_FOLDER if client == "ide" else OPEN_APP
        return OPEN_LIST

    def label(self, client):
        return ACTION_LABELS[self.action(client)]

    def open(self, session_id, client):
        action = self.action(client)
        if client == "vscode-terminal" and action == OPEN_FOLDER:
            if self._open_url(folder_url(self.cwd_reader(session_id))):
                return True, ""
            return False, t("message.0080")
        if action in {OPEN_APP, OPEN_FOLDER}:
            result = self.app_opener()
            if getattr(result, "opened", False):
                return True, ""
            return False, getattr(result, "message", "")
        if client == "cli":
            return False, t("message.0081")
        return False, ""

    def _open_url(self, url):
        if url is None or self.url_opener is None:
            return False
        try:
            return bool(self.url_opener(url))
        except OSError, RuntimeError, ValueError:
            return False
