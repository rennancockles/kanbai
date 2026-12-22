"""Tests for the hub daemon (`kanbai hub start/stop/status/logs`)."""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any

import pytest
from kanbai import daemon
from kanbai.errors import HubAlreadyRunningError, HubNotRunningError, HubPersistError


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the daemon at a temp dir so tests never touch the real ~/.kanbai."""
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))


class _FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid


class _FakeLauncher:
    """A launcher stub that records the command/kwargs it was called with."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def __call__(self, cmd: list[str], **kwargs: object) -> _FakeProcess:
        self.calls.append((cmd, kwargs))
        return _FakeProcess(self.pid)


def _fake_launcher(pid: int) -> Any:  # noqa: ANN401 - test double stands in for a callable
    return _FakeLauncher(pid)


def test_daemon_dir_respects_kanbai_home(tmp_path: Path) -> None:
    assert daemon.daemon_dir() == tmp_path / "home"
    assert daemon.pid_path() == tmp_path / "home" / "hub.pid"
    assert daemon.log_path() == tmp_path / "home" / "hub.log"


def test_status_is_none_when_never_started() -> None:
    assert daemon.status() is None


def test_start_writes_pid_sidecar_and_returns_info() -> None:
    launcher = _fake_launcher(pid=4242)
    info = daemon.start("127.0.0.1", 9000, launcher=launcher)
    assert info.pid == 4242
    assert info.host == "127.0.0.1"
    assert info.port == 9000
    assert daemon.pid_path().exists()


def test_start_passes_expected_command(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = _fake_launcher(pid=1)
    daemon.start("0.0.0.0", 1234, launcher=launcher)
    cmd, kwargs = launcher.calls[0]
    assert cmd[1:] == [
        "-m",
        "kanbai.cli",
        "hub",
        "--host",
        "0.0.0.0",
        "--port",
        "1234",
        "--no-browser",
    ]
    assert "stdout" in kwargs
    assert kwargs["stderr"] == subprocess.STDOUT


def test_start_truncates_a_stale_log_file() -> None:
    daemon.log_path().parent.mkdir(parents=True, exist_ok=True)
    daemon.log_path().write_text("stale output from a previous run\n" * 100)
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=1))
    assert daemon.log_path().read_text() == ""


def test_start_raises_when_already_running(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=1))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    with pytest.raises(HubAlreadyRunningError):
        daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=2))


def test_status_clears_a_stale_pid_file(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=1))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: False)
    assert daemon.status() is None
    assert not daemon.pid_path().exists()


def test_status_reports_running_when_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=1))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    info = daemon.status()
    assert info is not None
    assert info.pid == 1


def test_stop_raises_when_not_running() -> None:
    with pytest.raises(HubNotRunningError):
        daemon.stop()


def test_stop_sends_sigterm_and_removes_pid_file(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=777))
    alive = [True]  # alive until kill() is called, simulating a graceful SIGTERM exit
    monkeypatch.setattr(daemon, "is_alive", lambda pid: alive[0])
    kill_calls: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        alive[0] = False

    daemon.stop(kill=fake_kill)
    assert kill_calls == [(777, 15)]  # SIGTERM
    monkeypatch.setattr(daemon, "is_alive", lambda pid: False)
    assert daemon.status() is None


def test_stop_escalates_to_sigkill_when_still_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.start("127.0.0.1", 9000, launcher=_fake_launcher(pid=777))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    kill_calls: list[tuple[int, int]] = []
    daemon.stop(timeout=0.3, kill=lambda pid, sig: kill_calls.append((pid, sig)))
    assert len(kill_calls) == 2
    assert kill_calls[0][0] == 777
    assert kill_calls[1][0] == 777
    assert not daemon.pid_path().exists()


class _FakeLaunchctl:
    """A launchctl stub: records calls; a successful `bootstrap` plays the managed hub starting."""

    def __init__(self, *, bootstrap_returncode: int = 0, hub_comes_up: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.bootstrap_returncode = bootstrap_returncode
        self.hub_comes_up = hub_comes_up

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        returncode = self.bootstrap_returncode if args[0] == "bootstrap" else 0
        if args[0] == "bootstrap" and returncode == 0 and self.hub_comes_up:
            daemon.register_self("127.0.0.1", 9000)
        stderr = "Bootstrap failed: 5: Input/output error" if returncode else ""
        return subprocess.CompletedProcess(args, returncode, stdout="", stderr=stderr)


@pytest.fixture
def macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daemon, "_is_macos", lambda: True)


def _persist(launchctl: _FakeLaunchctl, **kwargs: Any) -> daemon.DaemonInfo:  # noqa: ANN401
    return daemon.start("127.0.0.1", 9000, persist=True, launchctl=launchctl, **kwargs)


def test_start_persist_is_rejected_off_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daemon, "_is_macos", lambda: False)
    launchctl = _FakeLaunchctl()
    with pytest.raises(HubPersistError, match="only supported on macOS"):
        _persist(launchctl)
    assert launchctl.calls == []
    assert not daemon.launch_agent_path().exists()


@pytest.mark.usefixtures("macos")
def test_start_persist_installs_and_loads_the_launch_agent() -> None:
    launchctl = _FakeLaunchctl()
    info = _persist(launchctl)
    assert (info.pid, info.host, info.port) == (os.getpid(), "127.0.0.1", 9000)
    assert daemon.is_persisted()
    target = f"gui/{os.getuid()}/com.kanbai.hub"
    assert launchctl.calls == [
        ["bootout", target],
        ["bootstrap", f"gui/{os.getuid()}", str(daemon.launch_agent_path())],
    ]


