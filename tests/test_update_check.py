"""User-requested update against the local test server: rules, check, download."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from scripts import serve_update_test
from watched_kettle.application import logging as app_logging, update_check
from watched_kettle.application.update_check import (
    UpdateService,
    download_url_allowed,
    installed_app_root,
    installer_asset_name,
    release_url_kind,
)
from watched_kettle.application.update_assets import installer_name
from watched_kettle.branding import (
    APPLICATION_VERSION,
    RELEASE_REPOSITORY,
    UPDATE_REPOSITORY,
)
from watched_kettle.integrations.agent_quota_rules import (
    MAX_RULES_BYTES,
    RULES_FILENAME,
    load_antigravity_rules,
)
from watched_kettle.ui.pet_tray import check_updates, update_action_text
from tests.update_bundle_support import KIND, build_release
from watched_kettle.localization import t

INSTALLER_NAME = "WatchedKettle-9.9.9-public-update-test-unsigned-setup.exe"


class AddressRuleTests(unittest.TestCase):
    def test_official_and_local_test_addresses(self):
        repo = "https://api.github.com/repos/leewb2280/watched-kettle/releases/latest"
        self.assertEqual(release_url_kind(repo, api=True), "official")
        self.assertEqual(
            release_url_kind("https://github.com/leewb2280/watched-kettle/releases"),
            "official",
        )
        self.assertEqual(
            release_url_kind("http://127.0.0.1:8765/api/releases/latest", api=True),
            "local-test",
        )
        self.assertEqual(
            release_url_kind("http://127.0.0.1:8765/releases"), "local-test"
        )
        # A test server on another PC of the same private network.
        for host in ("192.168.0.10", "10.1.2.3", "172.16.0.5", "172.31.255.1"):
            self.assertEqual(
                release_url_kind(f"http://{host}:8765/releases"), "local-test", host
            )

    def test_update_files_and_release_notes_come_from_two_repositories(self):
        # The addresses scripts/build_windows.ps1 writes into Public bundles.
        self.assertNotEqual(UPDATE_REPOSITORY, RELEASE_REPOSITORY)
        for repository in (UPDATE_REPOSITORY, RELEASE_REPOSITORY):
            self.assertEqual(
                release_url_kind(f"https://github.com/{repository}/releases"),
                "official",
            )
        self.assertEqual(
            release_url_kind(
                f"https://api.github.com/repos/{UPDATE_REPOSITORY}/releases/latest",
                api=True,
            ),
            "official",
        )

    def test_rejected_addresses(self):
        for url, api in (
            ("", False),
            ("https://github.com/org/repo/releases", True),
            ("https://api.github.com/repos/org/repo/releases/latest", False),
            ("http://github.com/org/repo/releases", False),
            ("https://github.com:8443/org/repo/releases", False),
            ("https://user@github.com/org/repo/releases", False),
            ("http://localhost:8765/releases", False),
            ("http://127.0.0.1/releases", False),
            ("http://127.0.0.1.example.com:8765/releases", False),
            ("http://192.168.0.10/releases", False),
            ("https://192.168.0.10:8765/releases", False),
            ("http://8.8.8.8:8765/releases", False),
            ("http://172.32.0.1:8765/releases", False),
            ("http://169.254.1.1:8765/releases", False),
            ("http://127.0.0.2:8765/releases", False),
            ("http://[::1]:8765/releases", False),
            ("http://kettle.local:8765/releases", False),
            ("https://127.0.0.1:8765/releases", False),
            ("file:///C:/releases", False),
        ):
            self.assertIsNone(release_url_kind(url, api=api), url)

    def test_download_hosts(self):
        for url in (
            "https://github.com/o/r/releases/download/v1.0.0/setup.exe",
            "https://objects.githubusercontent.com/a/b",
            "https://release-assets.githubusercontent.com/a/b",
        ):
            self.assertTrue(download_url_allowed(url, "official"), url)
        for url in (
            "http://github.com/o/r/releases/download/v1.0.0/setup.exe",
            "https://example.com/setup.exe",
            "https://githubusercontent.com.example.com/a",
            "http://127.0.0.1:8765/assets/setup.exe",
        ):
            self.assertFalse(download_url_allowed(url, "official"), url)
        self.assertTrue(
            download_url_allowed("http://127.0.0.1:8765/a", "local-test", 8765)
        )
        self.assertFalse(
            download_url_allowed("http://127.0.0.1:8766/a", "local-test", 8765)
        )
        self.assertFalse(
            download_url_allowed("https://github.com/a", "local-test", 8765)
        )
        # Only from the test server that was asked, on its port.
        lan = "192.168.0.10"
        self.assertTrue(
            download_url_allowed(f"http://{lan}:8765/a", "local-test", 8765, lan)
        )
        self.assertFalse(
            download_url_allowed("http://192.168.0.11:8765/a", "local-test", 8765, lan)
        )
        self.assertFalse(
            download_url_allowed("http://127.0.0.1:8765/a", "local-test", 8765, lan)
        )

    def test_installer_names_each_channel_may_run(self):
        self.assertTrue(
            installer_asset_name(
                "WatchedKettle-1.2.3-public-unsigned-setup.exe", "1.2.3", "official"
            )
        )
        self.assertTrue(
            installer_asset_name(
                "WatchedKettle-1.2.3-public-setup.exe", "1.2.3", "official"
            )
        )
        for name in (
            "WatchedKettle-1.2.3-private-pets-unsigned-setup.exe",
            "WatchedKettle-1.2.3-public-update-test-unsigned-setup.exe",
            "WatchedKettle-1.2.4-public-unsigned-setup.exe",
            "WatchedKettle-1.2.3-public-unsigned-setup.exe.sha256",
            "WatchedKettle-1.2.3-public-unsigned-setup.zip",
        ):
            self.assertFalse(installer_asset_name(name, "1.2.3", "official"), name)
        for name in (
            "WatchedKettle-1.2.3-public-update-test-unsigned-setup.exe",
            "WatchedKettle-1.2.3-private-pets-update-test-unsigned-setup.exe",
        ):
            self.assertTrue(installer_asset_name(name, "1.2.3", "local-test"), name)

    def test_only_an_installed_runtime_can_install(self):
        with TemporaryDirectory() as directory:
            app = Path(directory) / "WatchedKettle"
            runtime = app / "runtime" / "pet-only"
            runtime.mkdir(parents=True)
            executable = runtime / "WatchedKettle.exe"
            executable.write_bytes(b"")
            self.assertIsNone(installed_app_root(executable))
            (app / "runtime" / "edition").write_text("pet-only", encoding="utf-8")
            self.assertIsNone(installed_app_root(executable))
            (app / "unins000.exe").write_bytes(b"")
            self.assertEqual(installed_app_root(executable), app.resolve())
        # Source runs never install.
        self.assertIsNone(installed_app_root())


class UpdateSourcePathTests(unittest.TestCase):
    def test_source_runs_honor_the_override_and_frozen_builds_do_not(self):
        with patch.dict(os.environ, {"WATCHED_KETTLE_UPDATE_SOURCE": "C:/x/s.json"}):
            self.assertEqual(update_check.update_source_path(), Path("C:/x/s.json"))
            with (
                patch.object(update_check.sys, "frozen", True, create=True),
                patch.object(
                    update_check.sys, "executable", "C:/app/WatchedKettle.exe"
                ),
            ):
                self.assertEqual(
                    update_check.update_source_path(),
                    Path("C:/app/UPDATE_SOURCE.json"),
                )


class UpdateServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.updates = self.root / "updates"
        self.servers = []
        self.services = []
        self.installer = self.root / INSTALLER_NAME
        # Several network chunks, so progress and hashing run more than once.
        self.installer.write_bytes(os.urandom(300_000))

    def tearDown(self):
        for service in self.services:
            service.cancel()
        QTest.qWait(20)
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.temp.cleanup()

    def write_source(self, source):
        path = self.root / "UPDATE_SOURCE.json"
        path.write_text(json.dumps(source), encoding="utf-8")
        return path

    def serve(self, version="9.9.9", mode="ok"):
        server = serve_update_test.serve(0, self.installer, version, mode)
        self.servers.append(server)
        return self.write_source(
            serve_update_test.update_source(server.server_address[1])
        )

    def service(self, source):
        service = UpdateService(source, updates_dir=self.updates)
        self.services.append(service)
        return service

    def wait_while(self, service, *states, timeout_ms=10000):
        waited = 0
        while service.state in states and waited < timeout_ms:
            QTest.qWait(10)
            waited += 10
        self.assertNotIn(service.state, states)
        return service.snapshot()

    def check(self, source):
        service = self.service(source)
        service.check()
        return service, self.wait_while(service, "checking")

    def installed(self):
        return patch.object(update_check, "installed_app_root", return_value=self.root)

    def test_idle_schedule_hint_is_not_inferred_from_translated_messages(self):
        with patch.object(update_check, "t", return_value="Same translation"):
            service = self.service(self.root / "missing.json")
            service.set_auto_check(True)
            changes = []
            service.changed.connect(lambda: changes.append(service.snapshot()))
            service.check()
            self.assertEqual(service.state, "idle")
            changes.clear()
            service.set_auto_check(False)
            self.assertEqual(changes, [])

    def test_neutral_schedule_hint_updates_after_automatic_failure(self):
        service = self.service(self.root / "missing.json")
        service._automatic = True
        service._settle("error", "Failed")
        service.set_auto_check(True)
        self.assertEqual(service.snapshot()["message"], t("message.0024"))

    def test_requires_a_configured_and_consistent_source(self):
        _, update = self.check(self.root / "missing.json")
        self.assertEqual(update["state"], "idle")
        self.assertIn("아직", update["message"])
        for source in (
            {
                "api_url": "http://example.com/latest",
                "release_url": "https://github.com/org/repo/releases",
            },
            # Official API with a local page, or the reverse, never mixes.
            {
                "api_url": "https://api.github.com/repos/org/repo/releases/latest",
                "release_url": "http://127.0.0.1:8765/releases",
            },
            {
                "api_url": "http://127.0.0.1:8765/api/releases/latest",
                "release_url": "https://github.com/org/repo/releases",
            },
            # Two local test servers never mix either.
            {
                "api_url": "http://192.168.0.10:8765/api/releases/latest",
                "release_url": "http://192.168.0.11:8765/releases",
            },
            {
                "api_url": "http://192.168.0.10:8765/api/releases/latest",
                "release_url": "http://192.168.0.10:8766/releases",
            },
            # The release notes page follows the same rules.
            {
                "api_url": "https://api.github.com/repos/org/updates/releases/latest",
                "release_url": "",
                "notes_url": "https://github.com/org/repo/releases",
            },
            {
                "api_url": "https://api.github.com/repos/org/updates/releases/latest",
                "release_url": "https://github.com/org/updates/releases",
                "notes_url": "https://example.com/org/repo/releases",
            },
            {
                "api_url": "https://api.github.com/repos/org/updates/releases/latest",
                "release_url": "https://github.com/org/updates/releases",
                "notes_url": "http://127.0.0.1:8765/releases",
            },
            {
                "api_url": "http://127.0.0.1:8765/api/releases/latest",
                "release_url": "http://127.0.0.1:8765/releases",
                "notes_url": "http://127.0.0.1:8766/releases",
            },
        ):
            _, update = self.check(self.write_source(source))
            self.assertIn("올바르지", update["message"])

    def test_same_version_missing_release_and_broken_answer(self):
        _, update = self.check(self.serve(APPLICATION_VERSION))
        self.assertEqual(update["state"], "current")
        _, update = self.check(self.serve(mode="none"))
        self.assertEqual(
            (update["state"], update["message"]),
            ("idle", "아직 공개된 배포가 없습니다."),
        )
        _, update = self.check(self.serve(mode="invalid"))
        self.assertEqual((update["state"], update["retry"]), ("error", "check"))

    def test_an_automatic_check_stays_quiet_on_failure_and_reports_a_find(self):
        finished, found = [], []
        service = self.service(self.serve(mode="invalid"))
        service.automatic_finished.connect(finished.append)
        service.found.connect(found.append)
        service.set_auto_check(True)
        self.assertEqual(service.snapshot()["message"], t("message.0024"))
        service.check(automatic=True)
        update = self.wait_while(service, "checking")
        self.assertEqual(
            (update["state"], update["message"], update["retry"]),
            ("idle", t("message.0024"), ""),
        )
        # The same failure is shown when the user asked.
        service.check()
        self.assertEqual(self.wait_while(service, "checking")["state"], "error")
        service = self.service(self.serve())
        service.automatic_finished.connect(finished.append)
        service.found.connect(found.append)
        service.check(automatic=True)
        self.assertEqual(self.wait_while(service, "checking")["state"], "available")
        self.assertEqual((finished, found), ([False, True], ["9.9.9"]))

    def test_newer_release_offers_install_only_from_an_installed_runtime(self):
        source = self.serve()
        _, update = self.check(source)
        self.assertEqual(update["state"], "available")
        self.assertEqual(update["version"], "9.9.9")
        self.assertFalse(update["can_install"])
        self.assertIn("설치판에서만", update["message"])
        # Without notes_url (sources written before ADR 0008) the page is
        # the release that carries the update files.
        port = self.servers[-1].server_address[1]
        self.assertEqual(
            update["page_url"], f"http://127.0.0.1:{port}/releases/tag/v9.9.9"
        )
        with self.installed():
            _, update = self.check(source)
            self.assertTrue(update["can_install"])
            _, update = self.check(self.serve(mode="no-assets"))
            self.assertFalse(update["can_install"])
            self.assertIn("배포 페이지", update["message"])

    def test_the_page_link_opens_the_release_notes_of_another_repository(self):
        source = self.serve()
        row = json.loads(source.read_text(encoding="utf-8"))
        port = self.servers[-1].server_address[1]
        row["notes_url"] = f"http://127.0.0.1:{port}/notes/"
        with self.installed():
            service, update = self.check(self.write_source(row))
        self.assertEqual(update["state"], "available")
        # Without an index in the release, the full installer is offered.
        self.assertEqual(
            (service.release["kind"], service.release["name"]),
            ("installer", INSTALLER_NAME),
        )
        self.assertEqual(
            update["page_url"], f"http://127.0.0.1:{port}/notes/tag/v9.9.9"
        )

    def test_verified_download_starts_the_installer_and_quits(self):
        with (
            self.installed(),
            patch.object(update_check, "installer_language", return_value="en"),
            patch.object(
                update_check.QProcess, "startDetached", return_value=(True, 1)
            ) as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
            patch.object(update_check, "INSTALL_NOTICE_MS", 200),
        ):
            service, _ = self.check(self.serve())
            progress = []
            service.changed.connect(lambda: progress.append(service.snapshot()))
            service.download()
            update = self.wait_while(service, "downloading")
            # A full bar and the notice show before Setup starts and the app quits.
            self.assertEqual(update["state"], "installing", update["message"])
            self.assertEqual(update["message"], t("message.0020"))
            self.assertEqual((update["received"], update["total"]), (300_000, 300_000))
            start.assert_not_called()
            quit_app.assert_not_called()
            QTest.qWait(400)
            installer = self.updates / INSTALLER_NAME
            self.assertEqual(installer.read_bytes(), self.installer.read_bytes())
            self.assertEqual(list(self.updates.glob("*.part")), [])
            start.assert_called_once_with(
                str(installer),
                ["/VERYSILENT", "/RELAUNCH=1", "/LANG=en"],
                str(self.updates),
            )
            quit_app.assert_called_once()
            self.assertEqual(progress[0]["state"], "downloading")
            self.assertEqual(progress[0]["total"], 300_000)

    def assert_download_refused(self, service, message):
        with patch.object(update_check.QProcess, "startDetached") as start:
            service.download()
            update = self.wait_while(service, "downloading")
        self.assertEqual((update["state"], update["retry"]), ("error", "download"))
        self.assertIn(message, update["message"])
        start.assert_not_called()
        self.assertEqual(list(self.updates.glob("*")), [])
        # The same release can be tried again.
        self.assertTrue(service.snapshot()["can_install"])

    def test_mismatched_redirected_stalled_or_oversized_downloads_never_run(self):
        with self.installed():
            service, _ = self.check(self.serve(mode="bad-hash"))
            self.assert_download_refused(service, "배포와 달라")
            service, _ = self.check(self.serve(mode="redirect-elsewhere"))
            self.assert_download_refused(service, "허용하지 않은 주소")
            service, _ = self.check(self.serve())
            service.release = dict(service.release, size=1000)
            self.assert_download_refused(service, "배포와 달라")
            with patch.object(update_check, "STALL_TIMEOUT_MS", 300):
                service, _ = self.check(self.serve(mode="slow-download"))
                self.assert_download_refused(service, "오래 멈춰")

    def test_cancel_discards_the_partial_download(self):
        with self.installed():
            service, _ = self.check(self.serve(mode="slow-download"))
            service.download()
            waited = 0
            while service.snapshot()["received"] == 0 and waited < 5000:
                QTest.qWait(10)
                waited += 10
            self.assertGreater(service.snapshot()["received"], 0)
            service.cancel()
            update = self.wait_while(service, "downloading")
        self.assertEqual(update["state"], "available")
        self.assertEqual(list(self.updates.glob("*")), [])

    def test_download_needs_an_installable_release(self):
        service, _ = self.check(self.serve())
        service.download()
        self.assertEqual(service.state, "available")
        self.assertFalse(self.updates.exists())

    def test_leftover_installers_are_removed_and_other_files_stay(self):
        self.updates.mkdir()
        for name in (
            "WatchedKettle-0.0.1-public-unsigned-setup.exe",
            f"WatchedKettle-{APPLICATION_VERSION}-public-unsigned-setup.exe",
            "WatchedKettle-99.0.0-public-unsigned-setup.exe.part",
            "WatchedKettle-99.0.0-public-update-test-unsigned-setup.exe",
            "notes.txt",
        ):
            (self.updates / name).write_bytes(b"x")
        self.service(self.root / "missing.json").remove_finished_downloads()
        self.assertEqual(
            sorted(entry.name for entry in self.updates.iterdir()), ["notes.txt"]
        )


class PartialUpdateTests(unittest.TestCase):
    """Index, delta, staging and the launcher hand-off on the local channel."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.updates = self.root / "updates"
        base = build_release(self.root / "build", APPLICATION_VERSION)
        self.release = build_release(self.root / "build", "9.9.9", bases=base)
        # An installed app of the base version: launcher, edition, runtime.
        self.app_root = self.root / "app"
        runtime = self.app_root / "runtime"
        shutil.copytree(
            self.root / "build" / f"bundle-{APPLICATION_VERSION}-pet-assistant",
            runtime / "pet-assistant",
        )
        (runtime / "edition").write_text("pet-assistant", encoding="utf-8")
        self.servers, self.services = [], []
        patches = (
            patch.object(
                update_check, "installed_app_root", return_value=self.app_root
            ),
            patch.object(update_check, "installed_revision", return_value=1),
            patch.object(update_check, "installer_language", return_value="en"),
            patch.object(update_check, "INSTALL_NOTICE_MS", 50),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def tearDown(self):
        for service in self.services:
            service.cancel()
        QTest.qWait(20)
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def check(self, mode="ok", automatic=False, auto_install=False):
        server = serve_update_test.serve(0, mode=mode, release_dir=self.release)
        self.servers.append(server)
        source = self.root / "UPDATE_SOURCE.json"
        source.write_text(
            json.dumps(serve_update_test.update_source(server.server_address[1])),
            encoding="utf-8",
        )
        service = UpdateService(source, updates_dir=self.updates)
        service.set_auto_check(auto_install)
        service.set_auto_install(auto_install)
        self.services.append(service)
        self.found, self.staged = [], []
        service.found.connect(self.found.append)
        service.staged_ready.connect(self.staged.append)
        service.check(automatic=automatic)
        UpdateServiceTests.wait_while(self, service, "checking")
        return service

    def run_update(self, service):
        with (
            patch.object(
                update_check.QProcess, "startDetached", return_value=(True, 1)
            ) as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
        ):
            service.download()
            update = UpdateServiceTests.wait_while(
                self, service, "available", "downloading", "preparing", timeout_ms=20000
            )
            self.assertEqual(update["state"], "installing", update["message"])
            QTest.qWait(200)
        quit_app.assert_called_once()
        return start

    def test_a_delta_is_staged_and_the_launcher_swaps_it_in(self):
        service = self.check()
        update = service.snapshot()
        self.assertEqual(service.release["kind"], "delta")
        self.assertTrue(update["can_install"])
        self.assertRegex(update["message"], r"\(\d+KB\)\.$")
        self.assertEqual(
            [
                update_check._size_note(dict(size=size))
                for size in (17, 300_000, 6_050_509, 156_380_068)
            ],
            [" (1KB)", " (293KB)", " (5.8MB)", " (149MB)"],
        )
        start = self.run_update(service)
        start.assert_called_once_with(
            str(self.app_root / "WatchedKettle.exe"),
            ["--apply-staged-update"],
            str(self.app_root),
        )
        staged = self.app_root / "runtime" / "pet-assistant.next"
        self.assertEqual((staged / ".ready").read_text().strip(), "9.9.9")
        built = self.root / "build" / "bundle-9.9.9-pet-assistant"
        for path in built.rglob("*"):
            if path.is_file():
                relative = path.relative_to(built)
                self.assertEqual((staged / relative).read_bytes(), path.read_bytes())
        # The downloaded zip is gone once staged.
        self.assertEqual(list(self.updates.glob("*.zip")), [])

    def test_a_delta_that_cannot_apply_falls_back_to_the_edition_installer(self):
        service = self.check(mode="bad-delta")
        self.assertEqual(service.release["kind"], "delta")
        start = self.run_update(service)
        installer = self.updates / installer_name("9.9.9", KIND, "pet-assistant")
        start.assert_called_once_with(
            str(installer),
            ["/VERYSILENT", "/RELAUNCH=1", "/LANG=en"],
            str(self.updates),
        )
        self.assertFalse((self.app_root / "runtime" / "pet-assistant.next").exists())

    def test_an_automatic_update_stages_quietly_for_the_next_start(self):
        with (
            patch.object(update_check.QProcess, "startDetached") as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
        ):
            service = self.check(automatic=True, auto_install=True)
            update = UpdateServiceTests.wait_while(
                self, service, "downloading", "preparing", timeout_ms=20000
            )
            QTest.qWait(200)
        self.assertEqual(update["state"], "staged", update["message"])
        self.assertEqual(update["message"], t("update.staged", version="9.9.9"))
        start.assert_not_called()
        quit_app.assert_not_called()
        self.assertEqual((self.found, self.staged), ([], ["9.9.9"]))
        staged = self.app_root / "runtime" / "pet-assistant.next"
        self.assertEqual((staged / ".ready").read_text().strip(), "9.9.9")
        self.assertEqual(list(self.updates.glob("*.zip")), [])
        # Nothing to check until the next start; restarting now applies it.
        service.check()
        self.assertEqual(service.state, "staged")
        with (
            patch.object(
                update_check.QProcess, "startDetached", return_value=(True, 1)
            ) as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
        ):
            service.apply_now()
            self.assertEqual(service.state, "installing")
            QTest.qWait(200)
        start.assert_called_once_with(
            str(self.app_root / "WatchedKettle.exe"),
            ["--apply-staged-update"],
            str(self.app_root),
        )
        quit_app.assert_called_once()

    def test_an_automatic_update_needing_an_installer_is_only_announced(self):
        with (
            patch.object(update_check.QProcess, "startDetached") as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
        ):
            service = self.check(mode="bad-delta", automatic=True, auto_install=True)
            update = UpdateServiceTests.wait_while(
                self, service, "downloading", "preparing", timeout_ms=20000
            )
            QTest.qWait(100)
        self.assertEqual(update["state"], "available", update["message"])
        self.assertEqual(
            update["message"],
            t(
                "update.manual_install_needed",
                version="9.9.9",
                size=update_check._size_note(service.release),
            ),
        )
        self.assertTrue(update["can_install"])
        self.assertEqual(service.release["kind"], "installer")
        self.assertEqual((self.found, self.staged), (["9.9.9"], []))
        start.assert_not_called()
        quit_app.assert_not_called()
        self.assertFalse((self.app_root / "runtime" / "pet-assistant.next").exists())
        self.assertEqual(list(self.updates.glob("*.exe")), [])
        # The user's click downloads the installer as before.
        start = self.run_update(service)
        self.assertIn("-pet-assistant-update-", start.call_args.args[0])

    def test_only_an_automatic_check_with_the_setting_on_downloads(self):
        for automatic, auto_install in ((True, False), (False, True)):
            service = self.check(automatic=automatic, auto_install=auto_install)
            QTest.qWait(50)
            self.assertEqual(service.state, "available")
            self.assertEqual(self.found, ["9.9.9"] if automatic else [])
            self.assertEqual(self.staged, [])
        self.assertFalse((self.app_root / "runtime" / "pet-assistant.next").exists())

    def test_manual_check_delta_stages_automatically_when_triggered(self):
        with (
            patch.object(update_check.QProcess, "startDetached") as start,
            patch.object(update_check.QCoreApplication, "quit") as quit_app,
        ):
            service = self.check(automatic=False, auto_install=True)
            QTest.qWait(50)
            self.assertEqual(service.state, "available")
            self.assertEqual(service.release["kind"], "delta")
            self.assertTrue(service.stage_available_automatically())
            update = UpdateServiceTests.wait_while(
                self, service, "downloading", "preparing", timeout_ms=20000
            )
            QTest.qWait(100)
        self.assertEqual(update["state"], "staged", update["message"])
        self.assertEqual(self.staged, ["9.9.9"])
        start.assert_not_called()
        quit_app.assert_not_called()

    def test_manual_install_needed_message_follows_auto_install_toggle(self):
        with patch.object(update_check, "installed_revision", return_value=9):
            service = self.check(automatic=False, auto_install=True)
        update = service.snapshot()
        self.assertEqual(update["state"], "available")
        self.assertEqual(service.release["kind"], "installer")
        self.assertFalse(service.stage_available_automatically())
        self.assertEqual(
            update["message"],
            t(
                "update.manual_install_needed",
                version="9.9.9",
                size=update_check._size_note(service.release),
            ),
        )
        service.set_auto_install(False)
        self.assertEqual(
            service.snapshot()["message"],
            t(
                "message.0047",
                value0="9.9.9",
                value1=update_check._size_note(service.release),
            ),
        )
        service.set_auto_install(True)
        self.assertEqual(
            service.snapshot()["message"],
            t(
                "update.manual_install_needed",
                version="9.9.9",
                size=update_check._size_note(service.release),
            ),
        )
        # Without automatic checks nothing installs on its own either.
        service.set_auto_check(False)
        self.assertEqual(
            service.snapshot()["message"],
            t(
                "message.0047",
                value0="9.9.9",
                value1=update_check._size_note(service.release),
            ),
        )

    def test_start_keeps_an_update_staged_for_a_newer_version(self):
        runtime = self.app_root / "runtime"
        for name in ("pet-assistant.next", "pet-only.next"):
            (runtime / name).mkdir()
            (runtime / name / ".ready").write_text("9.9.9\n", encoding="ascii")

        def start():
            service = UpdateService(
                self.root / "missing.json", updates_dir=self.updates
            )
            self.services.append(service)
            QTest.qWait(50)
            return service

        def entries(expected):
            waited = 0
            while len(list(runtime.iterdir())) > expected and waited < 5000:
                QTest.qWait(20)
                waited += 20
            return sorted(entry.name for entry in runtime.iterdir())

        service = start()
        # Another edition's copy is never this install's.
        self.assertEqual(entries(3), ["edition", "pet-assistant", "pet-assistant.next"])
        update = service.snapshot()
        self.assertEqual((update["state"], update["version"]), ("staged", "9.9.9"))
        self.assertEqual(update["message"], t("update.staged", version="9.9.9"))
        # One for this version or an older one is a leftover.
        (runtime / "pet-assistant.next" / ".ready").write_text(
            APPLICATION_VERSION + "\n", encoding="ascii"
        )
        service = start()
        self.assertEqual(entries(2), ["edition", "pet-assistant"])
        self.assertEqual(service.state, "idle")
        service.apply_now()
        self.assertEqual(service.state, "idle")

    def add_full_installer(self):
        """The full installer and its checksum, as every Release carries."""
        installer = self.release / INSTALLER_NAME
        installer.write_bytes(b"full setup 9.9.9" * 1000)
        digest = hashlib.sha256(installer.read_bytes()).hexdigest().upper()
        (self.release / (INSTALLER_NAME + ".sha256")).write_text(
            f"{digest}  {INSTALLER_NAME}\n", encoding="ascii"
        )

    def test_deltas_without_edition_installers_fall_back_to_the_full_installer(self):
        # The release repository's 0.15.5 carries only the index, the deltas
        # from 0.15.4 and the full installer (ADR 0008).
        self.add_full_installer()
        for edition in ("pet-only", "pet-assistant"):
            (self.release / installer_name("9.9.9", KIND, edition)).unlink()
        service = self.check()
        self.assertEqual(service.release["kind"], "delta")
        self.assertEqual(service.release["fallback"]["name"], INSTALLER_NAME)
        start = self.run_update(self.check(mode="bad-delta"))
        self.assertEqual(start.call_args.args[0], str(self.updates / INSTALLER_NAME))

    def test_a_changed_installed_runtime_also_falls_back(self):
        library = (
            self.app_root / "runtime" / "pet-assistant" / "_internal" / "shared.dll"
        )
        library.write_bytes(b"x" * library.stat().st_size)
        start = self.run_update(self.check())
        self.assertIn("-pet-assistant-update-", start.call_args.args[0])

    def test_another_installer_revision_downloads_the_edition_installer(self):
        with patch.object(update_check, "installed_revision", return_value=2):
            service = self.check()
        self.assertEqual(service.release["kind"], "installer")
        self.assertEqual(
            service.release["name"], installer_name("9.9.9", KIND, "pet-assistant")
        )

    def test_a_version_too_old_for_a_delta_downloads_the_edition_installer(self):
        # Releases carry deltas from their last few versions only.
        with patch.object(update_check, "APPLICATION_VERSION", "0.0.1"):
            service = self.check()
            self.assertEqual(service.release["kind"], "installer")
            self.assertEqual(
                service.release["name"], installer_name("9.9.9", KIND, "pet-assistant")
            )
            start = self.run_update(service)
        self.assertIn("-pet-assistant-update-", start.call_args.args[0])

    def test_start_clears_what_an_earlier_update_left_and_reports_a_failure(self):
        runtime = self.app_root / "runtime"
        for name in ("pet-assistant.next", "pet-assistant.old", "pet-only.old-1"):
            (runtime / name).mkdir()
            (runtime / name / "file").write_bytes(b"x")
        (runtime / "update-result.txt").write_text(
            "state=failed\nversion=9.9.9\nreason=in_use\n", encoding="utf-8"
        )
        service = UpdateService(self.root / "missing.json", updates_dir=self.updates)
        self.services.append(service)
        QTest.qWait(50)
        waited = 0
        while len(list(runtime.iterdir())) > 2 and waited < 5000:
            QTest.qWait(20)
            waited += 20
        self.assertEqual(
            sorted(entry.name for entry in runtime.iterdir()),
            ["edition", "pet-assistant"],
        )
        self.assertIn("적용하지 못했습니다", service.snapshot()["message"])

    def test_update_timings_keep_their_sizes_and_counts_in_the_log(self):
        from watched_kettle.application.logging import _safe_event_fields

        fields = dict(bytes=6_050_509, linked=268, copied=0, extracted=4)
        self.assertEqual(
            _safe_event_fields(dict(fields, duration_ms=1)), dict(fields, duration_ms=1)
        )


class ServeUpdateTestTests(unittest.TestCase):
    def test_installer_version_comes_from_the_file_name(self):
        self.assertEqual(
            serve_update_test.installer_version(
                "dist/WatchedKettle-0.15.2-public-update-test-unsigned-setup.exe"
            ),
            "0.15.2",
        )
        self.assertEqual(
            serve_update_test.installer_version("setup.exe"), APPLICATION_VERSION
        )

    def test_release_lists_assets_that_redirect_to_downloads(self):
        with TemporaryDirectory() as directory:
            installer = (
                Path(directory) / "WatchedKettle-9.9.9-public-unsigned-setup.exe"
            )
            installer.write_bytes(b"setup")
            server = serve_update_test.serve(0, installer)
            try:
                base = server.base_url
                row = json.loads(
                    urlopen(base + "/api/releases/latest", timeout=5).read()
                )
                assets = {asset["name"]: asset for asset in row["assets"]}
                self.assertEqual(assets[installer.name]["size"], 5)
                checksum = urlopen(
                    assets[installer.name + ".sha256"]["browser_download_url"],
                    timeout=5,
                ).read()
                digest = hashlib.sha256(b"setup").hexdigest().upper()
                self.assertEqual(checksum, f"{digest}  {installer.name}\n".encode())
                download = urlopen(
                    assets[installer.name]["browser_download_url"], timeout=5
                )
                self.assertEqual(download.url, f"{base}/assets/{installer.name}")
                self.assertEqual(download.read(), b"setup")
                page = urlopen(base + "/releases/tag/v9.9.9", timeout=5).read()
                self.assertIn(f"/download/{installer.name}".encode(), page)
                for path in ("/download/other.exe", "/assets/../pyproject.toml"):
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(base + path, timeout=5)
                    self.assertEqual(caught.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()

    def test_announced_version_renames_the_assets(self):
        # Lets an installed build "upgrade" to --version 9.9.9 with its own
        # installer; the app only accepts assets named for the new version.
        with TemporaryDirectory() as directory:
            installer = (
                Path(directory)
                / f"WatchedKettle-{APPLICATION_VERSION}-public-update-test-unsigned-setup.exe"
            )
            installer.write_bytes(b"setup")
            server = serve_update_test.serve(0, installer, "9.9.9")
            try:
                names = [asset["name"] for asset in server.assets()]
                renamed = "WatchedKettle-9.9.9-public-update-test-unsigned-setup.exe"
                self.assertEqual(names, [renamed, renamed + ".sha256"])
                self.assertTrue(installer_asset_name(renamed, "9.9.9", "local-test"))
                self.assertTrue(server.checksum.decode().strip().endswith(renamed))
            finally:
                server.shutdown()
                server.server_close()


class FakeUpdatePreferences:
    def __init__(
        self, auto_check=True, last_check=0.0, announced="", auto_install=True
    ):
        self.auto_check = auto_check
        self.last_check = last_check
        self.announced = announced
        self.auto_install = auto_install

    def load_update_auto_install(self):
        return self.auto_install

    def load_update_announced_version(self):
        return self.announced

    def load_update_auto_check(self):
        return self.auto_check

    def load_update_last_check(self):
        return self.last_check

    def save_update_last_check(self, timestamp):
        self.last_check = timestamp


class UpdateCheckScheduleTests(unittest.TestCase):
    """Once a day by the wall clock; the checks themselves are stubbed."""

    DAY = update_check.AUTO_CHECK_INTERVAL_SECONDS
    COOLDOWN = update_check.AUTO_CHECK_STARTUP_COOLDOWN_SECONDS
    RETRY = update_check.AUTO_CHECK_RETRY_SECONDS

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = 1_000_000_000.0
        self.service = UpdateService(Path("missing.json"))
        self.checks = []
        self.service.check = lambda automatic=False: self.checks.append(automatic)
        self.addCleanup(self.service.deleteLater)

    def schedule(self, installed=True, **preferences):
        self.preferences = FakeUpdatePreferences(**preferences)
        schedule = update_check.UpdateCheckSchedule(
            self.service, self.preferences, clock=lambda: self.now
        )
        root = Path("app") if installed else None
        with patch.object(update_check, "installed_app_root", return_value=root):
            schedule.start()
        return schedule

    def test_checks_after_start_then_once_a_day(self):
        schedule = self.schedule()
        self.assertTrue(schedule.timer.isActive())
        self.assertEqual(
            schedule.timer.interval(), update_check.AUTO_CHECK_FIRST_DELAY_MS
        )
        self.assertTrue(self.service.auto_install)
        self.assertEqual(
            self.service.snapshot()["message"], t("update.auto_install_idle")
        )
        self.service.set_auto_install(False)
        self.assertEqual(self.service.snapshot()["message"], t("message.0024"))
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.assertEqual(schedule.timer.interval(), update_check.AUTO_CHECK_TICK_MS)
        self.service.automatic_finished.emit(True)
        self.assertEqual(self.preferences.last_check, self.now)
        self.now += self.DAY - 60
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.now += 60
        schedule._tick()
        self.assertEqual(self.checks, [True, True])

    def test_a_recent_check_waits_out_its_startup_cooldown_across_restarts(self):
        schedule = self.schedule(last_check=self.now - (self.COOLDOWN - 60))
        schedule._tick()
        self.assertEqual(self.checks, [])
        self.now += 60
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.service.automatic_finished.emit(True)
        # Once checked in this session, running checks keep the daily interval.
        self.now += self.DAY - 60
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.now += 60
        schedule._tick()
        self.assertEqual(self.checks, [True, True])

    def test_available_delta_stages_on_schedule_tick_without_rechecking(self):
        schedule = self.schedule()
        self.service._state.update(state="available", can_install=True)
        staged = []
        self.service.stage_available_automatically = lambda: staged.append(True) or True
        schedule._tick()
        self.assertEqual(staged, [True])
        self.assertEqual(self.checks, [])
        # A following tick within the daily interval does not re-trigger.
        self.now += self.COOLDOWN
        schedule._tick()
        self.assertEqual(staged, [True])
        self.assertEqual(self.checks, [])

    def test_found_delta_stages_on_next_tick_even_after_todays_check(self):
        schedule = self.schedule()
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.service.automatic_finished.emit(True)
        # A manual check later finds a version; staging need not wait a day.
        self.service._state.update(state="available", can_install=True)
        tries = []
        self.service.stage_available_automatically = lambda: tries.append(True) or False
        self.now += 3600
        schedule._tick()
        self.assertEqual(tries, [True])
        self.assertEqual(self.checks, [True])

    def test_failed_background_staging_retries_after_a_day(self):
        schedule = self.schedule()
        self.service._state.update(state="available", can_install=True)
        tries = []
        self.service.stage_available_automatically = lambda: tries.append(True) or True
        schedule._tick()
        # The download stopped and the row offers the version again.
        self.now += 3600
        schedule._tick()
        self.assertEqual(tries, [True])
        self.now += self.DAY - 3600
        schedule._tick()
        self.assertEqual(tries, [True, True])
        self.assertEqual(self.checks, [])

    def test_a_version_found_before_a_restart_is_checked_again_at_start(self):
        schedule = self.schedule(last_check=self.now - 60, announced="9.9.9")
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.checks.clear()
        schedule = self.schedule(
            last_check=self.now - 60, announced=APPLICATION_VERSION
        )
        schedule._tick()
        self.assertEqual(self.checks, [])

    def test_a_failed_check_tries_again_sooner_without_saving(self):
        schedule = self.schedule()
        schedule._tick()
        self.service.automatic_finished.emit(False)
        self.assertEqual(self.preferences.last_check, 0.0)
        self.now += self.RETRY - 1
        schedule._tick()
        self.assertEqual(self.checks, [True])
        self.now += 1
        schedule._tick()
        self.assertEqual(self.checks, [True, True])

    def test_the_tray_names_a_found_version(self):
        self.assertEqual(update_action_text(None), "업데이트 확인")
        self.assertEqual(update_action_text(self.service), "업데이트 확인")
        self.service._state.update(state="available", version="9.9.9")
        self.assertEqual(update_action_text(self.service), "새 버전 받기 (v9.9.9)")

    def test_the_tray_entry_opens_the_page_and_checks_once(self):
        opened = []
        for state, retry, checks in (
            ("idle", "", [False]),
            ("current", "", [False]),
            ("error", "check", [False]),
            ("error", "download", []),
            ("checking", "", []),
            ("available", "", []),
            ("downloading", "", []),
        ):
            with self.subTest(state=state, retry=retry):
                self.checks.clear()
                self.service._state.update(state=state, retry=retry)
                check_updates(self.service, lambda: opened.append(state))
                self.assertEqual(opened[-1], state)
                self.assertEqual(self.checks, checks)
        check_updates(None, lambda: opened.append("none"))
        self.assertEqual(opened[-1], "none")

    def test_a_clock_set_back_does_not_stop_the_checks(self):
        schedule = self.schedule(last_check=self.now + 30 * self.DAY)
        schedule._tick()
        self.assertEqual(self.checks, [True])

    def test_off_busy_found_or_source_run_never_checks(self):
        schedule = self.schedule(auto_check=False)
        self.assertFalse(schedule.timer.isActive())
        self.assertEqual(self.service.snapshot()["message"], t("message.0023"))
        schedule._tick()
        schedule.set_enabled(True)
        self.service._state["state"] = "available"
        schedule._tick()
        self.service._state["state"] = "downloading"
        schedule._tick()
        self.service._state["state"] = "staged"
        schedule._tick()
        self.assertEqual(self.checks, [])
        schedule.set_enabled(False)
        self.assertFalse(schedule.timer.isActive())
        self.service._state["state"] = "idle"
        source_run = self.schedule(installed=False)
        self.assertFalse(source_run.timer.isActive())
        source_run.set_enabled(True)
        self.assertFalse(source_run.timer.isActive())


class _QuotaRulesReleaseHandler(BaseHTTPRequestHandler):
    server: "_QuotaRulesReleaseServer"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == serve_update_test.API_PATH:
            row = {
                "tag_name": f"v{self.server.version}",
                "html_url": f"{self.server.base_url}/releases/tag/v{self.server.version}",
                "assets": self.server.assets_payload(),
            }
            body = json.dumps(row).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/download/"):
            name = path[len("/download/") :]
            if name in self.server.files or name in self.server.redirects:
                target = self.server.redirects.get(
                    name, f"{self.server.base_url}/assets/{name}"
                )
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()
                return

        if path.startswith("/assets/"):
            name = path[len("/assets/") :]
            if name in self.server.drop_connection:
                self.connection.close()
                return
            stall = self.server.stall_events.get(name)
            if stall is not None:
                stall.wait(timeout=5.0)
            status = self.server.statuses.get(name, 200)
            if status != 200:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if name in self.server.files:
                body = self.server.files[name]
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass
                return

        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


class _QuotaRulesReleaseServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, version=APPLICATION_VERSION):
        self.version = version
        self.files: dict[str, bytes] = {}
        self.custom_assets: list[dict[str, object]] | None = None
        self.redirects: dict[str, str] = {}
        self.statuses: dict[str, int] = {}
        self.drop_connection: set[str] = set()
        self.stall_events: dict[str, threading.Event] = {}
        self.omit_sizes: set[str] = set()
        super().__init__(("127.0.0.1", 0), _QuotaRulesReleaseHandler)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def handle_error(self, request, client_address):
        return

    def assets_payload(self):
        if self.custom_assets is not None:
            return self.custom_assets
        assets = []
        for name, data in self.files.items():
            entry: dict[str, object] = {
                "name": name,
                "browser_download_url": f"{self.base_url}/download/{name}",
            }
            if name not in self.omit_sizes:
                entry["size"] = len(data)
            assets.append(entry)
        return assets


class QuotaRulesSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache_path = self.root / "runtime" / RULES_FILENAME
        self.servers: list[_QuotaRulesReleaseServer] = []
        self.services: list[UpdateService] = []

    def tearDown(self):
        for service in self.services:
            service.close()
        QTest.qWait(20)
        for server in self.servers:
            for event in server.stall_events.values():
                event.set()
            server.shutdown()
            server.server_close()

    @staticmethod
    def _valid_rules_bytes(
        revision=2, group="neon", label="Gemini 4 Neon", short="Neon"
    ):
        payload = {
            "schemaVersion": 1,
            "revision": revision,
            "antigravity": {
                "groupOrder": ["gemini", group, "claude_gpt"],
                "groupLabels": {group: label},
                "widgetShortLabels": {group: short},
            },
        }
        return json.dumps(payload).encode("utf-8")

    @staticmethod
    def _checksum_bytes(raw_bytes, name=RULES_FILENAME):
        digest = hashlib.sha256(raw_bytes).hexdigest()
        return f"{digest}  {name}\n".encode("ascii")

    def _start_server(self, version=APPLICATION_VERSION):
        server = _QuotaRulesReleaseServer(version=version)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        return server

    def _make_service(self, server):
        source = self.root / f"UPDATE_SOURCE_{len(self.services)}.json"
        source.write_text(
            json.dumps(serve_update_test.update_source(server.server_address[1])),
            encoding="utf-8",
        )
        service = UpdateService(
            source,
            updates_dir=self.root / "updates",
            rules_cache_path=self.cache_path,
        )
        self.services.append(service)
        return service

    def _wait_for_check_and_rules(self, service, timeout_ms=5000):
        waited = 0
        while (
            service.state == "checking" or service._rules_reply is not None
        ) and waited < timeout_ms:
            QTest.qWait(10)
            waited += 10
        self.assertNotEqual(service.state, "checking")
        self.assertIsNone(service._rules_reply)

    def _seed_valid_cache(self):
        existing = self._valid_rules_bytes(
            revision=1, group="existing", label="Existing Group", short="Existing"
        )
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_bytes(existing)
        return existing

    def test_syncs_and_verifies_rules_when_app_version_is_current(self):
        raw_rules = self._valid_rules_bytes()
        server = self._start_server(version=APPLICATION_VERSION)
        server.files[RULES_FILENAME] = raw_rules
        server.files[RULES_FILENAME + ".sha256"] = self._checksum_bytes(raw_rules)

        service = self._make_service(server)
        service.check()
        self._wait_for_check_and_rules(service)

        self.assertEqual(service.state, "current")
        self.assertEqual(service.snapshot()["retry"], "")
        self.assertEqual(self.cache_path.read_bytes(), raw_rules)
        loaded = load_antigravity_rules(self.cache_path)
        self.assertEqual(loaded["groupLabels"]["neon"], "Gemini 4 Neon")
        self.assertEqual(
            [p.name for p in self.cache_path.parent.iterdir()], [RULES_FILENAME]
        )

    def test_syncs_rules_when_newer_version_available_without_checksum_asset(self):
        raw_rules = self._valid_rules_bytes(
            revision=3, group="argon_next", label="Argon Next", short="ArgonNext"
        )
        server = self._start_server(version="9.9.9")
        server.files[RULES_FILENAME] = raw_rules

        service = self._make_service(server)
        service.check()
        self._wait_for_check_and_rules(service)

        self.assertEqual(service.state, "available")
        self.assertEqual(service.snapshot()["version"], "9.9.9")
        loaded = load_antigravity_rules(self.cache_path)
        self.assertEqual(loaded["widgetShortLabels"]["argon_next"], "ArgonNext")

    def test_disallowed_host_and_redirect_fail_open_without_touching_cache_or_state(
        self,
    ):
        existing = self._seed_valid_cache()
        new_rules = self._valid_rules_bytes()

        # 1. Direct disallowed URL on rules asset.
        server1 = self._start_server()
        server1.custom_assets = [
            {
                "name": RULES_FILENAME,
                "size": len(new_rules),
                "browser_download_url": "https://evil.example.com/agent-quota-rules.json",
            }
        ]
        service1 = self._make_service(server1)
        service1.check()
        self._wait_for_check_and_rules(service1)
        self.assertEqual(service1.state, "current")
        self.assertEqual(self.cache_path.read_bytes(), existing)

        # 2. Redirect to disallowed host.
        server2 = self._start_server()
        server2.files[RULES_FILENAME] = new_rules
        server2.redirects[RULES_FILENAME] = (
            "https://evil.example.com/agent-quota-rules.json"
        )
        service2 = self._make_service(server2)
        service2.check()
        self._wait_for_check_and_rules(service2)
        self.assertEqual(service2.state, "current")
        self.assertEqual(self.cache_path.read_bytes(), existing)

        # 3. Allowed rules URL, but .sha256 asset points to disallowed host.
        server3 = self._start_server()
        server3.custom_assets = [
            {
                "name": RULES_FILENAME,
                "size": len(new_rules),
                "browser_download_url": f"{server3.base_url}/download/{RULES_FILENAME}",
            },
            {
                "name": RULES_FILENAME + ".sha256",
                "size": 90,
                "browser_download_url": "https://evil.example.com/agent-quota-rules.json.sha256",
            },
        ]
        server3.files[RULES_FILENAME] = new_rules
        service3 = self._make_service(server3)
        service3.check()
        self._wait_for_check_and_rules(service3)
        self.assertEqual(service3.state, "current")
        self.assertEqual(self.cache_path.read_bytes(), existing)

    def test_bad_sha256_and_checksum_errors_fail_open_without_corrupting_cache(self):
        existing = self._seed_valid_cache()
        new_rules = self._valid_rules_bytes()
        bad_checksums = (
            f"{'0' * 64}  {RULES_FILENAME}\n".encode("ascii"),
            b"not-a-valid-checksum\n",
            self._checksum_bytes(new_rules, name="other-file.json"),
        )
        for checksum_bytes in bad_checksums:
            with self.subTest(checksum=checksum_bytes):
                server = self._start_server()
                server.files[RULES_FILENAME] = new_rules
                server.files[RULES_FILENAME + ".sha256"] = checksum_bytes
                service = self._make_service(server)
                service.check()
                self._wait_for_check_and_rules(service)
                self.assertEqual(service.state, "current")
                self.assertEqual(self.cache_path.read_bytes(), existing)

        # Missing/404 checksum file when listed in assets must also fail-open.
        server_404 = self._start_server()
        server_404.files[RULES_FILENAME] = new_rules
        server_404.files[RULES_FILENAME + ".sha256"] = self._checksum_bytes(new_rules)
        server_404.statuses[RULES_FILENAME + ".sha256"] = 404
        service_404 = self._make_service(server_404)
        service_404.check()
        self._wait_for_check_and_rules(service_404)
        self.assertEqual(service_404.state, "current")
        self.assertEqual(self.cache_path.read_bytes(), existing)

    def test_corrupt_json_invalid_schema_and_oversized_rules_fail_open(self):
        existing = self._seed_valid_cache()
        bad_schema = json.dumps({"schemaVersion": 99, "antigravity": {}})
        invalid_payloads = (
            (b"{not valid json", False),
            (bad_schema.encode("utf-8"), False),
            (b"x" * (MAX_RULES_BYTES + 1024), True),
        )
        for payload, omit_size in invalid_payloads:
            with self.subTest(size=len(payload), omit_size=omit_size):
                server = self._start_server()
                server.files[RULES_FILENAME] = payload
                server.files[RULES_FILENAME + ".sha256"] = self._checksum_bytes(payload)
                if omit_size:
                    server.omit_sizes.add(RULES_FILENAME)
                service = self._make_service(server)
                service.check()
                self._wait_for_check_and_rules(service)
                self.assertEqual(service.state, "current")
                self.assertEqual(self.cache_path.read_bytes(), existing)

        # Metadata size > MAX_RULES_BYTES is rejected before download.
        server_meta = self._start_server()
        server_meta.custom_assets = [
            {
                "name": RULES_FILENAME,
                "size": MAX_RULES_BYTES + 1,
                "browser_download_url": f"{server_meta.base_url}/download/{RULES_FILENAME}",
            }
        ]
        service_meta = self._make_service(server_meta)
        service_meta.check()
        self._wait_for_check_and_rules(service_meta)
        self.assertEqual(service_meta.state, "current")
        self.assertEqual(self.cache_path.read_bytes(), existing)

    def test_network_failure_fails_open_without_changing_state_or_cache(self):
        existing = self._seed_valid_cache()
        new_rules = self._valid_rules_bytes()

        # HTTP 500 error on rules download.
        server_500 = self._start_server()
        server_500.files[RULES_FILENAME] = new_rules
        server_500.statuses[RULES_FILENAME] = 500
        service_500 = self._make_service(server_500)
        service_500.check()
        self._wait_for_check_and_rules(service_500)
        self.assertEqual(service_500.state, "current")
        self.assertEqual(service_500.snapshot()["retry"], "")
        self.assertEqual(self.cache_path.read_bytes(), existing)

        # Abrupt connection drop on rules download.
        server_drop = self._start_server()
        server_drop.files[RULES_FILENAME] = new_rules
        server_drop.drop_connection.add(RULES_FILENAME)
        service_drop = self._make_service(server_drop)
        service_drop.check()
        self._wait_for_check_and_rules(service_drop)
        self.assertEqual(service_drop.state, "current")
        self.assertEqual(service_drop.snapshot()["retry"], "")
        self.assertEqual(self.cache_path.read_bytes(), existing)

    def test_close_aborts_inflight_rules_reply_cleanly(self):
        server = self._start_server()
        stall = threading.Event()
        server.stall_events[RULES_FILENAME] = stall
        server.files[RULES_FILENAME] = self._valid_rules_bytes()

        service = self._make_service(server)
        service.check()
        waited = 0
        while (
            service.state == "checking" or service._rules_reply is None
        ) and waited < 5000:
            QTest.qWait(10)
            waited += 10
        self.assertEqual(service.state, "current")
        self.assertIsNotNone(service._rules_reply)

        service.close()
        service.close()
        self.assertIsNone(service._rules_reply)
        self.assertFalse(service._rules_timer.isActive())
        self.assertEqual(service.state, "current")
        self.assertFalse(self.cache_path.exists())
        stall.set()

    def test_rules_sync_logs_only_allowed_structured_fields(self):
        recorded: list[tuple[tuple[object, ...], dict[str, object]]] = []
        original_log = update_check.log_event

        def capture(*args, **kwargs):
            recorded.append((args, kwargs))
            return original_log(*args, **kwargs)

        raw_rules = self._valid_rules_bytes()
        server = self._start_server()
        server.files[RULES_FILENAME] = raw_rules
        server.files[RULES_FILENAME + ".sha256"] = self._checksum_bytes(raw_rules)

        with patch.object(update_check, "log_event", side_effect=capture):
            service = self._make_service(server)
            service.check()
            self._wait_for_check_and_rules(service)

            bad_server = self._start_server()
            bad_server.files[RULES_FILENAME] = b"{corrupt"
            bad_server.files[RULES_FILENAME + ".sha256"] = self._checksum_bytes(
                b"{corrupt"
            )
            bad_service = self._make_service(bad_server)
            bad_service.check()
            self._wait_for_check_and_rules(bad_service)

        rules_logs = [item for item in recorded if item[0][:1] == ("update.rules",)]
        self.assertGreaterEqual(len(rules_logs), 2)
        for _args, fields in rules_logs:
            self.assertTrue(set(fields).issubset(app_logging._EVENT_FIELDS), fields)
            self.assertEqual(app_logging._safe_event_fields(fields), fields)


if __name__ == "__main__":
    unittest.main()
