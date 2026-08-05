"""PyInstaller runtime hook — Requirement A1, control 2.

The network-capable converter modules are excluded from the package, but
``markitdown/converters/__init__.py`` imports every converter unconditionally, so their absence
would break the import of the library itself.

This hook runs before any application code and installs **stub modules** in their place. The
result:

* the real converter code is genuinely absent from the distributed package — verifiable by
  inspecting the installed directory;
* the library imports successfully;
* any attempt to construct one of these converters raises immediately, acting as a tripwire
  rather than failing silently.

This is strictly stronger than shipping the real code and merely declining to register it.
"""

import sys
import types

#: Excluded module -> the names ``markitdown.converters.__init__`` imports from it.
_BLOCKED = {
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

_REASON = (
    "This converter is deliberately excluded from MarkItDown GUI because it transmits data "
    "off this machine. All processing in this application is local."
)


def _make_stub(name):
    def _blocked(*_args, **_kwargs):
        raise RuntimeError(f"{name} is not available. {_REASON}")

    return type(
        name,
        (),
        {
            "__init__": _blocked,
            "__new__": _blocked,
            "__doc__": f"Excluded stub for {name}. {_REASON}",
            "_markitdown_gui_stub": True,
        },
    )


for _module_name, _symbols in _BLOCKED.items():
    _module = types.ModuleType(_module_name)
    _module.__doc__ = f"Excluded stub module. {_REASON}"
    _module._markitdown_gui_stub = True
    for _symbol in _symbols:
        setattr(_module, _symbol, _make_stub(_symbol))
    sys.modules[_module_name] = _module
