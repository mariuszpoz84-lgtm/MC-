"""Pomysł #11: Rejestr Windows jako VFS (reg://HKCU/...)
Pomysł #15: Przeglądarka JSON / XML / TOML jako drzewa VFS (klucze/tablice = katalogi).
"""

from __future__ import annotations

import errno
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from mc.vfs import VFSEntry

if sys.platform == "win32":
    import winreg
else:
    winreg = None

try:
    import tomllib
except ImportError:
    tomllib = None


# =============================================================================
#  #11: Rejestr Windows jako VFS (reg://)
# =============================================================================

_REG_ROOTS = {
    "HKEY_CURRENT_USER": getattr(winreg, "HKEY_CURRENT_USER", None),
    "HKEY_LOCAL_MACHINE": getattr(winreg, "HKEY_LOCAL_MACHINE", None),
    "HKEY_CLASSES_ROOT": getattr(winreg, "HKEY_CLASSES_ROOT", None),
    "HKEY_USERS": getattr(winreg, "HKEY_USERS", None),
    "HKEY_CURRENT_CONFIG": getattr(winreg, "HKEY_CURRENT_CONFIG", None),
}

_REG_TYPE_NAMES = {
    getattr(winreg, "REG_SZ", 1): "REG_SZ",
    getattr(winreg, "REG_EXPAND_SZ", 2): "REG_EXPAND_SZ",
    getattr(winreg, "REG_BINARY", 3): "REG_BINARY",
    getattr(winreg, "REG_DWORD", 4): "REG_DWORD",
    getattr(winreg, "REG_MULTI_SZ", 7): "REG_MULTI_SZ",
    getattr(winreg, "REG_QWORD", 11): "REG_QWORD",
}


