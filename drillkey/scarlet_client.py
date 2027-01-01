import os
import subprocess
import sys
import tempfile
from pathlib import Path


_WINDOWS_SESSION_HELPER = r'''
import ctypes
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

exe, cwd, cred_path = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(cred_path, "r", encoding="utf-8") as fp:
        username, password = fp.read().splitlines()[:2]
finally:
    try:
        os.unlink(cred_path)
    except OSError:
        pass

kernel = ctypes.windll.kernel32
user32 = ctypes.windll.user32
kernel.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.WriteConsoleInputW.argtypes = [
    wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
]
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", wintypes.BOOL),
        ("wRepeatCount", wintypes.WORD),
        ("wVirtualKeyCode", wintypes.WORD),
        ("wVirtualScanCode", wintypes.WORD),
        ("uChar", wintypes.WCHAR),
        ("dwControlKeyState", wintypes.DWORD),
    ]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [("EventType", wintypes.WORD), ("Event", KEY_EVENT_RECORD)]


conin = kernel.CreateFileW(
    "CONIN$", 0x80000000 | 0x40000000, 1 | 2, None, 3, 0, None
)
if conin == wintypes.HANDLE(-1).value:
    sys.exit(1)


def inject(text, enter=True):
    records = []
    for ch in text:
        scan = user32.VkKeyScanW(ch)
        vk = (scan & 0xFF) if scan != -1 else 0
        state = 0x0010 if scan != -1 and (scan & 0x100) else 0
        records.append(INPUT_RECORD(1, KEY_EVENT_RECORD(True, 1, vk, 0, ch, state)))
    if enter:
        records.append(INPUT_RECORD(1, KEY_EVENT_RECORD(True, 1, 0x0D, 0, "\r", 0)))
    buf = (INPUT_RECORD * len(records))(*records)
    written = wintypes.DWORD()
    kernel.WriteConsoleInputW(conin, buf, len(records), ctypes.byref(written))


try:
    conout = kernel.GetStdHandle(-11)
    mode = wintypes.DWORD()
    if kernel.GetConsoleMode(conout, ctypes.byref(mode)):
        kernel.SetConsoleMode(conout, mode.value | 0x0004)
except Exception:
    pass

proc = subprocess.Popen(
    [exe], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0
)
seen = ""
lock = threading.Lock()


def pump():
    global seen
    while True:
        chunk = proc.stdout.read(1)
        if not chunk:
            break
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
        with lock:
            seen += chunk.decode("utf-8", "replace")
            if len(seen) > 4000:
                seen = seen[-2000:]


threading.Thread(target=pump, daemon=True).start()


def wait_for(marker, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with lock:
            if marker in seen:
                return True
        time.sleep(0.02)
    return False


if wait_for("Select an option:"):
    inject("2")
if wait_for("Username:"):
    inject(username)
if wait_for("Password:"):
    time.sleep(0.05)
    inject(password)

while proc.poll() is None:
    time.sleep(0.05)
kernel.CloseHandle(conin)
'''


class ScarletError(RuntimeError):
    pass


class ScarletTimeout(ScarletError):
    pass


class ScarletResult:
    def __init__(self, status: str, detail: str = "") -> None:
        self.status = status
        self.detail = detail

    @property
    def authenticated(self) -> bool:
        return self.status == "SUCCESS"


