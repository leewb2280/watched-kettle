"""Shared VS Code folder-link helpers and row action labels for launchers."""

from __future__ import annotations

import re

from PySide6.QtCore import QUrl

from watched_kettle.localization.collections import MessageId, MessageMapping


# The first entries carry the folder the session started in. When they do not
# fit (a very long first message), callers can also inspect the tail.
CWD_SCAN_BYTES = 64 * 1024
# A local folder with a drive letter; network shares are not opened.
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")

OPEN_SESSION = "session"
OPEN_FOLDER = "folder"
OPEN_LIST = "list"
# The app only comes forward; no link reaches the conversation inside it.
OPEN_APP = "app"
ACTION_LABELS = MessageMapping(
    {
        OPEN_SESSION: MessageId("message.0077"),
        OPEN_FOLDER: MessageId("message.0078"),
        OPEN_LIST: MessageId("message.0079"),
        OPEN_APP: MessageId("launcher.open_app_action"),
    }
)


def is_local_drive_path(path):
    """Whether ``path`` starts with a Windows drive-letter root."""
    return isinstance(path, str) and bool(_DRIVE_PATH.match(path))


def folder_url(cwd):
    """Build a ``vscode://file/...`` URL for a local Windows folder, or None."""
    if not is_local_drive_path(cwd):
        return None
    url = QUrl()
    url.setScheme("vscode")
    url.setHost("file")
    url.setPath("/" + cwd.replace("\\", "/").rstrip("/"))
    return url
