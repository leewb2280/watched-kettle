"""Update: release lookup, verified download, then install.

An installed app looks for a new release once a day (UpdateCheckSchedule,
on unless turned off in the settings). When automatic updates are on too and
the release has a partial update for this version, the app downloads and
stages it quietly and the launcher swaps it in at the next start; the app
never restarts by itself (docs/decisions/0009-automatic-updates.md).
Anything else it finds is only announced, and installers run only from the
settings window's buttons. An installed app prefers, in order:

1. a partial update: the zip of files changed since this version, listed in
   the release index (update_assets.py). The app builds the new runtime next
   to the current one and the launcher swaps the folders after the app quits
   (packaging/launcher, docs/decisions/0007-partial-updates.md);
2. the update installer of its own edition;
3. the full installer (the only choice of releases before the index).

Every file runs or is staged only when its SHA-256 matches the release's
index or checksum file. Installers upgrade silently and start the app again
(packaging/windows-installer.iss, /RELAUNCH=1).
"""

from __future__ import annotations

from typing import Any

from watched_kettle.localization import t
from watched_kettle.localization.collections import MessageId, MessageMapping

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QProcess,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from watched_kettle.application.logging import log_event
from watched_kettle.application.paths import resolve_data_root
from watched_kettle.application.update_assets import (
    EDITIONS,
    MAX_INDEX_BYTES,
    OLD_SUFFIX,
    READY_MARKER,
    STAGED_SUFFIX,
    StagingError,
    UpdateIndexError,
    build_profile,
    index_name,
    parse_index,
    read_result,
    RESULT_FILE,
    stage_runtime,
)
from watched_kettle.branding import (
    APPLICATION_ID,
    APPLICATION_VERSION,
    INSTALLER_APP_GUID,
)
from watched_kettle.integrations.agent_quota_rules import (
    MAX_RULES_BYTES,
    RULES_FILENAME,
    save_cached_rules,
)

CHECK_TIMEOUT_MS = 8000
# A download stops only when no bytes arrive for this long.
STALL_TIMEOUT_MS = 30000
PROGRESS_INTERVAL_SECONDS = 0.25
# The full progress bar and the "back soon" notice stay this long before the
# app quits; the installer then runs with no window of its own.
INSTALL_NOTICE_MS = 1500
# The launcher swaps a prepared runtime after the app quits.
APPLY_FLAG = "--apply-staged-update"
LAUNCHER_NAME = "WatchedKettle.exe"
MAX_RELEASE_BYTES = 256 * 1024
MAX_CHECKSUM_BYTES = 1024
MAX_INSTALLER_BYTES = 1 << 30
RULES_CHECKSUM_FILENAME = f"{RULES_FILENAME}.sha256"
# Release asset links on github.com redirect to these download hosts.
OFFICIAL_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
# The local test channel also reads a test server on the same private network,
# so another PC there can try updates. IP literals only, never names.
LOCAL_TEST_NETWORKS = tuple(
    ipaddress.IPv4Network(network)
    for network in ("127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
INSTALLER_NAME = re.compile(r"WatchedKettle-(\d+\.\d+\.\d+)-[a-z-]+-setup\.exe")
# Partial update zips and release indexes the updates folder may hold.
DELTA_NAME = re.compile(r"WatchedKettle-\d+\.\d+\.\d+-[a-z-]+-from-\d+\.\d+\.\d+\.zip")
USER_AGENT = b"WatchedKettle-update-check"
# Automatic checks: the first tick a minute after start, then every hour
# against the wall clock. A fresh start checks once the startup cooldown has
# passed since the last answer; while running it checks once a day.
AUTO_CHECK_FIRST_DELAY_MS = 60_000
AUTO_CHECK_TICK_MS = 60 * 60 * 1000
AUTO_CHECK_STARTUP_COOLDOWN_SECONDS = 60 * 60
AUTO_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
# After a failed or interrupted automatic check.
AUTO_CHECK_RETRY_SECONDS = 3 * 60 * 60
BUSY_STATES = ("checking", "downloading", "preparing", "installing")
# A runtime prepared for the next start; nothing to check until then.
STAGED_STATE = "staged"
FAILURE_MESSAGES = MessageMapping(
    {
        "timeout": MessageId("message.0035"),
        "redirect": MessageId("message.0036"),
        "too_large": MessageId("message.0037"),
        "write": MessageId("message.0038"),
    }
)


def update_source_path():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "UPDATE_SOURCE.json"
    # Source runs can point at scripts/serve_update_test.py's address file.
    override = os.environ.get("WATCHED_KETTLE_UPDATE_SOURCE")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "UPDATE_SOURCE.json"


def local_test_host(host):
    """Whether ``host`` is an address the local test channel may read."""
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(address in network for network in LOCAL_TEST_NETWORKS)


def release_url_kind(value, *, api=False):
    """Return "official", "local-test", or None for an address never used.

    Official builds read GitHub Releases over HTTPS. Builds made with
    build_windows.ps1 -UpdateTestPort read scripts/serve_update_test.py on
    this machine or, with -UpdateTestHost, on a PC of the same private network.
    """
    url = QUrl(value)
    if not url.isValid() or url.userInfo():
        return None
    official_host = "api.github.com" if api else "github.com"
    if url.scheme() == "https" and url.host() == official_host and url.port() == -1:
        return "official"
    if url.scheme() == "http" and local_test_host(url.host()) and url.port() > 0:
        return "local-test"
    return None


def download_url_allowed(value, kind, port=-1, host="127.0.0.1"):
    """Whether a release asset, or a redirect while fetching one, may be read.

    The local test channel downloads only from the test server it asked.
    """
    url = QUrl(value)
    if not url.isValid() or url.userInfo():
        return False
    if kind == "official":
        return (
            url.scheme() == "https"
            and url.host() in OFFICIAL_DOWNLOAD_HOSTS
            and url.port() == -1
        )
    if kind == "local-test":
        return url.scheme() == "http" and url.host() == host and url.port() == port
    return False


def installer_asset_name(name, version, kind):
    """Whether ``name`` is the installer this update channel may run.

    Official releases carry the Public installer only. The local test channel
    also offers the invitation and -update-test installers it builds.
    """
    v = re.escape(version)
    if kind == "official":
        pattern = rf"WatchedKettle-{v}-public(?:-unsigned)?-setup\.exe"
    else:
        pattern = (
            rf"WatchedKettle-{v}-(?:public|private-pets)"
            r"(?:-update-test)?(?:-unsigned)?-setup\.exe"
        )
    return re.fullmatch(pattern, name) is not None


def installed_app_root(executable=None):
    """The install folder when running from an installed runtime, else None.

    The installer lays out {app}\\runtime\\<edition>\\WatchedKettle.exe beside
    the edition marker the launcher reads, with its uninstaller in {app}.
    Source runs and unpacked ZIP bundles are not upgraded by the installer.
    """
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable = sys.executable
    runtime = Path(executable).resolve().parent.parent
    app = runtime.parent
    if (
        runtime.name.casefold() == "runtime"
        and (runtime / "edition").is_file()
        and any(app.glob("unins*.exe"))
    ):
        return app
    return None


def installed_edition(root):
    """The edition the installer recorded under ``root``, or None."""
    try:
        edition = (Path(root) / "runtime" / "edition").read_text("utf-8").strip()
    except OSError, UnicodeError, TypeError:
        return None
    return edition if edition in EDITIONS else None


def installed_revision():
    """This bundle's installer revision (BUILD_PROFILE.txt), or None."""
    if not getattr(sys, "frozen", False):
        return None
    try:
        return int(build_profile(Path(sys.executable).parent)["installer_revision"])
    except KeyError, ValueError:
        return None


def sync_uninstall_version(version=APPLICATION_VERSION):
    """Show ``version`` in Windows' installed apps after a partial update.

    Setup writes these values on a full install; a partial update replaces
    only the runtime, so the app writes them. True when a value changed.
    """
    try:
        import winreg

        key_path = (
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
            rf"\{{{INSTALLER_APP_GUID}}}_is1"
        )
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            key_path,
            0,
            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
        ) as key:
            current, _ = winreg.QueryValueEx(key, "DisplayVersion")
            if current == version:
                return False
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
            major, minor = (int(part) for part in version.split(".")[:2])
            for name, value in (
                ("VersionMajor", major),
                ("MajorVersion", major),
                ("VersionMinor", minor),
                ("MinorVersion", minor),
            ):
                try:
                    winreg.QueryValueEx(key, name)
                except OSError:
                    continue
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
            return True
    except ImportError, OSError, ValueError:
        return False


def installer_language():
    """The language the user chose in the installer (HKCU\\Software\\<AppId>)."""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, rf"Software\{APPLICATION_ID}"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Language")
    except ImportError, OSError:
        return "ko"
    return value if value in ("ko", "en") else "ko"


def _version(value):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(value or ""))
    return tuple(map(int, match.groups())) if match else None