class ScarletClient:
    def __init__(self, executable: str | Path, timeout_seconds: float = 15.0) -> None:
        self.executable = Path(executable).expanduser()
        try:
            timeout = float(timeout_seconds)
        except (TypeError, ValueError) as exc:
            raise ScarletError("SCARLET timeout must be a positive number.") from exc
        if timeout <= 0 or timeout > 300:
            raise ScarletError("SCARLET timeout must be between 1 and 300 seconds.")
        self.timeout_seconds = timeout

    def validate(self) -> None:
        if not self.executable.exists():
            raise ScarletError(f"SCARLET executable not found: {self.executable}")
        if not self.executable.is_file():
            raise ScarletError(f"SCARLET path is not a file: {self.executable}")
        if os.name == "nt" and self.executable.suffix.lower() not in (".exe", ".bat", ".cmd"):
            raise ScarletError("SCARLET executable must be an executable file.")
        if not os.access(str(self.executable), os.X_OK) and os.name != "nt":
            raise ScarletError("SCARLET executable is not executable.")

    def _working_directory(self) -> str:
        parent = self.executable.parent
        project_root = parent.parent
        candidates = (project_root, parent)
        cwd = project_root if parent.name.lower() == "build" else parent
        for candidate in candidates:
            if (candidate / "data" / "accounts.db").exists():
                cwd = candidate
                break
        return str(cwd)

    def _run(self, args: list[str], stdin_text: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [str(self.executable), *args],
                input=stdin_text,
                cwd=self._working_directory(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ScarletTimeout(
                f"SCARLET verification timed out after {self.timeout_seconds:g} seconds."
            ) from exc
        except OSError as exc:
            raise ScarletError(f"Could not launch SCARLET: {exc}") from exc

    @staticmethod
    def _parse_status(process: subprocess.CompletedProcess) -> ScarletResult:
        marker = "SCARLET_AUTH_RESULT="
        for line in (process.stdout or "").splitlines():
            if marker in line:
                status = line.split(marker, 1)[1].strip()
                if status in ("SUCCESS", "FAILURE", "ERROR"):
                    if status == "ERROR":
                        return ScarletResult(status, "SCARLET reported an authentication error.")
                    return ScarletResult(status)

        detail = (process.stderr or "").strip()
        if process.returncode < 0:
            detail = f"SCARLET terminated unexpectedly with signal {-process.returncode}."
        elif process.returncode not in (0, 1, 2):
            detail = f"SCARLET exited with unexpected code {process.returncode}."
        elif not detail:
            detail = "SCARLET returned no recognized authentication result."
        return ScarletResult("ERROR", detail)

    def authenticate(self, username: str, password: str) -> ScarletResult:
        self.validate()
        if not username:
            raise ScarletError("Username cannot be empty.")
        return self._parse_status(
            self._run(["--machine-auth", username], password + "\n")
        )

    def authenticate_batch(self, username: str, passwords: list[str]) -> list[ScarletResult]:
        """Verify many candidates with a single SCARLET process (much faster)."""
        self.validate()
        if not username:
            raise ScarletError("Username cannot be empty.")
        if not passwords:
            return []

        payload = "\n".join(passwords) + "\n"
        process = self._run(["--machine-auth-batch", username], payload)
        marker = "SCARLET_AUTH_RESULT="
        results = []
        for line in (process.stdout or "").splitlines():
            if marker in line:
                status = line.split(marker, 1)[1].strip()
                if status in ("SUCCESS", "FAILURE", "ERROR"):
                    results.append(ScarletResult(status, "SCARLET reported an authentication error." if status == "ERROR" else ""))

        if len(results) != len(passwords):
            error = self._parse_status(process)
            if error.status == "ERROR":
                raise ScarletError(error.detail)
            raise ScarletError(
                f"SCARLET returned {len(results)} results for {len(passwords)} candidates."
            )
        return results

    def open_authenticated_session(self, username: str, password: str) -> None:
        """Open SCARLET interactively and auto-authenticate with the found credentials."""
        self.validate()
        if not username or not password:
            raise ScarletError("SCARLET session requires a username and password.")
        cwd = self._working_directory()

        if os.name != "nt":
            try:
                subprocess.run(
                    [str(self.executable)],
                    input="\n".join(("2", username, password)) + "\n",
                    cwd=cwd,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ScarletTimeout(
                    f"SCARLET interactive session timed out after {self.timeout_seconds:g} seconds."
                ) from exc
            except OSError as exc:
                raise ScarletError(f"Could not open SCARLET: {exc}") from exc
            return

        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".tmp", delete=False
            ) as cred_file:
                cred_file.write(username + "\n" + password + "\n")
                cred_path = cred_file.name
        except OSError as exc:
            raise ScarletError(f"Could not prepare SCARLET session: {exc}") from exc

        try:
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    _WINDOWS_SESSION_HELPER,
                    str(self.executable),
                    cwd,
                    cred_path,
                ],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            ).wait()
        except OSError as exc:
            raise ScarletError(f"Could not open SCARLET: {exc}") from exc
        finally:
            try:
                os.unlink(cred_path)
            except OSError:
                pass