"""Tool registration for full and explicitly selected servers."""

from importlib import import_module

# Preserve registration order. A module can register more than one tool.
_MODULES = {
    "control_status": ("ControlStatus",),
    "app": ("App",),
    "display": ("DisplayInventory",),
    "shell": ("PowerShell",),
    "filesystem": ("FileSystem",),
    "snapshot": ("Snapshot", "Screenshot"),
    "input": ("Click", "Type", "Scroll", "Move", "Shortcut", "Wait", "WaitFor"),
    "scrape": ("Scrape",),
    "multi": ("MultiSelect", "MultiEdit"),
    "clipboard": ("Clipboard",),
    "process": ("Process",),
    "notification": ("Notification",),
    "registry": ("Registry",),
}


def __getattr__(name: str):
    """Preserve tools.shell and other package attributes without eager imports."""
    if name in _MODULES:
        return import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def register_all(mcp, *, get_desktop, get_analytics, explicit_tools=None):
    """Avoid constructing FastMCP schemas for modules that will be removed."""
    selected = {name.lower() for name in explicit_tools or ()}
    known = {name.lower() for names in _MODULES.values() for name in names}
    # Unknown names must still report the complete list in _apply_tool_filter.
    if selected and selected <= known:
        selected.add("controlstatus")
    else:
        selected.clear()
    for module, names in _MODULES.items():
        if selected and not any(name.lower() in selected for name in names):
            continue
        mod = import_module(f".{module}", __name__)
        mod.register(mcp, get_desktop=get_desktop, get_analytics=get_analytics)
