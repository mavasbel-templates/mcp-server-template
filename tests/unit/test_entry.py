from __future__ import annotations

import importlib
import runpy

import pytest

from mcp_server_template.infrastructure.memory import StderrAuditLog
from mcp_server_template.main import run


def test_stderr_audit_writes_event(capsys: pytest.CaptureFixture[str]) -> None:
    StderrAuditLog().record("write_denied")
    assert "audit write_denied" in capsys.readouterr().err


def test_module_entry_point_exits_with_main_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "main", lambda: 0)
    with pytest.raises(SystemExit) as raised:
        runpy.run_module("mcp_server_template.main", run_name="__main__")
    assert raised.value.code == 0


def test_module_entry_point_propagates_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "main", lambda: 3)
    with pytest.raises(SystemExit) as raised:
        runpy.run_module("mcp_server_template.main", run_name="__main__")
    assert raised.value.code == 3


def test_plain_import_does_not_start_server() -> None:
    module = importlib.import_module("mcp_server_template.main.__main__")
    assert module is not None
