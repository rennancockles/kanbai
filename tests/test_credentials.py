"""Tests for the global hosted credentials store."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from kanbai import credentials
from kanbai.errors import KanbaiError


def test_load_returns_none_when_nothing_is_saved() -> None:
    assert credentials.load_token("https://a.example") is None


def test_save_then_load_round_trips_and_ignores_a_trailing_slash() -> None:
    credentials.save_token("https://a.example/", "tok-a")

    assert credentials.load_token("https://a.example") == "tok-a"
    assert credentials.load_token("https://a.example/") == "tok-a"


def test_tokens_are_kept_per_server() -> None:
    credentials.save_token("https://a.example", "tok-a")
    credentials.save_token("https://b.example", "tok-b")
    credentials.save_token("https://a.example", "tok-a2")

    assert credentials.load_token("https://a.example") == "tok-a2"
    assert credentials.load_token("https://b.example") == "tok-b"


def test_the_file_is_private_to_the_user() -> None:
    path = credentials.save_token("https://a.example", "tok-a")

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_special_characters_survive_the_round_trip() -> None:
    credentials.save_token('https://a.example/p"x', 'to"k\\en')

    assert credentials.load_token('https://a.example/p"x') == 'to"k\\en'


def test_a_corrupt_file_reads_as_empty_but_is_never_overwritten(tmp_path: Path) -> None:
    path = credentials.credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not [valid toml")

    assert credentials.load_token("https://a.example") is None
    with pytest.raises(KanbaiError, match="Could not read"):
        credentials.save_token("https://a.example", "tok")
    assert path.read_text() == "not [valid toml"


def test_refresh_only_replaces_an_existing_entry() -> None:
    credentials.refresh_token("https://a.example", "tok-new")
    assert credentials.load_token("https://a.example") is None  # never creates one

    credentials.save_token("https://a.example", "tok-old")
    credentials.refresh_token("https://a.example", "tok-new")
    assert credentials.load_token("https://a.example") == "tok-new"


def test_resolve_returns_a_plain_token_unchanged() -> None:
    assert credentials.resolve("kbp_abc", "https://a.example") == "kbp_abc"
    assert credentials.resolve("x${NAME}", "https://a.example") == "x${NAME}"


def test_resolve_reads_the_referenced_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANBAI_TEST_PAT", " kbp_from_env \n")

    assert credentials.resolve("${KANBAI_TEST_PAT}", "https://a.example") == "kbp_from_env"


@pytest.mark.parametrize("value", [None, ""])
def test_resolve_names_an_unset_or_empty_variable(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("KANBAI_TEST_PAT", raising=False)
    if value is not None:
        monkeypatch.setenv("KANBAI_TEST_PAT", value)

    with pytest.raises(KanbaiError, match=r"KANBAI_TEST_PAT.*not set|not set.*KANBAI_TEST_PAT"):
        credentials.resolve("${KANBAI_TEST_PAT}", "https://a.example")


def test_env_reference_builds_the_stored_form_and_rejects_bad_names() -> None:
    assert credentials.env_reference("KANBAI_TOKEN") == "${KANBAI_TOKEN}"
    for bad in ("1TOKEN", "MY-TOKEN", "A B", ""):
        with pytest.raises(KanbaiError, match="not a valid environment variable name"):
            credentials.env_reference(bad)


def test_a_reference_is_stored_and_loaded_as_written() -> None:
    credentials.save_token("https://a.example", "${KANBAI_TOKEN}")

    assert credentials.load_token("https://a.example") == "${KANBAI_TOKEN}"
