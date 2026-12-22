"""End-to-end tests for the CLI via Typer's test runner."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest
from kanbai import __version__, daemon, scaffold
from kanbai.cli import app
from kanbai.daemon import DaemonInfo
from kanbai.errors import HubAlreadyRunningError
from typer.testing import CliRunner

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temp dir that is the current working directory, with a board initialized."""
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init", "--name", "Demo"])
    assert result.exit_code == 0, result.output
    return tmp_path


def test_version_flag_prints_version_and_exits() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    assert __version__ in result.output


def test_no_args_still_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Usage:" in result.output


def test_add_lands_in_backlog_json(project: Path) -> None:
    add = runner.invoke(app, ["add", "First task", "--priority", "high", "--json"])
    assert add.exit_code == 0, add.output
    card = json.loads(add.output)
    assert card["id"] == "001"
    assert card["priority"] == "high"
    assert card["status"] == "backlog"

    listed = runner.invoke(app, ["list", "--json"])
    assert listed.exit_code == 0, listed.output
    board = json.loads(listed.output)
    assert [c["id"] for c in board["backlog"]] == ["001"]
    assert board["todo"] == []
    assert board["doing"] == []


def test_add_and_edit_type(project: Path) -> None:
    add = runner.invoke(app, ["add", "Fix the bug", "--type", "bug", "--json"])
    assert add.exit_code == 0, add.output
    card = json.loads(add.output)
    assert card["type"] == "bug"

    edited = runner.invoke(app, ["edit", card["id"], "--type", "feature", "--json"])
    assert edited.exit_code == 0, edited.output
    assert json.loads(edited.output)["type"] == "feature"


def test_add_rejects_unknown_type(project: Path) -> None:
    # Unlike --priority (a Typer enum validated at parse time), --type is a free string
    # validated against board config, so an unknown value surfaces as an uncaught
    # KanbaiError — the same behavior board.add()/edit() already have for other errors.
    result = runner.invoke(app, ["add", "Task", "--type", "not-a-type"])
    assert result.exit_code == 1
    assert "not-a-type" in str(result.exception)


def test_list_filters_by_type(project: Path) -> None:
    runner.invoke(app, ["add", "Fix the bug", "--type", "bug"])
    runner.invoke(app, ["add", "New thing", "--type", "feature"])
    listed = runner.invoke(app, ["list", "backlog", "--type", "bug", "--json"])
    assert listed.exit_code == 0, listed.output
    cards = json.loads(listed.output)
    assert [c["title"] for c in cards] == ["Fix the bug"]


def test_add_and_edit_version(project: Path) -> None:
    add = runner.invoke(app, ["add", "Task", "--version", "v1.0.0", "--json"])
    assert add.exit_code == 0, add.output
    card = json.loads(add.output)
    assert card["version"] == "v1.0.0"

    edited = runner.invoke(app, ["edit", card["id"], "--version", "v1.1.0", "--json"])
    assert edited.exit_code == 0, edited.output
    assert json.loads(edited.output)["version"] == "v1.1.0"