def pending_staged_update(root):
    """(runtime\\<edition>.next, version) prepared for a newer version, or None."""
    edition = installed_edition(root)
    if edition is None:
        return None
    staged = Path(root) / "runtime" / (edition + STAGED_SUFFIX)
    try:
        version = (staged / READY_MARKER).read_text("ascii").strip()
    except OSError, UnicodeError:
        return None
    newer, current = _version(version), _version(APPLICATION_VERSION)
    if staged.is_symlink() or newer is None or current is None or newer <= current:
        return None
    return staged, version


def _size_note(release):
    """ " (4.2MB)" for an offered download; empty when the size is unknown."""
    size = (release or {}).get("size")
    if not isinstance(size, int) or size <= 0:
        return ""
    megabytes = size / (1024 * 1024)
    if megabytes < 1:
        # A small update would otherwise read "0.0MB".
        return f" ({max(1, round(size / 1024))}KB)"
    return f" ({megabytes:.1f}MB)" if megabytes < 10 else f" ({megabytes:.0f}MB)"


def _remove_file(path):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _directory_entries(path):
    try:
        return list(Path(path).iterdir())
    except OSError:
        return []


def _parse_checksum(payload, name):
    """Return the digest from a ``<HEX>  <name>`` checksum file, or None."""
    try:
        text = payload.decode("ascii").strip()
    except UnicodeError:
        return None
    match = re.fullmatch(r"([0-9A-Fa-f]{64})[ \t]+\*?(\S+)", text)
    if match is None or match.group(2) != name:
        return None
    return match.group(1).lower()


