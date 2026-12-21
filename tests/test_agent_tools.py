"""Tests for the agent-facing tool layer and the optional MCP server."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from generate_fixtures import generate_fixtures
from sourcelint import agent_tools


@pytest.fixture(scope="module")
def fixtures_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("agent") / "fixtures"
    generate_fixtures(d)
    return d


def test_scan_source_data_summary_and_truncation(fixtures_dir: Path) -> None:
    out = agent_tools.scan_source_data(str(fixtures_dir), max_findings=2)
    assert out["ok"] is True
    assert sum(out["summary"].values()) >= 2
    assert len(out["findings"]) == 2 and out["findings_truncated"] is True
    # most severe first, with readable locations and redacted evidence
    sev = [f["severity"] for f in out["findings"]]
    assert sev == sorted(sev, key=["high", "warn", "info"].index)
    assert all("location_text" in f for f in out["findings"])
    assert all(f.get("evidence") in (None, "[redacted - rerun with --show-values]") for f in out["findings"])
    assert "review@sourcelint.com" in out["presentation_guidance"]
    json.dumps(out)  # must be JSON-serialisable for MCP transport


def test_scan_source_data_preset_and_validation(fixtures_dir: Path) -> None:
    out = agent_tools.scan_source_data(str(fixtures_dir), preset="Nature", max_findings=0)
    assert out["ok"] and out["preset"]["key"] == "nature" and len(out["preset"]["checklist"]) == 6
    assert agent_tools.scan_source_data("does/not/exist.xlsx")["ok"] is False
    assert agent_tools.scan_source_data(str(fixtures_dir), preset="lancet")["ok"] is False
    assert agent_tools.scan_source_data(str(fixtures_dir), scale_min=1)["ok"] is False


def test_rules_and_report_tools(fixtures_dir: Path, tmp_path: Path) -> None:
    rules = agent_tools.list_rules()["rules"]
    assert {"SL-DUP-001", "SL-STAT-006", "SL-PRESET-002"} <= {r["rule_id"] for r in rules}
    assert agent_tools.explain_rule("sl-stat-005")["title"].startswith("GRIMMER")
    assert agent_tools.explain_rule("SL-NOPE")["ok"] is False

    rep = agent_tools.write_report_file(str(fixtures_dir), str(tmp_path / "r.html"), preset="cell")
    assert rep["ok"] and Path(rep["report_path"]).read_text(encoding="utf-8").startswith("<!DOCTYPE html")
    assert agent_tools.write_report_file(str(fixtures_dir), str(tmp_path / "r.x"), format="docx")["ok"] is False


def test_mcp_server_registers_tools() -> None:
    pytest.importorskip("mcp")
    from sourcelint.mcp_server import build_server

    server = build_server()
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {"scan_source_data", "list_rules", "explain_rule", "write_report"}


def test_mcp_main_version_flag(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from sourcelint import __version__
    from sourcelint.mcp_server import main

    monkeypatch.setattr(sys, "argv", ["sourcelint-mcp", "--version"])
    assert main() == 0
    assert __version__ in capsys.readouterr().out
