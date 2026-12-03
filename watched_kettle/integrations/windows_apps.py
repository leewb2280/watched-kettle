"""Bring a registered desktop app forward, or start it, on an explicit request.

The target is the executable an app registered for its URI scheme or package,
never a window title or process name. Among its windows the one nearest the
top of the Z order wins; a refused activation is reported, not retried on
another window. Activation is confirmed after a short wait, since another
process's window comes forward on its own thread. Nothing is navigated, resumed, or passed as an argument.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import subprocess
import sys
import time
from uuid import UUID
import xml.etree.ElementTree as ET

from watched_kettle.localization import t


# How long an accepted activation may take to reach the foreground.
ACTIVATION_WAIT_SECONDS = 0.25
ACTIVATION_POLL_SECONDS = 0.01


@dataclass(frozen=True)
class AppInstallation:
    executable: Path
    aumid: str = ""


@dataclass(frozen=True)
class AppOpenResult:
    opened: bool
    message: str = ""
    operation: str = ""


def open_app(name, backend_factory, backend=None):
    """Activate the frontmost window of ``name`` or start its first install."""
    try:
        if backend is None:
            if sys.platform != "win32":
                return AppOpenResult(False, t("launcher.unsupported", app=name))
            backend = backend_factory()
        installations = backend.installations()
        if not installations:
            return AppOpenResult(False, t("launcher.not_found", app=name))
        paths = {os.path.normcase(str(item.executable)) for item in installations}
        for hwnd, executable in backend.windows():
            if os.path.normcase(str(executable)) in paths:
                if backend.activate(hwnd):
                    return AppOpenResult(True, operation="activated")
                return AppOpenResult(False, t("launcher.activate_failed", app=name))
        if backend.start(installations[0]):
            return AppOpenResult(True, operation="started")
        return AppOpenResult(False, t("launcher.start_failed", app=name))
    except OSError, ValueError, AttributeError, ET.ParseError:
        return AppOpenResult(False, t("launcher.access_failed", app=name))


class WindowsApps:
    """Bounded, on-demand Win32 operations; no title or process-name matching."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.w = ctypes, wintypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )
        self.user.EnumWindows.argtypes = (self.callback_type, wintypes.LPARAM)
        self.user.EnumWindows.restype = wintypes.BOOL
        for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
            function = getattr(self.user, name)
            function.argtypes, function.restype = (wintypes.HWND,), wintypes.BOOL
        self.user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user.GetWindow.restype = wintypes.HWND
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        self.user.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user.ShowWindow.restype = wintypes.BOOL
        self.kernel.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.kernel.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        self.kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL

    def registered_executable(self, scheme):
        """The absolute .exe a URI scheme's open command names, if any."""
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CLASSES_ROOT, scheme + r"\shell\open\command"
            ) as key:
                registered = winreg.QueryValueEx(key, "")[0]
        except OSError:
            return None
        command = os.path.expandvars(registered) if isinstance(registered, str) else ""
        executable = self.command_executable(command)
        return executable if executable and executable.is_file() else None

    def command_executable(self, command):
        if not isinstance(command, str) or not command.strip():
            return None
        c, w = self.ctypes, self.w
        shell = c.WinDLL("shell32")
        shell.CommandLineToArgvW.argtypes = (w.LPCWSTR, c.POINTER(c.c_int))
        shell.CommandLineToArgvW.restype = c.POINTER(w.LPWSTR)
        self.kernel.LocalFree.argtypes = (w.HLOCAL,)
        self.kernel.LocalFree.restype = w.HLOCAL
        argc = c.c_int()
        argv = shell.CommandLineToArgvW(command, c.byref(argc))
        if not argv:
            return None
        try:
            executable = Path(argv[0]) if argc.value else None
            return (
                executable
                if executable
                and executable.is_absolute()
                and executable.suffix.casefold() == ".exe"
                else None
            )
        finally:
            self.kernel.LocalFree(argv)

    def windows(self):
        """Visible unowned top-level windows and their executables, front first."""
        c, w = self.ctypes, self.w
        found = []
        visited = 0

        def visit(hwnd, _parameter):
            nonlocal visited
            visited += 1
            if visited > 4096:
                return False
            if not self.user.IsWindowVisible(hwnd) or self.user.GetWindow(hwnd, 4):
                return True
            pid = w.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, c.byref(pid))
            handle = self.kernel.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                size = w.DWORD(32768)
                buffer = c.create_unicode_buffer(size.value)
                if self.kernel.QueryFullProcessImageNameW(
                    handle, 0, buffer, c.byref(size)
                ):
                    found.append((int(hwnd), Path(buffer.value)))
            finally:
                self.kernel.CloseHandle(handle)
            return True

        self.user.EnumWindows(self.callback_type(visit), 0)
        return tuple(found)

    def activate(self, hwnd):
        if self.user.IsIconic(hwnd):
            self.user.ShowWindow(hwnd, 9)
        self.user.SetForegroundWindow(hwnd)
        return self.wait_foreground(hwnd)

    def wait_foreground(self, hwnd):
        """Whether ``hwnd`` becomes the foreground window within a short wait.

        Another process's window activates on its own thread. Until it does,
        Windows reports no foreground window: a window behind another app took
        10-11 ms to come forward (2026-11-18, Claude and Antigravity), so an
        immediate check reported a working activation as refused. A window
        that never comes forward is still a refusal.
        """
        deadline = time.monotonic() + ACTIVATION_WAIT_SECONDS
        while self.user.GetForegroundWindow() != hwnd:
            if time.monotonic() >= deadline:
                return False
            time.sleep(ACTIVATION_POLL_SECONDS)
        return True

    def start(self, installation):
        # The child gets no console, so a source run's terminal stays clean.
        subprocess.Popen(
            [str(installation.executable)],
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
        return True


class PackagedAppLauncher(WindowsApps):
    """A packaged (MSIX) app first, then a classic install's registered handler.

    Subclasses name the package family and the URI scheme its application
    declares; the scheme picks the app's own executable among the package's
    helper executables.
    """

    PACKAGE_FAMILY = ""
    PROTOCOL = ""

    def __init__(self):
        super().__init__()
        wintypes, ctypes = self.w, self.ctypes
        self.kernel.GetPackagesByPackageFamily.argtypes = (
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(wintypes.UINT),
            wintypes.LPWSTR,
        )
        self.kernel.GetPackagesByPackageFamily.restype = wintypes.LONG
        self.kernel.GetPackagePathByFullName.argtypes = (
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.UINT),
            wintypes.LPWSTR,
        )
        self.kernel.GetPackagePathByFullName.restype = wintypes.LONG

    def installations(self):
        found = list(self._packages())
        # A classic install must explicitly register the app's URI handler.
        executable = self.registered_executable(self.PROTOCOL)
        if executable and not any(executable == item.executable for item in found):
            found.append(AppInstallation(executable))
        return tuple(found)

    def _packages(self):
        c, w = self.ctypes, self.w
        family = self.PACKAGE_FAMILY
        count, size = w.UINT(), w.UINT()
        result = self.kernel.GetPackagesByPackageFamily(
            family, c.byref(count), None, c.byref(size), None
        )
        if result != 122 or not 0 < count.value <= 32 or not 0 < size.value <= 65536:
            return
        names, buffer = (w.LPWSTR * count.value)(), c.create_unicode_buffer(size.value)
        if self.kernel.GetPackagesByPackageFamily(
            family, c.byref(count), names, c.byref(size), buffer
        ):
            return
        for name in names:
            length = w.UINT()
            if (
                self.kernel.GetPackagePathByFullName(name, c.byref(length), None) != 122
                or not 0 < length.value <= 32768
            ):
                continue
            path = c.create_unicode_buffer(length.value)
            if self.kernel.GetPackagePathByFullName(name, c.byref(length), path):
                continue
            try:
                yield from manifest_installations(
                    Path(path.value), family, self.PROTOCOL
                )
            except OSError, ET.ParseError, KeyError:
                continue

    def start(self, installation):
        if not installation.aumid:
            return super().start(installation)
        # Use Windows.Launch, not a protocol activation that changes the page.
        from ctypes import Structure

        c, w = self.ctypes, self.w
        ole = c.OleDLL("ole32")

        class GUID(Structure):
            _fields_ = [("bytes", c.c_ubyte * 16)]

        def guid(value):
            return GUID((c.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le))

        ole.CoInitializeEx.argtypes = (c.c_void_p, w.DWORD)
        ole.CoInitializeEx.restype = c.c_long
        ole.CoUninitialize.argtypes = ()
        ole.CoCreateInstance.argtypes = (
            c.POINTER(GUID),
            c.c_void_p,
            w.DWORD,
            c.POINTER(GUID),
            c.POINTER(c.c_void_p),
        )
        initialized = ole.CoInitializeEx(None, 2)
        if initialized not in (0, 1, -2147417850):
            return False
        instance = c.c_void_p()
        try:
            clsid = guid("45ba127d-10a8-46ea-8ab7-56ea9078943c")
            iid = guid("2e941141-7f97-4756-ba1d-9decde894a3d")
            ole.CoCreateInstance(
                c.byref(clsid), None, 1, c.byref(iid), c.byref(instance)
            )
            table = c.cast(instance, c.POINTER(c.POINTER(c.c_void_p))).contents
            release = c.WINFUNCTYPE(w.ULONG, c.c_void_p)(table[2])
            try:
                activate = c.WINFUNCTYPE(
                    c.c_long,
                    c.c_void_p,
                    w.LPCWSTR,
                    w.LPCWSTR,
                    w.DWORD,
                    c.POINTER(w.DWORD),
                )(table[3])
                pid = w.DWORD()
                return (
                    activate(instance, installation.aumid, None, 2, c.byref(pid)) == 0
                )
            finally:
                release(instance)
        finally:
            if initialized in (0, 1):
                ole.CoUninitialize()


def manifest_installations(root, family, protocol):
    """The package's applications that declare ``protocol``, inside ``root``."""
    manifest = ET.parse(root / "AppxManifest.xml")
    for app in manifest.iter():
        if app.tag.rsplit("}", 1)[-1] != "Application":
            continue
        if not any(
            node.tag.rsplit("}", 1)[-1] == "Protocol" and node.get("Name") == protocol
            for node in app.iter()
        ):
            continue
        executable = (root / app.attrib["Executable"]).resolve()
        if executable.is_relative_to(root) and executable.is_file():
            yield AppInstallation(executable, family + "!" + app.attrib["Id"])
