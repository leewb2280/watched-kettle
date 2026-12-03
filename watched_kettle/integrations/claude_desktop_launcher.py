"""Bring the Claude desktop app forward, or start it, on an explicit request.

Claude Code sessions started in the desktop app report ``claude-desktop`` as
their entrypoint. The app has no documented link to a Claude Code
conversation, so like Codex it is only activated or started: nothing is
navigated, resumed, or passed as an argument.

The Microsoft Store package (``Claude_pzs8sxrjxfjjc``, application ``Claude``
declaring the ``claude`` scheme) was read on 2026-11-18. A classic install is
found through its registered ``claude`` handler, which was not available to
verify on that PC.
"""

from __future__ import annotations

import sys

from watched_kettle.integrations.windows_apps import PackagedAppLauncher, open_app


CLAUDE_PACKAGE_FAMILY = "Claude_pzs8sxrjxfjjc"
CLAUDE_APP_NAME = "Claude"


def open_claude_desktop(backend=None):
    return open_app(CLAUDE_APP_NAME, WindowsClaudeDesktopLauncher, backend)


def installed_claude_desktop(backend=None):
    """Whether a Claude desktop install was found; errors count as absent."""
    try:
        if backend is None:
            if sys.platform != "win32":
                return False
            backend = WindowsClaudeDesktopLauncher()
        return bool(backend.installations())
    except OSError, ValueError, AttributeError:
        return False


class WindowsClaudeDesktopLauncher(PackagedAppLauncher):
    """The packaged app first, then a classic install's registered handler."""

    PACKAGE_FAMILY = CLAUDE_PACKAGE_FAMILY
    PROTOCOL = "claude"