def test_json_output_is_plain_under_force_color(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # rich would wrap JSON in ANSI codes when FORCE_COLOR is set; --json must stay parseable.
    monkeypatch.setenv("FORCE_COLOR", "3")
    result = runner.invoke(app, ["add", "Task", "--json"])
    assert result.exit_code == 0, result.output
    assert "\x1b[" not in result.output  # no ANSI escape codes
    assert json.loads(result.output)["title"] == "Task"  # parseable


def test_next_and_lifecycle(project: Path) -> None:
    # Plan the work straight into the sprint so `next` can pick it up.
    runner.invoke(app, ["add", "Task A", "-c", "todo"])
    runner.invoke(app, ["add", "Task B", "-c", "todo"])

    nxt = runner.invoke(app, ["next", "--json"])
    assert nxt.exit_code == 0
    assert json.loads(nxt.output)["id"] == "001"

    assert runner.invoke(app, ["start", "001"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["list", "doing", "--json"]).output)[0]["id"] == "001"

    assert runner.invoke(app, ["done", "001"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["list", "done", "--json"]).output)[0]["id"] == "001"


def test_review_then_done_flow(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo"])
    runner.invoke(app, ["start", "001"])

    # `review` finishes the card into the review column (agent's step)...
    assert runner.invoke(app, ["review", "001"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["list", "review", "--json"]).output)[0]["id"] == "001"
    assert runner.invoke(app, ["list", "done", "--json"]).output.strip() == "[]"


def test_review_finalizes_straight_to_done_when_bypass_review_is_set(project: Path) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text().replace("[defaults]", "bypass_review = true\n\n[defaults]"))
    runner.invoke(app, ["add", "Task", "-c", "todo"])
    runner.invoke(app, ["start", "001"])

    result = runner.invoke(app, ["review", "001"])
    assert result.exit_code == 0
    assert "awaiting approval" not in result.output
    assert json.loads(runner.invoke(app, ["list", "done", "--json"]).output)[0]["id"] == "001"
    assert runner.invoke(app, ["list", "review", "--json"]).output.strip() == "[]"


def test_review_pushes_ntfy_notification_when_topic_configured(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')
    runner.invoke(app, ["add", "Task", "-c", "todo"])

    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )
    result = runner.invoke(app, ["review", "001"])
    assert result.exit_code == 0
    assert calls
    assert all(topic == "my-topic" for topic, _, _ in calls)
    assert any("in review" in title for _, title, _ in calls)


def test_review_skips_ntfy_when_topic_not_configured(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo"])

    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )
    result = runner.invoke(app, ["review", "001"])
    assert result.exit_code == 0
    assert calls == []

    # ...and `done` approves it (user's step).
    assert runner.invoke(app, ["done", "001"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["list", "done", "--json"]).output)[0]["id"] == "001"


def test_notify_hook_fires_on_agent_needs_input(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')

    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )
    payload = json.dumps({"notification_type": "agent_needs_input", "cwd": str(project)})
    result = runner.invoke(app, ["notify-hook"], input=payload)
    assert result.exit_code == 0
    assert calls
    assert calls[0][0] == "my-topic"


def test_notify_hook_sends_a_message_per_type_with_the_card_in_progress(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')
    runner.invoke(app, ["add", "Fix export", "-c", "doing"])
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )

    for notification_type, message in (
        ("permission_prompt", "Claude needs permission to Bash"),
        ("idle_prompt", "Claude is waiting for your input"),
    ):
        payload = json.dumps(
            {"notification_type": notification_type, "message": message, "cwd": str(project)}
        )
        assert runner.invoke(app, ["notify-hook"], input=payload).exit_code == 0

    titles = [title for _, title, _ in calls]
    assert titles[0].endswith("Claude needs your approval")
    assert titles[1].endswith("Claude is waiting for you")
    assert calls[0][2] == "Claude needs permission to Bash\n\nCard #001: Fix export"


def test_notify_hook_ignores_unrelated_notification_type(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')

    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )
    payload = json.dumps({"notification_type": "agent_completed", "cwd": str(project)})
    result = runner.invoke(app, ["notify-hook"], input=payload)
    assert result.exit_code == 0
    assert calls == []


def test_notify_hook_no_board_found_is_a_silent_noop(tmp_path: Path) -> None:
    payload = json.dumps({"notification_type": "agent_needs_input", "cwd": str(tmp_path)})
    result = runner.invoke(app, ["notify-hook"], input=payload)
    assert result.exit_code == 0


def test_notify_hook_malformed_json_is_a_silent_noop() -> None:
    result = runner.invoke(app, ["notify-hook"], input="not json")
    assert result.exit_code == 0


def test_notify_hook_uses_cwd_from_payload_not_process_cwd(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No board where the test runner's cwd actually is...
    elsewhere = tmp_path / "no-board-here"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')

    # ...but the payload's `cwd` points at the board, and that's what must be used.
    payload = json.dumps({"notification_type": "agent_needs_input", "cwd": str(project)})
    result = runner.invoke(app, ["notify-hook"], input=payload)
    assert result.exit_code == 0
    assert calls


def test_close_sprint_archives_done_and_keeps_active(project: Path) -> None:
    runner.invoke(app, ["add", "A", "-c", "todo"])
    runner.invoke(app, ["add", "B", "-c", "done"])
    result = runner.invoke(app, ["close-sprint", "--yes"])
    assert result.exit_code == 0
    assert runner.invoke(app, ["list", "done", "--json"]).output.strip() == "[]"
    todo = json.loads(runner.invoke(app, ["list", "todo", "--json"]).output)
    assert [c["title"] for c in todo] == ["A"]  # active columns left in place


def test_close_sprint_to_backlog(project: Path) -> None:
    runner.invoke(app, ["add", "A", "-c", "todo"])
    runner.invoke(app, ["add", "B", "-c", "done"])
    result = runner.invoke(app, ["close-sprint", "--to-backlog", "--yes"])
    assert result.exit_code == 0
    assert runner.invoke(app, ["list", "todo", "--json"]).output.strip() == "[]"


def test_close_sprint_stamps_version(project: Path) -> None:
    runner.invoke(app, ["add", "B", "-c", "done"])
    result = runner.invoke(app, ["close-sprint", "--version", "v2.0.0", "--yes"])
    assert result.exit_code == 0
    archived = json.loads(runner.invoke(app, ["list", "archive", "--json"]).output)
    assert archived[0]["version"] == "v2.0.0"


def test_close_sprint_blocked_by_cards_in_review(project: Path) -> None:
    runner.invoke(app, ["add", "Pending", "-c", "review"])
    runner.invoke(app, ["add", "Finished", "-c", "done"])
    result = runner.invoke(app, ["close-sprint", "--yes"])
    assert result.exit_code == 1
    assert "review" in result.output
    # Nothing changed: the done card was not archived.
    assert runner.invoke(app, ["list", "archive", "--json"]).output.strip() == "[]"


def test_close_sprint_blocked_by_pending_notice(project: Path) -> None:
    runner.invoke(app, ["add", "Fixed bug", "-c", "done", "--notice", "tell Ana [urgent]"])
    result = runner.invoke(app, ["close-sprint", "--yes"])
    assert result.exit_code == 1
    assert "pending notice" in result.output
    assert "Fixed bug" in result.output
    assert "tell Ana [urgent]" in result.output
    assert "--notice-sent" in result.output
    # Nothing changed: the done card was not archived.
    assert runner.invoke(app, ["list", "archive", "--json"]).output.strip() == "[]"


def test_close_sprint_allowed_once_notice_is_sent(project: Path) -> None:
    runner.invoke(app, ["add", "Fixed bug", "-c", "done", "--notice", "tell Ana"])
    runner.invoke(app, ["edit", "001", "--notice-sent"])
    result = runner.invoke(app, ["close-sprint", "--yes"])
    assert result.exit_code == 0


def test_sort_backlog_by_priority(project: Path) -> None:
    runner.invoke(app, ["add", "zeta", "-p", "low"])
    runner.invoke(app, ["add", "alpha", "-p", "high"])
    assert runner.invoke(app, ["sort", "backlog", "--by", "priority", "--desc"]).exit_code == 0
    backlog = json.loads(runner.invoke(app, ["list", "backlog", "--json"]).output)
    assert [c["title"] for c in backlog] == ["alpha", "zeta"]  # desc: high first, persisted


def test_sort_backlog_by_type(project: Path) -> None:
    runner.invoke(app, ["add", "fix it", "-t", "bug"])
    runner.invoke(app, ["add", "new thing", "-t", "feature"])
    assert runner.invoke(app, ["sort", "backlog", "--by", "type"]).exit_code == 0
    backlog = json.loads(runner.invoke(app, ["list", "backlog", "--json"]).output)
    assert [c["title"] for c in backlog] == ["fix it", "new thing"]  # alphabetical by type


def test_next_ignores_backlog(project: Path) -> None:
    runner.invoke(app, ["add", "Backlog only"])  # defaults to backlog
    result = runner.invoke(app, ["next", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) is None


def test_wip_limit_warns_when_exceeded(project: Path) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + "\n[wip]\ntodo = 1\n")
    runner.invoke(app, ["add", "A", "-c", "todo"])  # todo now 1 (at limit, no warning)
    result = runner.invoke(app, ["add", "B", "-c", "todo"])  # todo now 2 > 1
    assert result.exit_code == 0
    assert "WIP limit" in result.output


def test_next_empty_returns_null(project: Path) -> None:
    result = runner.invoke(app, ["next", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) is None


def test_list_archive_and_restore(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "done"])  # 001 in done
    runner.invoke(app, ["archive", "001"])
    archived = json.loads(runner.invoke(app, ["list", "archive", "--json"]).output)
    assert [c["id"] for c in archived] == ["001"]

    assert runner.invoke(app, ["restore", "001"]).exit_code == 0
    done = json.loads(runner.invoke(app, ["list", "done", "--json"]).output)
    assert [c["id"] for c in done] == ["001"]  # restored to origin column
    assert runner.invoke(app, ["list", "archive", "--json"]).output.strip() == "[]"


def test_missing_card_exits_nonzero(project: Path) -> None:
    result = runner.invoke(app, ["show", "404"])
    assert result.exit_code == 1


def test_no_board_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 1


def test_hub_add_list_remove(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)

    assert runner.invoke(app, ["hub", "add", str(board)]).exit_code == 0
    listed = json.loads(runner.invoke(app, ["hub", "list", "--json"]).output)
    assert listed == {"proj": str(board.resolve())}

    assert runner.invoke(app, ["hub", "remove", "proj"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["hub", "list", "--json"]).output) == {}


def test_hub_remove_by_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)

    runner.invoke(app, ["hub", "add", str(board)])
    result = runner.invoke(app, ["hub", "remove", str(board)])
    assert result.exit_code == 0
    assert json.loads(runner.invoke(app, ["hub", "list", "--json"]).output) == {}


def test_hub_add_rejects_path_without_board(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    (tmp_path / "empty").mkdir()
    result = runner.invoke(app, ["hub", "add", str(tmp_path / "empty")])
    assert result.exit_code == 1


def test_hub_serve_without_boards_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub"])
    assert result.exit_code == 1


def test_hub_serve_invokes_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)
    runner.invoke(app, ["hub", "add", str(board)])

    calls: dict[str, object] = {}

    def fake_serve_hub(
        boards: Callable[[], dict[str, str]], *, host: str, port: int, open_browser: bool
    ) -> None:
        calls.update(host=host, port=port, count=len(boards()), open_browser=open_browser)

    monkeypatch.setattr("kanbai.web.server.serve_hub", fake_serve_hub)
    result = runner.invoke(app, ["hub", "--port", "9000", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert calls == {"host": "127.0.0.1", "port": 9000, "count": 1, "open_browser": False}


def test_hub_serve_managed_records_its_pid_while_serving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    seen: dict[str, DaemonInfo | None] = {}

    def fake_serve_hub(
        boards: Callable[[], dict[str, str]], *, host: str, port: int, open_browser: bool
    ) -> None:
        seen["during"] = daemon.read_info()

    monkeypatch.setattr("kanbai.web.server.serve_hub", fake_serve_hub)
    result = runner.invoke(app, ["hub", "--port", "9000", "--no-browser", "--managed"])
    assert result.exit_code == 0, result.output
    during = seen["during"]
    assert during is not None
    assert (during.pid, during.host, during.port) == (os.getpid(), "127.0.0.1", 9000)
    assert daemon.read_info() is None


def test_hub_serve_unmanaged_leaves_hub_pid_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    monkeypatch.setattr("kanbai.web.server.serve_hub", lambda *a, **k: None)
    result = runner.invoke(app, ["hub", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert daemon.read_info() is None


def test_hub_start_without_boards_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub", "start"])
    assert result.exit_code == 1


def test_hub_start_invokes_daemon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)
    runner.invoke(app, ["hub", "add", str(board)])

    calls: dict[str, object] = {}

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.update(host=host, port=port, persist=persist)
        return DaemonInfo(pid=123, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "start", "--port", "9000", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert calls == {"host": "127.0.0.1", "port": 9000, "persist": False}
    assert "123" in result.output
    assert "at login" not in result.output


def test_hub_start_persist_passes_the_flag_and_mentions_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    calls: dict[str, object] = {}

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.update(persist=persist)
        return DaemonInfo(pid=123, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "start", "--persist", "--no-browser"])
    assert result.exit_code == 0, result.output
    assert calls == {"persist": True}
    assert "at login" in result.output
    assert "hub stop" in result.output


def test_hub_start_persist_reports_unsupported_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    monkeypatch.setattr("kanbai.daemon._is_macos", lambda: False)
    result = runner.invoke(app, ["hub", "start", "--persist", "--no-browser"])
    assert result.exit_code == 1
    assert "only supported on macOS" in result.output


def test_hub_start_reports_already_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)
    runner.invoke(app, ["hub", "add", str(board)])

    def fake_start(host: str, port: int, *, persist: bool = False) -> None:
        raise HubAlreadyRunningError(123, host, port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "start"])
    assert result.exit_code == 1
    assert "already running" in result.output


def test_hub_stop_when_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub", "stop"])
    assert result.exit_code == 1
    assert "not running" in result.output


def test_hub_stop_invokes_daemon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    calls: list[bool] = []
    monkeypatch.setattr("kanbai.daemon.stop", lambda: calls.append(True))
    result = runner.invoke(app, ["hub", "stop"])
    assert result.exit_code == 0, result.output
    assert calls == [True]


def _hub_with_board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    board = tmp_path / "proj"
    scaffold.init_board(board)
    runner.invoke(app, ["hub", "add", str(board)])


def test_hub_restart_reuses_running_host_and_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    calls: list[object] = []

    monkeypatch.setattr(
        "kanbai.daemon.status", lambda: DaemonInfo(pid=1, host="0.0.0.0", port=9123)
    )
    monkeypatch.setattr("kanbai.daemon.stop", lambda: calls.append("stop"))

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.append(("start", host, port))
        return DaemonInfo(pid=2, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "restart"])
    assert result.exit_code == 0, result.output
    assert calls == ["stop", ("start", "0.0.0.0", 9123)]


def test_hub_restart_when_not_running_starts_with_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    calls: list[object] = []
    monkeypatch.setattr("kanbai.daemon.stop", lambda: calls.append("stop"))

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.append(("start", host, port))
        return DaemonInfo(pid=2, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "restart", "--port", "9000"])
    assert result.exit_code == 0, result.output
    assert calls == [("start", "127.0.0.1", 9000)]


