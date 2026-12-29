"""Rozszerzone wirtualne systemy plików (VFS):
- Archiwa TAR / TGZ / TBZ2 / TXZ / GZ / BZ2 / XZ (stdlib)
- Zapis/usuwanie/testowanie/hasła w archiwach ZIP
- Archiwa 7z / RAR / ISO (przez opcjonalne 7z.exe lub Windows tar.exe)
- Zdalne VFS: FTP / FTPS (ftplib), SFTP (sftp.exe), WebDAV (http.client)
- Wirtualny panel Kosza Windows (recycle://)
- Wirtualny panel baz SQLite (.sqlite / .sqlite3 / .db)
- Rejestr aktywnych VFS (Ctrl+X A)
"""

from __future__ import annotations

import base64
import bz2
import csv
import errno
import ftplib
import gzip
import http.client
import io
import lzma
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
SINGLE_COMP_SUFFIXES = (".gz", ".bz2", ".xz")
EXT_ARCHIVE_SUFFIXES = (".7z", ".rar", ".iso")
SQLITE_SUFFIXES = (".sqlite", ".sqlite3", ".db")


@dataclass
class VFSEntry:
    name: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    extra: str = ""          # np. oryginalna ścieżka w Koszu albo target linku
    meta: object = None      # wewnętrzne metadane dostawcy


def is_tar_name(name: str) -> bool:
    low = name.lower()
    return any(low.endswith(s) for s in TAR_SUFFIXES)


def is_single_comp_name(name: str) -> bool:
    low = name.lower()
    return not is_tar_name(low) and any(low.endswith(s) for s in SINGLE_COMP_SUFFIXES)


def is_ext_archive_name(name: str) -> bool:
    low = name.lower()
    return any(low.endswith(s) for s in EXT_ARCHIVE_SUFFIXES)


def is_sqlite_file(path: Path) -> bool:
    if not path.is_file() or not any(path.name.lower().endswith(s) for s in SQLITE_SUFFIXES):
        return False
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def is_browsable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    low = path.name.lower()
    if low.endswith(".zip") or is_tar_name(low) or is_single_comp_name(low):
        return True
    if is_ext_archive_name(low) and find_external_archiver() is not None:
        return True
    if is_sqlite_file(path):
        return True
    return False