@pytest.mark.usefixtures("macos")
def test_launch_agent_plist_runs_the_managed_hub_at_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/opt/bin:/usr/bin")
    _persist(_FakeLaunchctl())
    plist = plistlib.loads(daemon.launch_agent_path().read_bytes())
    assert plist["Label"] == "com.kanbai.hub"
    assert plist["ProgramArguments"][1:] == [
        "-m",
        "kanbai.cli",
        "hub",
        "--host",
        "127.0.0.1",
        "--port",
        "9000",
        "--no-browser",
        "--managed",
    ]
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["StandardOutPath"] == str(daemon.log_path())
    assert plist["StandardErrorPath"] == str(daemon.log_path())
    env = plist["EnvironmentVariables"]
    assert env["PATH"] == "/opt/bin:/usr/bin"
    assert env["KANBAI_HOME"] == str(daemon.daemon_dir())


@pytest.mark.usefixtures("macos")
def test_start_persist_truncates_a_stale_log_file() -> None:
    daemon.log_path().parent.mkdir(parents=True, exist_ok=True)
    daemon.log_path().write_text("stale output from a previous run\n" * 100)
    _persist(_FakeLaunchctl())
    assert daemon.log_path().read_text() == ""


@pytest.mark.usefixtures("macos")
def test_start_persist_raises_when_already_running(monkeypatch: pytest.MonkeyPatch) -> None:
    daemon.write_info(daemon.DaemonInfo(pid=1, host="127.0.0.1", port=9000))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    launchctl = _FakeLaunchctl()
    with pytest.raises(HubAlreadyRunningError):
        _persist(launchctl)
    assert launchctl.calls == []


@pytest.mark.usefixtures("macos")
def test_start_persist_rolls_back_when_launchctl_refuses() -> None:
    launchctl = _FakeLaunchctl(bootstrap_returncode=5)
    with pytest.raises(HubPersistError, match="Input/output error"):
        _persist(launchctl)
    assert not daemon.launch_agent_path().exists()
    assert not daemon.is_persisted()


@pytest.mark.usefixtures("macos")
def test_start_persist_rolls_back_when_the_hub_never_comes_up() -> None:
    launchctl = _FakeLaunchctl(hub_comes_up=False)
    with pytest.raises(HubPersistError, match="did not come up"):
        _persist(launchctl, startup_timeout=0.3)
    assert not daemon.launch_agent_path().exists()
    assert launchctl.calls[-1] == ["bootout", f"gui/{os.getuid()}/com.kanbai.hub"]


@pytest.mark.usefixtures("macos")
def test_start_persist_ignores_a_stale_pid_file() -> None:
    daemon.write_info(daemon.DaemonInfo(pid=999999999, host="127.0.0.1", port=9000))
    info = _persist(_FakeLaunchctl())
    assert info.pid == os.getpid()


@pytest.mark.usefixtures("macos")
def test_stop_unloads_the_launch_agent_and_removes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    launchctl = _FakeLaunchctl()
    _persist(launchctl)
    launchctl.calls.clear()
    alive = [True]
    monkeypatch.setattr(daemon, "is_alive", lambda pid: alive[0])
    kill_calls: list[tuple[int, int]] = []

    def fake_launchctl(args: list[str]) -> subprocess.CompletedProcess[str]:
        launchctl.calls.append(args)
        alive[0] = False  # launchd's bootout takes the hub down with it
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    daemon.stop(kill=lambda pid, sig: kill_calls.append((pid, sig)), launchctl=fake_launchctl)
    assert launchctl.calls == [["bootout", f"gui/{os.getuid()}/com.kanbai.hub"]]
    assert kill_calls == []
    assert not daemon.launch_agent_path().exists()
    assert not daemon.pid_path().exists()
    assert not daemon.is_persisted()


@pytest.mark.usefixtures("macos")
def test_stop_terminates_a_hub_that_outlives_bootout(monkeypatch: pytest.MonkeyPatch) -> None:
    _persist(_FakeLaunchctl())
    alive = [True]
    monkeypatch.setattr(daemon, "is_alive", lambda pid: alive[0])
    kill_calls: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        alive[0] = False

    daemon.stop(kill=fake_kill, launchctl=_FakeLaunchctl())
    assert kill_calls == [(os.getpid(), 15)]
    assert not daemon.launch_agent_path().exists()


@pytest.mark.usefixtures("macos")
def test_stop_removes_a_launch_agent_whose_hub_is_not_running() -> None:
    launchctl = _FakeLaunchctl()
    _persist(launchctl)
    daemon.remove_info()  # e.g. the hub crashed and launchd gave up on it
    daemon.stop(launchctl=launchctl)
    assert not daemon.launch_agent_path().exists()


@pytest.mark.usefixtures("macos")
def test_stop_raises_when_neither_running_nor_persisted() -> None:
    with pytest.raises(HubNotRunningError):
        daemon.stop(launchctl=_FakeLaunchctl())


def test_unregister_self_leaves_another_process_pid_file_alone() -> None:
    daemon.write_info(daemon.DaemonInfo(pid=os.getpid() + 1, host="127.0.0.1", port=9000))
    daemon.unregister_self()
    assert daemon.pid_path().exists()
    daemon.register_self("127.0.0.1", 9000)
    daemon.unregister_self()
    assert not daemon.pid_path().exists()


def test_is_persisted_is_false_off_macos_even_with_a_plist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    daemon.launch_agent_path().parent.mkdir(parents=True, exist_ok=True)
    daemon.launch_agent_path().write_text("<plist/>")
    monkeypatch.setattr(daemon, "_is_macos", lambda: False)
    assert not daemon.is_persisted()
