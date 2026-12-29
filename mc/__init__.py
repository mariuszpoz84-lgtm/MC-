"""Rozszerzenia dla programu MC++ (bez zewnętrznych bibliotek)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_HOST_MODULE = None


def register_host(module) -> None:
    """Rejestruje główny moduł MC++.py (nazwa pliku zawiera '+', więc nie można jej importować składnią import)."""
    global _HOST_MODULE
    _HOST_MODULE = module


def host():
    """Zwraca główny moduł MC++.py (ładuje go dynamicznie, jeśli jeszcze nie został zarejestrowany)."""
    global _HOST_MODULE
    if _HOST_MODULE is not None:
        return _HOST_MODULE
    main_mod = sys.modules.get("__main__")
    if main_mod is not None and hasattr(main_mod, "App") and hasattr(main_mod, "fit"):
        _HOST_MODULE = main_mod
        return _HOST_MODULE
    script = Path(__file__).resolve().parent.parent / "MC++.py"
    spec = importlib.util.spec_from_file_location("mcpp_host", script)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mcpp_host"] = mod
    _HOST_MODULE = mod
    spec.loader.exec_module(mod)
    return mod
