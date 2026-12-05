"""CLI behaviour, exercised through typer's runner."""

import pytest
from typer.testing import CliRunner

from daybook.cli import cli

runner = CliRunner()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "cli.db"))
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    return tmp_path


def test_log_then_today(env):
    result = runner.invoke(cli, ["log", "Fixed the judge", "-t", "work", "-m", "90",
                                 "-s", "project=courtroom", "-s", "status=done"])
    assert result.exit_code == 0, result.output
    assert "logged" in result.output

    listed = runner.invoke(cli, ["today", "-t", "work"])
    assert "Fixed the judge" in listed.output


def test_log_rejects_field_from_another_tenant(env):
    result = runner.invoke(cli, ["log", "x", "-t", "work", "-s", "mood=great"])
    assert result.exit_code == 1
    assert "unknown field" in result.output


def test_log_rejects_malformed_set(env):
    result = runner.invoke(cli, ["log", "x", "-t", "work", "-s", "project"])
    assert result.exit_code == 1
    assert "key=value" in result.output


def test_log_to_unknown_tenant_lists_known_ones(env):
    result = runner.invoke(cli, ["log", "x", "-t", "ghost"])
    assert result.exit_code == 1
    assert "work" in result.output


def test_tenant_add_with_fields(env):
    result = runner.invoke(cli, ["tenant", "add", "side", "--name", "Side",
                                 "-f", "repo:text", "-f", "phase:select:spike|build|ship"])
    assert result.exit_code == 0
    assert "created" in result.output

    ok = runner.invoke(cli, ["log", "scaffolded it", "-t", "side", "-s", "phase=build"])
    assert ok.exit_code == 0
    bad = runner.invoke(cli, ["log", "x", "-t", "side", "-s", "phase=done"])
    assert bad.exit_code == 1


def test_tenant_list_shows_options(env):
    result = runner.invoke(cli, ["tenant", "list"])
    assert "work" in result.output
    assert "done" in result.output


def test_search_finds_entries(env):
    runner.invoke(cli, ["log", "pgvector recall tuning", "-t", "learning"])
    result = runner.invoke(cli, ["search", "pgvector"])
    assert "pgvector recall tuning" in result.output


def test_stats_reports_totals(env):
    runner.invoke(cli, ["log", "a", "-t", "work", "-m", "60", "-s", "project=prr"])
    runner.invoke(cli, ["log", "b", "-t", "work", "-m", "30", "-s", "project=prr"])
    result = runner.invoke(cli, ["stats", "-t", "work"])
    assert "1h 30m" in result.output
    assert "prr" in result.output


def test_export_emits_markdown(env):
    runner.invoke(cli, ["log", "wrote the export", "-t", "work", "--day", "2026-09-10"])
    result = runner.invoke(cli, ["export", "-t", "work"])
    assert "# Daybook" in result.output
    assert "2026-09-10" in result.output


def test_rm_requires_confirmation(env):
    runner.invoke(cli, ["log", "delete me", "-t", "work"])
    declined = runner.invoke(cli, ["rm", "1"], input="n\n")
    assert declined.exit_code == 1
    assert "delete me" in runner.invoke(cli, ["today"]).output

    accepted = runner.invoke(cli, ["rm", "1"], input="y\n")
    assert accepted.exit_code == 0
    assert "delete me" not in runner.invoke(cli, ["today"]).output


def test_week_spans_multiple_days(env):
    runner.invoke(cli, ["log", "older", "-t", "work", "--day", "2026-09-01"])
    runner.invoke(cli, ["log", "recent", "-t", "work"])
    result = runner.invoke(cli, ["week", "-n", "3"])
    assert "recent" in result.output
    assert "older" not in result.output


def test_where_prints_db_path(env):
    result = runner.invoke(cli, ["where"])
    assert "cli.db" in result.output