def test_hub_restart_keeps_a_persisted_hub_persistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    calls: list[object] = []
    monkeypatch.setattr("kanbai.daemon.is_persisted", lambda: True)
    monkeypatch.setattr("kanbai.daemon.stop", lambda: calls.append("stop"))

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.append(("start", host, port, persist))
        return DaemonInfo(pid=2, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "restart"])
    assert result.exit_code == 0, result.output
    assert calls == ["stop", ("start", "127.0.0.1", 8000, True)]


def test_hub_restart_persist_flag_makes_a_plain_hub_persistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hub_with_board(tmp_path, monkeypatch)
    calls: list[object] = []
    monkeypatch.setattr("kanbai.daemon.stop", lambda: calls.append("stop"))

    def fake_start(host: str, port: int, *, persist: bool = False) -> DaemonInfo:
        calls.append(("start", host, port, persist))
        return DaemonInfo(pid=2, host=host, port=port)

    monkeypatch.setattr("kanbai.daemon.start", fake_start)
    result = runner.invoke(app, ["hub", "restart", "--persist"])
    assert result.exit_code == 0, result.output
    assert calls == [("start", "127.0.0.1", 8000, True)]


def test_hub_restart_without_boards_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub", "restart"])
    assert result.exit_code == 1


def test_hub_status_reports_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub", "status"])
    assert result.exit_code == 0, result.output
    assert "not running" in result.output

    as_json = json.loads(runner.invoke(app, ["hub", "status", "--json"]).output)
    assert as_json == {"running": False}


