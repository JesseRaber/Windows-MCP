"""Snapshot should not wait on deliberately omitted or unresponsive providers."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from windows_mcp.desktop import service
from windows_mcp.tree import cache_utils
from windows_mcp.uia import UIATimeoutError


def foreground(monkeypatch, handles):
    desktop = service.Desktop.__new__(service.Desktop)
    monkeypatch.setattr(service.win32process, "GetWindowThreadProcessId", lambda hwnd: (1, 42))
    monkeypatch.setattr(service.win32gui, "GetAncestor", lambda hwnd, flag: 0)
    monkeypatch.setattr(service.win32gui, "GetWindow", lambda hwnd, flag: 0)
    current = iter(handles)
    monkeypatch.setattr(service.uia, "GetForegroundWindow", lambda: next(current))
    monkeypatch.setattr(service, "is_host_window", lambda h: False)
    monkeypatch.setenv("WINDOWS_MCP_EXCLUDE_PROCESSES", " Other.exe, OMIT.exe ")
    monkeypatch.setattr(service, "_window_process_name", lambda h: "omit.EXE" if h == 7 else None)
    desktop.get_window_from_element_handle = Mock(
        return_value=SimpleNamespace(ClassName="app", NativeWindowHandle=8)
    )
    wait = Mock()
    monkeypatch.setattr(service, "sleep", wait)
    return desktop, wait


def test_excluded_foreground_is_not_a_transient_focus_loss(monkeypatch):
    desktop, wait = foreground(monkeypatch, [7, 7])
    assert desktop.get_active_window([]) is None
    desktop.get_window_from_element_handle.assert_not_called()
    wait.assert_not_called()
    assert desktop.get_foreground_host_window() is None


def test_transient_null_still_retries(monkeypatch):
    desktop, wait = foreground(monkeypatch, [0, 8])
    window = listed_window()
    assert desktop.get_active_window([window]) is window
    desktop.get_window_from_element_handle.assert_called_once_with(8)
    wait.assert_called_once()


def test_cache_timeout_reaches_the_window_retry_policy():
    node = Mock()
    node.BuildUpdatedCache.side_effect = UIATimeoutError(-2147023436)
    with pytest.raises(UIATimeoutError):
        cache_utils.CachedControlHelper.build_cached_control(node, Mock())
    node.BuildUpdatedCache.assert_called_once()


def test_other_cache_failures_still_allow_uncached_access():
    node = Mock()
    node.BuildUpdatedCache.side_effect = RuntimeError("no cache")
    assert cache_utils.CachedControlHelper.build_cached_control(node, Mock()) is node


def test_last_retry_accepts_new_focus(monkeypatch):
    desktop, wait = foreground(monkeypatch, [0, 0, 8])
    window = listed_window()
    assert desktop.get_active_window([window]) is window
    assert wait.call_count == 2


def test_timeout_fallback_cannot_return_an_excluded_browser(monkeypatch):
    desktop, wait = foreground(monkeypatch, [8])
    monkeypatch.setattr(service.win32gui, "GetAncestor", lambda hwnd, flag: 7)
    desktop.get_window_from_element_handle.side_effect = UIATimeoutError(-2147023436)
    assert (
        desktop.get_active_window([SimpleNamespace(handle=7, is_browser=True, process_id=42)])
        is None
    )
    wait.assert_not_called()


@pytest.mark.parametrize("stage", ["cache", "scroll"])
def test_provider_timeout_skips_window_without_retry(monkeypatch, stage):
    from _ctypes import COMError
    from types import MethodType

    from windows_mcp.tree import service as walker
    from windows_mcp.tree.budget import TreeElementBudget
    from windows_mcp.uia import Control

    tree = walker.Tree.__new__(walker.Tree)
    tree.desktop = SimpleNamespace(is_window_browser=lambda node: False)
    tree.element_budget = TreeElementBudget(500)
    stalled = COMError(-2147023436, "test", (None, None, None, 0, None))
    cached = SimpleNamespace(
        CachedIsOffscreen=False,
        CachedControlTypeName="PaneControl",
        GetCachedPropertyValue=lambda prop: (42,),
        Element=Mock(),
        _supportedPatterns={},
    )
    cached.GetCachedPattern = MethodType(Control.GetCachedPattern, cached)
    cached.GetPattern = MethodType(Control.GetPattern, cached)
    cached.Element.GetCurrentPattern.side_effect = stalled
    node = SimpleNamespace(
        ClassName="Test", Name="Test", BoundingRectangle=Mock(), BuildUpdatedCache=Mock()
    )
    if stage == "cache":
        node.BuildUpdatedCache.side_effect = stalled
    else:
        node.BuildUpdatedCache.return_value = cached
    monkeypatch.setattr(walker, "ControlFromHandle", lambda handle: node)
    monkeypatch.setattr(walker, "is_host_window", lambda handle: False)
    monkeypatch.setattr(walker, "_excluded_process_names", set)
    monkeypatch.setattr(walker.win32gui, "IsWindow", lambda handle: True)
    monkeypatch.setattr(walker.CacheRequestFactory, "create_tree_traversal_cache", SimpleNamespace)
    sleep = Mock()
    monkeypatch.setattr(walker, "sleep", sleep)
    assert tree.get_window_wise_nodes([1], active_window_flag=False)[3] == [1]
    node.BuildUpdatedCache.assert_called_once()
    assert cached.Element.GetCurrentPattern.call_count == int(stage == "scroll")
    sleep.assert_not_called()


def test_unavailable_scroll_pattern_is_still_optional():
    from _ctypes import COMError

    from windows_mcp.uia import Control, PatternId

    node = SimpleNamespace(Element=Mock())
    node.Element.GetCurrentPattern.side_effect = COMError(
        -2147467262, "test", (None, None, None, 0, None)
    )
    assert Control.GetPattern(node, PatternId.ScrollPattern) is None


def listed_window():
    return service.Window(
        name="Example",
        is_browser=False,
        depth=0,
        status=service.Status.NORMAL,
        bounding_box=Mock(),
        handle=8,
        process_id=42,
    )


@pytest.mark.parametrize(
    "owner,pid,cls", [(0, 42, "App"), (9, 42, "App"), (0, 43, "App"), (0, 42, "Progman")]
)
def test_reuse_only_a_matching_unowned_app(monkeypatch, owner, pid, cls):
    desktop, wait = foreground(monkeypatch, [8])
    monkeypatch.setattr(service.win32gui, "GetAncestor", lambda hwnd, flag: hwnd)
    monkeypatch.setattr(service.win32gui, "GetWindow", lambda hwnd, flag: owner)
    monkeypatch.setattr(service.win32gui, "GetClassName", lambda hwnd: cls)
    monkeypatch.setattr(service.win32process, "GetWindowThreadProcessId", lambda hwnd: (1, pid))
    window = listed_window()
    desktop.get_window_from_element_handle.return_value.ClassName = cls
    desktop.get_window_from_element_handle.return_value.ProcessId = pid
    control = desktop.get_window_from_element_handle.return_value
    control.NativeWindowHandle = 8
    control.Name = "Example"
    control.BoundingRectangle = Mock(left=1, top=2, right=101, bottom=202)
    control.BoundingRectangle.width.return_value = 100
    control.BoundingRectangle.height.return_value = 200
    desktop.is_window_browser = lambda node: False
    desktop.get_window_status = lambda node: service.Status.NORMAL
    result = desktop.get_active_window([window])
    if pid != 42:
        assert result is not window and result.process_id == pid
    if owner or pid != 42 or cls == "Progman":
        desktop.get_window_from_element_handle.assert_called_once_with(8)
    else:
        desktop.get_window_from_element_handle.assert_not_called()
        assert result is window
    wait.assert_not_called()


def test_unlisted_foreground_reads_live_rectangle_once(monkeypatch):
    from unittest.mock import PropertyMock

    desktop, wait = foreground(monkeypatch, [8])
    rect = Mock(left=1, top=2, right=101, bottom=202)
    rect.width.return_value = 100
    rect.height.return_value = 200
    control = Mock(ClassName="App", NativeWindowHandle=8, Name="Example", ProcessId=42)
    read = PropertyMock(return_value=rect)
    type(control).BoundingRectangle = read
    desktop.get_window_from_element_handle.return_value = control
    desktop.is_window_browser = lambda node: False
    desktop.get_window_status = lambda node: service.Status.NORMAL
    assert desktop.get_active_window([]).bounding_box.width == 100
    read.assert_called_once()


@pytest.mark.parametrize("pid", [42, 43])
def test_browser_timeout_rechecks_process(monkeypatch, pid):
    desktop, wait = foreground(monkeypatch, [8, 8])
    window = listed_window()
    window.is_browser = True
    monkeypatch.setattr(service.win32process, "GetWindowThreadProcessId", lambda hwnd: (1, pid))
    desktop.get_window_from_element_handle.side_effect = UIATimeoutError(-2147023436)
    assert desktop.get_active_window([window]) is (window if pid == 42 else None)
    wait.assert_not_called()


@pytest.mark.parametrize("host", [True, False])
def test_resolved_parent_is_filtered(monkeypatch, host):
    desktop, wait = foreground(monkeypatch, [9, 9])
    parent = 10 if host else 7
    monkeypatch.setattr(service, "is_host_window", lambda hwnd: hwnd == 10)
    desktop.get_window_from_element_handle.return_value.NativeWindowHandle = parent
    window = listed_window()
    window.handle = parent
    assert desktop.get_foreground_window() is None
    assert desktop.get_active_window([window]) is None
    wait.assert_not_called()


@pytest.mark.parametrize("handles", [[0, 0, 0], [9, 0, 0]])
def test_exhausted_focus_does_not_reread_or_sleep(monkeypatch, handles):
    desktop, wait = foreground(monkeypatch, handles)
    error = Mock()
    monkeypatch.setattr(service.logger, "error", error)
    desktop.get_window_from_element_handle.side_effect = RuntimeError("transient")
    assert desktop.get_active_window([listed_window()]) is None
    assert wait.call_count == 2
    error.assert_not_called()


def test_owned_browser_fallback_uses_original_sample(monkeypatch):
    desktop, wait = foreground(monkeypatch, [9])
    window = listed_window()
    window.is_browser = True
    monkeypatch.setattr(service.win32gui, "GetAncestor", lambda hwnd, flag: 8)
    desktop.get_window_from_element_handle.side_effect = UIATimeoutError(-2147023436)
    assert desktop.get_active_window([window]) is window
    wait.assert_not_called()


def test_resolved_uia_identity_can_differ_from_frame_pid(monkeypatch):
    desktop, wait = foreground(monkeypatch, [8])
    monkeypatch.setattr(service.win32process, "GetWindowThreadProcessId", lambda hwnd: (1, 43))
    desktop.get_window_from_element_handle.return_value.ProcessId = 42
    window = listed_window()
    assert desktop.get_active_window([window]) is window


def test_foreground_override(monkeypatch):
    desktop, wait = foreground(monkeypatch, [])
    window = listed_window()
    desktop.get_foreground_window = Mock(
        return_value=SimpleNamespace(ClassName="App", NativeWindowHandle=8, ProcessId=42)
    )
    assert desktop.get_active_window([window]) is window
    desktop.get_foreground_window.assert_called_once_with()


def test_dom_timeout_is_not_an_absent_scrollbar():
    from windows_mcp.tree.service import Tree

    node = Mock()
    node.GetCachedPattern.side_effect = UIATimeoutError(-2147023436)
    with pytest.raises(UIATimeoutError):
        Tree._build_dom_node(node, Mock())


@pytest.mark.parametrize("pattern", ["TextPattern", "ValuePattern", "WindowPattern"])
def test_other_pattern_timeouts_propagate(pattern):
    from _ctypes import COMError
    from windows_mcp.uia import Control, PatternId

    node = SimpleNamespace(Element=Mock())
    node.Element.GetCurrentPattern.side_effect = COMError(
        -2147023436, "test", (None, None, None, 0, None)
    )
    with pytest.raises(COMError):
        Control.GetPattern(node, getattr(PatternId, pattern))


def test_class_foreground_override_avoids_native_reads(monkeypatch):
    desktop, wait = foreground(monkeypatch, [])
    window = listed_window()
    ctrl = SimpleNamespace(ClassName="App", NativeWindowHandle=8, ProcessId=42)
    monkeypatch.setattr(service.Desktop, "get_foreground_window", lambda self: ctrl)
    native = Mock(return_value=False)
    monkeypatch.setattr(service, "is_host_window", native)
    monkeypatch.setattr(service, "_excluded_window_process", native)
    monkeypatch.setattr(service, "_same_window_process", native)
    assert desktop.get_active_window([window]) is window
    native.assert_not_called()
