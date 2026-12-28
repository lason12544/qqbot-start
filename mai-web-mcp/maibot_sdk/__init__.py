"""Minimal maibot_sdk shim.

The original plugin.py is written for the MaiBot plugin host.  We do not run
MaiBot here; this shim only provides the decorators/base classes it imports so
that the MCP adapter can import and call the original lookup functions without
modifying plugin.py.
"""


def Field(default=None, *, default_factory=None, description=None, **kwargs):
    if default_factory is not None:
        try:
            return default_factory()
        except Exception:
            return default
    return default


class PluginConfigBase:
    pass


class MaiBotPlugin:
    pass


def _noop_decorator(*args, **kwargs):
    def decorate(fn):
        return fn
    return decorate


# @Tool(...) / @Command(...) are only metadata in MaiBot; the adapter exposes
# the tools to MCP directly, so no-op decorators are enough.
Tool = _noop_decorator
Command = _noop_decorator