def test_hub_status_reports_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        "kanbai.daemon.status", lambda: DaemonInfo(pid=123, host="127.0.0.1", port=9000)
    )
    result = runner.invoke(app, ["hub", "status"])
    assert result.exit_code == 0, result.output
    assert "123" in result.output

    as_json = json.loads(runner.invoke(app, ["hub", "status", "--json"]).output)
    assert as_json == {"running": True, "pid": 123, "host": "127.0.0.1", "port": 9000}


def test_hub_logs_missing_file_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    result = runner.invoke(app, ["hub", "logs"])
    assert result.exit_code == 1


def test_hub_logs_prints_file_contents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_HOME", str(tmp_path / "home"))
    log_dir = tmp_path / "home"
    log_dir.mkdir(parents=True)
    (log_dir / "hub.log").write_text("hello from the hub\n")
    result = runner.invoke(app, ["hub", "logs"])
    assert result.exit_code == 0, result.output
    assert "hello from the hub" in result.output


def test_done_prints_a_pending_notice_and_pushes_it_via_ntfy(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text() + '\n[notifications]\nntfy_topic = "my-topic"\n')
    runner.invoke(app, ["add", "Task", "-c", "todo", "--notice", "Tell [bold]Ana[/bold]"])
    runner.invoke(app, ["review", "001"])
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "kanbai.cli.notify_ntfy", lambda topic, n: calls.append((topic, n.title, n.body))
    )

    result = runner.invoke(app, ["done", "001"])

    assert result.exit_code == 0
    assert "notice pending for card 001" in result.output
    assert "Tell [bold]Ana[/bold]" in result.output
    assert "kanbai edit 001 --notice-sent" in result.output
    assert any(body == "Tell [bold]Ana[/bold]" for _, _, body in calls)