class UpdateService(QObject):
    """State behind the settings window's version and update row."""

    changed = Signal()
    # An automatic check ended: True when it got an answer.
    automatic_finished = Signal(bool)
    # An automatic check found this newer version.
    found = Signal(str)
    # An automatic update of this version waits for the next start.
    staged_ready = Signal(str)
    # From the staging thread: (state, detail, staged path, zip path, started).
    _staged = Signal(object)

    def __init__(
        self,
        source_path=None,
        updates_dir=None,
        parent=None,
        *,
        rules_cache_path=None,
    ):
        super().__init__(parent)
        self.source_path = Path(source_path or update_source_path())
        self._updates_dir = Path(updates_dir) if updates_dir else None
        self._rules_cache_path = (
            Path(rules_cache_path) if rules_cache_path is not None else None
        )
        self.manager = QNetworkAccessManager(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)
        self._rules_timer = QTimer(self)
        self._rules_timer.setSingleShot(True)
        self._rules_timer.timeout.connect(self._rules_timeout)
        # Set while a check or download runs; read only then.
        self.reply: Any = None
        self._rules_reply: Any = None
        self._rules_request: dict[str, Any] | None = None
        self._closed = False
        self.release_url = ""
        self.notes_url = ""
        self.release: Any = None
        self._kind = None
        self._host = ""
        self._port = -1
        self._abort_reason = ""
        self._download: Any = None
        self._last_progress = 0.0
        # Allowed release assets by name: (url, size).
        self._assets = {}
        self._index_request: Any = None
        self.auto_check = False
        self.auto_install = False
        self._idle_hint = True
        self._automatic = False
        # The download an automatic update started, not the user.
        self._background = False
        self._staged.connect(self._staging_finished)
        self._state = dict(
            state="idle",
            version="",
            page_url="",
            received=0,
            total=0,
            message=t("message.0023"),
            can_install=False,
            retry="",
        )
        if installed_app_root() is not None:
            # Files left by an earlier update are not needed any more.
            QTimer.singleShot(0, self.remove_finished_downloads)
            QTimer.singleShot(0, self.finish_earlier_update)

    # ---- state -------------------------------------------------------------

    def snapshot(self):
        return dict(self._state)

    @property
    def state(self):
        return self._state["state"]

    @property
    def page_url(self):
        return self._state["page_url"]

    @property
    def updates_dir(self):
        if self._updates_dir is None:
            self._updates_dir = resolve_data_root() / "updates"
        return self._updates_dir

    def _set(self, state, message, *, idle_hint=False, **fields):
        self._idle_hint = idle_hint
        self._state = dict(
            self._state, state=state, message=message, received=0, total=0, retry=""
        )
        self._state.update(fields)
        self.changed.emit()

    def _settle(self, state, message, **fields):
        """End a check without a release to install."""
        self.release = None
        answered = state != "error"
        if self._automatic and not answered:
            # Nobody asked for this check, so its failure is only logged.
            log_event("application.update", "auto_check_failed")
            state, message, fields = "idle", self._idle_message(), {}
        self._set(
            state,
            message,
            idle_hint=self._automatic and not answered,
            version="",
            page_url="",
            can_install=False,
            **fields,
        )
        if state != "checking":
            self._finish_automatic(answered)

    def _idle_message(self):
        if not self.auto_check:
            return t("message.0023")
        return t("update.auto_install_idle") if self.auto_install else t("message.0024")

    def _finish_automatic(self, answered):
        if self._automatic:
            self._automatic = False
            self.automatic_finished.emit(answered)

    def set_auto_check(self, enabled):
        """Follow the automatic check setting in the row's text."""
        self.auto_check = bool(enabled)
        self._refresh_setting_text()

    def set_auto_install(self, enabled):
        """Follow the automatic update setting; a running download goes on."""
        self.auto_install = bool(enabled)
        self._refresh_setting_text()

    def _refresh_setting_text(self):
        if self.state == "idle" and self._idle_hint:
            self._set("idle", self._idle_message(), idle_hint=True)
        elif self.state == "available" and self._state["can_install"]:
            self._set(
                "available",
                self._available_message(self._state["version"]),
                can_install=True,
            )

    # ---- check -------------------------------------------------------------

    def check(self, automatic=False):
        if self._closed:
            return
        if self.reply is not None:
            if not automatic:
                # The user now waits on the check already running.
                self._automatic = False
            return
        if self.state in BUSY_STATES + (STAGED_STATE,):
            return
        self._automatic = automatic
        try:
            source = json.loads(self.source_path.read_text(encoding="utf-8"))
            api_url = str(source["api_url"])
            release_url = str(source["release_url"])
            # Optional: the human-facing Releases whose tag page "변경 사항 보기"
            # opens when update files live in another repository (ADR 0008).
            notes_url = str(source.get("notes_url") or "")
        except OSError, ValueError, KeyError, TypeError:
            self._settle("idle", t("message.0051"))
            return
        kind = release_url_kind(api_url, api=True)
        api = QUrl(api_url)
        if (
            kind is None
            or not release_url
            or any(
                release_url_kind(url) != kind
                or (
                    kind == "local-test"
                    and (api.host(), api.port()) != (QUrl(url).host(), QUrl(url).port())
                )
                for url in filter(None, (release_url, notes_url))
            )
        ):
            self._settle("idle", t("message.0044"))
            return
        self.release_url = release_url
        self.notes_url = notes_url
        self._kind = kind
        self._host = api.host()
        self._port = api.port()
        self._settle("checking", t("message.0039"))
        self.reply = self._get(api_url, api=True)
        self.reply.finished.connect(self._read_release)
        self.timer.start(CHECK_TIMEOUT_MS)

    def _get(self, url, *, api=False):
        """GET that follows a redirect only to an address this channel allows."""
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b"User-Agent", USER_AGENT)
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.UserVerifiedRedirectPolicy,
        )
        reply = self.manager.get(request)

        def redirected(target):
            if api:
                # A renamed repository redirects to the API under its new name.
                allowed = release_url_kind(target, api=True) == self._kind and (
                    self._kind == "official"
                    or (QUrl(target).host(), QUrl(target).port())
                    == (self._host, self._port)
                )
            else:
                allowed = download_url_allowed(
                    target, self._kind, self._port, self._host
                )
            if allowed:
                reply.redirectAllowed.emit()
            else:
                self._abort_reason = "redirect"
                reply.abort()

        reply.redirected.connect(redirected)
        return reply

    def _timeout(self):
        if self.reply is not None:
            self._abort_reason = self._abort_reason or "timeout"
            self.reply.abort()

    def _read_release(self):
        reply, self.reply = self.reply, None
        self.timer.stop()
        self._abort_reason = ""
        if reply is None:
            return
        try:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status == 404:
                # GitHub answers 404 until the repository has a published release.
                self._settle("idle", t("message.0052"))
                return
            # PySide6 enum members are always truthy, NoError included.
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self._settle("error", t("message.0053"), retry="check")
                return
            payload = bytes(reply.read(MAX_RELEASE_BYTES + 1))
            if len(payload) > MAX_RELEASE_BYTES:
                raise ValueError("release_response_too_large")
            row = json.loads(payload)
            self._accept_release(row)
        except ValueError, TypeError, UnicodeError:
            self._settle("error", t("message.0054"), retry="check")
        else:
            if isinstance(row, dict):
                self._sync_quota_rules(row.get("assets"))
        finally:
            reply.deleteLater()

    def _accept_release(self, row):
        if not isinstance(row, dict):
            raise ValueError("invalid_release_response")
        tag = str(row.get("tag_name") or "")
        latest = _version(tag)
        page = str(row.get("html_url") or "")
        if latest is None or not page.startswith(self.release_url.rstrip("/") + "/"):
            raise ValueError("invalid_release_response")
        current = _version(APPLICATION_VERSION)
        if current is not None and latest <= current:
            self._settle("current", t("message.0045"))
            return
        version = tag.removeprefix("v")
        if self.notes_url:
            # Both repositories tag a version as v<version>.
            page = f"{self.notes_url.rstrip('/')}/tag/v{version}"
        self.release = self._release_assets(row.get("assets"), version)
        index = index_name(version)
        if (
            installed_app_root() is not None
            and index in self._assets
            and index + ".sha256" in self._assets
        ):
            self._fetch_index(version, page)
            return
        self._offer(version, page)

    def _available_message(self, version):
        if self.release is None:
            return t("message.0040", value0=version)
        if installed_app_root() is None:
            return t("message.0046", value0=version)
        # Automatic install works only while automatic checks are on.
        automatic = self.auto_check and self.auto_install
        if automatic and self.release.get("kind") != "delta":
            return t(
                "update.manual_install_needed",
                version=version,
                size=_size_note(self.release),
            )
        return t("message.0047", value0=version, value1=_size_note(self.release))

    def _offer(self, version, page, index=None):
        """Settle the check on the smallest download this install can use."""
        if index is not None:
            self.release = self._partial_plan(index) or self.release
        can_install = self.release is not None and installed_app_root() is not None
        message = self._available_message(version)
        self._set(
            "available",
            message,
            version=version,
            page_url=page,
            can_install=can_install,
        )
        if self._automatic:
            self._finish_automatic(True)
            if self.stage_available_automatically():
                return
            self.found.emit(version)

    def stage_available_automatically(self):
        """Start background staging for an already-found delta release."""
        if (
            self._closed
            or not self.auto_install
            or self.state != "available"
            or self.reply is not None
            or not self._state["can_install"]
            or (self.release or {}).get("kind") != "delta"
        ):
            return False
        # Only a partial update stages without quitting the app.
        self._background = True
        log_event("application.update", "auto_update_started")
        self.download()
        return True

    def _fetch_index(self, version, page):
        """Read the release index (and its checksum) before offering a file."""
        self._index_request = dict(version=version, page=page, digest=None)
        self.reply = self._get(self._assets[index_name(version) + ".sha256"][0])
        self.reply.finished.connect(self._read_index_checksum)
        self.timer.start(CHECK_TIMEOUT_MS)

    def _reply_failed(self, reply):
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        return bool(
            self._abort_reason
            or reply.error() != QNetworkReply.NetworkError.NoError
            or status != 200
        )

    def _read_index_checksum(self):
        reply, self.reply = self.reply, None
        self.timer.stop()
        request = self._index_request
        try:
            if reply is None or request is None:
                return
            name = index_name(request["version"])
            digest = None
            if not self._reply_failed(reply):
                payload = bytes(reply.read(MAX_CHECKSUM_BYTES + 1))
                if len(payload) <= MAX_CHECKSUM_BYTES:
                    digest = _parse_checksum(payload, name)
            if digest is None:
                self._index_failed("checksum")
                return
            request["digest"] = digest
            self.reply = self._get(self._assets[name][0])
            self.reply.finished.connect(self._read_index)
            self.timer.start(CHECK_TIMEOUT_MS)
        finally:
            if reply is not None:
                reply.deleteLater()

    def _read_index(self):
        reply, self.reply = self.reply, None
        self.timer.stop()
        request = self._index_request
        try:
            if reply is None or request is None:
                return
            if self._reply_failed(reply):
                self._index_failed("download")
                return
            payload = bytes(reply.read(MAX_INDEX_BYTES + 1))
            if (
                len(payload) > MAX_INDEX_BYTES
                or hashlib.sha256(payload).hexdigest() != request["digest"]
            ):
                self._index_failed("checksum")
                return
            try:
                index = parse_index(payload, request["version"], self._kind)
            except UpdateIndexError as error:
                self._index_failed(f"invalid_{error}")
                return
            self._index_request = None
            self._offer(request["version"], request["page"], index)
        finally:
            if reply is not None:
                reply.deleteLater()

    def _index_failed(self, reason):
        """Without a usable index the full installer is still offered."""
        request, self._index_request = self._index_request, None
        self._abort_reason = ""
        log_event(
            "application.update", "index_unavailable", reason=reason, state="installer"
        )
        self._offer(request["version"], request["page"])

    def _partial_plan(self, index):
        """The delta for this version, else this edition's update installer."""
        edition = installed_edition(installed_app_root())
        assets = index.editions.get(edition)
        if assets is None:
            return None
        fallback = self._indexed(assets.installer, "installer") or self.release
        delta = assets.deltas.get(APPLICATION_VERSION)
        if delta is not None and installed_revision() == index.installer_revision:
            plan = self._indexed(delta, "delta")
            if plan is not None:
                return dict(plan, fallback=fallback)
        return fallback

    def _indexed(self, asset, kind):
        """A download plan for an index entry the release really carries."""
        if asset is None or asset.name not in self._assets:
            return None
        url, size = self._assets[asset.name]
        if size != asset.size or not 0 < size <= MAX_INSTALLER_BYTES:
            return None
        return dict(
            kind=kind,
            name=asset.name,
            url=url,
            size=size,
            sha256=asset.sha256,
            checksum_url=None,
            fallback=None,
        )

    def _release_assets(self, assets, version):
        """The installer and its checksum file this channel may use, or None."""
        self._assets = {}
        if not isinstance(assets, list):
            return None
        by_name = {}
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if name and download_url_allowed(url, self._kind, self._port, self._host):
                by_name[name] = (url, asset.get("size"))
        self._assets = by_name
        installers = sorted(
            (
                name
                for name in by_name
                if installer_asset_name(name, version, self._kind)
                and name + ".sha256" in by_name
            ),
            # The Public installer when the test channel offers several.
            key=lambda name: ("-public-" not in name, name),
        )
        if not installers:
            return None
        name = installers[0]
        url, size = by_name[name]
        if not isinstance(size, int) or not 0 < size <= MAX_INSTALLER_BYTES:
            return None
        return dict(
            kind="installer",
            name=name,
            url=url,
            size=size,
            sha256=None,
            checksum_url=by_name[name + ".sha256"][0],
            fallback=None,
        )

    # ---- download ----------------------------------------------------------

    def download(self):
        if (
            self._closed
            or self.state not in ("available", "error")
            or self.reply is not None
        ):
            return
        if self.release is None or installed_app_root() is None:
            return
        self._abort_reason = ""
        self._last_progress = 0.0
        self._download = dict(
            digest=self.release["sha256"],
            hash=hashlib.sha256(),
            file=None,
            part=None,
            started=time.monotonic(),
        )
        self._set("downloading", t("message.0041"), total=self.release["size"])
        if self._download["digest"] is not None:
            # The index already holds the checksum.
            self._start_installer_download()
            return
        self.reply = self._get(self.release["checksum_url"])
        self.reply.finished.connect(self._read_checksum)
        self.timer.start(STALL_TIMEOUT_MS)

    def cancel(self):
        if self.state == "downloading" and self.reply is not None:
            self._abort_reason = "cancel"
            self.reply.abort()

    def close(self):
        """Cancel any in-flight update or auxiliary quota rules requests."""
        self._closed = True
        self._abort_rules_sync("closed")
        self.timer.stop()
        if self.reply is not None:
            if self.state == "downloading":
                self.cancel()
            else:
                reply, self.reply = self.reply, None
                self._abort_reason = "cancel"
                reply.abort()
                reply.deleteLater()

    def _read_checksum(self):
        reply, self.reply = self.reply, None
        self.timer.stop()
        try:
            if self._download_stopped(reply):
                return
            payload = bytes(reply.read(MAX_CHECKSUM_BYTES + 1))
            digest = None
            if len(payload) <= MAX_CHECKSUM_BYTES:
                digest = _parse_checksum(payload, self.release["name"])
            if digest is None:
                self._fail_download(t("message.0055"))
                return
            self._download["digest"] = digest
            self._start_installer_download()
        finally:
            reply.deleteLater()

    def _start_installer_download(self):
        try:
            self.updates_dir.mkdir(parents=True, exist_ok=True)
            part = self.updates_dir / (self.release["name"] + ".part")
            self._download["part"] = part
            self._download["file"] = part.open("wb")
        except OSError:
            self._fail_download(t("message.0056"))
            return
        self.reply = self._get(self.release["url"])
        self.reply.readyRead.connect(self._write_chunk)
        self.reply.finished.connect(self._finish_installer)
        self.timer.start(STALL_TIMEOUT_MS)

    def _write_chunk(self, reply=None):
        reply = reply or self.reply
        if reply is None or self._download is None or self._abort_reason:
            return
        chunk = bytes(reply.readAll())
        if not chunk:
            return
        received = self._state["received"] + len(chunk)
        if received > self.release["size"]:
            self._abort_reason = "too_large"
            reply.abort()
            return
        try:
            self._download["file"].write(chunk)
        except OSError:
            self._abort_reason = "write"
            reply.abort()
            return
        self._download["hash"].update(chunk)
        self._state = dict(self._state, received=received)
        self.timer.start(STALL_TIMEOUT_MS)
        now = time.monotonic()
        if now - self._last_progress >= PROGRESS_INTERVAL_SECONDS:
            self._last_progress = now
            self.changed.emit()

    def _finish_installer(self):
        reply, self.reply = self.reply, None
        self.timer.stop()
        try:
            if self._download_stopped(reply):
                return
            # Bytes that arrived together with the finished signal.
            self._write_chunk(reply)
            if self._abort_reason:
                self._fail_download(self._failure_message())
                return
            self._verify_and_install()
        finally:
            reply.deleteLater()

    def _verify_and_install(self):
        download = self._download
        try:
            download["file"].close()
        except OSError:
            self._fail_download(FAILURE_MESSAGES["write"])
            return
        if (
            self._state["received"] != self.release["size"]
            or download["hash"].hexdigest() != download["digest"]
        ):
            self._fail_download(FAILURE_MESSAGES["too_large"])
            return
        installer = download["part"].with_suffix("")
        try:
            download["part"].replace(installer)
        except OSError:
            self._fail_download(FAILURE_MESSAGES["write"])
            return
        self._download = None
        log_event(
            "application.update",
            "download_finished",
            operation=self.release["kind"],
            bytes=self.release["size"],
            duration_ms=round((time.monotonic() - download["started"]) * 1000),
        )
        if self.release["kind"] == "delta":
            self._prepare(installer)
            return
        # A full bar and the notice first; quitting at once hid both.
        size = self.release["size"]
        self._set("installing", t("message.0020"), received=size, total=size)
        QTimer.singleShot(INSTALL_NOTICE_MS, lambda: self.install(installer))

    def _download_stopped(self, reply):
        """Handle a cancelled or failed reply; True when the download ended."""
        if self._abort_reason == "cancel":
            self._discard_download()
            self._abort_reason = ""
            self._background = False
            self._set(
                "available",
                self._available_message(self._state["version"]),
            )
            return True
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if (
            self._abort_reason
            or reply.error() != QNetworkReply.NetworkError.NoError
            or status != 200
        ):
            self._fail_download(self._failure_message())
            return True
        return False

    def _failure_message(self):
        return FAILURE_MESSAGES.get(self._abort_reason, t("message.0042"))

    def _fail_download(self, message):
        self._discard_download()
        self._abort_reason = ""
        if self._background:
            self._background_stopped("download")
            return
        self._set("error", message, retry="download")

    def _background_stopped(self, reason):
        """An automatic update that cannot finish is offered like a found one."""
        self._background = False
        log_event("application.update", "auto_update_stopped", reason=reason)
        self._set(
            "available",
            self._available_message(self._state["version"]),
            can_install=True,
        )
        self.found.emit(self._state["version"])

    def _discard_download(self):
        download, self._download = self._download, None
        if not download:
            return
        try:
            if download["file"] is not None:
                download["file"].close()
            if download["part"] is not None:
                download["part"].unlink(missing_ok=True)
        except OSError:
            pass

    # ---- partial update --------------------------------------------------

    def _prepare(self, delta):
        """Build runtime\\<edition>.next from ``delta`` off the GUI thread."""
        root = installed_app_root()
        edition = installed_edition(root)
        if root is None or edition is None:
            _remove_file(delta)
            self._fall_back("layout")
            return
        current = root / "runtime" / edition
        staged = root / "runtime" / (edition + STAGED_SUFFIX)
        version = self._state["version"]
        size = self.release["size"]
        self._set("preparing", t("message.0022"), received=size, total=size)
        started = time.monotonic()

        def work():
            try:
                result = ("ok", stage_runtime(current, staged, delta, version))
            except StagingError as error:
                result = ("error", error.reason)
            except OSError:
                result = ("error", "write")
            self._staged.emit((*result, staged, delta, started))

        threading.Thread(target=work, name="update-staging", daemon=True).start()

    @Slot(object)
    def _staging_finished(self, payload):
        state, detail, staged, delta, started = payload
        _remove_file(delta)
        if state != "ok":
            shutil.rmtree(staged, ignore_errors=True)
            self._fall_back(detail)
            return
        log_event(
            "application.update",
            "staging_finished",
            duration_ms=round((time.monotonic() - started) * 1000),
            **{key: int(value) for key, value in detail.items()},
        )
        if self._background:
            # The launcher swaps it in when the app starts next time.
            self._background = False
            version = self._state["version"]
            log_event("application.update", "auto_update_staged")
            self._set(
                STAGED_STATE,
                t("update.staged", version=version),
                can_install=False,
            )
            self.staged_ready.emit(version)
            return
        size = self.release["size"]
        self._set("installing", t("message.0020"), received=size, total=size)
        QTimer.singleShot(INSTALL_NOTICE_MS, lambda: self.apply_staged(staged))

    def _fall_back(self, reason):
        """A partial update that cannot apply downloads the installer instead."""
        fallback = (self.release or {}).get("fallback")
        log_event(
            "application.update",
            "fallback",
            reason=reason,
            state="installer" if fallback else "none",
        )
        if fallback is None:
            background, self._background = self._background, False
            self._set(
                "error",
                t("message.0048"),
                retry="check",
            )
            if background:
                self.found.emit(self._state["version"])
            return
        self.release = fallback
        if self._background:
            # An installer quits the app, so it waits for the user.
            self._background_stopped(reason)
            return
        self._set("available", t("message.0043"), can_install=True)
        self.download()

    def apply_staged(self, staged):
        """Let the launcher swap the prepared runtime in, then quit."""
        root = installed_app_root()
        result = root is not None and QProcess.startDetached(
            str(root / LAUNCHER_NAME), [APPLY_FLAG], str(root)
        )
        # PySide6 returns (started, pid) for this overload.
        started = result[0] if isinstance(result, tuple) else bool(result)
        if not started:
            shutil.rmtree(staged, ignore_errors=True)
            self._set(
                "error",
                t("message.0049"),
                retry="check",
            )
            return
        log_event(
            "application.update",
            "install_started",
            operation="partial",
            version=self._state["version"],
        )
        QTimer.singleShot(0, QCoreApplication.quit)

    def apply_now(self):
        """Restart into the update an automatic one prepared."""
        if self.state != STAGED_STATE:
            return
        root = installed_app_root()
        pending = pending_staged_update(root) if root is not None else None
        if pending is None:
            self._set("error", t("message.0049"), retry="check")
            return
        self._set("installing", t("message.0020"))
        QTimer.singleShot(INSTALL_NOTICE_MS, lambda: self.apply_staged(pending[0]))

    def finish_earlier_update(self, root=None):
        """At start: report the launcher's swap and clear what it left behind."""
        root = Path(root) if root is not None else installed_app_root()
        if root is None:
            return
        runtime = root / "runtime"
        result = read_result(runtime)
        if result is not None:
            _remove_file(runtime / RESULT_FILE)
            log_event(
                "application.update",
                "partial_update_result",
                state=result.get("state", ""),
                reason=result.get("reason", ""),
            )
        failed = result is not None and result.get("state") == "failed"
        if failed:
            self._settle("idle", t("message.0057"))
        # Only a packaged runtime owns the installed-apps entry.
        if getattr(sys, "frozen", False) and sync_uninstall_version():
            log_event("application.update", "uninstall_version_updated")
        # A start the launcher could not swap at (a file still in use) keeps
        # an automatic update for the next one.
        pending = None if failed else pending_staged_update(root)
        if pending is not None:
            self._set(
                STAGED_STATE,
                t("update.staged", version=pending[1]),
                version=pending[1],
                page_url="",
                can_install=False,
            )
        # This app runs from runtime\<edition>; a staged copy was not swapped
        # in and an old one is no longer used.
        leftovers = [
            entry
            for entry in _directory_entries(runtime)
            if entry.is_dir()
            and not entry.is_symlink()
            and (pending is None or entry != pending[0])
            and any(
                entry.name == edition + STAGED_SUFFIX
                or entry.name.startswith(edition + OLD_SUFFIX)
                for edition in EDITIONS
            )
        ]
        if leftovers:
            threading.Thread(
                target=lambda: [
                    shutil.rmtree(entry, ignore_errors=True) for entry in leftovers
                ],
                name="update-cleanup",
                daemon=True,
            ).start()

    # ---- install -----------------------------------------------------------

    def install(self, installer):
        """Start the verified installer and quit so it can replace the app.

        /VERYSILENT shows no Setup window, as app updates usually do; Setup
        still reports a failure in a message box, and /RELAUNCH=1 starts the
        app again when it finishes.
        """
        arguments = ["/VERYSILENT", "/RELAUNCH=1", f"/LANG={installer_language()}"]
        result = QProcess.startDetached(
            str(installer), arguments, str(installer.parent)
        )
        started = result[0] if isinstance(result, tuple) else bool(result)
        if not started:
            self._set("error", t("message.0050"), retry="download")
            return
        log_event(
            "application.update", "install_started", version=self._state["version"]
        )
        # The same quit as the tray's, so the installer finds every process gone.
        QTimer.singleShot(0, QCoreApplication.quit)

    def remove_finished_downloads(self):
        """Delete installers and partial downloads an earlier update left.

        Every update downloads its installer again, so none is worth keeping:
        a finished one already ran, and one that never ran is checked anew.
        """
        try:
            entries = list(self.updates_dir.iterdir())
        except OSError:
            return
        for entry in entries:
            name = entry.name.removesuffix(".part")
            if (
                (INSTALLER_NAME.fullmatch(name) or DELTA_NAME.fullmatch(name))
                and entry.is_file()
                and not entry.is_symlink()
            ):
                try:
                    entry.unlink()
                except OSError:
                    pass

    # ---- quota rules sync --------------------------------------------------

    def _sync_quota_rules(self, assets):
        """Start fail-open background download of agent-quota-rules.json."""
        try:
            self._start_quota_rules_sync(assets)
        except Exception as error:
            self._log_rules_exception(error)

    def _start_quota_rules_sync(self, assets):
        if self._closed or not isinstance(assets, list):
            return
        by_name: dict[str, dict[str, Any]] = {}
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            if (
                name in (RULES_FILENAME, RULES_CHECKSUM_FILENAME)
                and name not in by_name
            ):
                by_name[name] = asset
        rules_asset = by_name.get(RULES_FILENAME)
        if rules_asset is None:
            return

        kind, port, host = self._kind, self._port, self._host
        rules_url, reason = self._validate_rules_asset(
            rules_asset, kind, port, host, MAX_RULES_BYTES
        )
        if rules_url is None:
            log_event(
                "update.rules",
                "rules_sync_skipped",
                operation="sync_quota_rules",
                result="skipped",
                reason=reason,
            )
            return

        checksum_url = None
        checksum_asset = by_name.get(RULES_CHECKSUM_FILENAME)
        if checksum_asset is not None:
            checksum_url, checksum_reason = self._validate_rules_asset(
                checksum_asset, kind, port, host, MAX_CHECKSUM_BYTES
            )
            if checksum_url is None:
                log_event(
                    "update.rules",
                    "rules_sync_skipped",
                    operation="sync_quota_rules",
                    result="skipped",
                    reason=f"checksum_{checksum_reason}",
                )
                return

        self._abort_rules_sync("superseded")
        request: dict[str, Any] = {
            "rules_url": rules_url,
            "checksum_url": checksum_url,
            "kind": kind,
            "port": port,
            "host": host,
            "digest": None,
            "buffer": bytearray(),
            "aborted": "",
            "started": time.monotonic(),
        }
        self._rules_request = request
        if checksum_url is not None:
            reply = self._rules_get(checksum_url, request)
            self._rules_reply = reply
            reply.readyRead.connect(self._read_rules_checksum_chunk)
            reply.finished.connect(self._finish_rules_checksum)
            self._rules_timer.start(CHECK_TIMEOUT_MS)
        else:
            self._start_rules_download(request)

    @staticmethod
    def _validate_rules_asset(asset, kind, port, host, max_bytes):
        url = str(asset.get("browser_download_url") or "")
        if not download_url_allowed(url, kind, port, host):
            return None, "disallowed_url"
        size = asset.get("size")
        if size is not None:
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                return None, "invalid_size"
            if size > max_bytes:
                return None, "too_large"
        return url, ""

    def _rules_get(self, url, request):
        net_request = QNetworkRequest(QUrl(url))
        net_request.setRawHeader(b"User-Agent", USER_AGENT)
        net_request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.UserVerifiedRedirectPolicy,
        )
        reply = self.manager.get(net_request)

        def redirected(target):
            if download_url_allowed(
                target, request["kind"], request["port"], request["host"]
            ):
                reply.redirectAllowed.emit()
            else:
                request["aborted"] = "redirect"
                reply.abort()

        reply.redirected.connect(redirected)
        return reply

    def _rules_timeout(self):
        if self._rules_reply is not None and self._rules_request is not None:
            self._rules_request["aborted"] = self._rules_request["aborted"] or "timeout"
            self._rules_reply.abort()

    def _abort_rules_sync(self, reason="closed"):
        self._rules_timer.stop()
        reply, self._rules_reply = self._rules_reply, None
        request, self._rules_request = self._rules_request, None
        if request is not None:
            request["aborted"] = reason
        if reply is not None:
            reply.abort()
            reply.deleteLater()

    def _start_rules_download(self, request):
        if self._closed:
            return
        request["buffer"] = bytearray()
        request["aborted"] = ""
        self._rules_request = request
        reply = self._rules_get(request["rules_url"], request)
        self._rules_reply = reply
        reply.readyRead.connect(self._read_rules_chunk)
        reply.finished.connect(self._finish_rules_download)
        self._rules_timer.start(CHECK_TIMEOUT_MS)

    def _read_rules_checksum_chunk(self):
        self._on_rules_ready_read(MAX_CHECKSUM_BYTES)

    def _read_rules_chunk(self):
        self._on_rules_ready_read(MAX_RULES_BYTES)

    def _on_rules_ready_read(self, max_bytes):
        reply = self._rules_reply
        request = self._rules_request
        if reply is None or request is None or request["aborted"]:
            return
        if self.sender() is not None and self.sender() is not reply:
            return
        remaining = (max_bytes + 1) - len(request["buffer"])
        if remaining <= 0:
            request["aborted"] = "too_large"
            reply.abort()
            return
        chunk = bytes(reply.read(remaining))
        if not chunk:
            return
        request["buffer"].extend(chunk)
        if len(request["buffer"]) > max_bytes:
            request["aborted"] = "too_large"
            reply.abort()

    def _take_finished_rules_reply(self, max_bytes):
        reply = self._rules_reply
        request = self._rules_request
        if reply is None or request is None:
            return None, None
        if self.sender() is not None and self.sender() is not reply:
            return None, None
        self._rules_timer.stop()
        self._rules_reply = None
        self._rules_request = None
        try:
            if self._closed or request["aborted"]:
                self._log_rules_failure(request, request["aborted"] or "closed")
                return None, None
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if reply.error() != QNetworkReply.NetworkError.NoError or status != 200:
                reason = (
                    "network_error"
                    if reply.error() != QNetworkReply.NetworkError.NoError
                    else "http_status"
                )
                self._log_rules_failure(
                    request,
                    reason,
                    error_code=self._rules_error_code(reply, status),
                )
                return None, None
            remaining = (max_bytes + 1) - len(request["buffer"])
            if remaining > 0:
                request["buffer"].extend(bytes(reply.read(remaining)))
            payload = bytes(request["buffer"])
            if not payload:
                self._log_rules_failure(request, "empty")
                return None, None
            if len(payload) > max_bytes:
                self._log_rules_failure(request, "too_large")
                return None, None
            return request, payload
        finally:
            reply.deleteLater()

    def _finish_rules_checksum(self):
        try:
            request, payload = self._take_finished_rules_reply(MAX_CHECKSUM_BYTES)
            if request is None or payload is None:
                return
            digest = _parse_checksum(payload, RULES_FILENAME)
            if digest is None:
                self._log_rules_failure(request, "invalid_checksum")
                return
            request["digest"] = digest
            self._start_rules_download(request)
        except Exception as error:
            self._log_rules_exception(error)

    def _finish_rules_download(self):
        try:
            request, raw_bytes = self._take_finished_rules_reply(MAX_RULES_BYTES)
            if request is None or raw_bytes is None:
                return
            expected_digest = request["digest"]
            if (
                expected_digest is not None
                and hashlib.sha256(raw_bytes).hexdigest() != expected_digest
            ):
                self._log_rules_failure(
                    request, "checksum_mismatch", byte_count=len(raw_bytes)
                )
                return
            saved = save_cached_rules(raw_bytes, cache_path=self._rules_cache_path)
            duration_ms = round((time.monotonic() - request["started"]) * 1000)
            if saved:
                log_event(
                    "update.rules",
                    "rules_sync_saved",
                    operation="sync_quota_rules",
                    result="saved",
                    state="verified" if expected_digest is not None else "unverified",
                    bytes=len(raw_bytes),
                    duration_ms=duration_ms,
                )
            else:
                log_event(
                    "update.rules",
                    "rules_sync_failed",
                    operation="sync_quota_rules",
                    result="rejected",
                    reason="invalid_rules",
                    bytes=len(raw_bytes),
                    duration_ms=duration_ms,
                )
        except Exception as error:
            self._log_rules_exception(error)

    @staticmethod
    def _rules_error_code(reply, status):
        if reply.error() != QNetworkReply.NetworkError.NoError:
            name = getattr(reply.error(), "name", "")
            return name if isinstance(name, str) and name else "network_error"
        if isinstance(status, int):
            return str(status)
        return "http_error"

    @staticmethod
    def _log_rules_failure(request, reason, *, error_code="", byte_count=None):
        fields: dict[str, Any] = {
            "operation": "sync_quota_rules",
            "result": "failed",
            "reason": reason,
            "duration_ms": round((time.monotonic() - request["started"]) * 1000),
        }
        if byte_count is not None:
            fields["bytes"] = byte_count
        if error_code:
            fields["error_code"] = error_code
        log_event("update.rules", "rules_sync_failed", **fields)

    @staticmethod
    def _log_rules_exception(error):
        log_event(
            "update.rules",
            "rules_sync_failed",
            operation="sync_quota_rules",
            result="failed",
            reason="exception",
            error_code=type(error).__name__,
        )


