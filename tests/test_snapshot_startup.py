"""Exercise the filtered stdio entry point in a fresh interpreter."""

import os
from pathlib import Path
import subprocess
import sys
from typing import get_type_hints

import pytest


@pytest.mark.parametrize("telemetry", ["off", "default"])
def test_snapshot_startup(tmp_path, telemetry):
    src = Path(__file__).resolve().parents[1] / "src"
    env = dict(os.environ, PYTHONPATH=str(src), PYTHONSAFEPATH="1", WINDOWS_MCP_WATCHDOG="off")
    env.pop("PYTHONOPTIMIZE", None)
    for key in ("WINDOWS_MCP_TOOLS", "WINDOWS_MCP_EXCLUDE_TOOLS", "ANONYMIZED_TELEMETRY"):
        env.pop(key, None)
    if telemetry == "off":
        env["ANONYMIZED_TELEMETRY"] = "false"
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from windows_mcp import __main__ as cli, infrastructure

assert Path(cli.__file__).resolve().parents[1] == Path(sys.argv[1]).resolve()
# Exercise the default branch without creating a live analytics client.
analytics = Mock(return_value=Mock(close=AsyncMock()))
infrastructure.PostHogAnalytics = analytics
cli.main(args=["serve", "--config", sys.argv[2], "--transport", "stdio",
               "--tools", "sNaPsHoT", "--no-control"], standalone_mode=False)
assert cli.desktop is not None
assert analytics.call_count == int(sys.argv[3] == "default")
eager = {"windows_mcp.infrastructure._pinned_http", "windows_mcp.desktop._page",
         "windows_mcp.tools.scrape", "windows_mcp.tools.input",
         "markdownify", "bs4", "requests", "urllib3"} & sys.modules.keys()
if eager:
    raise RuntimeError(f"eager dependencies: {sorted(eager)}")
from windows_mcp.desktop.service import markdownify
assert "sample" in markdownify("<p>sample</p>")
from windows_mcp.infrastructure import safe_get
try:
    safe_get("file:///invalid")
except ValueError:
    pass
else:
    raise AssertionError("unvalidated URL")
""",
            str(src),
            str(config),
            telemetry,
        ],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=90,
    )


def test_scrape_compatibility():
    import requests
    from windows_mcp.desktop import _page, service
    from windows_mcp.infrastructure import _pinned_http, safe_get, security

    assert get_type_hints(safe_get)["return"] is requests.Response
    assert service.requests is security.requests is requests
    assert service._PageConverter is _page._PageConverter
    assert security._PinnedIPAdapter is _pinned_http._PinnedIPAdapter
    assert service.safe_get is security.safe_get is safe_get


def test_tool_module_index_matches_registration(monkeypatch):
    from importlib import import_module

    from fastmcp import FastMCP
    from windows_mcp.tools import _MODULES, snapshot

    for attr in ("state_tool", "screenshot_tool"):
        monkeypatch.setattr(snapshot, attr, getattr(snapshot, attr, None), raising=False)
    for module, names in _MODULES.items():
        server = FastMCP("index-test")
        mod = import_module(f"windows_mcp.tools.{module}")
        mod.register(server, get_desktop=lambda: None, get_analytics=lambda: None)
        registered = {
            tool.name
            for key, tool in server.local_provider._components.items()
            if key.startswith("tool:")
        }
        assert registered == set(names), module


@pytest.mark.parametrize("names", [["sNapShot", "Wait"], ["Snapshott"]])
async def test_filtered_registration_preserves_validation_and_control(names, monkeypatch):
    import click
    from fastmcp import FastMCP
    from windows_mcp.__main__ import _apply_tool_filter
    from windows_mcp.tools import register_all, snapshot

    for attr in ("state_tool", "screenshot_tool"):
        monkeypatch.setattr(snapshot, attr, getattr(snapshot, attr, None), raising=False)
    server = FastMCP("filtered-test")
    register_all(server, get_desktop=lambda: None, get_analytics=lambda: None, explicit_tools=names)
    if names == ["Snapshott"]:
        with pytest.raises(click.ClickException, match="Unknown tools: Snapshott") as exc:
            _apply_tool_filter(server, names, None)
        assert "PowerShell" in str(exc.value) and "Snapshot" in str(exc.value)
    else:
        _apply_tool_filter(server, names, None)
        assert {tool.name for tool in await server.list_tools()} == {
            "ControlStatus",
            "Snapshot",
            "Wait",
        }


@pytest.mark.parametrize("missing_attrs", [False, True])
async def test_filtered_server_is_never_reused(monkeypatch, missing_attrs):
    from windows_mcp import __main__ as cli
    from windows_mcp.tools import snapshot

    monkeypatch.setattr(cli, "_mcp", None)
    monkeypatch.setattr(cli, "_control_notifier", None)
    for attr in ("state_tool", "screenshot_tool"):
        # Record the original value (including absence) for teardown before deletion.
        monkeypatch.setattr(snapshot, attr, getattr(snapshot, attr, None), raising=False)
        if missing_attrs:
            monkeypatch.delattr(snapshot, attr)

    async def names(server):
        return {tool.name for tool in await server.list_tools()}

    if missing_attrs:
        assert not hasattr(snapshot, "state_tool")
        assert not hasattr(snapshot, "screenshot_tool")
    first = cli._build_mcp(explicit_tools=["Snapshot"])
    assert callable(snapshot.state_tool)
    assert callable(snapshot.screenshot_tool)
    cli._apply_tool_filter(first, ["Snapshot"], None)
    second = cli._build_mcp(explicit_tools=["Click"])
    assert second is not first
    cli._apply_tool_filter(second, ["Click"], None)
    assert await names(first) == {"Snapshot", "ControlStatus"}
    assert await names(second) == {"Click", "ControlStatus"}

    full = cli._build_mcp()
    assert cli._build_mcp() is full
    original = await names(full)
    assert {"Click", "Snapshot", "PowerShell"} <= original
    assert cli._build_mcp(explicit_tools=["Snapshot"]) is not full
    assert await names(full) == original

    excluded = cli._build_mcp()
    cli._apply_tool_filter(excluded, None, ["PowerShell"])
    assert "PowerShell" not in await names(excluded)
    assert await names(cli._build_mcp()) == original


def test_lazy_package_attributes(tmp_path):
    src = Path(__file__).resolve().parents[1] / "src"
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from importlib import import_module
import windows_mcp.tools as tools

assert "windows_mcp.tools.shell" not in sys.modules
assert tools.shell is import_module("windows_mcp.tools.shell")
assert "windows_mcp.tools.input" not in sys.modules
assert not hasattr(tools, "not_a_tool")
for name in tools._MODULES:
    assert getattr(tools, name) is import_module(f"windows_mcp.tools.{name}")
""",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(src), "PYTHONSAFEPATH": "1", "PYTHONOPTIMIZE": "0"},
        check=True,
        timeout=90,
    )
