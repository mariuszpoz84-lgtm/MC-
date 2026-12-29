"""Narzędzia rozszerzone Midnight Commander+:
- Parser cURL (Chrome/Edge DevTools "Copy as cURL"), wzorce URL [001-050], harvester linków HTML
- Zaawansowane Multi-Rename ([N1-5], [Y]-[M]-[D], [EXIF], regex, wielkość liter)
- Symlinki, hardlinki, Junction Points, atrybuty Windows, touch, NTFS ADS (Zone.Identifier)
- Dzielenie/łączenie plików (Split/Combine), szyfrowanie hasłem, bezpieczne niszczenie (Shred)
- Status Git (gałąź + status plików), inteligentny podgląd (JSON/XML/CSV/SQLite/PE/EXIF/HTML)
- Menu użytkownika (F2 z makrami %f %d %D %t %b %e), reguły rozszerzeń (mc.ext)
- Kolejka zadań plikowych w tle (Ctrl+X J), UAC elevation, wykrywanie yt-dlp / aria2c
"""

from __future__ import annotations

import base64
import csv
import ctypes
import hashlib
import hmac
import html.parser
import io
import json
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import struct
import subprocess
import threading
import time
import urllib.parse
import xml.dom.minidom
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path


# =============================================================================
#  cURL parser, wzorce URL [001-050] i harvester linków HTML
# =============================================================================

@dataclass
class ParsedCurl:
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    cookie: str = ""
    referer: str = ""
    user_agent: str = ""
    login: str = ""
    password: str = ""


def parse_curl(text: str) -> ParsedCurl | None:
    """Parsuje polecenie `curl ...` (bash oraz Windows cmd z ^) z DevTools przeglądarki."""
    raw = text.strip()
    if not re.match(r"^curl(?:\.exe)?\s+", raw, re.IGNORECASE):
        return None
    # Usuń kontynuacje wierszy bash (\ + NL) i cmd (^ + NL)
    cleaned = re.sub(r"(\\|\^)\r?\n", " ", raw)
    # W cmd ^" oznacza " a ^^ oznacza ^
    if "^" in cleaned and "'" not in cleaned:
        cleaned = cleaned.replace('^"', '"').replace("^%", "%").replace("^&", "&").replace("^^", "^")
    try:
        tokens = shlex.split(cleaned, posix=True)
    except ValueError:
        tokens = cleaned.split()
    url = ""
    headers: dict[str, str] = {}
    cookie = referer = ua = login = password = ""
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-H", "--header") and i + 1 < len(tokens):
            hdr = tokens[i + 1]
            k, sep, v = hdr.partition(":")
            if sep:
                kl = k.strip().lower()
                val = v.strip()
                if kl == "cookie":
                    cookie = (cookie + "; " + val).lstrip("; ")
                elif kl == "referer":
                    referer = val
                elif kl == "user-agent":
                    ua = val
                elif kl == "authorization" and val.lower().startswith("basic "):
                    try:
                        dec = base64.b64decode(val[6:].strip()).decode("utf-8", "replace")
                        login, _, password = dec.partition(":")
                    except Exception:
                        headers[k.strip()] = val
                else:
                    headers[k.strip()] = val
            i += 2
        elif tok in ("-b", "--cookie") and i + 1 < len(tokens):
            cookie = (cookie + "; " + tokens[i + 1]).lstrip("; ")
            i += 2
        elif tok in ("-e", "--referer") and i + 1 < len(tokens):
            referer = tokens[i + 1]
            i += 2
        elif tok in ("-A", "--user-agent") and i + 1 < len(tokens):
            ua = tokens[i + 1]
            i += 2
        elif tok in ("-u", "--user") and i + 1 < len(tokens):
            login, _, password = tokens[i + 1].partition(":")
            i += 2
        elif tok in ("--url",) and i + 1 < len(tokens):
            url = tokens[i + 1]
            i += 2
        elif tok.startswith("-"):
            # Pomiń argument dla znanych flag z wartością
            if tok in ("-X", "--request", "-d", "--data", "--data-raw", "--data-binary", "-o", "--output"):
                i += 2
            else:
                i += 1
        else:
            if not url and re.match(r"^https?://", tok, re.IGNORECASE):
                url = tok
            i += 1
    if not url:
        return None
    return ParsedCurl(url, headers, cookie, referer, ua, login, password)


