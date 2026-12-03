"""The GUI target is registered identity, never a title or CLI process name."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from watched_kettle.integrations.claude_desktop_launcher import (
    CLAUDE_PACKAGE_FAMILY,
    installed_claude_desktop,
    open_claude_desktop,
)
from watched_kettle.integrations.codex_launcher import (
    WindowsCodexLauncher,
    open_codex,
)
from watched_kettle.integrations.windows_apps import (
    AppInstallation,
    manifest_installations,
)


class CodexLauncherTests(unittest.TestCase):
    def setUp(self):
        self.gui = Path("C:/Apps/Codex/ChatGPT.exe")
        self.installation = AppInstallation(self.gui, "CodexFamily!App")
        self.backend = Mock()
        self.backend.installations.return_value = (self.installation,)
        self.backend.windows.return_value = (
            (1, Path("C:/Apps/ChatGPT/ChatGPT.exe")),
            (2, Path("C:/Tools/codex.exe")),
            (3, self.gui),
            (4, self.gui),
        )
        self.backend.activate.return_value = True
        self.backend.start.return_value = True

    def test_skips_cli_and_other_chatgpt_then_activates_first_gui_in_z_order(self):
        result = open_codex(self.backend)
        self.assertTrue(result.opened)
        self.assertEqual(result.operation, "activated")
        self.backend.activate.assert_called_once_with(3)
        self.backend.start.assert_not_called()

    def test_denied_activation_never_starts_or_retries_other_windows(self):
        self.backend.activate.return_value = False
        self.assertFalse(open_codex(self.backend).opened)
        self.backend.activate.assert_called_once_with(3)
        self.backend.start.assert_not_called()

    def test_absent_window_starts_registered_app(self):
        self.backend.windows.return_value = ()
        result = open_codex(self.backend)
        self.assertEqual(result.operation, "started")
        self.backend.start.assert_called_once_with(self.installation)
        self.backend.activate.assert_not_called()

    def test_missing_install_and_start_failure_are_not_reported_as_success(self):
        self.backend.start.return_value = False
        self.backend.windows.return_value = ()
        self.assertFalse(open_codex(self.backend).opened)
        self.backend.installations.return_value = ()
        self.assertFalse(open_codex(self.backend).opened)

    def test_platform_and_access_errors_are_results(self):
        self.backend.installations.side_effect = OSError("denied")
        self.assertFalse(open_codex(self.backend).opened)
        with patch("watched_kettle.integrations.windows_apps.sys.platform", "other"):
            self.assertFalse(open_codex().opened)
        with patch(
            "watched_kettle.integrations.codex_launcher.WindowsCodexLauncher",
            side_effect=OSError("denied"),
        ):
            if sys.platform == "win32":
                self.assertFalse(open_codex().opened)

    def test_minimized_window_is_restored_without_repositioning(self):
        backend = object.__new__(WindowsCodexLauncher)
        user = Mock()
        user.IsIconic.return_value = True
        user.GetForegroundWindow.return_value = 42
        backend.user = user
        self.assertTrue(backend.activate(42))
        user.ShowWindow.assert_called_once_with(42, 9)
        user.SetForegroundWindow.assert_called_once_with(42)
        user.reset_mock()
        user.IsIconic.return_value = False
        user.GetForegroundWindow.return_value = 99
        with patch("watched_kettle.integrations.windows_apps.time.sleep"):
            self.assertFalse(backend.activate(42))
        user.ShowWindow.assert_not_called()

    def test_a_window_behind_another_app_is_confirmed_after_it_comes_forward(self):
        # Measured 2026-11-18: no foreground window for 10-11 ms while another
        # process's window activates; an immediate check called it refused.
        backend = object.__new__(WindowsCodexLauncher)
        user = Mock()
        user.IsIconic.return_value = False
        user.GetForegroundWindow.side_effect = [None, None, 42]
        backend.user = user
        with patch("watched_kettle.integrations.windows_apps.time.sleep") as sleep:
            self.assertTrue(backend.activate(42))
        self.assertEqual(sleep.call_count, 2)
        user.SetForegroundWindow.assert_called_once_with(42)

    def test_a_window_that_never_comes_forward_is_refused_after_the_wait(self):
        backend = object.__new__(WindowsCodexLauncher)
        user = Mock()
        user.IsIconic.return_value = False
        user.GetForegroundWindow.return_value = None
        backend.user = user
        clock = iter([0.0, 0.1, 0.2, 0.3])
        with (
            patch(
                "watched_kettle.integrations.windows_apps.time.monotonic",
                lambda: next(clock),
            ),
            patch("watched_kettle.integrations.windows_apps.time.sleep") as sleep,
        ):
            self.assertFalse(backend.activate(42))
        self.assertEqual(sleep.call_count, 2)
        user.SetForegroundWindow.assert_called_once_with(42)

    def test_classic_start_has_no_url_thread_or_resume_arguments(self):
        with patch(
            "watched_kettle.integrations.windows_apps.subprocess.Popen"
        ) as popen:
            backend = object.__new__(WindowsCodexLauncher)
            self.assertTrue(backend.start(AppInstallation(self.gui)))
        popen.assert_called_once_with(
            [str(self.gui)],
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )


class RegisteredExecutableTests(unittest.TestCase):
    def test_empty_registration_is_not_interpreted_as_the_current_python(self):
        backend = object.__new__(WindowsCodexLauncher)
        for command in ("", " ", None, 123):
            self.assertIsNone(backend.command_executable(command))

    @unittest.skipUnless(sys.platform == "win32", "Windows command parser")
    def test_registration_uses_an_absolute_executable_without_url_arguments(self):
        backend = WindowsCodexLauncher()
        self.assertEqual(
            backend.command_executable(
                '"C:\\Program Files\\Codex\\ChatGPT.exe" --open-url "%1"'
            ),
            Path("C:/Program Files/Codex/ChatGPT.exe"),
        )
        for command in ('codex.exe "%1"', '"C:\\Apps\\launch.bat" "%1"'):
            self.assertIsNone(backend.command_executable(command))


# The Claude desktop package (2026-11-18) ships helper executables beside the
# app; only the application that declares the scheme is the app.
CLAUDE_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
  xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10">
  <Applications>
    <Application Id="Claude" Executable="app\\claude.exe">
      <Extensions>
        <uap:Extension Category="windows.protocol">
          <uap:Protocol Name="claude" />
        </uap:Extension>
      </Extensions>
    </Application>
    <Application Id="SshProxy" Executable="app\\resources\\claude-ssh-proxy.exe" />
    <Application Id="Escape" Executable="..\\outside.exe">
      <Extensions>
        <uap:Extension Category="windows.protocol">
          <uap:Protocol Name="claude" />
        </uap:Extension>
      </Extensions>
    </Application>
  </Applications>
</Package>
"""