class RegistryVFS:
    """Przeglądanie, edycja, wyszukiwanie i eksport (.reg) Rejestru Windows w panelu."""

    scheme = "reg"

    @property
    def label(self) -> str:
        return "reg://"

    @staticmethod
    def _split(inner: str) -> tuple[str, str]:
        clean = inner.strip("/\\").replace("\\", "/")
        if not clean:
            return "", ""
        root, _, sub = clean.partition("/")
        return root.upper(), sub.replace("/", "\\")

    def _open_key(self, inner: str, access: int):
        if winreg is None:
            raise OSError(errno.ENOSYS, "Rejestr jest dostępny tylko w Windows.")
        root_name, sub = self._split(inner)
        hive = _REG_ROOTS.get(root_name)
        if hive is None:
            raise OSError(errno.ENOENT, f"Nieznana gałąź rejestru: {root_name}")
        return winreg.OpenKey(hive, sub, 0, access)

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        if winreg is None:
            return []
        root_name, _ = self._split(inner)
        if not root_name:
            return [VFSEntry(name, True, 0, 0.0, extra="Gałąź rejestru") for name in _REG_ROOTS]
        entries: list[VFSEntry] = []
        with self._open_key(inner, winreg.KEY_READ) as key:
            n_sub, n_val, _ = winreg.QueryInfoKey(key)
            for i in range(n_sub):
                try:
                    sub_name = winreg.EnumKey(key, i)
                    entries.append(VFSEntry(sub_name, True, 0, 0.0, extra="Klucz"))
                except OSError:
                    continue
            for i in range(n_val):
                try:
                    vname, vdata, vtype = winreg.EnumValue(key, i)
                    disp = vname or "(Domyślna)"
                    tname = _REG_TYPE_NAMES.get(vtype, f"TYPE_{vtype}")
                    preview = self._format_value(vdata, vtype)
                    entries.append(VFSEntry(disp, False, len(preview.encode("utf-8")), 0.0,
                                            extra=f"{tname} = {preview[:80]}",
                                            meta=(vname, vdata, vtype)))
                except OSError:
                    continue
        return entries

    @staticmethod
    def _format_value(vdata, vtype: int) -> str:
        if isinstance(vdata, bytes):
            return " ".join(f"{b:02X}" for b in vdata[:64]) + (" ..." if len(vdata) > 64 else "")
        if isinstance(vdata, list):
            return " | ".join(str(x) for x in vdata)
        if vtype in (getattr(winreg, "REG_DWORD", 4), getattr(winreg, "REG_QWORD", 11)) and isinstance(vdata, int):
            return f"{vdata} (0x{vdata:X})"
        return str(vdata)

    def read_bytes(self, inner: str, limit: int = 1024 * 1024) -> bytes:
        folder, _, name = inner.strip("/").rpartition("/")
        val_name = "" if name == "(Domyślna)" else name
        with self._open_key(folder, winreg.KEY_READ) as key:
            vdata, vtype = winreg.QueryValueEx(key, val_name)
        tname = _REG_TYPE_NAMES.get(vtype, str(vtype))
        lines = [
            f"Ścieżka: {folder.replace('/', chr(92))}",
            f"Nazwa:   {name}",
            f"Typ:     {tname}",
            "─" * 50,
            self._format_value(vdata, vtype),
        ]
        return "\n".join(lines).encode("utf-8")

    def create_key(self, inner: str, subkey_name: str):
        root_name, sub = self._split(inner)
        hive = _REG_ROOTS.get(root_name)
        if hive is None:
            raise OSError(errno.EINVAL, "Wejdź najpierw do gałęzi (np. HKEY_CURRENT_USER).")
        full_sub = f"{sub}\\{subkey_name}".lstrip("\\")
        with winreg.CreateKey(hive, full_sub):
            pass

    def set_value(self, inner: str, name: str, value_str: str, vtype_name: str = "REG_SZ"):
        val_name = "" if name == "(Domyślna)" else name
        type_map = {v: k for k, v in _REG_TYPE_NAMES.items()}
        vtype = type_map.get(vtype_name.upper(), winreg.REG_SZ)
        if vtype in (winreg.REG_DWORD, winreg.REG_QWORD):
            val = int(value_str.strip(), 0)
        elif vtype == winreg.REG_BINARY:
            val = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", value_str))
        elif vtype == winreg.REG_MULTI_SZ:
            val = [line for line in value_str.split("|")]
        else:
            val = value_str
        with self._open_key(inner, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, val_name, 0, vtype, val)

    def delete_item(self, inner: str, name: str, is_dir: bool):
        with self._open_key(inner, winreg.KEY_WRITE) as key:
            if is_dir:
                winreg.DeleteKey(key, name)
            else:
                winreg.DeleteValue(key, "" if name == "(Domyślna)" else name)

    def export_reg(self, inner: str, target_file: Path, max_depth: int = 8) -> int:
        """Eksportuje bieżący klucz (i podklucze) do standardowego pliku .reg (UTF-16 LE)."""
        root_name, sub = self._split(inner)
        if not root_name:
            raise ValueError("Wybierz konkretną gałąź/klucz do eksportu.")
        lines = ["Windows Registry Editor Version 5.00", ""]
        count = 0

        def walk(path_inner: str, depth: int):
            nonlocal count
            if depth > max_depth:
                return
            rn, sb = self._split(path_inner)
            full_header = f"{rn}\\{sb}" if sb else rn
            try:
                with self._open_key(path_inner, winreg.KEY_READ) as key:
                    n_sub, n_val, _ = winreg.QueryInfoKey(key)
                    lines.append(f"[{full_header}]")
                    count += 1
                    for i in range(n_val):
                        vname, vdata, vtype = winreg.EnumValue(key, i)
                        lhs = "@" if not vname else '"' + vname.replace("\\", "\\\\").replace('"', '\\"') + '"'
                        if vtype == winreg.REG_SZ:
                            escaped = str(vdata).replace("\\", "\\\\").replace('"', '\\"')
                            lines.append(f'{lhs}="{escaped}"')
                        elif vtype == winreg.REG_DWORD:
                            lines.append(f"{lhs}=dword:{int(vdata):08x}")
                        elif isinstance(vdata, bytes):
                            hexes = ",".join(f"{b:02x}" for b in vdata)
                            lines.append(f"{lhs}=hex:{hexes}")
                    lines.append("")
                    subnames = [winreg.EnumKey(key, i) for i in range(n_sub)]
            except OSError:
                return
            for sn in subnames:
                walk(f"{path_inner}/{sn}", depth + 1)

        walk(inner, 0)
        target_file.write_text("\r\n".join(lines), encoding="utf-16")
        return count

    def search(self, inner: str, needle: str, limit: int = 200) -> list[str]:
        """Wyszukuje nazwy kluczy i wartości pasujące do frazy w bieżącej gałęzi."""
        needle_l = needle.casefold()
        found: list[str] = []

        def walk(path_inner: str, depth: int):
            if len(found) >= limit or depth > 12:
                return
            try:
                with self._open_key(path_inner, winreg.KEY_READ) as key:
                    n_sub, n_val, _ = winreg.QueryInfoKey(key)
                    for i in range(n_val):
                        vname, vdata, vtype = winreg.EnumValue(key, i)
                        if needle_l in vname.casefold() or needle_l in str(vdata).casefold():
                            found.append(f"{path_inner}/{vname or '(Domyślna)'}")
                            if len(found) >= limit:
                                return
                    subnames = [winreg.EnumKey(key, i) for i in range(n_sub)]
            except OSError:
                return
            for sn in subnames:
                sub_path = f"{path_inner}/{sn}"
                if needle_l in sn.casefold():
                    found.append(sub_path)
                walk(sub_path, depth + 1)

        walk(inner, 0)
        return found

    def close(self):
        pass


# =============================================================================
#  #15: Przeglądarka JSON / XML / TOML jako drzewa VFS
# =============================================================================

DATA_TREE_SUFFIXES = (".json", ".xml", ".toml")


def is_data_tree_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in DATA_TREE_SUFFIXES