def expand_url_pattern(pattern: str, limit: int = 500) -> list[str]:
    """Rozwija wzorzec zakresu np. https://ex.com/p_[001-010].zip lub [a-f]."""
    m = re.search(r"\[(\d+)-(\d+)\]", pattern)
    if m:
        a_s, b_s = m.group(1), m.group(2)
        a, b = int(a_s), int(b_s)
        width = len(a_s) if a_s.startswith("0") else 0
        step = 1 if b >= a else -1
        out = []
        for n in range(a, b + step, step):
            rep = f"{n:0{width}d}" if width else str(n)
            out.append(pattern[:m.start()] + rep + pattern[m.end():])
            if len(out) >= limit:
                break
        return out
    m2 = re.search(r"\[([a-zA-Z])-([a-zA-Z])\]", pattern)
    if m2:
        a, b = ord(m2.group(1)), ord(m2.group(2))
        step = 1 if b >= a else -1
        return [pattern[:m2.start()] + chr(c) + pattern[m2.end():]
                for c in range(a, b + step, step)][:limit]
    return [pattern]


class _LinkParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if v and ((tag == "a" and k == "href") or (tag in ("img", "source", "video", "audio") and k == "src")):
                self.links.append(v.strip())


def harvest_html_links(html_text: str, base_url: str, ext_filter: str = "") -> list[str]:
    """Wyciąga absolutne adresy HTTP(S) ze strony HTML z opcjonalnym filtrem rozszerzeń (np. .zip;.iso)."""
    parser = _LinkParser()
    parser.feed(html_text)
    exts = [e.strip().lower().lstrip("*") for e in ext_filter.split(";") if e.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for href in parser.links:
        if href.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urllib.parse.urljoin(base_url, href)
        parts = urllib.parse.urlsplit(full)
        if parts.scheme.lower() not in ("http", "https"):
            continue
        clean = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
        if exts:
            low_path = parts.path.lower()
            if not any(low_path.endswith(e if e.startswith(".") else "." + e) for e in exts):
                continue
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def detect_external_downloaders() -> dict[str, str]:
    """Sprawdza dostępność yt-dlp oraz aria2c w PATH."""
    found = {}
    for tool in ("yt-dlp", "aria2c"):
        exe = shutil.which(tool)
        if exe:
            found[tool] = exe
    return found


# =============================================================================
#  JPEG EXIF (czysty Python) + Zaawansowane Multi-Rename
# =============================================================================

def read_jpeg_exif_date(path: Path) -> str:
    """Wyciąga datę zrobienia zdjęcia (DateTimeOriginal) z JPEG EXIF jako YYYY-MM-DD (lub '')."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return ""
            data = f.read(65536)
        m = re.search(rb"(20\d{2}|19\d{2}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})", data)
        if m:
            return f"{m.group(1).decode()}-{m.group(2).decode()}-{m.group(3).decode()}"
    except OSError:
        pass
    return ""


def plan_advanced_rename(entries: list, directory: Path, pattern: str, existing: set[str],
                         find_text: str = "", replace_text: str = "", use_regex: bool = False,
                         case_mode: str = "keep", start_counter: int = 1) -> list[tuple[str, str]]:
    """Zaawansowane masowe zmienianie nazw:
    [N] nazwa, [N1-5] wycinek, [E] rozszerzenie, [C] numer, [Y]/[M]/[D] data pliku, [EXIF] data zdjęcia,
    szukaj/zamień (także regex), zmiana wielkości liter (keep/lower/upper/title).
    """
    from mc import host
    check_filename = host().check_filename
    digits = max(3, len(str(start_counter + len(entries))))
    result: list[tuple[str, str]] = []
    regex_pat = re.compile(find_text, re.IGNORECASE) if (find_text and use_regex) else None

    for idx, entry in enumerate(entries):
        number = start_counter + idx
        stem, ext = (entry.name, "") if entry.is_dir else os.path.splitext(entry.name)
        ext_clean = ext[1:]
        tm = time.localtime(entry.mtime or time.time())
        exif_date = read_jpeg_exif_date(directory / entry.name) if (
            "[EXIF]" in pattern.upper() and not entry.is_dir) else ""

        def subst(m: re.Match) -> str:
            tok = m.group(1).upper()
            if tok == "N":
                return stem
            if tok.startswith("N") and "-" in tok:
                a_s, _, b_s = tok[1:].partition("-")
                a = max(1, int(a_s)) if a_s.isdigit() else 1
                b = int(b_s) if b_s.isdigit() else len(stem)
                return stem[a - 1:b]
            if tok == "E":
                return ext_clean
            if tok == "C":
                return f"{number:0{digits}d}"
            if tok == "Y":
                return f"{tm.tm_year:04d}"
            if tok == "M":
                return f"{tm.tm_mon:02d}"
            if tok == "D":
                return f"{tm.tm_mday:02d}"
            if tok == "EXIF":
                return exif_date or f"{tm.tm_year:04d}-{tm.tm_mon:02d}-{tm.tm_mday:02d}"
            return m.group(0)

        name = re.sub(r"\[(N\d*-\d*|N|E|C|Y|M|D|EXIF)\]", subst, pattern, flags=re.IGNORECASE)
        if not ext:
            name = name.rstrip(".")
        if find_text:
            if regex_pat:
                name = regex_pat.sub(replace_text, name)
            else:
                name = re.sub(re.escape(find_text), lambda _m: replace_text, name, flags=re.IGNORECASE)
        if case_mode == "lower":
            name = name.lower()
        elif case_mode == "upper":
            name = name.upper()
        elif case_mode == "title":
            s_part, e_part = os.path.splitext(name)
            name = s_part.title() + e_part.lower()
        check_filename(name)
        result.append((entry.name, name))

    taken = {n.casefold() for n in existing} - {old.casefold() for old, _ in result}
    for _, new_name in result:
        if new_name.casefold() in taken:
            raise ValueError(f"Nazwa już istnieje lub się powtarza: {new_name}")
        taken.add(new_name.casefold())
    return [(old, new) for old, new in result if old != new]


# =============================================================================
#  Symlinki, Hardlinki, Junctions, Atrybuty Windows, Touch, NTFS ADS
# =============================================================================

WIN_ATTR_FLAGS = {
    "R": 0x01,  # Read-only
    "H": 0x02,  # Hidden
    "S": 0x04,  # System
    "A": 0x20,  # Archive
}


def read_link_target(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None


def is_broken_link(path: Path) -> bool:
    try:
        st = path.lstat()
        import stat as _stat
        is_reparse = getattr(st, "st_reparse_tag", 0) in (
            getattr(_stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
            getattr(_stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
        )
        return (is_reparse or path.is_symlink()) and not path.exists()
    except OSError:
        return False


def create_symlink(link_path: Path, target: Path):
    os.symlink(target, link_path, target_is_directory=target.is_dir())


def create_hardlink(link_path: Path, target: Path):
    if target.is_dir():
        raise ValueError("Twardy link (hardlink) dotyczy tylko plików. Dla katalogu użyj Junction.")
    os.link(target, link_path)


def create_junction(link_path: Path, target: Path):
    """Tworzy NTFS Directory Junction (nie wymaga uprawnień administratora!)."""
    if not target.is_dir():
        raise ValueError("Junction można utworzyć tylko dla katalogu.")
    proc = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link_path), str(target)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0:
        raise OSError(proc.stderr.strip() or proc.stdout.strip() or "Nie udało się utworzyć Junction.")


def get_win_attrs(path: Path) -> dict[str, bool]:
    if os.name != "nt":
        return {k: False for k in WIN_ATTR_FLAGS}
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    k32.GetFileAttributesW.restype = wintypes.DWORD
    val = k32.GetFileAttributesW(str(path))
    if val == 0xFFFFFFFF:
        raise ctypes.WinError(ctypes.get_last_error())
    return {k: bool(val & flag) for k, flag in WIN_ATTR_FLAGS.items()}


def set_win_attrs(path: Path, flags: dict[str, bool]):
    if os.name != "nt":
        return
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    k32.GetFileAttributesW.restype = wintypes.DWORD
    k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    cur = k32.GetFileAttributesW(str(path))
    if cur == 0xFFFFFFFF:
        raise ctypes.WinError(ctypes.get_last_error())
    for k, flag in WIN_ATTR_FLAGS.items():
        if k in flags:
            if flags[k]:
                cur |= flag
            else:
                cur &= ~flag
    if not k32.SetFileAttributesW(str(path), cur):
        raise ctypes.WinError(ctypes.get_last_error())


def touch_file(path: Path, timestamp: float | None = None):
    ts = time.time() if timestamp is None else timestamp
    os.utime(path, (ts, ts))


class _WIN32_FIND_STREAM_DATA(ctypes.Structure):
    _fields_ = [("StreamSize", ctypes.c_longlong), ("cStreamName", wintypes.WCHAR * 296)]


def list_ads(path: Path) -> list[tuple[str, int]]:
    """Zwraca listę alternatywnych strumieni danych NTFS (ADS): [(nazwa, rozmiar)]."""
    if os.name != "nt":
        return []
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.FindFirstStreamW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.FindFirstStreamW.restype = wintypes.HANDLE
    k32.FindNextStreamW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.FindNextStreamW.restype = wintypes.BOOL
    k32.FindClose.argtypes = [wintypes.HANDLE]

    data = _WIN32_FIND_STREAM_DATA()
    handle = k32.FindFirstStreamW(str(path), 0, ctypes.byref(data), 0)
    invalid = wintypes.HANDLE(-1).value
    if handle == invalid or not handle:
        return []
    streams: list[tuple[str, int]] = []
    try:
        while True:
            name = data.cStreamName
            if name and name != "::$DATA":
                streams.append((name, int(data.StreamSize)))
            if not k32.FindNextStreamW(handle, ctypes.byref(data)):
                break
    finally:
        k32.FindClose(handle)
    return streams


def read_ads(path: Path, stream_name: str) -> bytes:
    """Czyta zawartość strumienia NTFS ADS (np. ':Zone.Identifier:$DATA')."""
    clean = stream_name if stream_name.startswith(":") else ":" + stream_name
    return Path(str(path) + clean).read_bytes()


def remove_ads(path: Path, stream_name: str):
    clean = stream_name if stream_name.startswith(":") else ":" + stream_name
    os.unlink(str(path) + clean)


def unblock_file(path: Path) -> bool:
    """Usuwa strumień Zone.Identifier (Mark of the Web). Zwraca True gdy istniał."""
    ads_path = str(path) + ":Zone.Identifier"
    try:
        os.unlink(ads_path)
        return True
    except OSError:
        return False


def run_elevated(executable: str, args: str = "", cwd: Path | None = None):
    """Uruchamia program lub powłokę jako Administrator (Windows UAC)."""
    if os.name != "nt":
        return
    shell32 = ctypes.WinDLL("shell32")
    shell32.ShellExecuteW(None, "runas", executable, args, str(cwd) if cwd else None, 1)


# =============================================================================
#  Split / Combine, Szyfrowanie hasłem, Bezpieczne niszczenie (Shred)
# =============================================================================

def split_file(source: Path, target_dir: Path, chunk_size: int, tick=None) -> list[Path]:
    """Dzieli plik na części nazwa.001, nazwa.002, ..."""
    if chunk_size <= 0:
        raise ValueError("Rozmiar części musi być większy od zera.")
    total = source.stat().st_size
    done = 0
    parts: list[Path] = []
    idx = 1
    with open(source, "rb") as src:
        while True:
            part_path = target_dir / f"{source.name}.{idx:03d}"
            written = 0
            with open(part_path, "wb") as dst:
                while written < chunk_size:
                    buf = src.read(min(1024 * 1024, chunk_size - written))
                    if not buf:
                        break
                    dst.write(buf)
                    written += len(buf)
                    done += len(buf)
                    if tick:
                        tick(done, total)
            if written == 0:
                part_path.unlink(missing_ok=True)
                break
            parts.append(part_path)
            idx += 1
            if done >= total:
                break
    return parts


def combine_files(first_part: Path, target_dir: Path, tick=None) -> Path:
    """Łączy części nazwa.001, nazwa.002, ... w jeden plik."""
    m = re.fullmatch(r"(.+)\.(\d{3,})", first_part.name)
    if not m:
        raise ValueError("Wybierz pierwszy plik części, np. plik.bin.001")
    base_name = m.group(1)
    parts = sorted(
        (p for p in first_part.parent.iterdir()
         if p.is_file() and re.fullmatch(re.escape(base_name) + r"\.\d{3,}", p.name)),
        key=lambda p: int(p.name.rsplit(".", 1)[1]),
    )
    if not parts:
        raise FileNotFoundError("Nie znaleziono części do połączenia.")
    total = sum(p.stat().st_size for p in parts)
    out_path = target_dir / base_name
    done = 0
    with open(out_path, "wb") as dst:
        for part in parts:
            with open(part, "rb") as src:
                while buf := src.read(1024 * 1024):
                    dst.write(buf)
                    done += len(buf)
                    if tick:
                        tick(done, total)
    return out_path


_ENC_MAGIC = b"MCENC1\x00\x00"


def _keystream(enc_key: bytes, nonce: bytes, counter: int, length: int) -> bytes:
    out = bytearray()
    blk = counter
    while len(out) < length:
        out.extend(hmac.new(enc_key, nonce + blk.to_bytes(8, "big"), hashlib.sha256).digest())
        blk += 1
    return bytes(out[:length])


def encrypt_file(source: Path, target: Path, password: str, tick=None):
    """Uwierzytelnione szyfrowanie pliku hasłem (PBKDF2-HMAC-SHA256 + CTR-HMAC + MAC)."""
    if not password:
        raise ValueError("Hasło nie może być puste.")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    master = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 150_000, dklen=64)
    enc_key, mac_key = master[:32], master[32:]
    total = source.stat().st_size
    mac = hmac.new(mac_key, _ENC_MAGIC + salt + nonce, hashlib.sha256)
    tmp = target.with_name(target.name + ".tmp")
    done = 0
    block_counter = 0
    try:
        with open(source, "rb") as src, open(tmp, "wb") as dst:
            dst.write(_ENC_MAGIC + salt + nonce)
            while chunk := src.read(64 * 1024):
                ks = _keystream(enc_key, nonce, block_counter, len(chunk))
                block_counter += (len(chunk) + 31) // 32
                ct = bytes(a ^ b for a, b in zip(chunk, ks))
                dst.write(ct)
                mac.update(ct)
                done += len(chunk)
                if tick:
                    tick(done, total)
            dst.write(mac.digest())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def decrypt_file(source: Path, target: Path, password: str, tick=None):
    """Deszyfruje plik utworzony przez encrypt_file, weryfikując integralność HMAC."""
    total = source.stat().st_size
    if total < len(_ENC_MAGIC) + 16 + 16 + 32:
        raise ValueError("To nie jest prawidłowy zaszyfrowany plik (.enc).")
    with open(source, "rb") as src:
        header = src.read(len(_ENC_MAGIC) + 32)
        if not header.startswith(_ENC_MAGIC):
            raise ValueError("Nieznany format zaszyfrowanego pliku.")
        salt = header[len(_ENC_MAGIC):len(_ENC_MAGIC) + 16]
        nonce = header[len(_ENC_MAGIC) + 16:]
        master = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 150_000, dklen=64)
        enc_key, mac_key = master[:32], master[32:]
        payload_len = total - len(header) - 32
        # Najpierw sprawdź MAC (Encrypt-then-MAC)
        mac = hmac.new(mac_key, header, hashlib.sha256)
        rem = payload_len
        while rem > 0:
            chunk = src.read(min(64 * 1024, rem))
            mac.update(chunk)
            rem -= len(chunk)
        stored_tag = src.read(32)
        if not hmac.compare_digest(mac.digest(), stored_tag):
            raise ValueError("Błędne hasło lub uszkodzony plik!")
        # Deszyfruj
        src.seek(len(header))
        tmp = target.with_name(target.name + ".tmp")
        done = 0
        block_counter = 0
        try:
            with open(tmp, "wb") as dst:
                rem = payload_len
                while rem > 0:
                    chunk = src.read(min(64 * 1024, rem))
                    ks = _keystream(enc_key, nonce, block_counter, len(chunk))
                    block_counter += (len(chunk) + 31) // 32
                    dst.write(bytes(a ^ b for a, b in zip(chunk, ks)))
                    done += len(chunk)
                    rem -= len(chunk)
                    if tick:
                        tick(done, payload_len)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


def shred_file(path: Path, passes: int = 3, tick=None):
    """Bezpieczne niszczenie pliku: wielokrotne nadpisanie + fsync + usunięcie."""
    if path.is_dir():
        for root, dirs, files in os.walk(path, topdown=False):
            for fname in files:
                shred_file(Path(root) / fname, passes=passes, tick=tick)
            for dname in dirs:
                (Path(root) / dname).rmdir()
        path.rmdir()
        return
    size = path.stat().st_size
    try:
        os.chmod(path, 0o666)
    except OSError:
        pass
    if size > 0:
        with open(path, "r+b") as f:
            for p in range(passes):
                f.seek(0)
                rem = size
                while rem > 0:
                    n = min(1024 * 1024, rem)
                    if p == 0:
                        data = os.urandom(n)
                    elif p == 1:
                        data = b"\x00" * n
                    else:
                        data = b"\xff" * n
                    f.write(data)
                    rem -= n
                    if tick:
                        tick(p * size + (size - rem), passes * size)
                f.flush()
                os.fsync(f.fileno())
    path.unlink()


# =============================================================================
#  Integracja z Git (gałąź i status plików w panelu)
# =============================================================================

def git_directory_info(path: Path) -> tuple[str, dict[str, str]]:
    """Zwraca (nazwa_gałęzi, {nazwa_pliku: status_git}) dla katalogu w repozytorium Git."""
    # Szybkie sprawdzenie czy w ogóle jesteśmy w repozytorium Git bez odpalania procesu
    in_git = False
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            in_git = True
            break
    if not in_git:
        return "", {}
    try:
        br = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=path,
                            capture_output=True, text=True, timeout=1.5,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        branch = br.stdout.strip() if br.returncode == 0 else ""
        st = subprocess.run(["git", "status", "--porcelain", "-uall", "."], cwd=path,
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=2.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        statuses: dict[str, str] = {}
        if st.returncode == 0:
            for line in st.stdout.splitlines():
                if len(line) < 4:
                    continue
                code = line[:2]
                rel = line[3:].strip().strip('"').split(" -> ")[-1]
                # Weź pierwszy segment ścieżki względnej (plik lub podkatalog)
                first = rel.replace("\\", "/").split("/", 1)[0]
                badge = "?" if "?" in code else ("A" if "A" in code else ("D" if "D" in code else "M"))
                statuses[first] = badge
        return branch, statuses
    except (OSError, subprocess.SubprocessError):
        return "", {}


# =============================================================================
#  Inteligentny podgląd plików specjalnych (Smart View w F3)
# =============================================================================

def _parse_image_info(path: Path) -> str | None:
    try:
        data = path.read_bytes()[:65536]
    except OSError:
        return None
    ext = path.suffix.lower()
    lines = [f"Obraz: {path.name}", f"Rozmiar pliku: {path.stat().st_size:,} B"]
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        lines.append(f"Format: PNG   Wymiary: {w} x {h} px")
    elif data.startswith(b"GIF8") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        lines.append(f"Format: GIF   Wymiary: {w} x {h} px")
    elif data.startswith(b"BM") and len(data) >= 26:
        w, h = struct.unpack("<ii", data[18:26])
        lines.append(f"Format: BMP   Wymiary: {w} x {abs(h)} px")
    elif data.startswith(b"\xff\xd8"):
        lines.append("Format: JPEG")
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                break
            marker = data[i + 1]
            if marker in (0xC0, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                lines.append(f"Wymiary: {w} x {h} px")
                break
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            i += 2 + seg_len
        exif_d = read_jpeg_exif_date(path)
        if exif_d:
            lines.append(f"Data EXIF: {exif_d}")
    else:
        return None
    return "\n".join(lines)


def _parse_pe_info(path: Path) -> str | None:
    try:
        with open(path, "rb") as f:
            dos = f.read(64)
            if len(dos) < 64 or dos[:2] != b"MZ":
                return None
            pe_off = struct.unpack("<I", dos[60:64])[0]
            f.seek(pe_off)
            pe = f.read(24)
            if len(pe) < 24 or pe[:4] != b"PE\x00\x00":
                return None
            machine, sections, ts, _, _, opt_size, chars = struct.unpack("<HHIIIHH", pe[4:24])
            machines = {0x14C: "x86 (32-bit)", 0x8664: "x64 (AMD64)", 0xAA64: "ARM64"}
            lines = [
                f"Plik binarny Windows PE: {path.name}",
                f"Architektura:  {machines.get(machine, hex(machine))}",
                f"Typ:           {'DLL' if chars & 0x2000 else 'EXE'}",
                f"Liczba sekcji: {sections}",
                f"Znacznik czasu:{time.strftime(' %Y-%m-%d %H:%M:%S', time.gmtime(ts)) if ts else ' brak'}",
                "", "Sekcje:",
            ]
            f.seek(pe_off + 24 + opt_size)
            for _ in range(min(sections, 32)):
                sec = f.read(40)
                if len(sec) < 40:
                    break
                sname = sec[:8].rstrip(b"\x00").decode("ascii", "replace")
                vsize, vaddr, rsize = struct.unpack("<III", sec[8:20])
                lines.append(f"  {sname:<10} VA=0x{vaddr:08X}  VSize={vsize:>10}  RawSize={rsize:>10}")
            return "\n".join(lines)
    except OSError:
        return None


def smart_render_file(path: Path) -> str | None:
    """Tworzy inteligentny tekstowy podgląd dla JSON, XML, CSV, SQLite, HTML, obrazów i EXE/DLL."""
    ext = path.suffix.lower()
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp"):
        return _parse_image_info(path)
    if ext in (".exe", ".dll", ".sys"):
        return _parse_pe_info(path)
    if ext in (".sqlite", ".sqlite3", ".db"):
        try:
            with open(path, "rb") as f:
                if f.read(16) != b"SQLite format 3\x00":
                    return None
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                tables = con.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                lines = [f"Baza SQLite: {path.name}  (tabel: {len(tables)})", "=" * 60]
                for tname, tsql in tables:
                    cnt = con.execute(f'SELECT COUNT(*) FROM "{tname.replace(chr(34), chr(34)*2)}"').fetchone()[0]
                    lines += ["", f"Tabela: {tname} ({cnt} wierszy)", tsql or ""]
                return "\n".join(lines)
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            return None
    if size > 4 * 1024 * 1024:
        return None
    if ext == ".json":
        try:
            obj = json.loads(path.read_text("utf-8", "replace"))
            return json.dumps(obj, ensure_ascii=False, indent=2)
        except ValueError:
            return None
    if ext in (".xml", ".svg"):
        try:
            return xml.dom.minidom.parseString(path.read_bytes()).toprettyxml(indent="  ")
        except Exception:
            return None
    if ext in (".csv", ".tsv"):
        try:
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(path.read_text("utf-8", "replace")), delimiter=delim))[:500]
            if not rows:
                return None
            cols = max(len(r) for r in rows)
            widths = [min(32, max((len(r[c]) if c < len(r) else 0) for r in rows)) for c in range(cols)]
            out = []
            for idx, r in enumerate(rows):
                out.append(" │ ".join((r[c] if c < len(r) else "")[:widths[c]].ljust(widths[c]) for c in range(cols)))
                if idx == 0:
                    out.append("─┼─".join("─" * w for w in widths))
            return "\n".join(out)
        except Exception:
            return None
    if ext in (".html", ".htm"):
        class _Strip(html.parser.HTMLParser):
            def __init__(self):
                super().__init__()
                self.skip = False
                self.parts: list[str] = []

            def handle_starttag(self, tag, attrs):
                if tag in ("script", "style"):
                    self.skip = True
                elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "tr"):
                    self.parts.append("\n")

            def handle_endtag(self, tag):
                if tag in ("script", "style"):
                    self.skip = False

            def handle_data(self, data):
                if not self.skip:
                    self.parts.append(data)
        p = _Strip()
        p.feed(path.read_text("utf-8", "replace"))
        return re.sub(r"\n{3,}", "\n\n", "".join(p.parts)).strip()
    return None


# =============================================================================
#  User Menu (MC F2) & Extension Rules (mc.ext)
# =============================================================================

DEFAULT_USER_MENU = [
    {"key": "p", "label": "Pobierz plik z internetu (URL / cURL / lista)", "action": "builtin:download"},
    {"key": "q", "label": "Lista i kolejka pobrań", "action": "builtin:downloads"},
    {"key": "z", "label": "Spakuj zaznaczone do ZIP w drugim panelu", "action": "builtin:pack_zip"},
    {"key": "t", "label": "Spakuj zaznaczone do TAR.GZ w drugim panelu", "action": "builtin:pack_targz"},
    {"key": "d", "label": "Porównaj pliki (Diff między panelami)", "action": "builtin:diff"},
    {"key": "s", "label": "Policz sumy kontrolne MD5 / SHA-1 / SHA-256", "action": "builtin:checksum"},
    {"key": "e", "label": "Otwórz bieżący katalog w Eksploratorze Windows", "cmd": 'explorer "%d"'},
    {"key": "w", "label": "Otwórz Windows Terminal / PowerShell tutaj", "cmd": 'start powershell -NoExit -Command "Set-Location \'%d\'"'},
    {"key": "a", "label": "Uruchom PowerShell jako Administrator (UAC)", "action": "builtin:admin_ps"},
    {"key": "c", "label": "Kopiuj pełną ścieżkę pliku do schowka", "action": "builtin:copy_path"},
    {"key": "g", "label": "Git status w bieżącym katalogu", "cmd": "git status"},
]


def expand_mc_macros(template: str, active_dir: Path | None, other_dir: Path | None,
                     current_name: str, selected_names: list[str]) -> str:
    """Rozwija klasyczne makra Midnight Commandera: %f, %d, %D, %t, %b, %e."""
    stem, ext = os.path.splitext(current_name)
    d_str = str(active_dir or "")
    D_str = str(other_dir or "")
    tagged = " ".join(f'"{n}"' if " " in n else n for n in selected_names)
    mapping = {
        "%f": current_name,
        "%d": d_str,
        "%D": D_str,
        "%t": tagged,
        "%b": stem,
        "%e": ext.lstrip("."),
    }
    out = template
    for k, v in mapping.items():
        out = out.replace(k, v)
    return out


def load_user_menu(config_folder: Path | None) -> list[dict]:
    if config_folder:
        p = config_folder / "user_menu.json"
        if p.is_file():
            try:
                data = json.loads(p.read_text("utf-8"))
                if isinstance(data, list) and data:
                    return data
            except (OSError, ValueError):
                pass
    return [dict(item) for item in DEFAULT_USER_MENU]


def save_user_menu(config_folder: Path | None, items: list[dict]):
    if config_folder:
        config_folder.mkdir(parents=True, exist_ok=True)
        (config_folder / "user_menu.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


# =============================================================================
#  Zadania plikowe w tle (MC Background Jobs - Ctrl+X J)
# =============================================================================

@dataclass
class BackgroundJob:
    id: int
    title: str
    operation: object
    state: str = "running"     # running, paused, done, cancelled, error
    error: str = ""
    started: float = field(default_factory=time.time)
    _pause_ev: threading.Event = field(default_factory=threading.Event)
    _cancel: bool = False

    def pause(self):
        if self.state == "running":
            self._pause_ev.set()
            self.state = "paused"

    def resume(self):
        if self.state == "paused":
            self._pause_ev.clear()
            self.state = "running"

    def cancel(self):
        self._cancel = True
        self._pause_ev.clear()


class BackgroundJobManager:
    """Zarządza operacjami kopiowania/przenoszenia/pakowania działającymi w tle."""

    def __init__(self):
        self.jobs: list[BackgroundJob] = []
        self._next_id = 1
        self._lock = threading.Lock()

    def submit(self, title: str, make_operation, on_done=None) -> BackgroundJob:
        from mc import host
        Cancelled = host().Cancelled
        with self._lock:
            job = BackgroundJob(self._next_id, title, None)
            self._next_id += 1
            self.jobs.append(job)

        def tick(_op=None):
            while job._pause_ev.is_set() and not job._cancel:
                time.sleep(0.05)
            if job._cancel:
                raise Cancelled

        def worker():
            try:
                op = make_operation(tick)
                job.operation = op
                op.run()
                if getattr(op, "cancelled", False) or job._cancel:
                    job.state = "cancelled"
                elif getattr(op, "errors", None):
                    job.state = "error"
                    job.error = "; ".join(op.errors[:2])
                else:
                    job.state = "done"
            except Exception as exc:
                job.state = "error"
                job.error = str(exc)
            finally:
                if on_done:
                    on_done(job)

        threading.Thread(target=worker, daemon=True).start()
        return job

    def active_count(self) -> int:
        return sum(1 for j in self.jobs if j.state in ("running", "paused"))

    def cleanup_finished(self):
        self.jobs = [j for j in self.jobs if j.state in ("running", "paused")]