class PackagedAppTests(unittest.TestCase):
    def package(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # Resolved, as a package path is: the temp folder may be an 8.3 name.
        root = Path(directory.name).resolve() / "package"
        for name in (
            "app/claude.exe",
            "app/resources/claude-ssh-proxy.exe",
        ):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"")
        (root.parent / "outside.exe").write_bytes(b"")
        (root / "AppxManifest.xml").write_text(CLAUDE_MANIFEST, encoding="utf-8")
        return root

    def test_only_the_scheme_application_inside_the_package_is_found(self):
        root = self.package()
        found = tuple(manifest_installations(root, CLAUDE_PACKAGE_FAMILY, "claude"))
        self.assertEqual(
            found,
            (
                AppInstallation(
                    (root / "app/claude.exe").resolve(),
                    CLAUDE_PACKAGE_FAMILY + "!Claude",
                ),
            ),
        )
        self.assertEqual(tuple(manifest_installations(root, "x", "codex")), ())

    def test_claude_desktop_opens_through_the_shared_window_rules(self):
        gui = Path("C:/Program Files/WindowsApps/Claude/app/claude.exe")
        backend = Mock()
        backend.installations.return_value = (AppInstallation(gui, "Claude!Claude"),)
        backend.windows.return_value = (
            (1, Path("C:/Users/example/.local/bin/claude.exe")),
            (2, Path("C:/PROGRAM FILES/WindowsApps/Claude/app/Claude.exe")),
        )
        backend.activate.return_value = True
        result = open_claude_desktop(backend)
        self.assertTrue(result.opened)
        # The Claude Code CLI shares the file name but is never the app.
        backend.activate.assert_called_once_with(2)
        backend.installations.return_value = ()
        result = open_claude_desktop(backend)
        self.assertFalse(result.opened)
        self.assertIn("Claude", result.message)

    def test_install_lookup_failures_count_as_absent(self):
        backend = Mock()
        backend.installations.return_value = ()
        self.assertFalse(installed_claude_desktop(backend))
        backend.installations.return_value = (AppInstallation(Path("C:/a.exe")),)
        self.assertTrue(installed_claude_desktop(backend))
        backend.installations.side_effect = OSError("denied")
        self.assertFalse(installed_claude_desktop(backend))
        with patch(
            "watched_kettle.integrations.claude_desktop_launcher.sys.platform",
            "other",
        ):
            self.assertFalse(installed_claude_desktop())