def _xml_to_dict(elem: ET.Element):
    out: dict = {}
    if elem.attrib:
        out["@attrs"] = dict(elem.attrib)
    text = (elem.text or "").strip()
    children = list(elem)
    if not children:
        if out:
            if text:
                out["#text"] = text
            return out
        return text
    if text:
        out["#text"] = text
    counts: dict[str, int] = {}
    for ch in children:
        tag = ch.tag.rsplit("}", 1)[-1]
        counts[tag] = counts.get(tag, 0) + 1
    seen: dict[str, int] = {}
    for ch in children:
        tag = ch.tag.rsplit("}", 1)[-1]
        if counts[tag] > 1:
            idx = seen.get(tag, 0)
            seen[tag] = idx + 1
            key = f"{tag}[{idx}]"
        else:
            key = tag
        out[key] = _xml_to_dict(ch)
    return out


class DataTreeVFS:
    """Pozwala wejść w plik JSON / XML / TOML jak do katalogu:
    słowniki i listy są podkatalogami, a pola skalarne plikami (F3 podgląd, F5 eksport poddrzewa).
    """

    def __init__(self, file_path: Path):
        self.archive = file_path
        ext = file_path.suffix.lower()
        raw = file_path.read_bytes()
        try:
            if ext == ".json":
                self.root_data = json.loads(raw.decode("utf-8", "replace"))
            elif ext == ".toml":
                if tomllib is None:
                    raise OSError(errno.ENOSYS, "Brak modułu tomllib (wymagany Python 3.11+).")
                self.root_data = tomllib.loads(raw.decode("utf-8", "replace"))
            elif ext == ".xml":
                elem = ET.fromstring(raw)
                tag = elem.tag.rsplit("}", 1)[-1]
                self.root_data = {tag: _xml_to_dict(elem)}
            else:
                raise ValueError(f"Nieobsługiwany format drzewa danych: {ext}")
        except Exception as exc:
            raise OSError(errno.EINVAL, f"Nie można sparsować {file_path.name}: {exc}") from exc

    def _navigate(self, inner: str):
        node = self.root_data
        clean = inner.strip("/")
        if not clean:
            return node
        for seg in clean.split("/"):
            if isinstance(node, dict):
                if seg in node:
                    node = node[seg]
                else:
                    raise OSError(errno.ENOENT, f"Brak klucza: {seg}")
            elif isinstance(node, list):
                m = re.fullmatch(r"\[(\d+)\]", seg)
                idx = int(m.group(1)) if m else (int(seg) if seg.isdigit() else -1)
                if 0 <= idx < len(node):
                    node = node[idx]
                else:
                    raise OSError(errno.ENOENT, f"Brak elementu: {seg}")
            else:
                raise OSError(errno.ENOTDIR, f"Węzeł nie jest kontenerem: {seg}")
        return node

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        node = self._navigate(inner)
        entries: list[VFSEntry] = []
        if isinstance(node, dict):
            for k, v in node.items():
                is_dir = isinstance(v, (dict, list))
                preview = f"({len(v)} elem.)" if is_dir else repr(v)[:60]
                size = len(json.dumps(v, ensure_ascii=False, default=str).encode("utf-8"))
                entries.append(VFSEntry(str(k), is_dir, size, 0.0, extra=preview))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                is_dir = isinstance(v, (dict, list))
                preview = f"({len(v)} elem.)" if is_dir else repr(v)[:60]
                size = len(json.dumps(v, ensure_ascii=False, default=str).encode("utf-8"))
                entries.append(VFSEntry(f"[{i}]", is_dir, size, 0.0, extra=preview))
        return entries

    def read_bytes(self, inner: str, limit: int = 16 * 1024 * 1024) -> bytes:
        node = self._navigate(inner)
        if isinstance(node, (dict, list)):
            text = json.dumps(node, ensure_ascii=False, indent=2, default=str)
        elif isinstance(node, str):
            text = node
        else:
            text = json.dumps(node, ensure_ascii=False, default=str)
        return text.encode("utf-8")[:limit]

    def extract(self, names: list[str], inner_folder: str, target_dir: Path, progress=None) -> list[str]:
        """Eksportuje wybrane klucze/poddrzewa jako pliki .json lub .txt do katalogu docelowego."""
        errors: list[str] = []
        for idx, name in enumerate(names):
            sub_path = f"{inner_folder}/{name}".strip("/")
            try:
                node = self._navigate(sub_path)
                safe_name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(".") or "node"
                if isinstance(node, (dict, list)):
                    out_file = target_dir / f"{safe_name}.json"
                    out_file.write_text(json.dumps(node, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
                else:
                    out_file = target_dir / f"{safe_name}.txt"
                    out_file.write_text(str(node), encoding="utf-8")
            except OSError as exc:
                errors.append(f"{name}: {exc}")
            if progress:
                progress(idx + 1, len(names))
        return errors
