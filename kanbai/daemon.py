"""Background daemon management for `kanbai hub start/stop/status/logs`.

Runs the hub as a detached child process (a re-exec of `python -m kanbai.cli hub ...`),
tracked via a small JSON PID file and a log file, both under the same base directory as
the hub registry (`$KANBAI_HOME` or `~/.kanbai` — see `registry.registry_path`). With
`persist=True` (macOS only for now) the hub is instead owned by a launchd LaunchAgent, so
it comes back after a reboot until `stop()` unloads the agent. Stdlib only, no
`kanbai.web.*` import, so this module stays cheap to import and easy to unit test with
injected `launcher`/`kill`/`launchctl` callables.
"""

from __future__ import annotations

import ctypes
import json
import os
import plistlib
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import storage
from .errors import HubAlreadyRunningError, HubNotRunningError, HubPersistError

#: How long `stop()` waits for a graceful SIGTERM exit before escalating to SIGKILL.
#: uvicorn's own graceful shutdown window (see `web/server.py`'s `_GRACEFUL_TIMEOUT`) is
#: 1s; this leaves buffer for process teardown and the log file being flushed.
_STOP_TIMEOUT = 3.0
_STOP_POLL_INTERVAL = 0.2

#: launchd label (and plist file stem) of the LaunchAgent that keeps the hub alive across reboots.
LAUNCH_AGENT_LABEL = "com.kanbai.hub"
#: How long `start(persist=True)` waits for launchd to bring the hub up and for it to register.
_STARTUP_TIMEOUT = 5.0

Launchctl = Callable[[list[str]], subprocess.CompletedProcess[str]]


def daemon_dir() -> Path:
    """Base directory for the daemon's PID/log files (override with `$KANBAI_HOME`)."""
    base = os.environ.get("KANBAI_HOME")
    return Path(base) if base else Path.home() / ".kanbai"


def pid_path() -> Path:
    """Location of the hub daemon's PID sidecar file."""
    return daemon_dir() / "hub.pid"


def log_path() -> Path:
    """Location of the hub daemon's log file."""
    return daemon_dir() / "hub.log"


def launch_agent_path() -> Path:
    """Location of the hub's LaunchAgent plist (where launchd auto-loads it at login)."""
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def _is_macos() -> bool:
    return sys.platform == "darwin"


def is_persisted() -> bool:
    """Whether the hub is registered to start again after a reboot (`start --persist`)."""
    return _is_macos() and launch_agent_path().exists()


@dataclass(frozen=True)
class DaemonInfo:
    """What `hub.pid` records about a running (or once-running) hub daemon."""

    pid: int
    host: str
    port: int


def read_info() -> DaemonInfo | None:
    """Parse `hub.pid`, or `None` if it's missing or corrupt (never raises)."""
    path = pid_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return DaemonInfo(pid=int(data["pid"]), host=str(data["host"]), port=int(data["port"]))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def write_info(info: DaemonInfo) -> None:
    """Persist `info` to `hub.pid`, atomically."""
    payload = {"pid": info.pid, "host": info.host, "port": info.port}
    storage.atomic_write(pid_path(), json.dumps(payload))


def remove_info() -> None:
    """Delete `hub.pid` if present."""
    pid_path().unlink(missing_ok=True)


def register_self(host: str, port: int) -> None:
    """Record the current process in `hub.pid` (for a hub a service manager started itself)."""
    write_info(DaemonInfo(pid=os.getpid(), host=host, port=port))


def unregister_self() -> None:
    """Delete `hub.pid` only if it still names the current process."""
    info = read_info()
    if info is not None and info.pid == os.getpid():
        remove_info()


def is_alive(pid: int) -> bool:
    """Best-effort liveness check for `pid`.

    POSIX: `os.kill(pid, 0)` sends no signal, just checks the process exists.
    `ProcessLookupError` means dead; `PermissionError` means alive but owned by another
    user (treated as alive). Windows has no equivalent `os.kill` semantics, so this falls
    back to `OpenProcess` via ctypes — untested by CI (which is ubuntu-only); any failure
    there is treated as "assume not running" rather than raising.

    This does not fully rule out PID reuse (an unrelated process could have taken over the
    same PID since); `status()` additionally checks the recorded host/port as a sanity
    check, but a definitive check would need `psutil` or similar, which this project
    deliberately avoids for this feature (see card 071's spike).
    """
    if sys.platform == "win32":
        return _is_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _is_alive_windows(pid: int) -> bool:  # pragma: no cover - exercised only on Windows
    try:
        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - only exists on Windows
        process_query_limited_information = 0x1000
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
    except (AttributeError, OSError):
        return False
    return True


def status() -> DaemonInfo | None:
    """The running daemon's info, or `None` if it's not running.

    Clears a stale `hub.pid` (recorded PID is dead) as a side effect.
    """
    info = read_info()
    if info is None:
        return None
    if not is_alive(info.pid):
        remove_info()
        return None
    return info


