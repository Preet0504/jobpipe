"""Everything that differs between macOS, Windows and Linux, in one place: locks, saved passwords, browsers, processes."""
import ctypes, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
NAME = "Windows" if WINDOWS else "macOS" if MAC else "Linux"


# ---------- one run at a time ----------

def try_lock(path):
    """An open, locked file, or None when someone else holds it. The lock goes when the file is closed or the process ends."""
    fh = open(path, "a+")
    try:
        if WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def unlock(fh):
    try:
        if WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        fh.close()


def lock_held(path):
    fh = try_lock(path)
    if fh:
        unlock(fh)
    return fh is None


# ---------- saved passwords ----------
# macOS keeps using its own Keychain tool, so passwords saved by earlier versions are found. Windows and Linux use the
# system's credential store (Credential Manager, Secret Service) through the `keyring` package.

SAFE_SECRET = re.compile(r"^[A-Za-z0-9 ._!-]{4,80}$")


def _keyring():
    try:
        import keyring
        return keyring
    except ImportError:
        raise RuntimeError("The 'keyring' package is missing: run  uv sync  once to install it.")


def secret_get(service, account):
    if MAC:
        r = subprocess.run(["security", "find-generic-password", "-s", service, "-a", account, "-w"], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    try:
        return _keyring().get_password(service, account)
    except Exception:
        return None


def secret_exists(service, account):
    """Whether something is saved, without reading it (so macOS shows no permission prompt)."""
    if MAC:
        return subprocess.run(["security", "find-generic-password", "-s", service, "-a", account], capture_output=True).returncode == 0
    return secret_get(service, account) is not None


def secret_set(service, account, value):
    """Save a password. It never goes on a command line, where other programs could read it."""
    if MAC:
        if not SAFE_SECRET.match(value) or not re.fullmatch(r"[^\s\"'\\]{1,200}", account):
            raise ValueError("that password has characters jobpipe cannot save safely")
        r = subprocess.run(["security", "-i"], input=f'add-generic-password -U -s "{service}" -a "{account}" -w "{value}"\n',
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("the Keychain refused to save it")
    else:
        _keyring().set_password(service, account, value)


def secret_prompt(service, account):
    """Ask for it in the terminal. macOS asks for the secret itself, so it never appears in argv or logs."""
    if MAC:
        subprocess.run(["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w"], check=True)
    else:
        import getpass
        _keyring().set_password(service, account, getpass.getpass("App password: "))


def secret_delete(service, account):
    if MAC:
        subprocess.run(["security", "delete-generic-password", "-s", service, "-a", account], capture_output=True)
    else:
        try:
            _keyring().delete_password(service, account)
        except Exception:
            pass


# ---------- browsers ----------

def _first(paths):
    return next((p for p in paths if p and Path(p).exists()), None)


def browser_path(kind):
    """Where Chrome ('chrome') or Edge ('msedge') is installed, or None."""
    env = lambda k: os.environ.get(k, "")
    if kind == "chrome":
        if MAC:
            return _first(["/Applications/Google Chrome.app"])
        if WINDOWS:
            return _first([f"{env(k)}\\Google\\Chrome\\Application\\chrome.exe" for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")])
        return next(filter(None, (shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chrome"))), None)
    if kind == "msedge":
        if MAC:
            return _first(["/Applications/Microsoft Edge.app"])
        if WINDOWS:
            return _first([f"{env(k)}\\Microsoft\\Edge\\Application\\msedge.exe" for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")])
        return next(filter(None, (shutil.which(n) for n in ("microsoft-edge", "microsoft-edge-stable"))), None)
    return None


def browser_channel(preference="auto"):
    """The Playwright channel to drive: 'chrome', 'msedge', or None for the Chromium that Playwright downloads itself."""
    if preference == "chromium":
        return None
    if preference in ("chrome", "msedge"):
        return preference
    return "chrome" if browser_path("chrome") else "msedge" if browser_path("msedge") else None


# ---------- the model server ----------

def ollama_exe():
    found = shutil.which("ollama")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    return _first(["/Applications/Ollama.app/Contents/Resources/ollama", f"{local}\\Programs\\Ollama\\ollama.exe", "/usr/local/bin/ollama"])


def ollama_hint():
    return ("Install Ollama from https://ollama.com/download, or use any other local model server and pick it under Profile → Models."
            if WINDOWS or MAC else
            "Install Ollama: curl -fsSL https://ollama.com/install.sh | sh  (or use another local model server under Profile → Models).")


# ---------- processes ----------

def spawn(cmd, log=None, env=None, cwd=None):
    """Start a program that keeps running if this one closes, in its own process group so it can be interrupted alone."""
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log or subprocess.DEVNULL, stderr=log or subprocess.DEVNULL,
                            env=env, cwd=cwd, **kw)


def pid_alive(pid):
    if WINDOWS:
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def command_of(pid):
    """The command line of a process, or '' where that cannot be read cheaply (Windows)."""
    if WINDOWS:
        return ""
    return subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout


def stop(proc, grace=25):
    """Ask a process to finish what it is doing (it closes its browser), then insist. Blocks up to `grace` seconds."""
    if proc.poll() is not None:
        return
    try:
        if WINDOWS:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            proc.send_signal(signal.SIGINT)
    except OSError:
        pass
    deadline = time.time() + grace
    while proc.poll() is None and time.time() < deadline:
        time.sleep(0.3)
    if proc.poll() is None:
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        proc.wait(10)


def handle_interrupts():
    """Windows delivers 'stop' as Ctrl+Break; treat it like Ctrl+C so a run closes its browser properly."""
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)


# ---------- this computer ----------

def ram_gb():
    if MAC:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip()
        return round(int(out) / 2**30) if out.isdigit() else None
    if WINDOWS:
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                        ("ptotal", ctypes.c_ulonglong), ("pfree", ctypes.c_ulonglong), ("vtotal", ctypes.c_ulonglong),
                        ("vfree", ctypes.c_ulonglong), ("xfree", ctypes.c_ulonglong)]
        status = Status(length=ctypes.sizeof(Status))
        return round(status.total / 2**30) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        m = re.search(r"MemTotal:\s+(\d+) kB", Path("/proc/meminfo").read_text())
        return round(int(m[1]) / 2**20) if m else None
    except OSError:
        return None


def battery():
    """(percent, plugged_in) or None on a desktop."""
    if MAC:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        m = re.search(r"(\d+)%", out)
        return (int(m[1]), "AC Power" in out) if m else None
    if WINDOWS:
        class Power(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                        ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        p = Power()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)) and p.percent <= 100 and p.flag != 128:  # 128: no battery
            return p.percent, p.ac == 1
        return None
    try:
        cells = sorted(Path("/sys/class/power_supply").glob("BAT*"))
        if not cells:
            return None
        percent = int((cells[0] / "capacity").read_text())
        plugged = any((a / "online").read_text().strip() == "1" for a in Path("/sys/class/power_supply").glob("A*") if (a / "online").exists())
        return percent, plugged
    except (OSError, ValueError):
        return None


def chip():
    if MAC:
        out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
        if out:
            return out
    if WINDOWS:
        return os.environ.get("PROCESSOR_IDENTIFIER", "")
    try:
        m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
        return m[1].strip() if m else ""
    except OSError:
        return ""