def test_review_before_done_does_not_print_the_notice(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo", "-n", "Tell Ana"])
    result = runner.invoke(app, ["review", "001"])
    assert "notice pending" not in result.output


def test_review_with_bypass_review_prints_the_notice(project: Path) -> None:
    cfg = project / ".kanbai" / "config.toml"
    cfg.write_text(cfg.read_text().replace("[defaults]", "bypass_review = true\n\n[defaults]"))
    runner.invoke(app, ["add", "Task", "-c", "todo", "-n", "Tell Ana"])
    result = runner.invoke(app, ["review", "001"])
    assert "notice pending for card 001" in result.output


def test_done_json_keeps_stdout_parseable(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo", "-n", "Tell Ana"])
    result = runner.invoke(app, ["done", "001", "--json"])
    assert json.loads(result.stdout)["notice"] == "Tell Ana"


def test_done_without_a_notice_prints_nothing_extra(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo"])
    assert "notice" not in runner.invoke(app, ["done", "001"]).output


def test_edit_notice_sent_silences_the_notice_and_show_reflects_it(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo", "-n", "Tell Ana"])
    assert "Tell Ana (pending)" in runner.invoke(app, ["show", "001"]).output

    assert runner.invoke(app, ["edit", "001", "--notice-sent"]).exit_code == 0
    assert "Tell Ana (sent)" in runner.invoke(app, ["show", "001"]).output
    assert "notice pending" not in runner.invoke(app, ["done", "001"]).output

    runner.invoke(app, ["edit", "001", "--no-notice-sent"])
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["notice_sent"] is False


def test_add_and_edit_group_show_in_show_and_json(project: Path) -> None:
    added = runner.invoke(app, ["add", "Task", "-c", "todo", "--group", " auth ", "--json"])
    assert json.loads(added.output)["group"] == "auth"
    assert "group: auth" in runner.invoke(app, ["show", "001"]).output

    assert runner.invoke(app, ["edit", "001", "-g", "billing"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["group"] == "billing"

    assert runner.invoke(app, ["edit", "001", "--group", ""]).exit_code == 0
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["group"] == ""
    assert "group: —" in runner.invoke(app, ["show", "001"]).output


def test_list_filters_by_group(project: Path) -> None:
    runner.invoke(app, ["add", "Auth task", "-g", "auth"])
    runner.invoke(app, ["add", "Plain task"])
    result = runner.invoke(app, ["list", "backlog", "--group", "auth", "--json"])
    assert [c["title"] for c in json.loads(result.output)] == ["Auth task"]


def test_add_and_edit_source_show_in_show_and_json(project: Path) -> None:
    added = runner.invoke(app, ["add", "Task", "-c", "todo", "--source", " PROJ-123 ", "--json"])
    assert json.loads(added.output)["source"] == "PROJ-123"
    assert "source: PROJ-123" in runner.invoke(app, ["show", "001"]).output

    assert runner.invoke(app, ["edit", "001", "-s", "email from Ana"]).exit_code == 0
    shown = json.loads(runner.invoke(app, ["show", "001", "--json"]).output)
    assert shown["source"] == "email from Ana"

    assert runner.invoke(app, ["edit", "001", "--source", ""]).exit_code == 0
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["source"] == ""
    assert "source: —" in runner.invoke(app, ["show", "001"]).output


def test_add_and_edit_block_show_in_show_json_and_list(project: Path) -> None:
    added = runner.invoke(
        app, ["add", "Task", "-c", "todo", "--block", " waiting on Ana ", "--json"]
    )
    assert json.loads(added.output)["blocked"] == "waiting on Ana"
    assert "blocked: waiting on Ana" in runner.invoke(app, ["show", "001"]).output
    assert "(blocked)" in runner.invoke(app, ["list", "todo"]).output

    assert runner.invoke(app, ["edit", "001", "-b", "legal review"]).exit_code == 0
    shown = json.loads(runner.invoke(app, ["show", "001", "--json"]).output)
    assert shown["blocked"] == "legal review"

    assert runner.invoke(app, ["edit", "001", "--unblock"]).exit_code == 0
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["blocked"] == ""
    assert "blocked: —" in runner.invoke(app, ["show", "001"]).output
    assert "(blocked)" not in runner.invoke(app, ["list", "todo"]).output


def test_edit_rejects_block_together_with_unblock(project: Path) -> None:
    runner.invoke(app, ["add", "Task", "-c", "todo"])
    result = runner.invoke(app, ["edit", "001", "--block", "x", "--unblock"])
    assert result.exit_code != 0


def test_next_skips_a_blocked_card(project: Path) -> None:
    runner.invoke(app, ["add", "Stuck", "-c", "todo", "-b", "waiting on Ana"])
    runner.invoke(app, ["add", "Free", "-c", "todo"])
    assert json.loads(runner.invoke(app, ["next", "--json"]).output)["title"] == "Free"


def test_show_lists_the_movement_history(project: Path) -> None:
    card = json.loads(runner.invoke(app, ["add", "Task", "--json"]).stdout)
    runner.invoke(app, ["move", card["id"], "todo"])
    runner.invoke(app, ["start", card["id"]])

    as_json = json.loads(runner.invoke(app, ["show", card["id"], "--json"]).stdout)
    assert [(h["from_column"], h["to_column"]) for h in as_json["history"]] == [
        ("backlog", "todo"),
        ("todo", "doing"),
    ]
    text = runner.invoke(app, ["show", card["id"]]).stdout
    assert "history:" in text
    assert "backlog → todo" in text
    assert "todo → doing" in text


def test_show_history_includes_block_and_unblock(project: Path) -> None:
    card = json.loads(runner.invoke(app, ["add", "Task", "--json"]).stdout)
    runner.invoke(app, ["edit", card["id"], "--block", "waiting on Ana"])
    runner.invoke(app, ["edit", card["id"], "--unblock"])

    text = runner.invoke(app, ["show", card["id"]]).stdout
    assert "blocked in backlog: waiting on Ana" in text
    assert "unblocked in backlog" in text
    as_json = json.loads(runner.invoke(app, ["show", card["id"], "--json"]).stdout)
    assert [h["event"] for h in as_json["history"]] == ["blocked", "unblocked"]


def test_add_and_edit_ticket_show_in_show_and_json(project: Path) -> None:
    added = runner.invoke(app, ["add", "Task", "-c", "todo", "--ticket", " PROJ-123 ", "--json"])
    assert json.loads(added.output)["ticket"] == "PROJ-123"
    assert "ticket: PROJ-123" in runner.invoke(app, ["show", "001"]).output

    assert runner.invoke(app, ["edit", "001", "-T", "https://example.com/PROJ-9"]).exit_code == 0
    shown = json.loads(runner.invoke(app, ["show", "001", "--json"]).output)
    assert shown["ticket"] == "https://example.com/PROJ-9"

    assert runner.invoke(app, ["edit", "001", "--ticket", ""]).exit_code == 0
    assert json.loads(runner.invoke(app, ["show", "001", "--json"]).output)["ticket"] == ""
    assert "ticket: —" in runner.invoke(app, ["show", "001"]).output


def _ids(output: str) -> list[str]:
    data = json.loads(output)
    if isinstance(data, dict):
        return sorted(card["id"] for cards in data.values() for card in cards)
    return sorted(card["id"] for card in data)


def test_list_filters_cards_by_ticket_key_or_url(project: Path) -> None:
    runner.invoke(app, ["add", "A", "-c", "todo", "-T", "PROJ-1"])
    runner.invoke(app, ["add", "B", "-c", "doing", "-T", "https://jira.example.com/browse/PROJ-1"])
    runner.invoke(app, ["add", "C", "-c", "todo", "-T", "PROJ-12"])
    runner.invoke(app, ["add", "D", "-c", "todo"])

    by_key = runner.invoke(app, ["list", "--ticket", "PROJ-1", "--json"])
    assert _ids(by_key.output) == ["001", "002"]  # the URL form matches, PROJ-12 does not
    assert _ids(
        runner.invoke(app, ["list", "-T", "https://x/browse/PROJ-12", "--json"]).output
    ) == ["003"]
    assert _ids(runner.invoke(app, ["list", "-T", "NOPE-1", "--json"]).output) == []


def test_list_ticket_combines_with_a_column_and_other_filters(project: Path) -> None:
    runner.invoke(app, ["add", "A", "-c", "todo", "-T", "PROJ-1", "-t", "bug"])
    runner.invoke(app, ["add", "B", "-c", "todo", "-T", "PROJ-1", "-t", "feature"])
    runner.invoke(app, ["add", "C", "-c", "doing", "-T", "PROJ-1"])

    assert _ids(runner.invoke(app, ["list", "todo", "-T", "PROJ-1", "--json"]).output) == [
        "001",
        "002",
    ]
    only_bug = runner.invoke(app, ["list", "todo", "-T", "PROJ-1", "-t", "bug", "--json"])
    assert _ids(only_bug.output) == ["001"]


def test_list_ticket_finds_archived_cards(project: Path) -> None:
    runner.invoke(app, ["add", "Done one", "-c", "done", "-T", "PROJ-1"])
    runner.invoke(app, ["add", "Other", "-c", "done", "-T", "PROJ-2"])
    runner.invoke(app, ["archive", "001"])
    runner.invoke(app, ["archive", "002"])

    archived = runner.invoke(app, ["list", "archive", "-T", "PROJ-1", "--json"])
    assert _ids(archived.output) == ["001"]
    assert json.loads(archived.output)[0]["archived_from"] == "done"
    assert _ids(runner.invoke(app, ["list", "-T", "PROJ-1", "--json"]).output) == []  # board only


def test_list_ticket_text_output_shows_only_the_matching_cards(project: Path) -> None:
    runner.invoke(app, ["add", "Linked card", "-c", "todo", "-T", "PROJ-1"])
    runner.invoke(app, ["add", "Unrelated card", "-c", "todo"])

    result = runner.invoke(app, ["list", "todo", "-T", "PROJ-1"])

    assert result.exit_code == 0
    assert "Linked card" in result.output
    assert "Unrelated card" not in result.output
