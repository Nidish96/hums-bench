"""Plug-in registry for indicators and ML models.

Built-ins register themselves on import. User plug-ins are plain ``.py`` files placed in
any folder listed in the project's *plugin directories* (default: ``./plugins``); every
class decorated with :func:`register_indicator` / :func:`register_model` becomes available
in the GUI's "Add indicator" / "Add model" dialogs. Use *Tools ▸ Reload plug-ins* after
editing a plug-in file — no restart needed.
"""
from __future__ import annotations

import importlib.util
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

INDICATORS: Dict[str, type] = {}
MODELS: Dict[str, type] = {}
PLUGIN_SOURCES: Dict[str, str] = {}   # type_id -> file it came from ("built-in" for ours)


@dataclass
class Param:
    """Describes one user-editable parameter. The GUI builds its editor from this."""
    name: str
    default: Any = 0.0
    label: str = ""
    kind: str = "float"            # float | int | str | bool | choice | file
    unit: str = ""
    choices: Sequence[str] = field(default_factory=tuple)
    help: str = ""
    minimum: float = -1e12
    maximum: float = 1e12

    @property
    def title(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()


def _register(table: Dict[str, type], cls: type) -> type:
    tid = getattr(cls, "type_id", None)
    if not tid:
        raise ValueError(f"{cls.__name__} needs a class attribute 'type_id'")
    table[tid] = cls
    mod = sys.modules.get(cls.__module__)
    src = getattr(mod, "__file__", "") or ""
    PLUGIN_SOURCES[tid] = "built-in" if cls.__module__.startswith("hums.") else src
    return cls


def register_indicator(cls: type) -> type:
    """Class decorator: make an :class:`~hums.indicators.base.Indicator` available."""
    return _register(INDICATORS, cls)


def register_model(cls: type) -> type:
    """Class decorator: make a :class:`~hums.models.base.ModelPlugin` available."""
    return _register(MODELS, cls)


def load_builtins() -> None:
    import hums.indicators.builtin  # noqa: F401
    import hums.indicators.machinery  # noqa: F401
    import hums.models.examples     # noqa: F401


def load_plugins(dirs: List[str], base: Optional[Path] = None) -> List[Tuple[str, str]]:
    """Import every ``*.py`` in ``dirs`` (files starting with ``_`` are skipped).

    Returns a list of (file, error message) for plug-ins that failed to import; working
    plug-ins are registered as a side effect. Re-importing a file replaces its classes.
    """
    errors: List[Tuple[str, str]] = []
    for d in dirs:
        p = Path(d)
        if not p.is_absolute() and base is not None:
            p = base / p
        if not p.is_dir():
            continue
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))      # allow helper modules next to plug-ins
        for f in sorted(p.glob("*.py")):
            if f.name.startswith("_"):
                continue
            modname = f"hums_plugin_{f.stem}"
            try:
                spec = importlib.util.spec_from_file_location(modname, f)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[modname] = mod
                spec.loader.exec_module(mod)
            except Exception:
                errors.append((str(f), traceback.format_exc(limit=3)))
    return errors