def find_external_archiver() -> tuple[str, str] | None:
    """Zwraca ('7z', ścieżka) lub ('tar', ścieżka) gdy dostępny zewnętrzny archiwizer."""
    for candidate in ("7z", "7za", r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        found = shutil.which(candidate) if "\\" not in candidate else (candidate if os.path.isfile(candidate) else None)
        if found:
            return ("7z", found)
    tar_exe = shutil.which("tar")
    if tar_exe:
        return ("tar", tar_exe)
    return None


def sanitize_inner(name: str) -> str:
    name = name.replace("\\", "/").strip("/")
    parts = []
    for part in name.split("/"):
        part = re.sub(r'[<>:"|?*\x00-\x1f]', "_", part).strip().rstrip(". ")
        if part and part not in (".", ".."):
            parts.append(part)
    return "/".join(parts)


# =============================================================================
#  Archiwa TAR / GZ / BZ2 / XZ / 7z / RAR / ISO
# =============================================================================

class TarArchiveVFS:
    """Przeglądanie, podgląd, rozpakowywanie i pakowanie archiwów TAR*."""

    def __init__(self, archive: Path):
        self.archive = archive
        self._tree: dict[str, dict[str, tarfile.TarInfo | None]] | None = None
        self._mtime = -1

    def _load_tree(self) -> dict[str, dict[str, tarfile.TarInfo | None]]:
        st = self.archive.stat()
        if self._tree is not None and self._mtime == st.st_mtime_ns:
            return self._tree
        tree: dict[str, dict[str, tarfile.TarInfo | None]] = {"": {}}
        try:
            with tarfile.open(self.archive, "r:*") as tf:
                for member in tf.getmembers():
                    clean = sanitize_inner(member.name)
                    if not clean:
                        continue
                    parts = clean.split("/")
                    for depth, part in enumerate(parts):
                        folder = "/".join(parts[:depth])
                        if depth < len(parts) - 1 or member.isdir():
                            tree[folder][part] = None
                            tree.setdefault("/".join(parts[:depth + 1]), {})
                        else:
                            tree[folder][part] = member
        except (tarfile.TarError, OSError, EOFError, lzma.LZMAError) as exc:
            raise OSError(errno.EINVAL, f"Uszkodzone archiwum TAR: {exc}", str(self.archive)) from exc
        self._tree = tree
        self._mtime = st.st_mtime_ns
        return tree

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        tree = self._load_tree()
        inner = inner.strip("/")
        if inner not in tree:
            raise OSError(errno.ENOENT, "Nie ma takiego katalogu w archiwum", inner)
        result = []
        for name, info in tree[inner].items():
            if info is None:
                result.append(VFSEntry(name, True))
            else:
                result.append(VFSEntry(name, False, info.size, float(info.mtime)))
        return result

    def read_bytes(self, inner: str, limit: int = 32 * 1024 * 1024) -> bytes:
        tree = self._load_tree()
        inner = inner.strip("/")
        folder, _, name = inner.rpartition("/")
        info = tree.get(folder, {}).get(name)
        if info is None:
            raise OSError(errno.ENOENT, "Nie ma takiego pliku w archiwum", inner)
        if info.size > limit:
            raise OSError(errno.EFBIG, "Plik w archiwum jest za duży do podglądu", inner)
        with tarfile.open(self.archive, "r:*") as tf:
            extracted = tf.extractfile(info)
            return extracted.read() if extracted else b""

    def extract(self, names: list[str], inner_folder: str, target_dir: Path, progress=None) -> list[str]:
        tree = self._load_tree()
        inner_folder = inner_folder.strip("/")
        errors: list[str] = []

        def collect(folder: str, name: str, rel: Path, out: list[tuple[tarfile.TarInfo | None, Path]]):
            info = tree.get(folder, {}).get(name)
            if info is None:
                out.append((None, rel))
                sub = f"{folder}/{name}".lstrip("/")
                for child in sorted(tree.get(sub, ())):
                    collect(sub, child, rel / child, out)
            else:
                out.append((info, rel))

        plan: list[tuple[tarfile.TarInfo | None, Path]] = []
        for name in names:
            collect(inner_folder, name, Path(name), plan)
        with tarfile.open(self.archive, "r:*") as tf:
            for idx, (info, rel) in enumerate(plan):
                dest = target_dir / rel
                try:
                    if info is None:
                        dest.mkdir(parents=True, exist_ok=True)
                    else:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        src = tf.extractfile(info)
                        if src is not None:
                            with src, open(dest, "wb") as out_f:
                                shutil.copyfileobj(src, out_f, 1024 * 1024)
                            try:
                                os.utime(dest, (info.mtime, info.mtime))
                            except OSError:
                                pass
                except OSError as exc:
                    errors.append(f"{rel}: {exc}")
                if progress:
                    progress(idx + 1, len(plan))
        return errors


def pack_tar(sources: list[Path], target: Path, compression: str = "gz", tick=None) -> list[str]:
    """Pakuje pliki/katalogi do .tar / .tar.gz / .tar.bz2 / .tar.xz."""
    mode = f"w:{compression}" if compression else "w"
    errors: list[str] = []
    tmp = target.with_name(target.name + ".tmp")
    try:
        with tarfile.open(tmp, mode) as tf:
            for idx, src in enumerate(sources):
                try:
                    tf.add(src, arcname=src.name)
                except OSError as exc:
                    errors.append(f"{src.name}: {exc}")
                if tick:
                    tick(idx + 1, len(sources))
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return errors


class SingleCompressedVFS:
    """Przeglądanie pojedynczo skompresowanych plików .gz / .bz2 / .xz."""

    def __init__(self, archive: Path):
        self.archive = archive
        self.inner_name = archive.stem or "plik"

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        if inner.strip("/"):
            return []
        st = self.archive.stat()
        return [VFSEntry(self.inner_name, False, st.st_size, st.st_mtime)]

    def _opener(self):
        low = self.archive.name.lower()
        if low.endswith(".gz"):
            return gzip.open
        if low.endswith(".bz2"):
            return bz2.open
        return lzma.open

    def read_bytes(self, inner: str, limit: int = 32 * 1024 * 1024) -> bytes:
        with self._opener()(self.archive, "rb") as f:
            data = f.read(limit + 1)
            if len(data) > limit:
                raise OSError(errno.EFBIG, "Plik jest za duży do podglądu", inner)
            return data

    def extract(self, names: list[str], inner_folder: str, target_dir: Path, progress=None) -> list[str]:
        dest = target_dir / self.inner_name
        try:
            with self._opener()(self.archive, "rb") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            if progress:
                progress(1, 1)
            return []
        except (OSError, EOFError, lzma.LZMAError) as exc:
            return [f"{self.inner_name}: {exc}"]


class ExternalArchiveVFS:
    """Obsługa .7z / .rar / .iso przez 7z.exe lub Windows tar.exe."""

    def __init__(self, archive: Path):
        self.archive = archive
        found = find_external_archiver()
        if not found:
            raise OSError(errno.ENOENT, "Brak 7z.exe lub tar.exe do obsługi tego archiwum")
        self.kind, self.exe = found
        self._tree: dict[str, dict[str, tuple[int, float] | None]] | None = None

    def _load_tree(self) -> dict[str, dict[str, tuple[int, float] | None]]:
        if self._tree is not None:
            return self._tree
        tree: dict[str, dict[str, tuple[int, float] | None]] = {"": {}}
        if self.kind == "7z":
            proc = subprocess.run([self.exe, "l", "-slt", str(self.archive)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode != 0:
                raise OSError(errno.EINVAL, f"7z nie może otworzyć archiwum: {proc.stderr.strip()}")
            cur_path, cur_size, cur_dir = "", 0, False
            for line in proc.stdout.splitlines() + [""]:
                if not line.strip():
                    if cur_path:
                        clean = sanitize_inner(cur_path)
                        if clean:
                            parts = clean.split("/")
                            for depth, part in enumerate(parts):
                                folder = "/".join(parts[:depth])
                                if depth < len(parts) - 1 or cur_dir:
                                    tree[folder][part] = None
                                    tree.setdefault("/".join(parts[:depth + 1]), {})
                                else:
                                    tree[folder][part] = (cur_size, 0.0)
                    cur_path, cur_size, cur_dir = "", 0, False
                elif line.startswith("Path = "):
                    cur_path = line[7:].strip()
                elif line.startswith("Size = ") and line[7:].strip().isdigit():
                    cur_size = int(line[7:].strip())
                elif line.startswith("Folder = "):
                    cur_dir = line[9:].strip() == "+"
        else:
            proc = subprocess.run([self.exe, "-tf", str(self.archive)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode != 0:
                raise OSError(errno.EINVAL, f"tar nie może otworzyć archiwum: {proc.stderr.strip()}")
            for line in proc.stdout.splitlines():
                is_dir = line.endswith("/")
                clean = sanitize_inner(line)
                if not clean:
                    continue
                parts = clean.split("/")
                for depth, part in enumerate(parts):
                    folder = "/".join(parts[:depth])
                    if depth < len(parts) - 1 or is_dir:
                        tree[folder][part] = None
                        tree.setdefault("/".join(parts[:depth + 1]), {})
                    else:
                        tree[folder][part] = (0, 0.0)
        self._tree = tree
        return tree

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        tree = self._load_tree()
        inner = inner.strip("/")
        if inner not in tree:
            raise OSError(errno.ENOENT, "Nie ma takiego katalogu w archiwum", inner)
        return [VFSEntry(name, meta is None, meta[0] if meta else 0, meta[1] if meta else 0.0)
                for name, meta in tree[inner].items()]

    def read_bytes(self, inner: str, limit: int = 32 * 1024 * 1024) -> bytes:
        with tempfile.TemporaryDirectory() as td:
            self.extract([inner.rsplit("/", 1)[-1]], inner.rpartition("/")[0], Path(td))
            target = Path(td) / inner.rsplit("/", 1)[-1]
            if not target.is_file():
                for candidate in Path(td).rglob("*"):
                    if candidate.is_file():
                        target = candidate
                        break
            if not target.is_file():
                raise OSError(errno.ENOENT, "Nie udało się odczytać pliku z archiwum")
            data = target.read_bytes()
            if len(data) > limit:
                raise OSError(errno.EFBIG, "Plik za duży do podglądu")
            return data

    def extract(self, names: list[str], inner_folder: str, target_dir: Path, progress=None) -> list[str]:
        targets = [f"{inner_folder}/{n}".lstrip("/") for n in names]
        if self.kind == "7z":
            cmd = [self.exe, "x", "-y", f"-o{target_dir}", str(self.archive), *targets]
        else:
            cmd = [self.exe, "-xf", str(self.archive), "-C", str(target_dir), *targets]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if progress:
            progress(1, 1)
        return [] if proc.returncode == 0 else [proc.stderr.strip() or f"Błąd rozpakowywania ({proc.returncode})"]


# =============================================================================
#  Rozszerzenia ZIP: dodawanie, usuwanie, testowanie CRC, hasło
# =============================================================================

def zip_add_files(archive: Path, sources: list[Path], inner_folder: str = "", tick=None) -> list[str]:
    """Dodaje pliki/katalogi do istniejącego archiwum ZIP."""
    inner_folder = inner_folder.strip("/")
    errors: list[str] = []
    with zipfile.ZipFile(archive, "a", zipfile.ZIP_DEFLATED) as zf:
        for idx, src in enumerate(sources):
            try:
                if src.is_dir():
                    for root, _, files in os.walk(src):
                        rel_dir = Path(root).relative_to(src.parent).as_posix()
                        arc_dir = f"{inner_folder}/{rel_dir}".lstrip("/")
                        zf.writestr(arc_dir + "/", b"")
                        for fname in files:
                            full = Path(root) / fname
                            zf.write(full, f"{arc_dir}/{fname}")
                else:
                    arc_name = f"{inner_folder}/{src.name}".lstrip("/")
                    zf.write(src, arc_name)
            except OSError as exc:
                errors.append(f"{src.name}: {exc}")
            if tick:
                tick(idx + 1, len(sources))
    return errors


def zip_delete_members(archive: Path, names: list[str], inner_folder: str = "") -> int:
    """Usuwa wybrane pliki/katalogi z archiwum ZIP poprzez bezpieczne przepisanie."""
    inner_folder = inner_folder.strip("/")
    prefixes = {f"{inner_folder}/{n}".lstrip("/") for n in names}
    removed = 0
    tmp = archive.with_name(archive.name + ".tmp")
    try:
        with zipfile.ZipFile(archive, "r") as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                clean = sanitize_inner(item.filename)
                if any(clean == p or clean.startswith(p + "/") for p in prefixes):
                    removed += 1
                    continue
                zout.writestr(item, zin.read(item.filename))
        os.replace(tmp, archive)
    finally:
        tmp.unlink(missing_ok=True)
    return removed


def zip_test_integrity(archive: Path, password: str = "") -> str | None:
    """Zwraca None gdy archiwum jest sprawne, albo nazwę pierwszego uszkodzonego pliku."""
    with zipfile.ZipFile(archive, "r") as zf:
        if password:
            zf.setpassword(password.encode("utf-8"))
        return zf.testzip()


def zip_extract_with_password(archive: Path, names: list[str], inner_folder: str,
                              target_dir: Path, password: str) -> list[str]:
    """Rozpakowuje wybrane pliki z zaszyfrowanego archiwum ZIP."""
    inner_folder = inner_folder.strip("/")
    prefixes = {f"{inner_folder}/{n}".lstrip("/") for n in names}
    errors: list[str] = []
    pwd = password.encode("utf-8")
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            clean = sanitize_inner(info.filename)
            if not clean:
                continue
            if not any(clean == p or clean.startswith(p + "/") for p in prefixes):
                continue
            rel = clean[len(inner_folder):].lstrip("/") if inner_folder else clean
            dest = target_dir / Path(*rel.split("/"))
            try:
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, pwd=pwd) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                errors.append(f"{rel}: {exc}")
    return errors


# =============================================================================
#  SQLite VFS (przeglądanie tabel jak katalogu plików CSV)
# =============================================================================

class SQLiteVFS:
    """Pozwala wejść do pliku .sqlite/.db jak do archiwum i oglądać/eksportować tabele jako CSV."""

    def __init__(self, db_path: Path):
        self.db_path = db_path

    def _connect(self):
        return sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)

    def listdir(self, inner: str = "") -> list[VFSEntry]:
        if inner.strip("/"):
            return []
        entries = []
        con = self._connect()
        try:
            cur = con.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name")
            for name, kind in cur.fetchall():
                try:
                    count = con.execute(f'SELECT COUNT(*) FROM "{name.replace(chr(34), chr(34)*2)}"').fetchone()[0]
                except sqlite3.Error:
                    count = 0
                entries.append(VFSEntry(f"{name}.csv", False, count, 0.0, extra=kind))
        finally:
            con.close()
        return entries

    def read_bytes(self, inner: str, limit: int = 16 * 1024 * 1024) -> bytes:
        table = inner.strip("/").removesuffix(".csv")
        buf = io.StringIO()
        writer = csv.writer(buf)
        con = self._connect()
        try:
            safe = table.replace('"', '""')
            cur = con.execute(f'SELECT * FROM "{safe}"')
            headers = [desc[0] for desc in cur.description or ()]
            if headers:
                writer.writerow(headers)
            for row in cur:
                writer.writerow(row)
                if buf.tell() > limit:
                    writer.writerow(["... (ucięto podgląd powyżej limitu)"])
                    break
        finally:
            con.close()
        return buf.getvalue().encode("utf-8")

    def extract(self, names: list[str], inner_folder: str, target_dir: Path, progress=None) -> list[str]:
        errors: list[str] = []
        for idx, name in enumerate(names):
            try:
                data = self.read_bytes(name, limit=256 * 1024 * 1024)
                (target_dir / name).write_bytes(data)
            except (sqlite3.Error, OSError) as exc:
                errors.append(f"{name}: {exc}")
            if progress:
                progress(idx + 1, len(names))
        return errors


# =============================================================================
#  Recycle Bin VFS (recycle://)
# =============================================================================

@dataclass
class RecycleItem:
    display_name: str
    original_path: Path
    data_path: Path
    info_path: Path
    size: int
    deleted_at: float
    is_dir: bool


def scan_recycle_bin() -> list[RecycleItem]:
    """Skanuje Kosz Windows ($Recycle.Bin) na wszystkich dyskach stałych."""
    items: list[RecycleItem] = []
    if os.name != "nt":
        return items
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    mask = k32.GetLogicalDrives()
    drives = [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
    for drive in drives:
        if k32.GetDriveTypeW(drive) != 3:
            continue
        bin_root = Path(drive) / "$Recycle.Bin"
        if not bin_root.exists():
            continue
        try:
            user_dirs = list(bin_root.iterdir())
        except OSError:
            continue
        for udir in user_dirs:
            try:
                with os.scandir(udir) as entries:
                    for ent in entries:
                        if not ent.name.upper().startswith("$I"):
                            continue
                        info_p = Path(ent.path)
                        data_p = info_p.with_name("$R" + info_p.name[2:])
                        if not os.path.lexists(data_p):
                            continue
                        try:
                            raw = info_p.read_bytes()
                        except OSError:
                            continue
                        if len(raw) < 28 or raw[0] not in (1, 2):
                            continue
                        orig_size = int.from_bytes(raw[8:16], "little")
                        deleted_at = int.from_bytes(raw[16:24], "little") / 1e7 - 11644473600
                        orig_str = raw[24 if raw[0] == 1 else 28:].decode("utf-16-le", "replace").split("\0")[0]
                        orig_p = Path(orig_str)
                        is_dir = data_p.is_dir()
                        items.append(RecycleItem(
                            display_name=orig_p.name or orig_str,
                            original_path=orig_p,
                            data_path=data_p,
                            info_path=info_p,
                            size=orig_size,
                            deleted_at=deleted_at,
                            is_dir=is_dir,
                        ))
            except OSError:
                continue
    items.sort(key=lambda x: x.deleted_at, reverse=True)
    return items


class RecycleBinVFS:
    """Wirtualny panel Kosza Windows (recycle://)."""

    scheme = "recycle"

    def __init__(self):
        self._items: dict[str, RecycleItem] = {}

    @property
    def label(self) -> str:
        return "recycle://"

    def listdir(self, path: str = "") -> list[VFSEntry]:
        self._items.clear()
        result: list[VFSEntry] = []
        seen: dict[str, int] = {}
        for item in scan_recycle_bin():
            name = item.display_name
            if name in seen:
                seen[name] += 1
                name = f"{name} [{seen[name]}]"
            else:
                seen[name] = 1
            self._items[name] = item
            result.append(VFSEntry(name, item.is_dir, item.size, item.deleted_at,
                                   extra=str(item.original_path), meta=item))
        return result

    def restore(self, name: str, target_dir: Path | None = None) -> Path:
        item = self._items[name]
        dest = (target_dir / item.original_path.name) if target_dir else item.original_path
        if os.path.lexists(dest):
            raise FileExistsError(f"Plik już istnieje: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(item.data_path), str(dest))
        item.info_path.unlink(missing_ok=True)
        return dest

    def purge(self, name: str):
        item = self._items[name]
        if item.data_path.is_dir():
            shutil.rmtree(item.data_path)
        else:
            item.data_path.unlink(missing_ok=True)
        item.info_path.unlink(missing_ok=True)

    def close(self):
        pass


# =============================================================================
#  Zdalne VFS: FTP / FTPS, SFTP, WebDAV
# =============================================================================

class RemoteVFS:
    """Bazowa klasa dla zdalnych systemów plików (FTP/FTPS/SFTP/WebDAV)."""

    scheme: str = "remote"

    def __init__(self, uri: str):
        self.uri = uri
        self.parsed = urllib.parse.urlsplit(uri)
        self.host = self.parsed.hostname or ""
        self.port = self.parsed.port
        self.user = urllib.parse.unquote(self.parsed.username or "")
        self.password = urllib.parse.unquote(self.parsed.password or "")

    @property
    def label(self) -> str:
        port = f":{self.port}" if self.port else ""
        user = f"{self.user}@" if self.user else ""
        return f"{self.scheme}://{user}{self.host}{port}"

    def listdir(self, remote_path: str) -> list[VFSEntry]:
        raise NotImplementedError

    def download_file(self, remote_path: str, local_path: Path):
        raise NotImplementedError

    def upload_file(self, local_path: Path, remote_path: str):
        raise NotImplementedError

    def mkdir(self, remote_path: str):
        raise NotImplementedError

    def delete(self, remote_path: str, is_dir: bool = False):
        raise NotImplementedError

    def rename(self, old_path: str, new_path: str):
        raise NotImplementedError

    def read_bytes(self, remote_path: str, limit: int = 16 * 1024 * 1024) -> bytes:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "item"
            self.download_file(remote_path, tmp)
            data = tmp.read_bytes()
            if len(data) > limit:
                raise OSError(errno.EFBIG, "Plik zdalny za duży do podglądu")
            return data

    def close(self):
        pass


class FTPVFS(RemoteVFS):
    """FTP / FTPS VFS oparty na standardowej bibliotece ftplib."""

    def __init__(self, uri: str, use_tls: bool = False):
        super().__init__(uri)
        self.scheme = "ftps" if use_tls else "ftp"
        self.use_tls = use_tls
        self.ftp: ftplib.FTP | None = None
        self._connect()

    def _connect(self):
        cls = ftplib.FTP_TLS if self.use_tls else ftplib.FTP
        ftp = cls()
        ftp.connect(self.host, self.port or 21, timeout=15)
        ftp.login(self.user or "anonymous", self.password or "anonymous@")
        if self.use_tls and isinstance(ftp, ftplib.FTP_TLS):
            ftp.prot_p()
        self.ftp = ftp

    def _ensure(self):
        try:
            self.ftp.voidcmd("NOOP")
        except Exception:
            self._connect()

    def listdir(self, remote_path: str) -> list[VFSEntry]:
        self._ensure()
        remote_path = remote_path or "/"
        entries: list[VFSEntry] = []
        try:
            for name, facts in self.ftp.mlsd(remote_path):
                if name in (".", ".."):
                    continue
                is_dir = facts.get("type", "").lower() in ("dir", "cdir", "pdir")
                size = int(facts.get("size", 0)) if str(facts.get("size", "")).isdigit() else 0
                mtime = 0.0
                mod = facts.get("modify", "")
                if len(mod) >= 14 and mod[:14].isdigit():
                    try:
                        mtime = time.mktime(time.strptime(mod[:14], "%Y%m%d%H%M%S"))
                    except ValueError:
                        pass
                entries.append(VFSEntry(name, is_dir, size, mtime))
            return entries
        except ftplib.error_perm:
            pass
        lines: list[str] = []
        self.ftp.cwd(remote_path)
        self.ftp.retrlines("LIST", lines.append)
        for line in lines:
            parts = line.split(None, 8)
            if len(parts) < 9:
                continue
            name = parts[8]
            if name in (".", ".."):
                continue
            is_dir = parts[0].startswith("d")
            size = int(parts[4]) if parts[4].isdigit() else 0
            entries.append(VFSEntry(name, is_dir, size, 0.0))
        return entries

    def download_file(self, remote_path: str, local_path: Path):
        self._ensure()
        with open(local_path, "wb") as f:
            self.ftp.retrbinary(f"RETR {remote_path}", f.write)

    def upload_file(self, local_path: Path, remote_path: str):
        self._ensure()
        with open(local_path, "rb") as f:
            self.ftp.storbinary(f"STOR {remote_path}", f)

    def mkdir(self, remote_path: str):
        self._ensure()
        self.ftp.mkd(remote_path)

    def delete(self, remote_path: str, is_dir: bool = False):
        self._ensure()
        if is_dir:
            self.ftp.rmd(remote_path)
        else:
            self.ftp.delete(remote_path)

    def rename(self, old_path: str, new_path: str):
        self._ensure()
        self.ftp.rename(old_path, new_path)

    def close(self):
        if self.ftp:
            try:
                self.ftp.quit()
            except Exception:
                pass
            self.ftp = None


class SFTPVFS(RemoteVFS):
    """SFTP VFS wykorzystujący wbudowanego w Windows klienta sftp.exe."""

    scheme = "sftp"

    def __init__(self, uri: str):
        super().__init__(uri)
        self.exe = shutil.which("sftp")
        if not self.exe:
            raise OSError(errno.ENOENT, "Nie znaleziono klienta sftp.exe (OpenSSH w Windows).")

    def _run_batch(self, commands: list[str]) -> str:
        target = f"{self.user}@{self.host}" if self.user else self.host
        args = [self.exe, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
        if self.port:
            args += ["-P", str(self.port)]
        args += ["-b", "-", target]
        proc = subprocess.run(args, input="\n".join(commands) + "\n", capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0:
            raise OSError(errno.EIO, proc.stderr.strip() or f"Błąd SFTP ({proc.returncode})")
        return proc.stdout

    def listdir(self, remote_path: str) -> list[VFSEntry]:
        out = self._run_batch([f'ls -la "{remote_path or "."}"'])
        entries: list[VFSEntry] = []
        for line in out.splitlines():
            parts = line.split(None, 8)
            if len(parts) < 9 or parts[0][0] not in "-dl":
                continue
            name = parts[8]
            if name in (".", ".."):
                continue
            entries.append(VFSEntry(name, parts[0].startswith("d"),
                                    int(parts[4]) if parts[4].isdigit() else 0))
        return entries

    def download_file(self, remote_path: str, local_path: Path):
        self._run_batch([f'get "{remote_path}" "{local_path}"'])

    def upload_file(self, local_path: Path, remote_path: str):
        self._run_batch([f'put "{local_path}" "{remote_path}"'])

    def mkdir(self, remote_path: str):
        self._run_batch([f'mkdir "{remote_path}"'])

    def delete(self, remote_path: str, is_dir: bool = False):
        cmd = "rmdir" if is_dir else "rm"
        self._run_batch([f'{cmd} "{remote_path}"'])

    def rename(self, old_path: str, new_path: str):
        self._run_batch([f'rename "{old_path}" "{new_path}"'])


class WebDAVVFS(RemoteVFS):
    """WebDAV / WebDAVS VFS oparty na stdlib http.client + ElementTree."""

    def __init__(self, uri: str, use_https: bool = True):
        super().__init__(uri)
        self.scheme = "webdavs" if use_https else "webdav"
        self.use_https = use_https

    def _headers(self, extra: dict | None = None) -> dict[str, str]:
        h = {"User-Agent": "MC++/2.0"}
        if self.user or self.password:
            tok = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
            h["Authorization"] = f"Basic {tok}"
        if extra:
            h.update(extra)
        return h

    def _req(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        cls = http.client.HTTPSConnection if self.use_https else http.client.HTTPConnection
        kwargs = {"timeout": 15}
        if self.use_https:
            kwargs["context"] = ssl.create_default_context()
        conn = cls(self.host, self.port or (443 if self.use_https else 80), **kwargs)
        try:
            quoted = urllib.parse.quote(path or "/", safe="/%:@")
            conn.request(method, quoted, body=body, headers=self._headers(headers))
            resp = conn.getresponse()
            data = resp.read()
            if resp.status >= 400:
                raise OSError(errno.EIO, f"WebDAV HTTP {resp.status}: {resp.reason}")
            return resp.status, data
        finally:
            conn.close()

    def listdir(self, remote_path: str) -> list[VFSEntry]:
        remote_path = "/" + remote_path.strip("/")
        if not remote_path.endswith("/"):
            remote_path += "/"
        _, data = self._req("PROPFIND", remote_path, headers={"Depth": "1"})
        root = ET.fromstring(data)
        entries: list[VFSEntry] = []
        base_norm = remote_path.rstrip("/")
        for resp in root.iter():
            if not resp.tag.lower().endswith("response"):
                continue
            href = ""
            is_dir = False
            size = 0
            for elem in resp.iter():
                tag = elem.tag.lower().rsplit("}", 1)[-1]
                if tag == "href" and elem.text:
                    href = urllib.parse.unquote(urllib.parse.urlsplit(elem.text).path)
                elif tag == "collection":
                    is_dir = True
                elif tag == "getcontentlength" and elem.text and elem.text.isdigit():
                    size = int(elem.text)
            norm = href.rstrip("/")
            if not norm or norm == base_norm:
                continue
            name = norm.rsplit("/", 1)[-1]
            entries.append(VFSEntry(name, is_dir, size))
        return entries

    def download_file(self, remote_path: str, local_path: Path):
        _, data = self._req("GET", remote_path)
        local_path.write_bytes(data)

    def upload_file(self, local_path: Path, remote_path: str):
        self._req("PUT", remote_path, body=local_path.read_bytes())

    def mkdir(self, remote_path: str):
        self._req("MKCOL", remote_path)

    def delete(self, remote_path: str, is_dir: bool = False):
        self._req("DELETE", remote_path)

    def rename(self, old_path: str, new_path: str):
        scheme = "https" if self.use_https else "http"
        dest = f"{scheme}://{self.host}{urllib.parse.quote(new_path, safe='/')}"
        self._req("MOVE", old_path, headers={"Destination": dest})


# =============================================================================
#  Rejestr aktywnych VFS (Ctrl+X A)
# =============================================================================

class VFSManager:
    """Zarządza aktywnymi połączeniami VFS (FTP/FTPS/SFTP/WebDAV/Recycle)."""

    def __init__(self):
        self.mounts: dict[str, RemoteVFS | RecycleBinVFS] = {}

    def open(self, uri: str) -> tuple[RemoteVFS | RecycleBinVFS, str]:
        uri = uri.strip()
        if uri.lower().startswith("recycle://"):
            key = "recycle://"
            if key not in self.mounts:
                self.mounts[key] = RecycleBinVFS()
            return self.mounts[key], ""
        if uri.lower().startswith("reg://"):
            from mc.vfs_extra import RegistryVFS
            key = "reg://"
            if key not in self.mounts:
                self.mounts[key] = RegistryVFS()
            return self.mounts[key], uri[6:].strip("/")
        parts = urllib.parse.urlsplit(uri)
        scheme = parts.scheme.lower()
        base_uri = urllib.parse.urlunsplit((scheme, parts.netloc, "", "", ""))
        path = parts.path or "/"
        if base_uri not in self.mounts:
            if scheme == "ftp":
                self.mounts[base_uri] = FTPVFS(uri, use_tls=False)
            elif scheme == "ftps":
                self.mounts[base_uri] = FTPVFS(uri, use_tls=True)
            elif scheme == "sftp":
                self.mounts[base_uri] = SFTPVFS(uri)
            elif scheme in ("webdav", "webdavs"):
                self.mounts[base_uri] = WebDAVVFS(uri, use_https=(scheme == "webdavs"))
            else:
                raise ValueError(f"Nieobsługiwany protokół VFS: {scheme}")
        return self.mounts[base_uri], path

    def active_list(self) -> list[tuple[str, str]]:
        return [(key, vfs.label) for key, vfs in self.mounts.items()]

    def close(self, key: str):
        vfs = self.mounts.pop(key, None)
        if vfs:
            vfs.close()

    def close_all(self):
        for key in list(self.mounts):
            self.close(key)