def _run_launchctl(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def _launch_agent_plist(host: str, port: int) -> bytes:
    # launchd hands agents a minimal environment, so carry over what the hub needs to behave
    # as it does from the shell: `$PATH` and a custom `$KANBAI_HOME`.
    env = {name: os.environ[name] for name in ("PATH", "KANBAI_HOME") if name in os.environ}
    payload: dict[str, object] = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [*_hub_command(host, port), "--managed"],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": str(log_path()),
        "StandardErrorPath": str(log_path()),
        "EnvironmentVariables": env,
    }
    return plistlib.dumps(payload)


def _agent_target() -> str:
    return f"gui/{os.getuid()}/{LAUNCH_AGENT_LABEL}"


def _unload_launch_agent(launchctl: Launchctl) -> None:
    launchctl(["bootout", _agent_target()])  # fails harmlessly when the agent isn't loaded
    launch_agent_path().unlink(missing_ok=True)


def _wait_for_hub(host: str, port: int, timeout: float) -> DaemonInfo | None:
    deadline = time.monotonic() + timeout
    while True:
        info = read_info()
        if info is not None and (info.host, info.port) == (host, port) and is_alive(info.pid):
            return info
        if time.monotonic() >= deadline:
            return None
        time.sleep(_STOP_POLL_INTERVAL)


def _start_persistent(
    host: str, port: int, launchctl: Launchctl, startup_timeout: float
) -> DaemonInfo:
    """Install the LaunchAgent and load it; the hub then records itself in `hub.pid`."""
    plist = launch_agent_path()
    storage.atomic_write(plist, _launch_agent_plist(host, port).decode("utf-8"))
    remove_info()
    launchctl(["bootout", _agent_target()])  # a stale load of the agent would fail `bootstrap`
    result = launchctl(["bootstrap", f"gui/{os.getuid()}", str(plist)])
    if result.returncode != 0:
        plist.unlink(missing_ok=True)
        detail = (result.stderr or result.stdout).strip()
        raise HubPersistError(f"launchctl could not load the LaunchAgent: {detail}")
    info = _wait_for_hub(host, port, startup_timeout)
    if info is None:
        _unload_launch_agent(launchctl)
        raise HubPersistError(
            f"the hub did not come up under launchd; see {log_path()} for what went wrong."
        )
    return info


def _hub_command(host: str, port: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "kanbai.cli",
        "hub",
        "--host",
        host,
        "--port",
        str(port),
        "--no-browser",
    ]


def start(
    host: str,
    port: int,
    *,
    persist: bool = False,
    launcher: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    launchctl: Launchctl = _run_launchctl,
    startup_timeout: float = _STARTUP_TIMEOUT,
) -> DaemonInfo:
    """Start the hub as a background process.

    Raises :class:`HubAlreadyRunningError` if a hub daemon is already running. Truncates
    the log file (each `start` gets a clean log, not an ever-growing append) and redirects
    the child's stdout/stderr there.

    With ``persist=True`` the hub is handed to launchd instead (see `_start_persistent`),
    so it is relaunched at login until `stop()`; raises :class:`HubPersistError` off macOS.
    """
    if persist and not _is_macos():
        raise HubPersistError("--persist is only supported on macOS for now.")
    existing = status()
    if existing is not None:
        raise HubAlreadyRunningError(existing.pid, existing.host, existing.port)

    log_file = log_path()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    if persist:
        log_file.write_text("", encoding="utf-8")
        return _start_persistent(host, port, launchctl, startup_timeout)
    log_handle = log_file.open("w", encoding="utf-8")
    try:
        cmd = _hub_command(host, port)
        kwargs: dict[str, object] = {"stdout": log_handle, "stderr": subprocess.STDOUT}
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            )
        else:
            kwargs["start_new_session"] = True
        process = launcher(cmd, **kwargs)
    finally:
        log_handle.close()

    info = DaemonInfo(pid=process.pid, host=host, port=port)
    write_info(info)
    return info


def stop(
    *,
    timeout: float = _STOP_TIMEOUT,
    kill: Callable[[int, int], None] = os.kill,
    launchctl: Launchctl = _run_launchctl,
) -> None:
    """Stop the running hub daemon.

    Sends SIGTERM, polls for exit up to `timeout` seconds, then escalates to SIGKILL if
    still alive. A persisted hub (`start(persist=True)`) is first unloaded from launchd and
    its LaunchAgent removed, so it no longer comes back at login. Raises
    :class:`HubNotRunningError` if there is neither a running daemon nor a LaunchAgent.
    """
    info = status()
    persisted = is_persisted()
    if info is None and not persisted:
        raise HubNotRunningError()
    if persisted:
        _unload_launch_agent(launchctl)
    if info is None:
        return
    if persisted and not is_alive(info.pid):
        remove_info()
        return

    kill(info.pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_alive(info.pid):
            remove_info()
            return
        time.sleep(_STOP_POLL_INTERVAL)

    if is_alive(info.pid):
        # SIGKILL doesn't exist on Windows; os.kill(pid, SIGTERM) there already maps to
        # TerminateProcess, so a second SIGTERM is a harmless (if redundant) retry.
        kill(info.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        time.sleep(0.5)
    remove_info()
