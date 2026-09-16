"""PyInstaller runtime hook replacing excluded converters with stubs.

The network-capable converters are excluded from the package, but
``markitdown/converters/__init__.py`` imports every converter unconditionally, so their absence
would prevent the library from importing at all.

This hook runs before any application code and installs stub modules in their place, so that:

* the real converter code is genuinely absent from the distributed package, which can be
  confirmed by inspecting the installed directory;
* the library imports successfully;
* any attempt to construct one of these converters raises immediately.

This is stronger than shipping the real code and declining to register it.
"""

from __future__ import annotations

import sys
import types
from typing import Any, NoReturn

#: Excluded module mapped to the names ``markitdown.converters.__init__`` imports from it.
_BLOCKED: dict[str, tuple[str, ...]] = {
    "markitdown.converters._wikipedia_converter": ("WikipediaConverter",),
    "markitdown.converters._youtube_converter": ("YouTubeConverter",),
    "markitdown.converters._bing_serp_converter": ("BingSerpConverter",),
    "markitdown.converters._audio_converter": ("AudioConverter",),
    "markitdown.converters._doc_intel_converter": (
        "DocumentIntelligenceConverter",
        "DocumentIntelligenceFileType",
    ),
    "markitdown.converters._cu_converter": (
        "ContentUnderstandingConverter",
        "ContentUnderstandingFileType",
    ),
}

#: Attribute marking a stub, so the self-check can confirm the real code is absent.
STUB_MARKER = "_markitdown_gui_stub"

_REASON = (
    "This converter is deliberately excluded from MarkItDown GUI because it transmits data "
    "off this machine. All processing in this application is local."
)


def _make_stub(name: str) -> type:
    """Build a stub class that refuses construction.

    Args:
        name: Name of the excluded class.

    Returns:
        A class whose construction raises :class:`RuntimeError`.
    """

    def _refuse(*_args: Any, **_kwargs: Any) -> NoReturn:  # noqa: ANN401
        message = f"{name} is not available. {_REASON}"
        raise RuntimeError(message)

    return type(
        name,
        (),
        {
            "__init__": _refuse,
            "__new__": _refuse,
            "__doc__": f"Excluded stub for {name}. {_REASON}",
            STUB_MARKER: True,
        },
    )


def _install_stubs() -> None:
    """Replace every excluded module in :data:`sys.modules` with a stub."""
    for module_name, symbols in _BLOCKED.items():
        module = types.ModuleType(module_name)
        module.__doc__ = f"Excluded stub module. {_REASON}"
        setattr(module, STUB_MARKER, True)
        for symbol in symbols:
            setattr(module, symbol, _make_stub(symbol))
        sys.modules[module_name] = module


_install_stubs()