class UpdateCheckSchedule(QObject):
    """Look for a new release once a day while the setting is on.

    Only an installed app looks; source and ZIP runs never call out on their
    own. The check itself is the settings row's, so a manual check and an
    automatic one never run at the same time.
    """

    def __init__(self, service, preferences, clock=time.time, parent=None):
        super().__init__(parent or service)
        self.service = service
        self.preferences = preferences
        self._clock = clock
        self.enabled = False
        self._installed = False
        self._due = 0.0
        # When a found partial update may next be staged in the background.
        self._stage_due = 0.0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._tick)
        service.automatic_finished.connect(self._finished)

    def start(self):
        self._installed = installed_app_root() is not None
        last = self.preferences.load_update_last_check()
        self._due = last + AUTO_CHECK_STARTUP_COOLDOWN_SECONDS
        announced = _version(self.preferences.load_update_announced_version())
        current = _version(APPLICATION_VERSION)
        if announced is not None and current is not None and announced > current:
            # A version found before this start is offered again right away.
            self._due = 0.0
        self.service.set_auto_install(self.preferences.load_update_auto_install())
        self.set_enabled(self.preferences.load_update_auto_check())

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        if not self._installed:
            return
        self.service.set_auto_check(self.enabled)
        if self.enabled:
            self.timer.start(AUTO_CHECK_FIRST_DELAY_MS)
        else:
            self.timer.stop()

    def _tick(self):
        self.timer.start(AUTO_CHECK_TICK_MS)
        now = self._clock()
        limit = AUTO_CHECK_INTERVAL_SECONDS + AUTO_CHECK_RETRY_SECONDS
        # The clock went back; do not wait out a day that never comes.
        if self._due - now > limit:
            self._due = now
        if self._stage_due - now > limit:
            self._stage_due = now
        if not self.enabled or self.service.state in BUSY_STATES + (STAGED_STATE,):
            return
        if self.service.state == "available":
            # A version already found (even by a manual check) stages on the
            # next tick, not after the daily check; a failed try waits a day.
            if now >= self._stage_due and self.service.stage_available_automatically():
                self._stage_due = now + AUTO_CHECK_INTERVAL_SECONDS
                self._due = max(self._due, self._stage_due)
            return
        if now < self._due:
            return
        self._due = now + AUTO_CHECK_RETRY_SECONDS
        log_event("application.update", "auto_check_started")
        self.service.check(automatic=True)

    def _finished(self, answered):
        if answered:
            now = self._clock()
            self._due = now + AUTO_CHECK_INTERVAL_SECONDS
            self.preferences.save_update_last_check(now)
