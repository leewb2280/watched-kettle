"""Activate the registered Codex GUI without navigating or resuming a thread."""

from __future__ import annotations

from watched_kettle.integrations.windows_apps import PackagedAppLauncher, open_app


CODEX_PACKAGE_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"


def open_codex(backend=None):
    return open_app("Codex", WindowsCodexLauncher, backend)


class WindowsCodexLauncher(PackagedAppLauncher):
    """The packaged app first, then a classic install's registered handler."""

    PACKAGE_FAMILY = CODEX_PACKAGE_FAMILY
    PROTOCOL = "codex"
