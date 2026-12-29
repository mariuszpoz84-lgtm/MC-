"""MC++ - dwupanelowy menedżer plików w stylu Midnight Commandera
z kolejką pobierania plików z internetu (Shift+F2, Shift+F3), wstrzymywaniem i wznawianiem.
Na dole działa wiersz poleceń: komendy PowerShell i cmd.
Bez podanego katalogu otwiera ostatnio używane. Ustawienia: %APPDATA%\\MC++

Uruchomienie:  python MC++.py [katalog]
Wymagania:     Windows 10/11, Python 3.10+ (bez dodatkowych bibliotek)
"""

from __future__ import annotations

import base64
import codecs
import collections
import ctypes
import errno
import fnmatch
import functools
import hashlib
import http.client
import io
import json
import lzma
import mimetypes
import os
import re
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import types
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from ctypes import wintypes
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import mc
from mc import diff as mc_diff
from mc import editor as mc_editor
from mc import lan_share as mc_lan
from mc import menus as mc_menus
from mc import organizer as mc_organizer
from mc import search as mc_search
from mc import subshell as mc_subshell
from mc import sys_tools as mc_sys
from mc import themes as mc_themes
from mc import tools as mc_tools
from mc import vfs as mc_vfs
from mc import vfs_extra as mc_vfs_extra

mc.register_host(sys.modules[__name__])

if sys.platform == "win32":
    import msvcrt

KB = 1024
MB = 1024 ** 2
GB = 1024 ** 3


# =============================================================================
#  Formatowanie wartości
# =============================================================================

def format_speed(bytes_per_second: float) -> str:
    """Poniżej 1 MB/s wynik w KB/s, od 1 MB/s w górę w MB/s."""
    if bytes_per_second < MB:
        return f"{bytes_per_second / KB:.1f} KB/s"
    return f"{bytes_per_second / MB:.1f} MB/s"


def format_size(size: int, reference: int) -> str:
    """Jednostkę wyznacza rozmiar całego pliku (reference), nie pobranej części.

    Pliki do 1 GB: megabajty z dokładnością do 0.1.
    Pliki od 1 GB: gigabajty z dokładnością do 0.01 (czyli do 10 MB).
    """
    if reference < GB:
        return f"{size / MB:.1f} MB"
    return f"{size / GB:.2f} GB"


def human_size(size: int) -> str:
    """1018 B, 15.45 KB, 3.07 MB, 4.56 GB. Zaokrągla w dół, by 1023.999 MB nie stało się 1024 MB."""
    for unit, name in ((GB, "GB"), (MB, "MB"), (KB, "KB")):
        if size >= unit:
            hundredths = size * 100 // unit
            return f"{hundredths // 100}.{hundredths % 100:02} {name}"
    return f"{size} B"


def format_progress(done: int, total: int | None) -> str:
    if total is None:
        return f"{format_size(done, done)} / ?"
    return f"{format_size(done, total)} / {format_size(total, total)}"


def format_percent(done: int, total: int | None) -> str:
    if total is None:
        return "?"
    if total == 0:
        return "100.0%"
    # Zaokrąglamy w dół, żeby 100% pojawiło się dopiero po pobraniu całości.
    return f"{done * 1000 // total / 10:.1f}%"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds > 99 * 3600:
        return "--:--:--"
    seconds = int(seconds)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


# =============================================================================
#  Adresy i nazwy plików
# =============================================================================

def normalize_url(text: str) -> str:
    """Zamienia wklejony tekst na poprawny adres http(s) albo zgłasza ValueError."""
    text = text.strip().strip("<>\"'").strip()
    if not text:
        raise ValueError("Adres jest pusty.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("Nieprawidłowy adres.") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Obsługiwane są tylko adresy http:// i https://")
    if not host:
        raise ValueError("Nieprawidłowy adres.")
    if "@" in parts.netloc:
        raise ValueError("Adresy z loginem i hasłem nie są obsługiwane.")
    try:
        host = f"[{host}]" if ":" in host else host.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError("Nieprawidłowa nazwa serwera.") from None
    netloc = f"{host}:{port}" if port else host
    path = urllib.parse.quote(parts.path or "/", safe="/%:=&~+!$,;'@()*[]")
    query = urllib.parse.quote(parts.query, safe="/%:=&?~+!$,;'@()*[]")
    return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize_filename(name: str) -> str:
    """Nazwę podaje serwer, więc usuwamy z niej ścieżki i znaki niedozwolone."""
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    name = re.sub(r'[<>:"|?*]', "_", name).strip().rstrip(". ")
    if name.split(".")[0].strip().upper() in _RESERVED:
        name = "_" + name
    if len(name) > 180:
        stem, ext = os.path.splitext(name)
        ext = ext[:20]
        name = stem[:180 - len(ext)] + ext
    return name


def filename_from_response(url: str, headers) -> str:
    name = headers.get_filename() or ""
    try:  # serwery często wysyłają surowe UTF-8, które http.client czyta jako latin-1
        name = name.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    name = sanitize_filename(name)
    if not name:
        path = urllib.parse.urlsplit(url).path
        name = sanitize_filename(urllib.parse.unquote(path.rsplit("/", 1)[-1]))
    if not name:
        name = "pobrany_plik" + (mimetypes.guess_extension(headers.get_content_type()) or "")
    return name


# =============================================================================
#  Silnik pobierania
# =============================================================================

PART_SUFFIX = ".part"        # niedokończony plik
META_SUFFIX = ".part.json"   # adres i dane potrzebne do bezpiecznego wznowienia

QUEUED = "queued"        # czeka na wolne miejsce w kolejce lub na swoją godzinę
CONNECTING = "connecting"
CONFLICT = "conflict"    # plik lub jego część już istnieje - decyduje użytkownik
RUNNING = "running"
WAITING = "waiting"      # przerwa przed automatycznym ponowieniem
CHECKING = "checking"    # liczenie sumy kontrolnej
PAUSED = "paused"
STOPPED = "stopped"      # przerwane przez użytkownika
ERROR = "error"
DONE = "done"

ACTIVE = (CONNECTING, RUNNING, WAITING, CHECKING)
RETRY_DELAYS = (5, 15, 60)       # sekundy przed kolejnymi próbami
SEGMENT_MIN = 8 * MB             # mniejszych fragmentów nie opłaca się tworzyć


class ResumeRefused(Exception):
    """Pobierania nie da się bezpiecznie kontynuować - trzeba zacząć od nowa."""


class ChecksumError(ResumeRefused):
    """Plik pobrano w całości, ale nie jest tym, czego oczekiwano."""


class DownloadError(Exception):
    """Błąd z gotowym komunikatem dla użytkownika."""


@dataclass
class Segment:
    """Fragment pliku [start, end); done to liczba bajtów pobranych od początku fragmentu."""
    start: int
    end: int
    done: int = 0

    @property
    def position(self) -> int:
        return self.start + self.done

    @property
    def left(self) -> int:
        return self.end - self.position


def split_segments(total: int, count: int) -> list[Segment]:
    count = max(1, min(count, total // SEGMENT_MIN))
    edges = [total * i // count for i in range(count + 1)]
    return [Segment(a, b) for a, b in zip(edges, edges[1:])]


@dataclass
class Meta:
    url: str
    total: int | None = None
    etag: str | None = None
    modified: str | None = None
    segments: list[list[int]] | None = None   # [start, end, done]; brak = pobieranie po kolei
    referer: str = ""
    checksum: str = ""

    @classmethod
    def load(cls, path: Path) -> Meta | None:
        try:
            data = json.loads(path.read_text("utf-8"))
            total = data.get("total")
            total = None if total is None else int(total)
            segments = data.get("segments") or None
            if segments:
                segments, edge = [[int(n) for n in item] for item in segments], 0
                for start, end, done in segments:
                    if start != edge or not 0 <= done <= end - start:
                        raise ValueError("uszkodzona lista fragmentów")
                    edge = end
                if edge != total:
                    raise ValueError("uszkodzona lista fragmentów")
            return cls(normalize_url(data["url"]), total, data.get("etag"), data.get("modified"),
                       segments, str(data.get("referer") or ""), str(data.get("checksum") or ""))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def save(self, path: Path):
        write_atomic(path, json.dumps(asdict(self)))

    def validator(self) -> str | None:
        """Wartość If-Range: gwarantuje, że serwer dośle ciąg dalszy TEGO SAMEGO pliku."""
        if self.etag and not self.etag.startswith("W/"):
            return self.etag
        return self.modified


def write_atomic(path: Path, text: str):
    """Zapis przez plik tymczasowy: przerwany nie zniszczy poprzedniej zawartości."""
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(text, "utf-8")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def make_sparse(file) -> bool:
    """Bez tego zapis w środku dużego pliku kazałby systemowi najpierw wypełnić go zerami."""
    k32 = ctypes.WinDLL("kernel32")
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID]
    return bool(k32.DeviceIoControl(msvcrt.get_osfhandle(file.fileno()), 0x900C4, None, 0, None, 0,
                                    ctypes.byref(wintypes.DWORD()), None))


HASHES = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}   # długość zapisu: algorytm


def parse_checksum(text: str) -> str:
    """Suma jako małe litery bez odstępów; ValueError, gdy to nie MD5/SHA."""
    text = re.sub(r"^(md5|sha-?\d+)\s*[:=]\s*", "", text.strip(), flags=re.IGNORECASE)
    text = re.sub(r"\s", "", text).lower()
    if text and (len(text) not in HASHES or not re.fullmatch(r"[0-9a-f]+", text)):
        raise ValueError("Suma kontrolna musi być w formacie MD5, SHA-1, SHA-256 lub SHA-512.")
    return text


def hash_file(path: Path, names: list[str], progress) -> dict[str, str]:
    """progress(przeczytane bajty) może przerwać liczenie wyjątkiem."""
    hashes, done = {name: hashlib.new(name) for name in names}, 0
    with open(path, "rb") as file:
        while data := file.read(MB):
            for item in hashes.values():
                item.update(data)
            done += len(data)
            progress(done)
    return {name: item.hexdigest() for name, item in hashes.items()}


class RateLimiter:
    """Wspólny limit prędkości wszystkich pobierań (bajty na sekundę, 0 = bez limitu)."""

    def __init__(self, limit: int = 0):
        self._lock = threading.Lock()
        self._limit, self._next, self._version = limit, 0.0, 0

    @property
    def limit(self) -> int:
        return self._limit

    @limit.setter
    def limit(self, value: int):
        with self._lock:
            self._limit, self._next = value, 0.0
            self._version += 1   # czekający według starego limitu mają ruszyć od razu

    def chunk(self, size: int) -> int:
        limit = self._limit
        return min(size, max(4 * KB, limit // 10)) if limit else size

    def wait(self, size: int, cancelled):
        with self._lock:
            if not self._limit:
                return
            self._next = max(self._next, time.monotonic()) + size / self._limit
            deadline, version = self._next, self._version
        while (left := deadline - time.monotonic()) > 0:
            if cancelled() or version != self._version:
                return
            time.sleep(min(left, 0.1))


class _Session:
    """Połączenia jednego pobierania wraz z zapisywanym plikiem.

    Odczytu z sieci nie da się w Windows natychmiast przerwać z innego wątku, dlatego
    abort() nie czeka na wątek, tylko odbiera mu plik. Porzucony wątek nie zmieni już
    niczego na dysku i sam się zakończy najpóźniej po upływie limitu czasu połączenia.
    """

    def __init__(self):
        self.cancelled = False
        self.received = False     # czy w tej próbie zapisano jakieś dane
        self.transferring = False
        self.lock = threading.RLock()
        self._socks: list[socket.socket] = []
        self._file = None

    def open_file(self, path: Path, mode: str) -> bool:
        with self.lock:
            if not self.cancelled:
                self._file = open(path, mode)
            return not self.cancelled

    def prepare_sparse(self, size: int) -> bool:
        with self.lock:
            if self.cancelled or not make_sparse(self._file):
                return False
            self._file.truncate(size)
            return True

    def write(self, data: bytes, segment: Segment | None = None) -> bool:
        with self.lock:
            if not self.cancelled:
                if segment:
                    self._file.seek(segment.position)
                self._file.write(data)
                self._file.flush()
                if segment:
                    segment.done += len(data)
                self.received = True
            return not self.cancelled

    def sync(self):
        """Utrwala dane na dysku, nie wstrzymując zapisu przez pozostałe wątki."""
        with self.lock:
            if self.cancelled or not self._file:
                return
            handle = os.dup(self._file.fileno())
        try:
            os.fsync(handle)
        finally:
            os.close(handle)

    def close_file(self):
        with self.lock:
            if self._file:
                file, self._file = self._file, None
                file.close()

    def attach(self, sock):
        with self.lock:
            self._socks = [s for s in self._socks if s.fileno() != -1] + [sock]
            if self.cancelled:
                self.disconnect()

    def abort(self):
        with self.lock:
            self.cancelled = True
            self.disconnect()
            self.close_file()

    def disconnect(self):
        with self.lock:
            for sock in self._socks:
                try:  # serwer przestaje wysyłać dane; z pominięciem warstwy SSL
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
                except OSError:
                    pass
            self._socks = []

    def tracked(self, base):
        session = self

        class Tracked(base):
            def connect(self):
                super().connect()
                session.attach(self.sock)

        return Tracked


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Hasło i ciasteczka są tylko dla serwera, któremu użytkownik je podał."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        new = super().redirect_request(request, fp, code, msg, headers, newurl)
        if new is not None:
            old_url, new_url = map(urllib.parse.urlsplit, (request.full_url, new.full_url))
            if old_url.hostname != new_url.hostname or (old_url.scheme, new_url.scheme) == ("https", "http"):
                new.remove_header("Authorization")
                new.remove_header("Cookie")
        return new


# Pliki zajęte przez trwające pobierania: dwa nie mogą pisać do tego samego.
_claims: dict[str, "Download"] = {}
_claims_lock = threading.Lock()


class Download:
    CHUNK = 256 * KB
    SPEED_WINDOW = 3.0
    SAVE_INTERVAL = 5.0

    def __init__(self, url: str, directory: Path | str, timeout: float = 20, segments: int = 1,
                 retries: tuple = (), limiter: RateLimiter | None = None):
        self.url = normalize_url(url)
        self.directory = Path(directory)
        self.timeout = timeout
        self.segments = segments
        self.retries = retries
        self.limiter = limiter or RateLimiter()
        self.checksum = ""
        self.login = self.password = self.cookie = self.referer = ""
        self.extra_headers: dict[str, str] = {}
        self.not_before: float | None = None   # planowany start (time.time())
        self.target: Path | None = None
        self.state = CONNECTING
        self.message = ""
        self.done = 0
        self.total: int | None = None
        self.resume_refused = False
        self.retry_at = 0.0           # czas następnej próby (time.monotonic())
        self._retry_mode = "probe"
        self._ranges = False          # czy serwer deklaruje obsługę wznawiania
        self._parts: list[Segment] | None = None
        self._meta: Meta | None = None
        self._hold = threading.Event()
        self._lock = threading.Lock()
        self._session: _Session | None = None
        self._samples: collections.deque = collections.deque()

    @classmethod
    def from_part(cls, part: Path, **kwargs) -> Download | None:
        """Odtwarza pobieranie z pliku .part pozostawionego na dysku."""
        target = part.with_name(part.name[:-len(PART_SUFFIX)])
        meta = Meta.load(target.with_name(target.name + META_SUFFIX))
        if meta is None:
            return None
        download = cls(meta.url, part.parent, **kwargs)
        download.target = target
        download.referer, download.checksum = meta.referer, meta.checksum
        download.done, download.total = download.downloaded_size(), meta.total
        return download

    # --- informacje dla interfejsu -------------------------------------------

    @property
    def part(self) -> Path:
        return self.target.with_name(self.target.name + PART_SUFFIX)

    @property
    def meta_path(self) -> Path:
        return self.target.with_name(self.target.name + META_SUFFIX)

    def part_size(self) -> int:
        try:
            return self.part.stat().st_size if self.target else 0
        except OSError:
            return 0

    def downloaded_size(self) -> int:
        """Przy pobieraniu fragmentami plik od razu ma pełny rozmiar - liczą się dane."""
        size = self.part_size()
        meta = Meta.load(self.meta_path) if size else None
        return sum(item[2] for item in meta.segments) if meta and meta.segments else size

    @property
    def can_resume(self) -> bool:
        return (not self.resume_refused and self.part_size() > 0
                and Meta.load(self.meta_path) is not None)

    @property
    def taken(self) -> bool:
        """Czy ten sam plik zapisuje właśnie inne pobieranie."""
        with _claims_lock:
            return self.target is not None and _claims.get(self._claim_key(), self) is not self

    @property
    def speed(self) -> float:
        now = time.monotonic()
        with self._lock:
            samples = self._samples
            while len(samples) > 1 and now - samples[0][0] > self.SPEED_WINDOW:
                samples.popleft()
            if self.state != RUNNING or not samples:
                return 0.0
            start, done = samples[0]
            return max(0, self.done - done) / max(now - start, 0.25)

    @property
    def eta(self) -> float | None:
        speed = self.speed
        if self.total is None or speed <= 0:
            return None
        return (self.total - self.done) / speed

    # --- sterowanie ----------------------------------------------------------

    def start(self):
        self.launch("probe")

    def resume(self):
        self.launch("resume")

    def restart(self):
        self.launch("restart")

    def retry_now(self):
        if self.state == WAITING:
            self.launch(self._retry_mode)

    def use_free_name(self):
        """Zapis pod wolną nazwą: plik (1).zip, plik (2).zip..."""
        stem, ext = os.path.splitext(self.target.name)
        number = 1
        while self.target.exists() or self.part.exists() or self.taken:
            self.target = self.directory / f"{stem} ({number}){ext}"
            number += 1

    def pause(self):
        if self.state != RUNNING:
            return
        # Gdy serwer umie wznawiać, zwalniamy połączenie: i tak by wygasło.
        # W przeciwnym razie trzymamy je otwarte, bo to jedyna szansa na ciąg dalszy.
        if self._ranges:
            self._session.abort()
            self._save_progress()
        with self._lock:
            if self.state == RUNNING:  # w międzyczasie mogło się zakończyć
                self.state = PAUSED
                self._hold.set()

    def unpause(self):
        if self.state != PAUSED:
            return
        if self._ranges:
            self.resume()
            return
        with self._lock:
            if self.state == PAUSED:
                self._reset_speed()
                self.state = RUNNING
                self._hold.clear()

    def stop(self):
        if self._session:
            self._session.abort()
        with self._lock:
            stopped = self.state in (*ACTIVE, PAUSED, QUEUED, CONFLICT)
            if stopped:
                self.state, self.message = STOPPED, "Pobieranie przerwane."
        if stopped:
            self._save_progress()
            self._release()

    def discard(self):
        """Usuwa niedokończony plik."""
        if self._session:
            self._session.abort()
        self._parts = None
        self.part.unlink(missing_ok=True)
        self.meta_path.unlink(missing_ok=True)
        self._release()

    # --- wnętrze -------------------------------------------------------------

    def _claim_key(self) -> str:
        return os.path.normcase(os.path.abspath(self.target))

    def _claim(self) -> bool:
        with _claims_lock:
            return _claims.setdefault(self._claim_key(), self) is self

    def _release(self):
        with _claims_lock:
            for key in [k for k, owner in _claims.items() if owner is self]:
                del _claims[key]

    def _save_progress(self):
        """Zapisuje postęp fragmentów; przy pobieraniu po kolei wystarcza rozmiar pliku."""
        if self._parts and self._meta and self.part_size():
            self._meta.segments = [[s.start, s.end, s.done] for s in self._parts]
            try:
                self._meta.save(self.meta_path)
            except OSError:
                pass  # zostaje poprzedni zapis: najwyżej część danych pobierze się ponownie

    def _reset_speed(self):
        self._samples.clear()
        self._samples.append((time.monotonic(), self.done))

    def launch(self, mode: str):
        if self._session:
            self._session.abort()
        session = _Session()
        with self._lock:
            self._session = session
            self.state = CONNECTING
            self.message = ""
            self.resume_refused = False
            self._hold.clear()
        threading.Thread(target=self._worker, args=(session, mode), daemon=True).start()

    def _set_state(self, session: _Session, state: str, message: str = "", refused=False):
        with session.lock:       # po abort() żaden stan nie może się już zmienić
            if session.cancelled:
                return
            if state in (DONE, ERROR, CONFLICT):
                self._release()
            with self._lock:
                self.state, self.message, self.resume_refused = state, message, refused

    def _worker(self, session: _Session, mode: str):
        attempt = 0
        while True:
            session.received = session.transferring = False
            try:
                self._download(session, mode)
                return
            except ResumeRefused as exc:
                session.close_file()
                self._set_state(session, ERROR, str(exc), refused=True)
                return
            except Exception as exc:  # każdy błąd ma trafić do okna, a nie zniknąć w wątku
                session.close_file()
                message = describe_error(exc)
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                if session.received:
                    attempt = 0
                if session.transferring:
                    mode = "resume" if self._ranges and self.can_resume else None
                if mode is None or attempt >= len(self.retries) or not is_temporary(exc):
                    self._set_state(session, ERROR, message)
                    return
                delay = max(self.retries[attempt], retry_after(exc))
                attempt += 1
                self._retry_mode, self.retry_at = mode, time.monotonic() + delay
                self._set_state(session, WAITING, message)
                while time.monotonic() < self.retry_at:
                    if session.cancelled:
                        return
                    time.sleep(0.05)
                self._set_state(session, CONNECTING)
                if session.cancelled:
                    return

    def _open(self, session: _Session, headers: dict):
        class Http(urllib.request.HTTPHandler):
            def http_open(self, request):
                return self.do_open(session.tracked(http.client.HTTPConnection), request)

        class Https(urllib.request.HTTPSHandler):
            def https_open(self, request):
                return self.do_open(session.tracked(http.client.HTTPSConnection), request,
                                    context=ssl.create_default_context())

        own = {}
        if self.login or self.password:
            token = base64.b64encode(f"{self.login}:{self.password}".encode()).decode()
            own["Authorization"] = f"Basic {token}"
        if self.cookie:
            own["Cookie"] = self.cookie
        if self.referer:
            own["Referer"] = self.referer
        request = urllib.request.Request(self.url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MC++/2.0",
            "Accept": "*/*", "Accept-Encoding": "identity", **self.extra_headers, **own, **headers})
        return urllib.request.build_opener(Http, Https, _Redirect).open(request, timeout=self.timeout)

    def _if_range(self, meta: Meta) -> str | None:
        return meta.validator() if meta.url == self.url else None

    def _check_space(self, needed: int | None):
        if needed is None:
            return
        free = shutil.disk_usage(self.directory).free
        if needed > free:
            raise DownloadError(f"Za mało miejsca na dysku: potrzeba {human_size(needed)}, "
                                f"wolne {human_size(free)}.")

    def _download(self, session: _Session, mode: str):
        offset, meta, headers, if_range = 0, None, {}, None
        if mode != "probe" and not self._claim():
            self._set_state(session, CONFLICT)
            return
        if mode == "resume":
            meta = Meta.load(self.meta_path)
            offset = self.part_size()
            if meta is None or offset == 0:
                offset = 0
            elif meta.segments:
                if offset != meta.total:
                    raise ResumeRefused("Niedokończony plik jest uszkodzony.")
                self._check_space(meta.total - self.downloaded_size())
                return self._transfer_segments(session, meta, [Segment(*s) for s in meta.segments])
            else:
                self.done, self.total = offset, meta.total
                if meta.total == offset:
                    return self._finish(session)
                if meta.total is not None and offset > meta.total:
                    raise ResumeRefused("Niedokończony plik jest uszkodzony.")
                headers["Range"] = f"bytes={offset}-"
                if_range = self._if_range(meta)
                if if_range:
                    headers["If-Range"] = if_range

        try:
            response = self._open(session, headers)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and offset:
                exc.close()
                size = re.fullmatch(r"bytes \*/(\d+)", exc.headers.get("Content-Range", ""))
                if size and int(size[1]) == offset and meta.total in (None, offset):
                    self.total = offset
                    return self._finish(session)
                raise ResumeRefused("Plik na serwerze ma inny rozmiar niż poprzednio.") from None
            raise

        with response:
            if session.cancelled:
                return
            if mode == "probe":
                self.target = self.directory / filename_from_response(response.url, response.headers)
                length = response.headers.get("Content-Length", "")
                self.total = int(length) if length.isdigit() else None
                # Najpierw rezerwacja: dwa pobierania mogą sprawdzać tę samą nazwę równocześnie.
                if not self._claim() or self.target.exists() or self.part.exists():
                    self._set_state(session, CONFLICT)
                    return
            if offset:
                self._check_partial(response, offset, meta, if_range)
                self._ranges = True
                self._check_space(None if self.total is None else self.total - offset)
            else:
                length = response.headers.get("Content-Length", "")
                self.total = int(length) if length.isdigit() else None
                self._ranges = "bytes" in response.headers.get("Accept-Ranges", "").lower()
                if self.total is not None:   # stara część zostanie zastąpiona
                    self._check_space(self.total - self.downloaded_size())
            meta = Meta(self.url, self.total, response.headers.get("ETag"),
                        response.headers.get("Last-Modified"), None, self.referer, self.checksum)
            parts = split_segments(self.total, self.segments) if (
                not offset and self._ranges and self.total and meta.validator()) else []
            if len(parts) < 2:
                self._transfer(session, response, offset, meta)
                return
            try:
                self._transfer_segments(session, meta, parts, response)
                return
            except ChecksumError:
                raise
            except ResumeRefused:
                pass
        # Serwer obiecał obsługę fragmentów, ale jej nie ma - pobieramy zwyczajnie.
        session.close_file()
        self.segments = 1
        self._download(session, "restart")

    def _check_partial(self, response, offset: int, meta: Meta, if_range: str | None):
        if response.status != 206:
            raise ResumeRefused("Serwer nie pozwala wznowić tego pliku lub plik się zmienił.")
        found = re.fullmatch(r"bytes (\d+)-\d+/(\d+|\*)", response.headers.get("Content-Range", ""))
        if not found or int(found[1]) != offset:
            raise ResumeRefused("Serwer odesłał niewłaściwy fragment pliku.")
        total = None if found[2] == "*" else int(found[2])
        changed = meta.total is not None and total is not None and total != meta.total
        # Inny adres (np. odnowiony link) wolno kontynuować tylko przy znanym, zgodnym rozmiarze.
        if meta.url != self.url:
            changed = changed or meta.total is None or total is None
        elif not if_range and meta.etag and response.headers.get("ETag"):
            changed = changed or meta.etag != response.headers["ETag"]
        if changed:
            raise ResumeRefused("Plik na serwerze różni się od pobranej części.")
        self.total = total if total is not None else meta.total

    def _start_transfer(self, session: _Session, done: int):
        with self._lock:
            self.done = done
            self._reset_speed()
        session.transferring = True

    def _count(self, size: int):
        with self._lock:
            self.done += size
            now = time.monotonic()
            if now - self._samples[-1][0] >= 0.1:
                self._samples.append((now, self.done))

    def _open_part(self, session: _Session, mode: str) -> bool:
        with session.lock:
            if mode == "wb" and not session.cancelled:
                # Dane starej części nie mogą nawet przez chwilę opisywać nowego pliku.
                self._parts = None
                self.meta_path.unlink(missing_ok=True)
            return session.open_file(self.part, mode)

    def _transfer(self, session: _Session, response, offset: int, meta: Meta):
        self._parts = None
        if not self._open_part(session, "ab" if offset else "wb"):
            return
        meta.save(self.meta_path)
        self._start_transfer(session, offset)
        self._set_state(session, RUNNING)
        while True:
            while self._hold.is_set() and not session.cancelled:
                time.sleep(0.05)
            data = response.read1(self.limiter.chunk(self.CHUNK))
            if not data:
                break
            if not session.write(data):
                return
            self._count(len(data))
            self.limiter.wait(len(data), lambda: session.cancelled)
        if self.total is not None and self.done < self.total:
            raise ConnectionError("przedwczesny koniec danych")
        self._finish(session)

    def _transfer_segments(self, session: _Session, meta: Meta, parts: list[Segment], response=None):
        """Pobiera fragmenty kilkoma połączeniami; pierwsze może już być otwarte (response).

        Gdy serwer odrzuci lub zerwie dodatkowe połączenie, jego fragment przejmują pozostałe.
        """
        fresh = response is not None
        if not self._open_part(session, "wb" if fresh else "r+b"):
            return
        if fresh and not session.prepare_sparse(meta.total):
            if not session.cancelled:    # system plików bez plików rzadkich (np. pendrive)
                session.close_file()
                self._transfer(session, response, 0, meta)
            return
        renewed = Meta(self.url, meta.total, meta.etag if fresh or meta.url == self.url else None,
                       meta.modified if fresh or meta.url == self.url else None, None,
                       self.referer, self.checksum)
        self._ranges, self.total = True, meta.total
        lock, failures = threading.Lock(), []
        pending = collections.deque(part for part in parts if part.left)

        def stopped() -> bool:
            return session.cancelled or bool(failures)

        def work(opened=None):
            nonlocal alive
            part = None
            try:
                while not stopped():
                    with lock:
                        if not pending:
                            return
                        part = pending.popleft()
                    self._read_segment(session, part, meta, opened, stopped)
                    part = opened = None
            except Exception as exc:
                with lock:
                    if part is not None:
                        pending.append(part)
                    if alive == 1 or not is_connection_error(exc):
                        failures.append(exc)
                    elif isinstance(exc, urllib.error.HTTPError):
                        exc.close()
                if failures:
                    session.disconnect()
            finally:
                with lock:
                    alive -= 1

        with session.lock:
            if session.cancelled:
                return
            self._parts, self._meta = parts, renewed
            if fresh:
                renewed.segments = [[s.start, s.end, s.done] for s in parts]
                renewed.save(self.meta_path)
        self._start_transfer(session, sum(part.done for part in parts))
        if fresh:
            self._set_state(session, RUNNING)
        while pending and not stopped():
            count = max(1, min(self.segments, len(pending)))
            alive = count
            threads = [threading.Thread(target=work, args=(response if i == 0 else None,), daemon=True)
                       for i in range(count)]
            response = None
            for thread in threads:
                thread.start()
            saved = time.monotonic()
            while any(thread.is_alive() for thread in threads):
                threads[0].join(0.05)
                if not threads[0].is_alive():
                    time.sleep(0.02)
                if session.cancelled:
                    return
                if time.monotonic() - saved >= self.SAVE_INTERVAL:
                    # Kolejność ma znaczenie: zapis postępu nie może wyprzedzić danych na dysku.
                    state = [[s.start, s.end, s.done] for s in parts]
                    session.sync()
                    with session.lock:
                        if session.cancelled:
                            return
                        renewed.segments = state
                        try:
                            renewed.save(self.meta_path)
                        except OSError:
                            pass
                    saved = time.monotonic()
        with session.lock:
            if session.cancelled:
                return
            self._save_progress()
        if failures:
            raise failures[0]
        self._finish(session)

    def _read_segment(self, session: _Session, part: Segment, meta: Meta, response, stopped):
        if response is None:
            headers = {"Range": f"bytes={part.position}-{part.end - 1}"}
            if_range = self._if_range(meta)
            if if_range:
                headers["If-Range"] = if_range
            response = self._open(session, headers)
            with response:
                self._check_partial(response, part.position, meta, if_range)
                self._read_part(session, part, response, stopped)
        else:
            with response:
                self._read_part(session, part, response, stopped)

    def _read_part(self, session: _Session, part: Segment, response, stopped):
        if self.state == CONNECTING:
            self._set_state(session, RUNNING)
        while part.left and not stopped():
            data = response.read1(min(part.left, self.limiter.chunk(self.CHUNK)))
            if not data:
                raise ConnectionError("przedwczesny koniec danych")
            if not session.write(data, part):
                return
            self._count(len(data))
            self.limiter.wait(len(data), stopped)

    def _verify(self, session: _Session):
        name = HASHES[len(self.checksum)]
        self._set_state(session, CHECKING)

        def progress(_done):
            if session.cancelled:
                raise Cancelled
        if hash_file(self.part, [name], progress)[name] != self.checksum:
            raise ChecksumError("Suma kontrolna się nie zgadza - plik jest uszkodzony lub inny.")

    def _finish(self, session: _Session):
        session.close_file()
        if self.checksum:
            try:
                self._verify(session)
            except Cancelled:
                return
        with session.lock:
            if session.cancelled:
                return
            os.replace(self.part, self.target)
            self.meta_path.unlink(missing_ok=True)
            self._parts = None
            self._set_state(session, DONE, "Suma kontrolna się zgadza." if self.checksum
                            else "Plik został pobrany.")


def is_connection_error(exc: BaseException) -> bool:
    """Błąd serwera lub sieci - w odróżnieniu od błędu dysku albo zmiany pliku."""
    return isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError,
                            http.client.HTTPException, ssl.SSLError))


def is_temporary(exc: BaseException) -> bool:
    """Czy jest sens próbować ponownie bez udziału użytkownika."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 429, 500, 502, 503, 504)
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        exc = exc.reason
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    return (isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError,
                             http.client.HTTPException, ssl.SSLError))
            or getattr(exc, "winerror", None) in (10050, 10051, 10065))   # sieć niedostępna


def retry_after(exc: BaseException) -> int:
    """Serwer może sam podać, ile sekund odczekać."""
    value = (exc.headers.get("Retry-After") or "") if isinstance(exc, urllib.error.HTTPError) else ""
    return min(int(value), 600) if value.isdigit() else 0


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, DownloadError):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        hints = {401: "wymagane logowanie", 403: "brak dostępu", 404: "nie ma takiego pliku",
                 410: "plik usunięto", 429: "zbyt wiele żądań", 503: "serwer przeciążony"}
        return f"Serwer odrzucił żądanie: {exc.code} ({hints.get(exc.code, exc.reason)})."
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        exc = exc.reason
    if isinstance(exc, socket.gaierror):
        return "Nie znaleziono serwera. Sprawdź adres i połączenie z internetem."
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "Certyfikat serwera jest nieprawidłowy."
    if isinstance(exc, TimeoutError):
        return "Serwer przestał odpowiadać."
    if isinstance(exc, ConnectionRefusedError):
        return "Serwer odrzucił połączenie."
    if isinstance(exc, (ConnectionError, http.client.HTTPException, ssl.SSLError)):
        return "Połączenie zostało zerwane."
    if isinstance(exc, FileExistsError):
        return "Taka nazwa już istnieje."
    if isinstance(exc, PermissionError):
        return "Brak uprawnień do zapisu albo plik jest używany przez inny program."
    if isinstance(exc, OSError) and (exc.errno == errno.ENOSPC or
                                     getattr(exc, "winerror", None) == 112):
        return "Brak miejsca na dysku."
    return f"Błąd: {exc or type(exc).__name__}"


# =============================================================================
#  Ustawienia, historia i kolejka
# =============================================================================

def config_dir() -> Path:
    return Path(os.environ.get("MCPP_HOME") or
                Path(os.environ.get("APPDATA") or Path.home()) / "MC++")


SORTS = {"name": "Nazwa", "ext": "Typ", "size": "Rozmiar", "date": "Data"}


@dataclass
class Settings:
    left: str = ""
    right: str = ""
    sort: str = "name"
    reverse: bool = False
    hidden: bool = False
    parallel: int = 3        # ile plików naraz
    segments: int = 4        # ile połączeń na jeden plik
    limit: int = 0           # KB/s, 0 = bez limitu
    retry: bool = True
    sound: bool = True
    shell: str = "auto"      # auto, ps lub cmd
    theme: str = "classic"   # motyw kolorystyczny
    color_by_type: bool = True
    git_status: bool = True
    horizontal: bool = False  # Alt+, układ poziomy/pionowy paneli
    natural_sort: bool = False
    dirs_first: bool = True
    external_editor: str = ""
    auto_extract: bool = False
    clipboard_watch: bool = False
    download_rules: list = field(default_factory=list)   # [{"mask": "*.iso", "dir": "..."}]
    favorites: list = field(default_factory=list)
    tabs: list = field(default_factory=list)      # katalogi w kartach lewego i prawego panelu
    commands: list = field(default_factory=list)  # ostatnio wpisane komendy
    queue: list = field(default_factory=list)   # niedokończone pobierania (bez haseł)

    def __post_init__(self):
        self.path: Path | None = None

    @classmethod
    def load(cls, path: Path) -> Settings:
        settings = cls()
        settings.path = path
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for item in fields(cls):
                if type(data.get(item.name)) is type(getattr(settings, item.name)):
                    setattr(settings, item.name, data[item.name])
        settings.parallel = max(1, min(settings.parallel, 10))
        settings.segments = max(1, min(settings.segments, 16))
        settings.limit = max(0, settings.limit)
        settings.favorites = [f for f in settings.favorites if isinstance(f, str)]
        settings.commands = [c for c in settings.commands if isinstance(c, str)]
        settings.tabs = [[p for p in side if isinstance(p, str) and p][:App.MAX_TABS]
                         for side in settings.tabs if isinstance(side, list)][:2]
        if settings.shell not in SHELLS:
            settings.shell = "auto"
        if settings.sort not in SORTS:
            settings.sort = "name"
        if settings.theme not in mc_themes.THEMES:
            settings.theme = "classic"
        settings.download_rules = [r for r in settings.download_rules if isinstance(r, dict)
                                   and isinstance(r.get("mask"), str) and isinstance(r.get("dir"), str)]
        return settings

    def save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(self.path, json.dumps(asdict(self), ensure_ascii=False, indent=1))
        except OSError:
            pass  # brak zapisu ustawień nie może przeszkodzić w pracy


class History:
    LIMIT = 500

    def __init__(self, path: Path | None):
        self.path = path
        self.items: list[dict] = []    # od najstarszego
        try:
            lines = path.read_text("utf-8", "replace").splitlines() if path else []
        except OSError:
            lines = []
        for line in lines[-self.LIMIT:]:
            try:
                item = json.loads(line)
                self.items.append({"time": float(item["time"]), "size": int(item["size"]), **{
                    key: str(item[key]) for key in ("url", "name", "directory", "result")}})
            except (ValueError, KeyError, TypeError):
                continue
        if len(lines) > self.LIMIT:
            self._rewrite()

    def add(self, download: Download):
        results = {DONE: "Pobrano", STOPPED: "Przerwano"}
        item = {"time": time.time(), "url": download.url,
                "name": download.target.name if download.target else "", "size": download.done,
                "directory": str(download.directory),
                "result": results.get(download.state, download.message)}
        self.items.append(item)
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as file:
                    file.write(json.dumps(item, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def remove(self, item: dict):
        self.items.remove(item)
        self._rewrite()

    def clear(self):
        self.items = []
        self._rewrite()

    def _rewrite(self):
        if self.path:
            try:
                write_atomic(self.path, "".join(
                    json.dumps(item, ensure_ascii=False) + "\n" for item in self.items))
            except OSError:
                pass


class DownloadQueue:
    """Pobierania w kolejności dodania. pump() trzeba wywoływać regularnie."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.limiter = RateLimiter(settings.limit * KB)
        self.items: list[Download] = []
        self.after = ""             # "", "sleep" lub "shutdown" po zakończeniu wszystkiego
        self._modes: dict[Download, str] = {}
        self._seen: dict[Download, str] = {}
        self._worked = False

    def options(self) -> dict:
        return {"segments": self.settings.segments, "limiter": self.limiter,
                "retries": RETRY_DELAYS if self.settings.retry else ()}

    def submit(self, download: Download, mode: str):
        """Ustawia w kolejce; mode: probe, resume lub restart."""
        if download not in self.items:
            self.items.append(download)
        download.state, download.message = QUEUED, ""
        self._modes[download] = mode
        self._seen[download] = QUEUED
        self.pump_starts()

    def continue_(self, download: Download) -> bool:
        """Wznawia bez pytania, o ile nie grozi to nadpisaniem czegokolwiek."""
        if download.state == PAUSED:
            download.unpause()
        elif download.state == WAITING:
            download.retry_now()
        elif download.state in (STOPPED, ERROR) and (download.target is None or download.can_resume):
            self.submit(download, "probe" if download.target is None else "resume")
        else:
            return False
        return True

    def remove(self, download: Download):
        download.stop()
        self.items.remove(download)
        self._modes.pop(download, None)
        self._seen.pop(download, None)

    def active(self) -> list[Download]:
        return [d for d in self.items if d.state in ACTIVE]

    def unfinished(self) -> list[Download]:
        """Pobierania, które mają się jeszcze wykonać bez udziału użytkownika."""
        return [d for d in self.items if d.state in (*ACTIVE, QUEUED, PAUSED)]

    def find(self, target: Path) -> Download | None:
        key = os.path.normcase(os.path.abspath(target))
        return next((d for d in self.items if d.target and d.state != DONE
                     and os.path.normcase(os.path.abspath(d.target)) == key), None)

    def uses(self, path: Path) -> bool:
        """Czy plik lub coś w tym katalogu należy do trwającego pobierania."""
        path = Path(os.path.normcase(path))
        return any(Path(os.path.normcase(d.part)).is_relative_to(path)
                   or Path(os.path.normcase(d.meta_path)).is_relative_to(path)
                   for d in self.unfinished() if d.target)

    def pump_starts(self):
        free = self.settings.parallel - len(self.active())
        for download in self.items:
            if free <= 0:
                break
            if download.state == QUEUED and (download.not_before or 0) <= time.time():
                download.not_before = None
                download.launch(self._modes.pop(download, "probe"))
                free -= 1

    def pump(self) -> list[Download]:
        """Uruchamia kolejne pobierania; zwraca te, które właśnie się zatrzymały."""
        ended = []
        for download in self.items:
            state = download.state
            if state != self._seen.get(download):
                self._seen[download] = state
                if state in (DONE, ERROR, STOPPED, CONFLICT):
                    ended.append(download)
                    self._worked = True
        self.pump_starts()
        return ended

    def set_after(self, action: str):
        self.after, self._worked = action, False

    def power_due(self) -> bool:
        return bool(self.after) and self._worked and not self.unfinished()

    def totals(self) -> tuple[int, int | None, float]:
        """Pobrano, razem (None = nieznane) i prędkość trwających pobierań."""
        items = [d for d in self.active()]
        total = None if any(d.total is None for d in items) else sum(d.total for d in items)
        return sum(d.done for d in items), total, sum(d.speed for d in items)

    # --- zapis między uruchomieniami -----------------------------------------

    def dump(self) -> list[dict]:
        return [{"url": d.url, "directory": str(d.directory), "referer": d.referer,
                 "checksum": d.checksum, "target": d.target.name if d.target else ""}
                for d in self.items if d.state != DONE]

    def restore(self, data: list):
        for item in data:
            try:
                download = None
                directory = Path(item["directory"])
                if item["target"]:
                    part = directory / (sanitize_filename(item["target"]) + PART_SUFFIX)
                    download = Download.from_part(part, **self.options()) if part.exists() else None
                if download is None:
                    download = Download(item["url"], directory, **self.options())
                    download.referer = str(item["referer"])
                    download.checksum = parse_checksum(item["checksum"])
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            download.state, download.message = STOPPED, "Z poprzedniego uruchomienia programu."
            self.items.append(download)
            self._seen[download] = STOPPED


def parse_url_list(text: str) -> tuple[list[str], list[str]]:
    """Adresy z kolejnych wierszy (bez powtórzeń) oraz wiersze, które adresami nie są."""
    urls, bad = [], []
    for line in text.splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        try:
            if re.search(r"\s", line):
                raise ValueError
            url = normalize_url(line)
            if url not in urls:
                urls.append(url)
        except ValueError:
            bad.append(line)
    return urls, bad


def parse_start(text: str, now: float | None = None) -> float | None:
    """"23:30" -> najbliższa taka godzina; pusty tekst -> None (od razu)."""
    text = text.strip()
    if not text:
        return None
    found = re.fullmatch(r"(\d{1,2})[:.](\d{2})", text)
    if not found or int(found[1]) > 23 or int(found[2]) > 59:
        raise ValueError("Godzinę startu wpisz w postaci GG:MM, np. 23:30.")
    now = time.time() if now is None else now
    today = time.localtime(now)
    parts = [today.tm_year, today.tm_mon, today.tm_mday, int(found[1]), int(found[2]), 0, 0, 0, -1]
    moment = time.mktime(tuple(parts))
    if moment <= now:
        parts[2] += 1    # mktime sam przechodzi do następnego miesiąca
        moment = time.mktime(tuple(parts))
    return moment


def split_credentials(text: str) -> tuple[str, str, str]:
    """https://login:hasło@serwer/plik -> adres bez danych logowania, login, hasło."""
    found = re.match(r"\s*(https?://)([^/?#@]*)@(.*)", text, re.IGNORECASE | re.DOTALL)
    if not found:
        return text, "", ""
    login, _, password = found[2].partition(":")
    return found[1] + found[3], urllib.parse.unquote(login), urllib.parse.unquote(password)


def power(action: str):
    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", "0"], creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)


# =============================================================================
#  Operacje na plikach
# =============================================================================

COPY, MOVE, DELETE = "copy", "move", "delete"


class Cancelled(Exception):
    """Użytkownik przerwał operację."""


class OperationError(Exception):
    """Pozycja, której nie da się przetworzyć; reszta operacji trwa dalej."""


_COPY_PROGRESS = ctypes.WINFUNCTYPE(
    wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID)


def system_copy(source: Path, target: Path, progress) -> None:
    """Kopiowanie funkcją systemu: zachowuje daty, atrybuty i dodatkowe strumienie pliku.

    progress(bajty) jest wywoływane w trakcie; wyjątek z niego przerywa kopiowanie.
    """
    failure = None

    def callback(_total, transferred, *_):
        nonlocal failure
        try:
            progress(transferred)
            return 0
        except BaseException as exc:  # wyjątek nie może przejść przez kod systemu
            failure = exc
            return 1                  # PROGRESS_CANCEL

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CopyFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, _COPY_PROGRESS,
                                wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD]
    copied = k32.CopyFileExW(str(source), str(target), _COPY_PROGRESS(callback), None, None, 1)
    code = ctypes.get_last_error()
    if failure:
        raise failure
    if not copied:
        raise ctypes.WinError(code)


class _ShellOperation(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
        _layout_ = "ms"
    _fields_ = [("hwnd", wintypes.HWND), ("function", wintypes.UINT), ("source", ctypes.c_void_p),
                ("target", ctypes.c_void_p), ("flags", wintypes.WORD), ("aborted", wintypes.BOOL),
                ("mappings", wintypes.LPVOID), ("title", wintypes.LPCWSTR)]


def has_recycle_bin(path: Path) -> bool:
    """Kosz mają dyski stałe; pendrive'y i dyski sieciowe - nie."""
    k32 = ctypes.WinDLL("kernel32")
    k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    return k32.GetDriveTypeW(path.anchor) == 3


def system_delete(path: Path, permanent: bool) -> None:
    # Bez okien Windows. Wyjątek: 0x4000 każe systemowi ostrzec, gdyby pliku jednak
    # nie dało się przenieść do Kosza (wyłączony Kosz, zbyt duży plik).
    flags = 0x4 | 0x10 | 0x400 | (0 if permanent else 0x40 | 0x4000)
    names = ctypes.create_unicode_buffer(str(path) + "\0")  # lista kończy się dwoma zerami
    operation = _ShellOperation(function=3, source=ctypes.addressof(names), flags=flags)
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if operation.aborted:
        raise Cancelled
    if os.path.lexists(path):
        raise OperationError("nie można usunąć (plik w użyciu lub brak uprawnień)")


def make_writable(path: Path):
    if not os.stat(path).st_mode & stat.S_IWRITE:
        os.chmod(path, stat.S_IWRITE)


def is_link(info: os.stat_result) -> bool:
    return info.st_reparse_tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)


class FileOperation:
    """Kopiuje, przenosi lub usuwa podane pliki i katalogi.

    tick(operacja)     - wywoływane często; rysuje postęp i może zgłosić Cancelled
    ask(źródło, cel)   - pytanie o nadpisanie: "yes", "all", "no" lub "none"
    Błąd jednego pliku trafia do errors i nie zatrzymuje pozostałych.
    """

    def __init__(self, kind: str, sources: list[Path], target: Path | None, tick, ask=None,
                 permanent: bool = False):
        self.kind, self.sources, self.target = kind, sources, target
        self.permanent = permanent
        self.current = sources[0].name
        self.items_done = 0
        self.bytes_done = self.bytes_total = 0
        self.errors: list[str] = []
        self.failed: list[Path] = []
        self.journal: list[tuple] = []     # wykonane kroki, które można cofnąć
        self.overwritten = 0
        self.completed: set[str] = set()   # nazwy pozycji wykonanych w całości
        self.cancelled = False
        self._tick, self._ask = tick, ask
        self._overwrite: bool | None = None  # odpowiedź "dla wszystkich"
        # W obrębie jednego dysku przeniesienie to tylko zmiana nazwy.
        self._rename = kind == MOVE and self._same_volume()

    def _same_volume(self) -> bool:
        return os.stat(self.sources[0].parent).st_dev == os.stat(self.target).st_dev

    def run(self):
        try:
            if self.kind != DELETE and not self._rename:
                for source in self.sources:
                    self._scan(source)
            for source in self.sources:
                if self._delete(source) if self.kind == DELETE else self._put_top(source):
                    self.completed.add(source.name)
                self.items_done += 1
        except Cancelled:
            self.cancelled = True

    def _fail(self, path: Path, exc: Exception):
        reason = str(exc) if isinstance(exc, OperationError) else describe_error(exc)
        self.errors.append(f"{path.name}: {reason}")
        self.failed.append(path)

    def _scan(self, path: Path):
        self._tick(self)
        try:
            info = path.lstat()
            if is_link(info):
                return
            if stat.S_ISDIR(info.st_mode):
                for child in path.iterdir():
                    self._scan(child)
            else:
                self.bytes_total += info.st_size
        except OSError:
            pass  # ten sam błąd zostanie zgłoszony przy kopiowaniu

    def _delete(self, path: Path) -> bool:
        self.current = path.name
        self._tick(self)
        try:
            started = time.time()
            system_delete(path, self.permanent)
            if not self.permanent:
                self.journal.append(("bin", path, started))
            return True
        except (OSError, OperationError) as exc:
            self._fail(path, exc)
            return False

    def _put_top(self, source: Path) -> bool:
        inner = os.path.normcase(os.path.realpath(self.target))
        outer = os.path.normcase(os.path.realpath(source))
        if inner == outer or inner.startswith(outer.rstrip("\\") + "\\"):
            self._fail(source, OperationError("katalogu nie można umieścić w nim samym"))
            return False
        return self._put(source, self.target / source.name)

    def _put(self, source: Path, target: Path) -> bool:
        """Kopiuje lub przenosi jedną pozycję. Zwraca False, gdy coś pominięto."""
        self.current = source.name
        self._tick(self)
        try:
            info = source.lstat()
            exists = os.path.lexists(target)
            if exists and os.path.exists(target) and os.path.samefile(source, target):
                raise OperationError("źródło i cel to ten sam plik")
            if self._rename and not exists:
                os.rename(source, target)
                self.journal.append(("move", source, target))
                return True
            if is_link(info):
                raise OperationError("łącza symboliczne nie są kopiowane")
            if stat.S_ISDIR(info.st_mode):
                return self._put_directory(source, target, exists)
            if exists:
                if target.is_dir():
                    raise OperationError("w miejscu docelowym jest katalog o tej nazwie")
                if not self._may_overwrite(source, target):
                    self.bytes_done += info.st_size
                    return False
            if self._rename:
                make_writable(target)
                os.replace(source, target)
            else:
                self._copy_file(source, target, info.st_size)
                if self.kind == MOVE:
                    make_writable(source)
                    source.unlink()
            if self.kind == MOVE:
                self.journal.append(("move", source, target))
                self.overwritten += exists
            return True
        except (OSError, OperationError) as exc:
            self._fail(source, exc)
            return False

    def _put_directory(self, source: Path, target: Path, exists: bool) -> bool:
        if exists and not target.is_dir():
            raise OperationError("w miejscu docelowym jest plik o tej nazwie")
        if not exists:
            target.mkdir()
            if self.kind == MOVE:
                self.journal.append(("mkdir", target))
        complete = True
        for child in sorted(source.iterdir()):
            complete = self._put(child, target / child.name) and complete
        if not exists:
            shutil.copystat(source, target)
        if self.kind == MOVE and complete:
            make_writable(source)
            source.rmdir()
            self.journal.append(("rmdir", source))
        return complete

    def _may_overwrite(self, source: Path, target: Path) -> bool:
        if self._overwrite is None:
            answer = self._ask(source, target)
            if answer in ("all", "none"):
                self._overwrite = answer == "all"
            return answer in ("yes", "all")
        return self._overwrite

    def _copy_file(self, source: Path, target: Path, size: int):
        # Kopia powstaje pod nazwą tymczasową, więc przerwanie nie zniszczy pliku,
        # który miał być nadpisany, ani nie zostawi uciętej kopii.
        start, temporary = self.bytes_done, temporary_name(target)

        def progress(transferred: int):
            self.bytes_done = start + min(transferred, size)
            self._tick(self)

        try:
            system_copy(source, temporary, progress)
            if target.exists():
                make_writable(target)
            os.replace(temporary, target)
        finally:
            self.bytes_done = start + size
            if os.path.lexists(temporary):
                make_writable(temporary)
                temporary.unlink()


@dataclass
class UndoEntry:
    label: str
    steps: list[tuple]           # ("move", skąd, dokąd), ("mkdir", p), ("rmdir", p), ("bin", p, czas)
    lost: int = 0                # pliki nadpisane przy przenoszeniu - tych nie da się odzyskać
    names: tuple | None = None   # (katalog, [(stara, nowa)]) po zmianie nazw


def recycled(path: Path, since: float) -> tuple[Path, Path] | None:
    """Szuka w Koszu pozycji usuniętej spod podanej ścieżki: (dane, plik opisu)."""
    best = None
    for folder in Path(path.anchor, "$Recycle.Bin").glob("*"):
        try:
            infos = [i.path for i in os.scandir(folder) if i.name.upper().startswith("$I")]
        except OSError:
            continue             # Kosz innego użytkownika
        for info in infos:
            try:
                data = Path(info).read_bytes()
            except OSError:
                continue
            if len(data) < 28 or data[0] not in (1, 2):
                continue
            # wersja, rozmiar, czas usunięcia (100 ns od 1601 r.), [długość,] ścieżka UTF-16
            moment = int.from_bytes(data[16:24], "little") / 1e7 - 11644473600
            name = data[24 if data[0] == 1 else 28:].decode("utf-16-le", "replace").split("\0")[0]
            if os.path.normcase(name) == os.path.normcase(path) and moment >= since - 3:
                content = Path(info).with_name("$R" + Path(info).name[2:])
                if os.path.lexists(content) and (best is None or moment > best[0]):
                    best = moment, content, Path(info)
    return best[1:] if best else None


class UndoOperation(FileOperation):
    """Wykonuje kroki dziennika od końca. W remaining zostają te, których nie udało się cofnąć."""

    def __init__(self, entry: UndoEntry, tick):
        super().__init__(COPY, [step[1] for step in entry.steps], None, tick)
        self.steps = entry.steps
        self.remaining: list[tuple] = []

    def run(self):
        for number in range(len(self.steps) - 1, -1, -1):
            step = self.steps[number]
            self.current = step[1].name
            try:
                self._tick(self)
                self._undo(*step)
            except Cancelled:
                self.cancelled = True
                self.remaining = self.steps[:number + 1] + self.remaining
                return
            except (OSError, OperationError) as exc:
                self._fail(step[1], exc)
                self.remaining.insert(0, step)
            self.items_done += 1

    def _undo(self, kind: str, path: Path, detail=None):
        if kind == "mkdir":
            if path.is_dir():
                if any(path.iterdir()):
                    raise OperationError("katalog nie jest pusty, więc zostaje")
                path.rmdir()
            return
        if kind == "rmdir":
            path.mkdir(parents=True, exist_ok=True)
            return
        if os.path.lexists(path):
            raise OperationError("w dawnym miejscu jest już plik o tej nazwie")
        if kind == "bin":
            found = recycled(path, detail)
            if found is None:
                raise OperationError("nie ma go już w Koszu")
            path.parent.mkdir(parents=True, exist_ok=True)
            os.rename(found[0], path)
            found[1].unlink(missing_ok=True)
            return
        if not os.path.lexists(detail):
            raise OperationError(f"nie ma go już w katalogu {detail.parent}")
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.stat(path.parent).st_dev == os.stat(detail.parent).st_dev:
            os.rename(detail, path)
        else:
            self._copy_file(detail, path, detail.stat().st_size)
            make_writable(detail)
            detail.unlink()


# --- kto używa pliku ----------------------------------------------------------

class _ProcessInfo(ctypes.Structure):
    _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME),
                ("name", wintypes.WCHAR * 256), ("service", wintypes.WCHAR * 64),
                ("type", ctypes.c_int), ("status", wintypes.ULONG), ("session", wintypes.DWORD),
                ("restartable", wintypes.BOOL)]


def files_inside(paths: list[Path], limit: int = 1000) -> list[str]:
    """Pliki z podanych pozycji; z katalogów co najwyżej limit pierwszych."""
    result, stack = [], [str(path) for path in reversed(paths)]
    while stack and len(result) < limit:
        path = stack.pop()
        try:
            info = os.lstat(path)
            if is_link(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as items:
                    stack.extend(item.path for item in items)
            else:
                result.append(path)
        except OSError:
            continue
    return result


def find_lockers(files: list[str]) -> list[str]:
    """Programy, które mają otwarte podane pliki (Menedżer ponownego uruchamiania Windows)."""
    if not files:
        return []
    manager = ctypes.WinDLL("rstrtmgr")
    manager.RmRegisterResources.argtypes = [
        wintypes.DWORD, wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR), wintypes.UINT,
        ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p]
    manager.RmGetList.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.UINT),
                                  ctypes.POINTER(wintypes.UINT), ctypes.c_void_p,
                                  ctypes.POINTER(wintypes.DWORD)]
    session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
    if manager.RmStartSession(ctypes.byref(session), 0, key):
        return []
    try:
        names = (wintypes.LPCWSTR * len(files))(*files)
        if manager.RmRegisterResources(session, len(files), names, 0, None, 0, None):
            return []
        needed, count, reasons = wintypes.UINT(), wintypes.UINT(16), wintypes.DWORD()
        for _ in range(5):       # lista może urosnąć między pytaniami
            found = (_ProcessInfo * count.value)()
            code = manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), found,
                                     ctypes.byref(reasons))
            if code != 234:      # ERROR_MORE_DATA
                break
            count.value = needed.value + 4
        if code:
            return []
        return [f"{item.name or item.service or 'nieznany program'} (PID {item.pid})"
                + (" - ten program" if item.pid == os.getpid() else "") for item in found[:count.value]]
    finally:
        manager.RmEndSession(session)


def tree_sizes(root: str, tick) -> dict[str, int]:
    """Rozmiar każdego katalogu w drzewie, razem z podkatalogami."""
    sizes, parents, stack = {}, {}, [root]
    while stack:
        folder = stack.pop()
        tick()
        sizes[folder] = 0
        try:
            with os.scandir(folder) as items:
                for item in items:
                    try:
                        info = item.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_link(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        parents[item.path] = folder
                        stack.append(item.path)
                    else:
                        sizes[folder] += info.st_size
        except OSError:
            continue
    for folder in reversed(sizes):       # podkatalogi są zawsze dalej niż ich katalog
        if folder in parents:
            sizes[parents[folder]] += sizes[folder]
    return sizes


def companion(path: Path) -> Path | None:
    """Dane do wznowienia (.part.json) muszą wędrować razem z plikiem .part."""
    if path.name.lower().endswith(PART_SUFFIX):
        meta = path.with_name(path.name + ".json")
        if meta.is_file():
            return meta
    return None


def temporary_name(target: Path) -> Path:
    number = 0
    while os.path.lexists(path := target.with_name(f"~kopia{os.getpid()}-{number}.tmp")):
        number += 1
    return path


def tree_size(path: Path, tick) -> int:
    """Rozmiar zawartości katalogu; tick() może przerwać liczenie wyjątkiem."""
    total, stack = 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as items:
                for item in items:
                    tick()
                    try:
                        info = item.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_link(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(item.path)
                    else:
                        total += info.st_size
        except OSError:
            continue
    return total


# --- zmiana nazw --------------------------------------------------------------

def check_filename(name: str):
    if not name.strip():
        raise ValueError("Nazwa jest pusta.")
    if bad := re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ValueError(f"Niedozwolony znak w nazwie: {bad[0]!r}")
    if name != name.rstrip(". ") or name.split(".")[0].strip().upper() in _RESERVED:
        raise ValueError(f"System nie pozwala na taką nazwę: {name}")
    if len(name) > 255:
        raise ValueError("Nazwa jest za długa.")


def plan_rename(entries: list[Entry], pattern: str, existing: set[str]) -> list[tuple[str, str]]:
    """Nowe nazwy według wzorca: [N] nazwa, [E] rozszerzenie, [C] numer (001, 002...).

    existing - wszystkie nazwy w katalogu. ValueError, gdy powstałyby złe lub powtórzone nazwy.
    """
    digits, result = max(3, len(str(len(entries)))), []
    for number, entry in enumerate(entries, 1):
        stem, ext = (entry.name, "") if entry.is_dir else os.path.splitext(entry.name)
        values = {"N": stem, "E": ext[1:], "C": f"{number:0{digits}}"}
        name = re.sub(r"\[([NEC])\]", lambda m: values[m[1].upper()], pattern, flags=re.IGNORECASE)
        if not ext:
            name = name.rstrip(".")
        check_filename(name)
        result.append((entry.name, name))
    taken = {name.casefold() for name in existing} - {old.casefold() for old, _ in result}
    for _, name in result:
        if name.casefold() in taken:
            raise ValueError(f"Taka nazwa już istnieje lub się powtarza: {name}")
        taken.add(name.casefold())
    return [(old, new) for old, new in result if old != new]


def rename_all(directory: Path, pairs: list[tuple[str, str]]):
    """Zmienia nazwy wszystkich plików albo żadnego. Pozwala też zamienić nazwy miejscami."""
    steps = []
    for old, new in pairs:
        steps.append((directory / old, directory / new))
        if meta := companion(directory / old):
            if new.lower().endswith(PART_SUFFIX):
                steps.append((meta, directory / (new + ".json")))
    done = []

    def rename(source: Path, target: Path):
        os.rename(source, target)
        done.append((source, target))
    try:
        middle = []
        for number, (source, target) in enumerate(steps):
            temporary = directory / f"~nazwa{os.getpid()}-{number}.tmp"
            rename(source, temporary)
            middle.append((temporary, target))
        for temporary, target in middle:
            rename(temporary, target)
    except OSError:
        for source, target in reversed(done):
            try:
                os.rename(target, source)
            except OSError:
                pass
        raise


# --- archiwa ZIP --------------------------------------------------------------

@functools.lru_cache(maxsize=4)
def _zip_tree(path: str, _modified: int, _size: int) -> dict[str, dict[str, zipfile.ZipInfo | None]]:
    """Katalogi archiwum: ścieżka -> {nazwa: plik albo None dla podkatalogu}."""
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
    tree: dict = {"": {}}
    for info in infos:
        # Nazwy pochodzą z obcego pliku: "..", dysk ani znaki sterujące nie mogą przejść dalej.
        parts = [name for name in map(sanitize_filename, info.filename.split("/")) if name]
        for depth, name in enumerate(parts):
            folder = "/".join(parts[:depth])
            if depth < len(parts) - 1 or info.is_dir():
                if tree[folder].get(name) is not None:
                    break       # plik i katalog o tej samej nazwie
                tree[folder][name] = None
                tree.setdefault("/".join(parts[:depth + 1]), {})
            elif name not in tree[folder] or tree[folder][name] is not None:
                tree[folder][name] = info
    return tree


def zip_tree(archive: Path) -> dict[str, dict[str, zipfile.ZipInfo | None]]:
    info = archive.stat()
    try:
        return _zip_tree(str(archive), info.st_mtime_ns, info.st_size)
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as exc:
        raise OSError(errno.EINVAL, "Uszkodzone archiwum", str(archive)) from exc


def split_archive(path: Path) -> tuple[Path, str] | None:
    """C:\\x\\a.zip\\kat\\plik -> (C:\\x\\a.zip, "kat/plik"); None poza archiwum."""
    for candidate in (path, *path.parents):
        if candidate.suffix.lower() == ".zip" and candidate.is_file():
            return candidate, path.relative_to(candidate).as_posix().removeprefix(".")
    return None


def zip_member(path: Path) -> tuple[Path, zipfile.ZipInfo]:
    archive, inner = split_archive(path)
    folder, _, name = inner.rpartition("/")
    info = zip_tree(archive).get(folder, {}).get(name)
    if info is None:
        raise OSError(errno.ENOENT, "Nie ma takiego pliku", str(path))
    return archive, info


ZIP_ERRORS = (OSError, OperationError, zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError,
              RuntimeError, NotImplementedError)


def zip_problem(exc: Exception) -> Exception:
    if isinstance(exc, NotImplementedError):
        return OperationError("nieobsługiwany rodzaj kompresji")
    if isinstance(exc, RuntimeError):
        return OperationError("plik jest zabezpieczony hasłem")
    if isinstance(exc, (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError)):
        return OperationError("archiwum jest uszkodzone")
    return exc


class ExtractOperation(FileOperation):
    """Rozpakowuje pozycje archiwum (ścieżki w rodzaju a.zip\\kat) do katalogu target."""

    def __init__(self, sources: list[Path], target: Path, tick, ask):
        super().__init__(COPY, sources, target, tick, ask)
        self.archive, inner = split_archive(sources[0].parent)
        self.folder = inner
        self.tree = zip_tree(self.archive)

    def run(self):
        try:
            names = [source.name for source in self.sources]
            self.bytes_total = sum(self._size(self.folder, name) for name in names)
            free = shutil.disk_usage(self.target).free
            if self.bytes_total > free:
                self.errors.append(f"Za mało miejsca na dysku: potrzeba "
                                   f"{human_size(self.bytes_total)}, "
                                   f"wolne {human_size(free)}")
                return
            with zipfile.ZipFile(self.archive) as archive:
                for name in names:
                    if self._extract(archive, self.folder, name, self.target / name):
                        self.completed.add(name)
                    self.items_done += 1
        except Cancelled:
            self.cancelled = True
        except ZIP_ERRORS as exc:
            self._fail(self.archive, zip_problem(exc))

    def _size(self, folder: str, name: str) -> int:
        info = self.tree[folder].get(name)
        if info is not None:
            return info.file_size
        inner = f"{folder}/{name}".lstrip("/")
        return sum(self._size(inner, child) for child in self.tree.get(inner, ()))

    def _extract(self, archive, folder: str, name: str, target: Path) -> bool:
        self.current = name
        self._tick(self)
        info = self.tree[folder].get(name)
        try:
            if info is None:
                if os.path.lexists(target) and not target.is_dir():
                    raise OperationError("w miejscu docelowym jest plik o tej nazwie")
                target.mkdir(exist_ok=True)
                inner, complete = f"{folder}/{name}".lstrip("/"), True
                for child in sorted(self.tree.get(inner, ())):
                    complete = self._extract(archive, inner, child, target / child) and complete
                return complete
            if os.path.lexists(target):
                if target.is_dir():
                    raise OperationError("w miejscu docelowym jest katalog o tej nazwie")
                if not self._may_overwrite(info, target):
                    self.bytes_done += info.file_size
                    return False
            self._extract_file(archive, info, target)
            return True
        except ZIP_ERRORS as exc:
            self._fail(target, zip_problem(exc))
            return False

    def _extract_file(self, archive, info: zipfile.ZipInfo, target: Path):
        start, temporary = self.bytes_done, temporary_name(target)
        try:
            with archive.open(info) as source, open(temporary, "wb") as output:
                while data := source.read(MB):
                    output.write(data)
                    self.bytes_done += len(data)
                    self._tick(self)
            try:
                moment = time.mktime((*info.date_time, 0, 0, -1))
                os.utime(temporary, (moment, moment))
            except (ValueError, OverflowError, OSError):
                pass  # nieprawidłowa data w archiwum
            if target.exists():
                make_writable(target)
            os.replace(temporary, target)
        finally:
            self.bytes_done = start + info.file_size
            temporary.unlink(missing_ok=True)


class PackOperation(FileOperation):
    """Pakuje pozycje do nowego archiwum target (cała ścieżka pliku .zip)."""

    def __init__(self, sources: list[Path], target: Path, tick):
        super().__init__(COPY, sources, target, tick)

    def run(self):
        temporary = temporary_name(self.target)
        self._skip = {os.path.normcase(temporary), os.path.normcase(self.target)}
        try:
            for source in self.sources:
                self._scan(source)
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                for source in self.sources:
                    if self._pack(archive, source, source.name):
                        self.completed.add(source.name)
                    self.items_done += 1
            if self.completed or not self.errors:
                os.replace(temporary, self.target)
        except Cancelled:
            self.cancelled = True
            self.completed.clear()
        except OSError as exc:       # np. brak miejsca: niepełne archiwum jest bezużyteczne
            self._fail(self.target, exc)
            self.completed.clear()
        finally:
            temporary.unlink(missing_ok=True)

    def _pack(self, archive, path: Path, name: str) -> bool:
        if os.path.normcase(path) in self._skip:
            return True
        self.current = path.name
        self._tick(self)
        try:
            info = path.lstat()
            if is_link(info):
                raise OperationError("łącza symboliczne nie są pakowane")
            entry = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
            if stat.S_ISDIR(info.st_mode):
                children = sorted(path.iterdir())
                archive.writestr(entry, b"")
                complete = True
                for child in children:
                    complete = self._pack(archive, child, f"{name}/{child.name}") and complete
                return complete
            source = open(path, "rb")
        except (PermissionError, FileNotFoundError, OperationError) as exc:
            self._fail(path, exc)
            return False
        entry.compress_type = zipfile.ZIP_DEFLATED
        start = self.bytes_done
        with source, archive.open(entry, "w") as output:
            while data := source.read(MB):
                output.write(data)
                self.bytes_done += len(data)
                self._tick(self)
        self.bytes_done = start + info.st_size
        return True


# =============================================================================
#  Wiersz poleceń
# =============================================================================

SHELLS = {"auto": "automatycznie", "ps": "zawsze PowerShell", "cmd": "zawsze cmd"}

_VERBS = ("add|checkpoint|clear|close|compare|complete|compress|connect|convert|convertfrom|convertto|"
          "copy|debug|disable|disconnect|dismount|enable|enter|exit|expand|export|find|foreach|format|"
          "get|grant|group|import|initialize|install|invoke|join|limit|measure|mount|move|new|open|optimize|"
          "out|pop|publish|push|read|receive|register|remove|rename|repair|reset|resolve|restart|restore|"
          "resume|revoke|save|search|select|send|set|show|sort|split|start|stop|submit|suspend|switch|sync|"
          "tee|test|trace|unblock|uninstall|unlock|unregister|update|use|wait|where|write")
_ALIASES = ("ls|cat|ps|pwd|cp|mv|rm|kill|sleep|clear|history|man|select|measure|foreach|gci|gc|gi|gm|gp|"
            "gps|gsv|gcm|gv|iex|irm|iwr|ni|ri|sls|tee|echo\\s+\\$\\S|write|%\\s*\\{|\\?\\s*\\{")
_POWERSHELL = re.compile(
    rf"(?:^|[|;{{(&=])\s*(?:(?:{_VERBS})-[a-z]+\b|(?:{_ALIASES})(?=\s|$|[;|)}}])|\S+\.ps1\b)"
    r"|^\s*(?:&\s|[\[@(\"'])|\$[a-z_({?]|\|\s*[%?]\s*\{", re.IGNORECASE)


def detect_shell(text: str) -> str:
    """Rozpoznaje składnię PowerShella; całą resztę wykonuje cmd.

    Programy (git, ping...) działają w obu, a np. "sc" czy "where" znaczą w PowerShellu co innego.
    """
    return "ps" if _POWERSHELL.search(text) else "cmd"


def shell_command(shell: str, text: str) -> str:
    """Pełny wiersz uruchamiający komendę. Ścieżki bezwzględne: w bieżącym katalogu
    mógłby leżeć obcy cmd.exe."""
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    if shell == "ps":
        program = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        return subprocess.list2cmdline([str(program), "-NoLogo", "-Command", text])
    return f'"{system / "cmd.exe"}" /s /c "{text}"'


def change_directory_target(text: str, base: Path | None) -> Path | None:
    """Katalog docelowy samodzielnego "cd ..." albo "D:"; None, gdy to inna komenda."""
    text = text.strip()
    if re.fullmatch(r"[a-z]:", text, re.IGNORECASE):
        return Path(text.upper() + "\\")
    if re.search(r"[&|;<>]", re.sub(r'"[^"]*"|\'[^\']*\'', "", text)):
        return None
    found = re.fullmatch(r"(?:(?:cd|chdir)(?:\s+/d\b)?|set-location|sl)(?:\s+(.+)|([\\/.].*))",
                         text, re.IGNORECASE)
    if not found:
        return None
    target = (found[1] or found[2]).strip().strip("\"'")
    target = re.sub(r"\$env:(\w+)", r"%\1%", target, flags=re.IGNORECASE)
    target = os.path.expandvars(re.sub(r"^(~|\$HOME)(?=[\\/]|$)", "%USERPROFILE%", target,
                                       flags=re.IGNORECASE))
    if re.fullmatch(r"[a-z]:", target, re.IGNORECASE):
        target += "\\"
    return Path(os.path.normpath(os.path.join(base or "", target)))


def complete_name(text: str, base: Path) -> tuple[str, list[str]]:
    """Dopełnia nazwę pliku na końcu tekstu. Zwraca nowy tekst i pasujące nazwy."""
    token = re.search(r"\"[^\"]*$|[^\s\"]*$", text)[0]
    folder, start = os.path.split(token.lstrip('"').replace("/", "\\"))
    try:
        with os.scandir(os.path.join(base, folder)) as items:
            found = sorted((i.name, i.is_dir()) for i in items if i.name.casefold().startswith(start.casefold()))
    except OSError:
        found = []
    if not found:
        return text, []
    names = [name for name, _ in found]
    common = names[0]
    while not all(name.casefold().startswith(common.casefold()) for name in names):
        common = common[:-1]
    path = os.path.join(folder, common if len(common) >= len(start) else start)
    single = len(found) == 1
    if single and found[0][1]:
        path += "\\"
    if token.startswith('"') or re.search(r"[\s&()';,]", path):
        path = '"' + path + ('"' if single and not found[0][1] else "")
    return text[:len(text) - len(token)] + path, names


# =============================================================================
#  Podgląd plików
# =============================================================================

class Viewer:
    """Wiersze pliku tekstowego lub widok szesnastkowy (mcview). Czyta tylko to, co widać na ekranie."""

    BACK = 64 * KB          # jak daleko wstecz szukać początku bardzo długiego wiersza
    HEX_ROW = 16
    LIMIT = 32 * MB         # większych plików z archiwum i UTF-16 nie wczytujemy do pamięci

    def __init__(self, path: Path | None, raw_mode: bool = False, data: bytes | None = None, name: str = ""):
        self.source_path: Path | None = None
        self.raw_mode = raw_mode
        self.smart_mode = False
        self.smart_available = False
        self._raw_file = None
        self._smart_bytes: bytes | None = None
        self.wrap = True
        self.h_offset = 0
        self.follow = False
        self.name = name or (path.name if path else "podgląd")
        if data is not None:
            self.file = io.BytesIO(data)
        elif path is not None and split_archive(path) and not path.is_file():
            archive, info = zip_member(path)
            if info.file_size > self.LIMIT:
                raise OperationError("Plik w archiwum jest za duży do podglądu - najpierw go rozpakuj.")
            try:
                with zipfile.ZipFile(archive) as opened:
                    self.file = io.BytesIO(opened.read(info))
            except ZIP_ERRORS as exc:
                raise OperationError(f"Podgląd: {zip_problem(exc)}.") from exc
        else:
            self.source_path = path
            self.file = open(path, "rb")
        self._raw_file = self.file
        self.size = self.file.seek(0, 2)
        self.top = 0
        self.width = 80
        self._detect()
        if self.source_path and not raw_mode:
            smart = mc_tools.smart_render_file(self.source_path)
            if smart:
                self.smart_available = True
                self._smart_bytes = smart.encode("utf-8", "replace")
                self._activate_smart(True)

    def _activate_smart(self, on: bool):
        if not self.smart_available or self._smart_bytes is None:
            return
        self.smart_mode = on
        if on:
            self.file = io.BytesIO(self._smart_bytes)
            self.size = len(self._smart_bytes)
            self.encoding = "utf-8"
            self.hex = False
        else:
            self.file = self._raw_file
            self.size = self.file.seek(0, 2)
            self._detect()
        self.top = 0
        self.h_offset = 0

    def toggle_smart(self) -> bool:
        if not self.smart_available:
            return False
        self._activate_smart(not self.smart_mode)
        return True

    def close(self):
        if self._raw_file is not None:
            self._raw_file.close()
        elif self.file is not None:
            self.file.close()

    def refresh_follow(self) -> bool:
        """Odświeża rozmiar pliku w trybie tail -f. Zwraca True, gdy plik urósł."""
        if not self.follow or not self.source_path or self.smart_mode:
            return False
        new_size = self.file.seek(0, 2)
        if new_size != self.size:
            self.size = new_size
            return True
        return False

    def hex_edit(self, offset: int, byte_value: int):
        """Zmienia pojedynczy bajt pliku na podanym offsecie (tylko pliki lokalne)."""
        if not self.source_path or self.smart_mode:
            raise OperationError("Edycja HEX jest dostępna tylko dla zwykłych plików na dysku.")
        if not 0 <= offset < self.size or not 0 <= byte_value <= 255:
            raise ValueError("Offset lub wartość bajtu (00-FF) poza zakresem.")
        self._raw_file.close()
        with open(self.source_path, "r+b") as f:
            f.seek(offset)
            f.write(bytes([byte_value]))
            f.flush()
        self._raw_file = self.file = open(self.source_path, "rb")
        self.size = self.file.seek(0, 2)

    def set_encoding(self, enc: str):
        self.encoding = enc
        self.hex = False

    def read(self, start: int, size: int) -> bytes:
        self.file.seek(start)
        return self.file.read(size)

    def _detect(self):
        sample, self.encoding = self.read(0, 64 * KB), "utf-8"
        if sample[:2] in (b"\xff\xfe", b"\xfe\xff") and self.size <= self.LIMIT:
            text = self.read(0, self.size).decode("utf-16", "replace")
            if self.file is not self._raw_file:
                self.file.close()
            self.file = io.BytesIO(text.encode("utf-8", "replace"))
            self.size, sample = self.file.seek(0, 2), b""
        self.hex = b"\0" in sample
        try:
            codecs.getincrementaldecoder("utf-8")().decode(sample)
        except UnicodeDecodeError:
            self.encoding = "cp1250"

    def _char(self, data: bytes, index: int) -> tuple[str, int]:
        first = data[index]
        if first < 0x80:
            return chr(first), 1
        if self.encoding != "utf-8":
            return data[index:index + 1].decode(self.encoding, "replace"), 1
        size = 2 if first < 0xE0 else 3 if first < 0xF0 else 4
        try:
            return data[index:index + size].decode("utf-8"), size
        except UnicodeDecodeError:
            return "\ufffd", 1

    def row(self, offset: int) -> tuple[str, int]:
        """Tekst wiersza ekranu od podanego miejsca i początek następnego."""
        if self.hex:
            data = self.read(offset, self.HEX_ROW)
            codes = " ".join(f"{byte:02X}" for byte in data)
            text = "".join(chr(b) if 32 <= b < 127 else "." for b in data)
            return f"{offset:010X}  {codes:<47}  {text}", offset + len(data)
        if not self.wrap:
            # Bez zawijania: czytaj pełną linię do \n (max 64KB) i utnij od h_offset
            data = self.read(offset, self.BACK)
            nl = data.find(b"\n")
            if nl >= 0:
                raw_line, following = data[:nl], offset + nl + 1
            else:
                raw_line, following = data, offset + max(len(data), 1 if data else 0)
            decoded = raw_line.decode(self.encoding, "replace").replace("\r", "").replace("\ufeff", "")
            decoded = decoded.expandtabs(8)
            return decoded[self.h_offset:self.h_offset + self.width], following
        data, index, out, used = self.read(offset, self.width * 4 + 4), 0, [], 0
        while index < len(data):
            char, size = self._char(data, index)
            if char == "\n":
                return "".join(out), offset + index + 1
            text = " " * (8 - used % 8) if char == "\t" else "" if char in "\r\ufeff" else char
            wide = len(cells(text))
            if used + wide > self.width:
                break
            out.append(text)
            used += wide
            index += size
        return "".join(out), offset + max(index, 1 if data else 0)

    def previous(self, offset: int) -> int:
        if self.hex:
            return max(0, (offset - 1) // self.HEX_ROW * self.HEX_ROW)
        if offset <= 0:
            return 0
        begin = max(0, offset - self.BACK)
        data = self.read(begin, offset - begin)
        cut = data.rfind(b"\n", 0, len(data) - 1)
        if cut >= 0:
            begin += cut + 1
        elif begin:
            while data and data[0] & 0xC0 == 0x80 and self.encoding == "utf-8":
                data, begin = data[1:], begin + 1
        if not self.wrap:
            return begin
        while True:
            _, following = self.row(begin)
            if following >= offset or following <= begin:
                return begin
            begin = following

    def scroll(self, rows: int):
        for _ in range(abs(rows)):
            if rows < 0:
                self.top = self.previous(self.top)
            else:
                following = self.row(self.top)[1]
                if following >= self.size:
                    break
                self.top = following

    def end(self, rows: int):
        self.top = self.size
        self.scroll(-rows)

    def toggle_hex(self):
        self.hex = not self.hex
        if self.hex:
            self.top -= self.top % self.HEX_ROW
        elif self.top:
            self.top = self.previous(self.top + 1)

    def goto(self, spec: str):
        """Skok do: 0x1A0 (offset hex), 50% (procent), albo 120 (numer linii)."""
        spec = spec.strip()
        if not spec:
            return
        if spec.lower().startswith("0x"):
            off = max(0, min(int(spec, 16), max(0, self.size - 1)))
            self.show(off)
        elif spec.endswith("%"):
            pct = max(0.0, min(100.0, float(spec[:-1])))
            self.show(int(self.size * pct / 100.0))
        else:
            target_line = max(1, int(spec))
            off, cur = 0, 1
            while cur < target_line and off < self.size:
                chunk = self.read(off, MB)
                if not chunk:
                    break
                pos = 0
                while cur < target_line:
                    nl = chunk.find(b"\n", pos)
                    if nl < 0:
                        off += len(chunk)
                        break
                    cur += 1
                    pos = nl + 1
                    if cur == target_line:
                        off += pos
                        break
            self.show(min(off, max(0, self.size - 1)))

    def find(self, text: str, start: int, tick, forward: bool = True,
             use_regex: bool = False, hex_bytes: bool = False) -> int | None:
        """Szuka tekstu, wyrażenia regularnego albo sekwencji bajtów HEX w przód lub wstecz."""
        if hex_bytes:
            cleaned = re.sub(r"[^0-9a-fA-F]", "", text)
            if not cleaned or len(cleaned) % 2:
                raise ValueError("Podaj parzystą liczbę cyfr szesnastkowych, np. 50 4B 03 04.")
            needle = bytes.fromhex(cleaned)
            pattern = re.compile(re.escape(needle))
            longest = len(needle)
        elif use_regex:
            pattern = re.compile(text.encode(self.encoding, "replace"), re.IGNORECASE)
            longest = 256
        else:
            forms = {form.encode(self.encoding, "replace") for form in (text, text.lower(), text.upper())}
            pattern = re.compile(b"|".join(map(re.escape, forms)), re.IGNORECASE)
            longest = max(map(len, forms))

        if forward:
            pos = max(0, start)
            while pos < self.size:
                data = self.read(pos, MB + longest)
                if found := pattern.search(data):
                    return pos + found.start()
                pos += MB
                if tick:
                    tick(min(pos, self.size), self.size)
            return None
        # Szukanie wstecz
        end = min(self.size, max(0, start))
        while end > 0:
            chunk_start = max(0, end - MB)
            data = self.read(chunk_start, min(self.size - chunk_start, (end - chunk_start) + longest))
            matches = [m for m in pattern.finditer(data) if chunk_start + m.start() < end]
            if matches:
                return chunk_start + matches[-1].start()
            end = chunk_start
            if tick:
                tick(self.size - end, self.size)
        return None

    def show(self, offset: int):
        """Przewija tak, by podane miejsce było w pierwszym wierszu."""
        self.top = offset - offset % self.HEX_ROW if self.hex else self.previous(offset + 1)


# =============================================================================
#  Panel plików
# =============================================================================

@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int = 0
    mtime: float = 0
    is_link: bool = False
    broken_link: bool = False
    link_target: str = ""
    extra_path: Path | None = None   # pełna ścieżka dla trybu Panelize
    git_badge: str = ""              # M, ?, A, D
    vfs_extra: str = ""              # np. oryginalna ścieżka w Koszu


_NATURAL_RE = re.compile(r"(\d+)")


def natural_key(text: str):
    return [int(p) if p.isdigit() else p.casefold() for p in _NATURAL_RE.split(text)]


def list_drives() -> list[str]:
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]


def directory_signature(path: Path | None) -> int | None:
    """Zmienia się, gdy przybędzie, zniknie lub zmieni się plik. None = nie śledzimy (archiwum)."""
    if path is None:
        return hash(tuple(list_drives()))
    items = set()
    with os.scandir(path) as found:
        for item in found:
            try:
                info = item.stat(follow_symlinks=False)
                items.add((item.name, info.st_size, info.st_mtime_ns, info.st_file_attributes))
            except OSError:
                continue
    return hash(frozenset(items))


class Watcher(threading.Thread):
    """Porównuje widoczne katalogi z tym, co pokazują panele. Działa w osobnym wątku,
    żeby wolny dysk sieciowy nie zatrzymywał klawiatury."""

    INTERVAL = 1.0

    def __init__(self, panels: list[Panel], stale: set):
        super().__init__(daemon=True)
        self.panels, self.stale, self.stopped = panels, stale, threading.Event()

    def run(self):
        delay = self.INTERVAL
        while not self.stopped.wait(delay):
            started = time.monotonic()
            for panel in list(self.panels):
                path, shown = panel.path, panel.signature
                if shown is None:
                    continue
                try:
                    changed = directory_signature(path) != shown
                except (FileNotFoundError, NotADirectoryError):
                    changed = True
                except OSError:
                    continue     # chwilowy błąd, np. sieci
                if changed:
                    self.stale.add(path)
            delay = max(self.INTERVAL, 20 * (time.monotonic() - started))


class Panel:
    """Lista plików jednego katalogu; path == None oznacza listę dysków.

    Obsługuje katalogi lokalne, archiwa (ZIP/TAR/GZ/BZ2/XZ/7z/RAR/ISO), bazy SQLite,
    zdalne VFS (FTP/FTPS/SFTP/WebDAV), Kosz (recycle://) oraz tryb Panelize.
    """

    VIEW_MODES = ("full", "brief", "tree")

    def __init__(self, path: Path, settings: Settings | None = None):
        self.path: Path | None = path
        self.settings = settings or Settings()
        self.entries: list[Entry] = []
        self.cursor = 0
        self.top = 0
        self.marked: set[str] = set()   # nazwy zaznaczonych plików i katalogów
        self.sizes: dict[str, int] = {}  # policzone rozmiary katalogów
        self.free: int | None = None     # wolne miejsce na dysku
        self.in_archive = False
        self.signature: int | None = None  # stan katalogu w chwili wczytania
        self.area: tuple[int, int, int, int] | None = None  # x, y, szerokość, wysokość listy
        # Stan niezależny per panel (MC Left / Right)
        self.panel_sort: str | None = None
        self.panel_reverse: bool | None = None
        self.view_mode: str = "full"     # full, brief, quick_view, info, tree
        self.file_filter: str = ""       # np. "*.py;*.txt"
        self.dir_history: list[Path] = []
        self.history_pos: int = -1
        # Panelize i rozszerzone VFS (TAR/SQLite/FTP/SFTP/WebDAV/Recycle)
        self.panelized: tuple[str, list[Path]] | None = None
        self.vfs_provider: object | None = None
        self.vfs_inner: str = ""
        self.vfs_return_path: Path | None = None
        self.vfs_return_select: str | None = None
        self.git_branch: str = ""
        self.git_map: dict[str, str] = {}
        self.load(path)

    @property
    def sort_by(self) -> str:
        return self.panel_sort if self.panel_sort is not None else self.settings.sort

    @property
    def sort_reverse(self) -> bool:
        return self.panel_reverse if self.panel_reverse is not None else self.settings.reverse

    @property
    def is_virtual(self) -> bool:
        return self.in_archive or self.vfs_provider is not None or self.panelized is not None

    @property
    def display_title(self) -> str:
        if self.panelized is not None:
            return f"[Panelize] {self.panelized[0]}"
        if self.vfs_provider is not None:
            if isinstance(self.vfs_provider, (mc_vfs.RemoteVFS, mc_vfs.RecycleBinVFS, mc_vfs_extra.RegistryVFS)):
                return f"{self.vfs_provider.label}/{self.vfs_inner.lstrip('/')}"
            base = getattr(self.vfs_provider, "archive", None) or getattr(self.vfs_provider, "db_path", "")
            return f"{base}\\{self.vfs_inner}" if self.vfs_inner else str(base)
        title = str(self.path or "Dyski")
        if self.git_branch and not self.in_archive:
            title = f"[{self.git_branch}] {title}"
        if self.file_filter:
            title += f" ({self.file_filter})"
        return title

    @property
    def current(self) -> Entry | None:
        return self.entries[self.cursor] if self.entries else None

    def entry_path(self, entry: Entry) -> Path | None:
        if entry.extra_path is not None:
            return entry.extra_path
        if self.path is not None:
            return self.path / entry.name
        return None

    def _read_directory(self, path: Path) -> list[Entry]:
        entries, names = [], set()
        git_map: dict[str, str] = {}
        self.git_branch = ""
        if self.settings.git_status:
            self.git_branch, git_map = mc_tools.git_directory_info(path)
        self.git_map = git_map
        filt_pats = [m.strip().casefold() for m in self.file_filter.split(";") if m.strip()] if self.file_filter else []
        with os.scandir(path) as items:
            for item in items:
                try:
                    info = item.stat(follow_symlinks=False)
                    names.add(item.name.casefold())
                    if info.st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN and not self.settings.hidden:
                        continue
                    link = is_link(info)
                    is_dir = stat.S_ISDIR(info.st_mode)
                    broken = False
                    target_str = ""
                    if link:
                        target_str = mc_tools.read_link_target(Path(item.path)) or ""
                        try:
                            is_dir = os.path.isdir(item.path)
                            broken = not os.path.exists(item.path)
                        except OSError:
                            broken = True
                    if filt_pats and not is_dir:
                        if not any(fnmatch.fnmatchcase(item.name.casefold(), p) for p in filt_pats):
                            continue
                    entries.append(Entry(
                        item.name, is_dir, info.st_size, info.st_mtime,
                        is_link=link, broken_link=broken, link_target=target_str,
                        git_badge=git_map.get(item.name, ""),
                    ))
                except OSError:
                    continue
        if not self.settings.hidden:  # dane wznawiania widać tylko, gdy zostały bez pliku .part
            entries = [e for e in entries if not (e.name.casefold().endswith(META_SUFFIX)
                                                  and e.name.casefold()[:-5] in names)]
        return entries

    @staticmethod
    def _read_archive(archive: Path, inner: str) -> list[Entry]:
        tree = zip_tree(archive)
        if inner not in tree:
            raise OSError(errno.ENOENT, "Nie ma takiego katalogu", str(archive / inner))
        entries = []
        for name, info in tree[inner].items():
            try:
                moment = time.mktime((*info.date_time, 0, 0, -1)) if info else 0
            except (ValueError, OverflowError):
                moment = 0
            entries.append(Entry(name, info is None, info.file_size if info else 0, moment))
        return entries

    def _sort_key(self, entry: Entry):
        nk = natural_key(entry.name) if self.settings.natural_sort else entry.name.casefold()
        size = self.sizes.get(entry.name, 0) if entry.is_dir else entry.size
        ext = "" if entry.is_dir else os.path.splitext(entry.name.casefold())[1]
        return {"name": (nk,), "ext": (ext, nk), "size": (size, nk), "date": (entry.mtime, nk)}[self.sort_by]

    def _sort_entries(self, entries: list[Entry]):
        entries.sort(key=self._sort_key, reverse=self.sort_reverse)
        if self.settings.dirs_first:
            entries.sort(key=lambda e: not e.is_dir)

    def _record_history(self, path: Path | None):
        if path is None or self.in_archive or self.vfs_provider is not None:
            return
        if self.dir_history and 0 <= self.history_pos < len(self.dir_history):
            if self.dir_history[self.history_pos] == path:
                return
            del self.dir_history[self.history_pos + 1:]
        self.dir_history.append(path)
        if len(self.dir_history) > 100:
            del self.dir_history[:-100]
        self.history_pos = len(self.dir_history) - 1

    def go_history(self, step: int) -> bool:
        """Cofanie/ponawianie katalogów w panelu (Alt+Y / Alt+U)."""
        new_pos = self.history_pos + step
        if not 0 <= new_pos < len(self.dir_history):
            return False
        target = self.dir_history[new_pos]
        if not target.is_dir():
            return False
        self.history_pos = new_pos
        self.load(target, record_history=False)
        return True

    def set_panelize(self, title: str, paths: list[Path]):
        """Wstawia wirtualną listę ścieżek (Panelize) do aktywnego panelu."""
        self.vfs_provider = None
        self.vfs_inner = ""
        self.panelized = (title, list(paths))
        entries = [Entry("..", True)]
        for p in paths:
            try:
                st = p.stat()
                rel = str(p.relative_to(self.path)) if (self.path and p.is_relative_to(self.path)) else str(p)
                entries.append(Entry(rel, p.is_dir(), st.st_size, st.st_mtime, extra_path=p))
            except OSError:
                continue
        self.entries = entries
        self.marked = set()
        self.signature = None
        self.cursor = self.top = 0

    def clear_panelize(self):
        if self.panelized is not None:
            self.panelized = None
            self.load(self.path, record_history=False)

    def open_vfs(self, provider, inner: str = "", return_path: Path | None = None, return_select: str | None = None):
        """Otwiera rozszerzony VFS (TAR, GZ, 7z, SQLite, FTP, SFTP, WebDAV, RecycleBin)."""
        if self.vfs_provider is None and return_path is not None:
            self.vfs_return_path = return_path
            self.vfs_return_select = return_select
        vfs_items = provider.listdir(inner)
        entries = [Entry(it.name, it.is_dir, it.size, it.mtime, vfs_extra=it.extra) for it in vfs_items]
        self._sort_entries(entries)
        entries.insert(0, Entry("..", True))
        self.panelized = None
        self.in_archive = False
        self.vfs_provider = provider
        self.vfs_inner = inner.strip("/")
        self.entries = entries
        self.marked = set()
        self.signature = None
        self.cursor = self.top = 0

    def load(self, path: Path | None, select: str | None = None, record_history: bool = True):
        """Wczytuje katalog. Przy błędzie zgłasza OSError i niczego nie zmienia."""
        archive, free = None, None
        signature = None
        if path is None or path.is_dir():     # przed listą: zmiana w trakcie da najwyżej ponowne wczytanie
            signature = directory_signature(path)
        if path is None:
            entries = [Entry(drive, True) for drive in list_drives()]
            self.git_branch, self.git_map = "", {}
        else:
            archive = None if path.is_dir() else split_archive(path)
            entries = self._read_archive(*archive) if archive else self._read_directory(path)
            try:
                free = shutil.disk_usage(archive[0].parent if archive else path).free
            except OSError:
                pass
        # Odświeżenie zachowuje zaznaczenie, zmiana katalogu je kasuje.
        same_dir = path == self.path and self.vfs_provider is None and self.panelized is None
        if same_dir:
            self.marked &= {e.name for e in entries}
        else:
            self.marked, self.sizes = set(), {}
        self.vfs_provider = None
        self.vfs_inner = ""
        self.panelized = None
        if path is not None:
            self._sort_entries(entries)
            entries.insert(0, Entry("..", True))
        self.path, self.entries, self.free, self.in_archive = path, entries, free, bool(archive)
        self.signature = signature
        self.cursor = self.top = 0
        if select:
            self.select(select)
        if record_history and not archive:
            self._record_history(path)

    def select(self, name: str):
        for index, entry in enumerate(self.entries):
            if entry.name.casefold() == name.casefold():
                self.cursor = index

    def refresh(self, select: str | None = None):
        if self.panelized is not None:
            title, paths = self.panelized
            self.set_panelize(title, [p for p in paths if p.exists()])
            if select:
                self.select(select)
            return
        if self.vfs_provider is not None:
            cur_name = self.current.name if self.current else None
            self.open_vfs(self.vfs_provider, self.vfs_inner)
            if select or cur_name:
                self.select(select or cur_name)
            return
        cursor, name = self.cursor, self.current.name if self.current else None
        path, top = self.path, self.top
        before = path
        while True:  # katalog mógł w międzyczasie zniknąć - cofamy się do istniejącego
            try:
                self.load(path, record_history=False)
                break
            except OSError:
                path = path.parent if path.parent != path else None
        self.cursor = max(0, min(cursor, len(self.entries) - 1))
        if path == before:
            self.top = top       # odświeżenie w tle nie może przewijać listy
        if select or name:
            self.select(select or name)

    def move(self, delta: int):
        self.cursor = max(0, min(self.cursor + delta, len(self.entries) - 1))

    def hit(self, x: int, y: int) -> bool:
        if self.area is None:
            return False
        left, top, width, height = self.area
        return left <= x < left + width and top <= y < top + height

    def index_at(self, y: int) -> int | None:
        index = self.top + y - self.area[1]
        return index if index < len(self.entries) else None

    def toggle_mark(self, index: int):
        name = self.entries[index].name
        if (self.path is not None or self.vfs_provider is not None) and name != "..":
            self.marked ^= {name}

    def mark_range(self, first: int, last: int, on: bool):
        """Zaznacza (odznacza) wszystkie pozycje między dwoma miejscami listy."""
        names = {e.name for e in self.entries[min(first, last):max(first, last) + 1]} - {".."}
        if self.path is not None or self.vfs_provider is not None:
            self.marked = self.marked | names if on else self.marked - names

    def mark_mask(self, masks: str, on: bool = True, include_dirs: bool = False) -> int:
        """Zaznacza (odznacza) pliki (i opcjonalnie katalogi) pasujące do masek rozdzielonych średnikiem."""
        patterns = [mask.strip().casefold() for mask in masks.split(";") if mask.strip()]
        found = {e.name for e in self.entries if e.name != ".." and (include_dirs or not e.is_dir)
                 and any(fnmatch.fnmatchcase(e.name.casefold(), p) for p in patterns)}
        before = len(self.marked)
        self.marked = self.marked | found if on else self.marked - found
        return abs(len(self.marked) - before)

    def mark_same_ext(self) -> int:
        """Zaznacza wszystkie pliki o tym samym rozszerzeniu co plik pod kursorem (Alt++)."""
        entry = self.current
        if not entry or entry.is_dir or entry.name == "..":
            return 0
        ext = os.path.splitext(entry.name.casefold())[1]
        found = {e.name for e in self.entries if not e.is_dir and os.path.splitext(e.name.casefold())[1] == ext}
        before = len(self.marked)
        self.marked |= found
        return len(self.marked) - before

    def invert_marks(self, include_dirs: bool = False):
        self.marked ^= {e.name for e in self.entries if e.name != ".." and (include_dirs or not e.is_dir)}

    def find_name(self, text: str, start: int = 0, step: int = 1) -> bool:
        """Ustawia kursor na najbliższej nazwie: najpierw zaczynającej się od tekstu,
        a gdy takiej nie ma - zawierającej go."""
        text, count = text.casefold(), len(self.entries)
        for match in (str.startswith, str.__contains__):
            for number in range(count):
                index = (start + number * step) % count
                if match(self.entries[index].name.casefold(), text):
                    self.cursor = index
                    return True
        return False

    def selection(self) -> list[Entry]:
        """Zaznaczone pozycje, a gdy nic nie zaznaczono - ta pod kursorem."""
        marked = [e for e in self.entries if e.name in self.marked]
        if marked or (self.path is None and self.vfs_provider is None) or self.current is None or self.current.name == "..":
            return marked
        return [self.current]

    def go_up(self):
        if self.panelized is not None:
            self.clear_panelize()
            return
        if self.vfs_provider is not None:
            if self.vfs_inner:
                parent, _, child = self.vfs_inner.rpartition("/")
                self.open_vfs(self.vfs_provider, parent)
                if child:
                    self.select(child)
            else:
                ret_p, ret_sel = self.vfs_return_path, self.vfs_return_select
                self.vfs_provider = None
                self.vfs_inner = ""
                self.load(ret_p or self.path, select=ret_sel, record_history=False)
            return
        if self.path is None:
            return
        if self.path.parent == self.path:
            self.load(None, select=str(self.path))
        else:
            self.load(self.path.parent, select=self.path.name)

    def enter(self):
        entry = self.current
        if entry is None:
            return
        if entry.name == "..":
            self.go_up()
            return
        if self.vfs_provider is not None:
            if entry.is_dir:
                nxt = f"{self.vfs_inner}/{entry.name}".strip("/")
                self.open_vfs(self.vfs_provider, nxt)
            return
        if self.panelized is not None:
            if entry.extra_path and entry.extra_path.is_dir():
                self.load(entry.extra_path)
            return
        if entry.is_dir:
            self.load(Path(entry.name) if self.path is None else self.path / entry.name)
            return
        if self.path is None or self.in_archive:
            return
        full = self.path / entry.name
        low = entry.name.lower()
        if low.endswith(".zip"):
            self.load(full)
        elif mc_vfs.is_tar_name(low):
            self.open_vfs(mc_vfs.TarArchiveVFS(full), "", self.path, entry.name)
        elif mc_vfs.is_single_comp_name(low):
            self.open_vfs(mc_vfs.SingleCompressedVFS(full), "", self.path, entry.name)
        elif mc_vfs.is_ext_archive_name(low) and mc_vfs.find_external_archiver():
            self.open_vfs(mc_vfs.ExternalArchiveVFS(full), "", self.path, entry.name)
        elif mc_vfs.is_sqlite_file(full):
            self.open_vfs(mc_vfs.SQLiteVFS(full), "", self.path, entry.name)


# =============================================================================
#  Konsola Windows: klawiatura, schowek, ekran
# =============================================================================

class _KeyEvent(ctypes.Structure):
    _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD),
                ("scan", wintypes.WORD), ("char", wintypes.WCHAR), ("control", wintypes.DWORD)]


class _MouseEvent(ctypes.Structure):
    _fields_ = [("x", wintypes.SHORT), ("y", wintypes.SHORT), ("buttons", wintypes.DWORD),
                ("control", wintypes.DWORD), ("flags", wintypes.DWORD)]


class _Event(ctypes.Union):
    _fields_ = [("key", _KeyEvent), ("mouse", _MouseEvent)]


class _InputRecord(ctypes.Structure):
    _anonymous_ = ["event"]
    _fields_ = [("type", wintypes.WORD), ("event", _Event)]


@dataclass(frozen=True)
class Mouse:
    action: str          # "left", "right", "drag" (prawym), "wheel_up", "wheel_down"
    x: int
    y: int
    double: bool = False


VK_NAMES = {0x08: "BACKSPACE", 0x09: "TAB", 0x0D: "ENTER", 0x13: "PAUSE", 0x1B: "ESC",
            0x21: "PGUP", 0x22: "PGDN", 0x23: "END", 0x24: "HOME", 0x25: "LEFT", 0x26: "UP",
            0x27: "RIGHT", 0x28: "DOWN", 0x2D: "INSERT", 0x2E: "DEL",
            **{0x70 + i: f"F{i + 1}" for i in range(12)}}


class Console:
    def __init__(self):
        k32 = self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetStdHandle.argtypes = [wintypes.DWORD]
        k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.ReadConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_InputRecord),
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.stdin = k32.GetStdHandle(-10 & 0xFFFFFFFF)
        self.stdout = k32.GetStdHandle(-11 & 0xFFFFFFFF)
        self.in_mode, self.out_mode = wintypes.DWORD(), wintypes.DWORD()
        self.keys: collections.deque[str | Mouse] = collections.deque()
        self.modifiers: frozenset[str] = frozenset()
        self.surrogate = ""
        self.buttons = 0                 # wciśnięte przyciski myszy
        self.last_press = (0.0, -1, -1)  # czas i miejsce ostatniego kliknięcia lewym
        self.double_time = ctypes.windll.user32.GetDoubleClickTime() / 1000
        self._user32 = ctypes.windll.user32

    def __enter__(self):
        if not (self.k32.GetConsoleMode(self.stdin, ctypes.byref(self.in_mode))
                and self.k32.GetConsoleMode(self.stdout, ctypes.byref(self.out_mode))):
            raise RuntimeError("Program trzeba uruchomić w oknie konsoli "
                               "(Windows Terminal, PowerShell lub cmd).")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        self.raw_mode()
        self.write("\x1b[?1049h\x1b[?25l\x1b]0;MC++\x07")
        return self

    def raw_mode(self):
        # Bez trybu wierszowego, echa i przetwarzania Ctrl+C: czytamy surowe klawisze.
        # Mysz (0x10) dociera do programu dopiero po wyłączeniu "szybkiej edycji" (0x40).
        mode = self.in_mode.value & ~(0x1 | 0x2 | 0x4 | 0x40 | 0x200)
        self.k32.SetConsoleMode(self.stdin, mode | 0x10 | 0x80)
        self.k32.SetConsoleMode(self.stdout, self.out_mode.value | 0x1 | 0x4)

    def resume(self):
        """Powrót do okna programu."""
        self.raw_mode()
        self.write("\x1b[0m\x1b[?1049h\x1b[?25l")

    def flush_input(self):
        self.keys.clear()
        self.k32.FlushConsoleInputBuffer(wintypes.HANDLE(self.stdin))

    def suspend(self):
        """Przywraca zwykły ekran i tryb konsoli, np. na czas działania komendy."""
        # Znacznik "ignoruj Ctrl+C", odziedziczony po programie, który nas uruchomił,
        # przeszedłby na komendy i nie dałoby się ich przerwać.
        self.k32.SetConsoleCtrlHandler(None, False)
        self.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        self.k32.SetConsoleMode(self.stdin, self.in_mode.value)
        self.k32.SetConsoleMode(self.stdout, self.out_mode.value)

    def __exit__(self, *_):
        self.suspend()

    def write(self, text: str):
        sys.stdout.write(text)
        sys.stdout.flush()

    def flash(self):
        """Miga przyciskiem na pasku zadań, gdy okno nie jest na wierzchu (klasyczna konsola)."""
        k32, user32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
        k32.GetConsoleWindow.restype = wintypes.HWND
        user32.FlashWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        user32.GetForegroundWindow.restype = wintypes.HWND
        window = k32.GetConsoleWindow()
        if window and window != user32.GetForegroundWindow():
            user32.FlashWindow(window, True)

    def _poll_modifiers(self) -> bool:
        """Sprawdza stan klawiszy CTRL/ALT/SHIFT (z ochroną polskiego AltGr)."""
        try:
            gaks = self._user32.GetAsyncKeyState
            ralt = bool(gaks(0xA5) & 0x8000)   # VK_RMENU (AltGr)
            lalt = bool(gaks(0xA4) & 0x8000)   # VK_LMENU (lewy Alt)
            lctrl = bool(gaks(0xA2) & 0x8000)  # VK_LCONTROL
            rctrl = bool(gaks(0xA3) & 0x8000)  # VK_RCONTROL
            shift = bool(gaks(0x10) & 0x8000)  # VK_SHIFT
        except Exception:
            return False
        mods = set()
        # AltGr w Polsce wciska jednocześnie VK_RMENU + VK_LCONTROL: ignorujemy jako modyfikator skrótu.
        if lalt and not ralt:
            mods.add("ALT")
        if (rctrl or (lctrl and not ralt)):
            mods.add("CTRL")
        if shift:
            mods.add("SHIFT")
        new_mods = frozenset(mods)
        if new_mods != self.modifiers:
            self.modifiers = new_mods
            return True
        return False

    def _update_modifiers_from_control(self, control: int):
        """Aktualizuje modyfikatory na podstawie pola dwControlKeyState zdarzenia Win32."""
        ralt = bool(control & 0x0001)
        lalt = bool(control & 0x0002)
        rctrl = bool(control & 0x0004)
        lctrl = bool(control & 0x0008)
        shift = bool(control & 0x0010)
        mods = set()
        if lalt and not ralt:
            mods.add("ALT")
        if rctrl or (lctrl and not ralt):
            mods.add("CTRL")
        if shift:
            mods.add("SHIFT")
        new_mods = frozenset(mods)
        if new_mods != self.modifiers:
            self.modifiers = new_mods
            if not self.keys or self.keys[-1] != "MOD_CHANGE":
                self.keys.append("MOD_CHANGE")

    def read_key(self, timeout: float) -> str | Mouse | None:
        """Nazwa klawisza ("F2", "ALT_F7", "DEL"...), pojedynczy znak, zdarzenie myszy,
        "MOD_CHANGE" (zmiana CTRL/ALT/SHIFT) albo None po upływie czasu."""
        deadline = time.monotonic() + timeout
        while not self.keys:
            wait = max(0, int((deadline - time.monotonic()) * 1000))
            step = min(wait, 60) if wait > 0 else 0
            if self.k32.WaitForSingleObject(self.stdin, step) != 0:
                if self._poll_modifiers():
                    return "MOD_CHANGE"
                if time.monotonic() >= deadline:
                    return None
                continue
            records, count = (_InputRecord * 128)(), wintypes.DWORD()
            if not self.k32.ReadConsoleInputW(self.stdin, records, 128, ctypes.byref(count)):
                raise ctypes.WinError(ctypes.get_last_error())
            for record in records[:count.value]:
                if record.type == 1:
                    self._translate(record.key)
                elif record.type == 2:
                    self._translate_mouse(record.mouse)
        return self.keys.popleft()

    def drain(self) -> str:
        """Zabiera resztę wklejonego tekstu, by nie trafiła do następnego okna."""
        text = ""
        while key := self.read_key(0.05):
            if key == "ENTER":
                text += "\n"
            elif isinstance(key, str) and len(key) == 1:
                text += key
        return text

    def _translate(self, event: _KeyEvent):
        char = event.char
        ctrl_state = event.control
        # Śledzenie samych klawiszy modyfikatorów (wciśnięcie i puszczenie odświeża pasek u góry)
        if event.vk in (0x10, 0x11, 0x12):
            self._update_modifiers_from_control(ctrl_state)
            if event.down or event.vk != 0x12 or char == "\0":
                return
        if not event.down:
            # Znak wpisany przez Alt+kod przychodzi przy puszczeniu klawisza Alt.
            if event.vk != 0x12 or char == "\0":
                return
        self._update_modifiers_from_control(ctrl_state)
        ralt = bool(ctrl_state & 0x0001)
        lalt = bool(ctrl_state & 0x0002)
        rctrl = bool(ctrl_state & 0x0004)
        lctrl = bool(ctrl_state & 0x0008)
        shift = bool(ctrl_state & 0x0010)
        is_altgr = ralt and lctrl
        is_alt = lalt and not ralt and not is_altgr
        is_ctrl = (rctrl or lctrl) and not is_altgr
        repeat = max(1, event.repeat)

        # BEZWZGLĘDNY ZAKAZ ALT+F4 (zamyka okno programu w Windows)
        if is_alt and event.vk == 0x73:
            return

        # Klawisze funkcyjne F1..F12 z modyfikatorami
        if 0x70 <= event.vk <= 0x7B:
            fn = f"F{event.vk - 0x70 + 1}"
            if is_alt:
                self.keys.append("ALT_" + fn)
            elif is_ctrl:
                self.keys.append("CTRL_" + fn)
            elif shift:
                self.keys.append("SHIFT_" + fn)
            else:
                self.keys.extend([fn] * repeat)
            return

        # Klawisze Alt + litera / znak / Enter (MC skróty!)
        if is_alt and not is_ctrl:
            if event.vk == 0x0D:
                self.keys.append("ALT_ENTER")
                return
            if 0x41 <= event.vk <= 0x5A:
                self.keys.append(("ALT_SHIFT_" if shift else "ALT_") + chr(event.vk))
                return
            if event.vk == 0xBE or char == ".":      # Alt+.
                self.keys.append("ALT_.")
                return
            if event.vk == 0xBC or char == ",":      # Alt+,
                self.keys.append("ALT_,")
                return
            if event.vk == 0xBF or char in ("?", "/"):  # Alt+? (MC Find File!)
                self.keys.append("ALT_?")
                return
            if event.vk in (0xBB, 0x6B) or char == "+":  # Alt++ (zaznacz to samo rozszerzenie)
                self.keys.append("ALT_+")
                return
            if event.vk in (0xBD, 0x6D) or char == "-":
                self.keys.append("ALT_-")
                return
            return

        # Ctrl+Space (MC: policz rozmiar katalogu), Ctrl+\ (MC: Hotlist)
        if is_ctrl and not is_alt:
            if event.vk == 0x20:
                self.keys.append("CTRL_SPACE")
                return
            if char == "\x1c" or event.vk == 0xDC:
                self.keys.append("CTRL_BSLASH")
                return
            if event.vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28):
                self.keys.append("CTRL_" + VK_NAMES[event.vk])
                return

        # Shift+Insert (wklej), Shift+Tab, Shift+Nawigacja (edytor)
        if shift and not is_ctrl and not is_alt:
            if event.vk == 0x2D:
                self.keys.append("PASTE")
                return
            if event.vk == 0x09:
                self.keys.append("SHIFT_TAB")
                return
            if event.vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28):
                self.keys.append("SHIFT_" + VK_NAMES[event.vk])
                return

        if char >= " " and char != "\x7f":
            if "\ud800" <= char <= "\udbff":
                self.surrogate = char
                return
            if "\udc00" <= char <= "\udfff":
                char = (self.surrogate + char).encode("utf-16", "surrogatepass").decode("utf-16", "ignore")
                self.surrogate = ""
                if not char:
                    return
            self.keys.extend([char] * repeat)
        elif char == "\x16":
            self.keys.append("PASTE")          # Ctrl+V
        elif char == "\x03":
            self.keys.append("CTRL_C")
        elif char == "\x12":
            self.keys.append("CTRL_R")
        elif "\x01" <= char <= "\x1a" and 0x41 <= event.vk <= 0x5A:
            self.keys.append("CTRL_" + chr(event.vk))
        elif event.vk in VK_NAMES:
            self.keys.extend([VK_NAMES[event.vk]] * repeat)
        elif char in "\r\n":
            self.keys.append("ENTER")          # koniec wiersza we wklejonym tekście

    def _translate_mouse(self, event: _MouseEvent):
        if event.flags & 0x4:  # kółko: kierunek to znak górnego słowa
            up = not event.buttons & 0x80000000
            self.keys.append(Mouse("wheel_up" if up else "wheel_down", event.x, event.y))
            return
        if event.flags & 0x8:  # przewijanie w poziomie
            return
        if event.flags & 0x1 and event.buttons & self.buttons & 0x2:  # ruch z prawym przyciskiem
            if self.keys and isinstance(self.keys[-1], Mouse) and self.keys[-1].action == "drag":
                self.keys.pop()    # liczy się tylko ostatnie położenie
            self.keys.append(Mouse("drag", event.x, event.y))
            return
        pressed, self.buttons = event.buttons & ~self.buttons, event.buttons
        if pressed & 0x1:
            now = time.monotonic()
            last, x, y = self.last_press
            double = (x, y) == (event.x, event.y) and now - last <= self.double_time
            self.last_press = (0.0, -1, -1) if double else (now, event.x, event.y)
            self.keys.append(Mouse("left", event.x, event.y, double))
        elif pressed & 0x2:
            self.keys.append(Mouse("right", event.x, event.y))


def read_clipboard() -> str:
    user32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [wintypes.UINT], wintypes.HANDLE
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [wintypes.HGLOBAL], ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        pointer = k32.GlobalLock(handle) if handle else None
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            k32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def cells(text: str) -> list[str]:
    """Dzieli tekst na komórki ekranu; po znaku podwójnej szerokości następuje ""."""
    result = []
    for char in unicodedata.normalize("NFC", text):
        category = unicodedata.category(char)
        if category in ("Cc", "Cs"):
            char = "?"
        elif category in ("Mn", "Me", "Cf"):
            continue
        result.append(char)
        if unicodedata.east_asian_width(char) in "WF":
            result.append("")
    return result


def fit(text: str, width: int, align: str = "<", keep_end: bool = False) -> list[str]:
    """Dopasowuje tekst do szerokości: przycina wielokropkiem lub dopełnia spacjami."""
    row = cells(text)
    if width <= 0:
        return []
    if len(row) > width:
        if keep_end:
            row = row[len(row) - width + 1:]
            row = ["…"] + ([" "] + row[1:] if row and row[0] == "" else row)
        else:
            row = row[:width - 1]
            if row and unicodedata.east_asian_width(row[-1] or " ") in "WF":
                row[-1] = " "
            row.append("…")
    pad = width - len(row)
    if align == ">":
        return [" "] * pad + row
    if align == "^":
        return [" "] * (pad // 2) + row + [" "] * (pad - pad // 2)
    return row + [" "] * pad


def shorten(text: str, width: int = 60) -> str:
    """Skraca długi tekst w środku, zostawiając początek i koniec."""
    if len(cells(text)) <= width:
        return text
    half = width // 2
    return "".join(fit(text, half)) + "".join(fit(text, width - half, keep_end=True))[1:]


def style(fg: str, bg: str) -> str:
    def rgb(color):
        return ";".join(str(int(color[i:i + 2], 16)) for i in (0, 2, 4))
    return f"\x1b[38;2;{rgb(fg)};48;2;{rgb(bg)}m"


# Paleta kart VGA, żeby kolory były takie jak w DOS niezależnie od motywu terminala.
BLACK, BLUE, CYAN, RED, GRAY = "000000", "0000AA", "00AAAA", "AA0000", "AAAAAA"
DARK, LGREEN, LCYAN, YELLOW, WHITE = "555555", "55FF55", "55FFFF", "FFFF55", "FFFFFF"

S_PANEL = style(LCYAN, BLUE)
S_DIR = style(WHITE, BLUE)
S_PART = style(LGREEN, BLUE)
S_MARKED = style(YELLOW, BLUE)
S_MARKED_CURSOR = style(YELLOW, "006060")  # ciemniejsze tło, bo żółty na CYAN jest nieczytelny
S_HEADER = style(YELLOW, BLUE)
S_CURSOR = style(BLACK, CYAN)
S_KEYNUM = style(GRAY, BLACK)
S_KEY = style(BLACK, CYAN)
S_STATUS = style(GRAY, BLACK)
S_ALERT = style(YELLOW, BLACK)
S_SHADOW = style(DARK, BLACK)
S_DIALOG = style(BLACK, GRAY)
S_VALUE = style(BLUE, GRAY)
S_ERROR = style(WHITE, RED)
S_ERROR_VALUE = style(YELLOW, RED)
S_FIELD = style(WHITE, BLUE)
S_FIELD_CURSOR = style(BLUE, WHITE)
S_COMMAND = style(WHITE, BLACK)
S_COMMAND_CURSOR = style(BLACK, WHITE)
S_PROMPT = style(LGREEN, BLACK)
S_HINT = style(DARK, BLACK)
S_BUTTON = style(BLACK, CYAN)
S_BUTTON_ON = style(WHITE, BLACK)


class Screen:
    """Bufor ekranu: rysujemy całą klatkę, a wysyłamy tylko zmienione wiersze."""

    def __init__(self, console: Console):
        self.console = console
        self.width = self.height = 0
        self.rows: list[list[tuple[str, str]]] = []
        self.shown: list = []

    def begin(self):
        size = shutil.get_terminal_size() if not sys.stdout.isatty() else os.get_terminal_size()
        if (size.columns, size.lines) != (self.width, self.height):
            self.width, self.height = size.columns, size.lines
            self.shown = [None] * self.height
        self.rows = [[(" ", S_PANEL)] * self.width for _ in range(self.height)]

    def put(self, x: int, y: int, text: str | list[str], look: str):
        if not 0 <= y < self.height:
            return
        row = self.rows[y]
        text = cells(text) if isinstance(text, str) else text
        # Zasłonięcie połowy znaku podwójnej szerokości rozsunęłoby wiersz - zamieniamy go na spację.
        end = x + len(text)
        if text and 0 < x < self.width and row[x][0] == "":
            row[x - 1] = (" ", row[x - 1][1])
        if text and 0 <= end < self.width and row[end][0] == "":
            row[end] = (" ", row[end][1])
        for char in text:
            if 0 <= x < self.width:
                row[x] = (char, look)
            x += 1

    def box(self, x: int, y: int, w: int, h: int, look: str, title: str = "",
            title_look: str | None = None):
        self.put(x, y, "╔" + "═" * (w - 2) + "╗", look)
        for line in range(y + 1, y + h - 1):
            self.put(x, line, "║" + " " * (w - 2) + "║", look)
        self.put(x, y + h - 1, "╚" + "═" * (w - 2) + "╝", look)
        if title:
            label = fit(title, min(len(cells(title)), w - 6), keep_end=True)
            self.put(x + (w - len(label) - 2) // 2, y, [" ", *label, " "], title_look or look)

    def shadow(self, x: int, y: int, w: int, h: int):
        for line in range(y + 1, y + h + 1):
            for column in range(x + 2, x + w + 2):
                if 0 <= line < self.height and 0 <= column < self.width:
                    self.rows[line][column] = (self.rows[line][column][0], S_SHADOW)

    def flush(self):
        out = []
        for y, row in enumerate(self.rows):
            if row == self.shown[y]:
                continue
            self.shown[y] = row
            out.append(f"\x1b[{y + 1};1H")
            look = None
            for x, (char, new_look) in enumerate(row):
                if new_look != look:
                    out.append(new_look)
                    look = new_look
                if char and x + 1 == self.width and unicodedata.east_asian_width(char) in "WF":
                    char = " "
                out.append(char)
        if out:
            self.console.write("".join(out))


# =============================================================================
#  Program
# =============================================================================

MAIN_KEYS = mc_menus.BASE_KEYS

# Klawisze wywoływane kliknięciem w górny pasek, gdy napis nie jest nazwą klawisza.
KEY_NAMES = {"←→": "RIGHT", "Ctrl+V": "PASTE", "PAUSE/P": "PAUSE", "↑↓": "DOWN",
             "F5/Enter": "F5", "Spacja": " "}

HELP = [("Pomoc - Skróty Midnight Commander (F1-F10)", [
    "F1  Pomoc            | F2  Menu użytkownika (User Menu)",
    "F3  Podgląd (mcview) | F4  Edytor (mcedit) | Shift+F4 Nowy plik",
    "F5  Kopiuj / Rozpak. | F6  Przenieś        | Shift+F6 Zmień nazwę/Multi",
    "F7  Nowy katalog     | F8  Usuń do Kosza   | Shift+F8 Usuń trwale",
    "F9  Menu górne MC    | F10 Wyjście         | Shift+F9 Zapisz ustawienia",
    "Tab Przełącz panel   | Insert / Ctrl+T Zaznacz | + - * / Alt++ Maski",
    "Alt+F1 / Alt+F2      Lista dysków (lewy / prawy panel)",
    "Alt+F3               Podgląd surowy | Alt+F5 Spakuj | Alt+F6 Rozpakuj",
    "Alt+F7 / Alt+?       Szukaj plików i treści (Find File + Panelize)",
    "Shift+F7 / Ctrl+P    Fuzzy Finder (fzf) / Paleta wszystkich poleceń",
    "Ctrl+U / Alt+I / O   Zamień panele / Zrównaj / Otwórz w drugim panelu",
    "Alt+T / Alt+, / Alt+.Tryb widoku / Układ pion-poziom / Ukryte pliki",
    "Alt+Y / Alt+U / Alt+CWstecz / Dalej (historia katalogów) / Quick cd",
    "Ctrl+\\ / Ctrl+S      Ulubione katalogi (Hotlist) / Szybkie szukanie",
    "Ctrl+D / Ctrl+K      Mapa dysku (ncdu) / Kto używa pliku (Lockers)",
    "Ctrl+Z / Ctrl+N / W  Cofnij / Nowa karta / Zamknij kartę (Ctrl+←→)",
    "Przytrzymaj CTRL, ALT lub SHIFT, aby zobaczyć skróty na pasku u góry!",
]), ("Pomoc - Prefiks Ctrl+X (Midnight Commander+)", [
    "Ctrl+X Q             Quick View (podgląd na żywo w drugim panelu)",
    "Ctrl+X I             Info Panel (szczegóły pliku i dysku w 2. panelu)",
    "Ctrl+X D / Ctrl+X V  Porównaj katalogi / Wizualny Diff + Merge (mcdiff)",
    "Ctrl+X Y / Ctrl+X U  Synchronizacja katalogów / Wyszukiwarka duplikatów",
    "Ctrl+X S / Ctrl+X L  Utwórz Symlink / Twardy link lub NTFS Junction",
    "Ctrl+X C             Atrybuty Windows, daty (touch) i strumienie ADS",
    "Ctrl+X J / Ctrl+X !  Zadania w tle (Background Jobs) / External Panelize",
    "Ctrl+X F / Ctrl+X A  Połącz FTP/FTPS/SFTP/WebDAV / Aktywne VFS",
    "Ctrl+X B / Ctrl+X E  Kosz jako panel (recycle://) / Motyw kolorystyczny",
    "Ctrl+X H             Dodaj bieżący katalog do ulubionych (Hotlist)",
    "Ctrl+X P / R / T     Wstaw ścieżkę lewego/prawego panelu/zaznaczonych",
]), ("Pomoc - Pobieranie i Wiersz poleceń", [
    "Shift+F2 / Ctrl+G    Pobierz plik (URL, cURL z DevTools, lista, [001-050])",
    "Shift+F3 / Ctrl+J    Lista i kolejka pobrań | Ctrl+B Limit prędkości",
    "F9 → Pobieranie      Harvester linków HTML, yt-dlp/aria2c, reguły, schowek",
    "",
    "Wiersz poleceń (na dole - po prostu zacznij pisać):",
    "Enter                Wykonanie komendy (PS / CMD rozpoznawane automat.)",
    "Tab / Alt+Enter      Dopełnienie nazwy / Wstaw nazwę pliku spod kursora",
    "Alt+P / Alt+N / Alt+HPoprzednia / następna komenda / Lista historii",
    "Ctrl+O               Trwała powłoka (Subshell) z synchronizacją katalogu",
    "Esc / Ctrl+C         Wyczyszczenie wiersza poleceń",
    "",
    "Uwaga: skrót Alt+F4 nie jest używany (zamyka okno systemu Windows).",
])]

OPERATIONS = {  # klawisz: rodzaj, tytuł, przycisk, podsumowanie
    "F5": (COPY, "Kopiowanie", "Kopiuj", "Skopiowano"),
    "F6": (MOVE, "Przenoszenie", "Przenieś", "Przeniesiono"),
    "F8": (DELETE, "Usuwanie", "Usuń", "Usunięto"),
}

AFTER = {"": "nic nie rób", "sleep": "uśpij komputer", "shutdown": "wyłącz komputer"}

STATES = {QUEUED: "W kolejce", CONNECTING: "Łączenie...", RUNNING: "Pobieranie", PAUSED: "Wstrzymano",
          WAITING: "Ponowienie", CHECKING: "Sprawdzanie", STOPPED: "Przerwano",
          ERROR: "Błąd", DONE: "Zakończono", CONFLICT: "Plik już istnieje"}


class LineEdit:
    """Jednowierszowe pole tekstowe."""

    def __init__(self, text: str = "", secret: bool = False):
        self.text, self.position, self.secret = text, len(text), secret

    def handle(self, key: str):
        text, position = self.text, self.position
        if key == "PASTE":
            key = "".join(c for c in read_clipboard().strip() if c >= " ")
            self.insert(key)
        elif len(key) == 1:
            self.insert(key)
        elif key == "BACKSPACE" and position:
            self.text = text[:position - 1] + text[position:]
            self.position -= 1
        elif key == "DEL":
            self.text = text[:position] + text[position + 1:]
        elif key in ("LEFT", "RIGHT", "HOME", "END"):
            self.position = {"LEFT": max(0, position - 1), "RIGHT": min(len(text), position + 1),
                             "HOME": 0, "END": len(text)}[key]

    def insert(self, added: str):
        self.text = self.text[:self.position] + added + self.text[self.position:]
        self.position += len(added)

    def draw(self, screen: Screen, x: int, y: int, width: int, active: bool,
             look: str | None = None, cursor: str | None = None):
        start = max(0, self.position - width + 1) if active else 0
        for column in range(width):
            index = start + column
            char = self.text[index] if index < len(self.text) else " "
            if self.secret and index < len(self.text):
                char = "•"
            elif len(cells(char)) != 1:
                char = "?"  # znak nietypowej szerokości; w tekście zostaje bez zmian
            screen.put(x + column, y, char,
                       (cursor or S_FIELD_CURSOR) if active and index == self.position else look or S_FIELD)


class App:
    MAX_TABS = 9

    def __init__(self, console: Console, start: Path, settings: Settings | None = None):
        self.console = console
        self.screen = Screen(console)
        self.settings = settings or Settings()   # bez pliku: nic nie jest zapisywane
        self.theme = mc_themes.ThemeManager(self.settings.theme)
        self.vfs_manager = mc_vfs.VFSManager()
        self.bg_jobs = mc_tools.BackgroundJobManager()
        self.subshell = mc_subshell.PersistentSubshell()
        self.basket = mc_organizer.FileBasket()
        self.prefix = ""                         # np. "CTRL_X" podczas oczekiwania na 2. klawisz
        self._last_clip = ""                     # ostatnio widziany schowek dla monitora URL
        folder = self.settings.path.parent if self.settings.path else None
        self.config_folder = folder
        self.tags = mc_organizer.TagStore(folder / "tags.sqlite" if folder else None)
        self.history = History(folder / "history.jsonl" if folder else None)
        self.queue = DownloadQueue(self.settings)
        self.queue.restore(self.settings.queue)
        second = Path(self.settings.right or Path.home() / "Downloads")
        self.panels = [self._open_panel(start, Path(start.anchor)), self._open_panel(second, start)]
        self.tabs: list[list[Panel | Path]] = []   # Path = karta jeszcze nieotwierana
        self.tab = [0, 0]                          # numer widocznej karty w każdym panelu
        for side, panel in enumerate(self.panels):
            saved = self.settings.tabs[side] if side < len(self.settings.tabs) else []
            tabs: list = [Path(path) for path in saved]
            if panel.path not in tabs:
                tabs = tabs[:self.MAX_TABS - 1] + [panel.path]
            self.tab[side] = tabs.index(panel.path)
            tabs[self.tab[side]] = panel
            self.tabs.append(tabs)
        self.undo_log: list[UndoEntry] = []
        self.drag: tuple | None = None    # panel, zaznaczanie czy odznaczanie, ostatni wiersz
        self.active = 0
        self.status = ""
        self.page = 10
        self.zones: list[tuple[int, int, int, str]] = []  # x, y, szerokość, klawisz
        self.last_click: tuple | None = None
        self.stale: set[Path] = set()     # katalogi zmienione przez pobierania w tle
        self.busy = False                 # trwa operacja na plikach
        self.command = LineEdit()
        self.recalled = 0                 # która komenda z historii, licząc od końca
        self.outside = False              # ekran należy do uruchomionej komendy
        self.needle = ""                  # ostatnio szukany tekst w podglądzie
        self._ticked = self._shown_at = 0.0
        self._in_tick = False
        self._title = self._taskbar = ""
        self._awake = False

    def _open_panel(self, path: Path, fallback: Path) -> Panel:
        try:
            return Panel(path, self.settings)
        except OSError:
            return Panel(fallback, self.settings)

    @property
    def panel(self) -> Panel:
        return self.panels[self.active]

    @property
    def other(self) -> Panel:
        return self.panels[1 - self.active]

    def read_key(self, timeout: float, mouse: bool = False) -> str | Mouse | None:
        """Kliknięcie w górny pasek lub przycisk zamienia na odpowiadający mu klawisz.

        Pozostałe zdarzenia myszy zwraca tylko na życzenie (mouse=True).
        """
        self.tick()    # każde okno czeka na klawisze tutaj, więc kolejka działa zawsze
        key = self.console.read_key(timeout)
        if not isinstance(key, Mouse):
            return key
        if key.action != "drag":
            self.drag = None
        if key.action == "left":
            for x, y, width, name in reversed(self.zones):
                if y == key.y and x <= key.x < x + width:
                    self.last_click = None
                    # Drugie kliknięcie dwukliku trafiłoby już w następne okno.
                    return None if key.double else name
        if mouse:
            return key
        self.last_click = None
        return None

    # --- praca w tle ---------------------------------------------------------

    def tick(self):
        now = time.monotonic()
        if self._in_tick or now - self._ticked < 0.1:
            return
        self._ticked, self._in_tick = now, True
        try:
            for download in self.queue.pump():
                self.download_ended(download)
            if now - self._shown_at >= 0.5 and not self.outside:
                self._shown_at = now
                self.show_progress()
                waiting = self.queue.dump()
                if waiting != self.settings.queue:
                    self.settings.queue = waiting
                    self.settings.save()
                if self.settings.clipboard_watch and not self.busy:
                    self._check_clipboard_url()
            if self.queue.power_due() and not self.busy:
                self.power_off()
        finally:
            self._in_tick = False

    def _check_clipboard_url(self):
        try:
            text = read_clipboard().strip()
        except Exception:
            return
        if not text or text == self._last_clip:
            return
        self._last_clip = text
        if re.match(r"^https?://\S+$", text, re.IGNORECASE) and self.panel.path and not self.panel.is_virtual:
            try:
                url = normalize_url(text)
            except ValueError:
                return
            self.status = f"Wykryto URL w schowku (Shift+F2 aby pobrać): {shorten(url, 55)}"

    def download_ended(self, download: Download):
        self.stale.add(download.directory)
        name = shorten(download.target.name if download.target else download.url, 50)
        if download.state != CONFLICT:
            self.history.add(download)
        if download.state == STOPPED:
            return
        extra_msg = ""
        if download.state == DONE and download.target and download.target.is_file():
            # Reguły automatycznego przenoszenia pobranych plików wg maski
            for rule in self.settings.download_rules:
                if fnmatch.fnmatchcase(download.target.name.casefold(), rule["mask"].casefold()):
                    dest_dir = Path(rule["dir"])
                    try:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest = dest_dir / download.target.name
                        if not dest.exists():
                            shutil.move(str(download.target), str(dest))
                            download.target = dest
                            self.stale.add(dest_dir)
                            extra_msg = f" → {dest_dir.name}"
                    except OSError:
                        pass
                    break
            # Auto-rozpakowywanie po pobraniu
            if self.settings.auto_extract:
                t = download.target
                low = t.name.lower()
                try:
                    if low.endswith(".zip"):
                        out_dir = t.parent / t.stem
                        out_dir.mkdir(exist_ok=True)
                        with zipfile.ZipFile(t) as zf:
                            zf.extractall(out_dir)
                        extra_msg += " (rozpakowano)"
                    elif mc_vfs.is_tar_name(low):
                        out_dir = t.parent / t.name.split(".")[0]
                        out_dir.mkdir(exist_ok=True)
                        mc_vfs.TarArchiveVFS(t).extract(
                            [e.name for e in mc_vfs.TarArchiveVFS(t).listdir("")], "", out_dir)
                        extra_msg += " (rozpakowano)"
                except Exception:
                    pass
        self.status = {DONE: f"Pobrano: {name}{extra_msg}",
                       ERROR: f"Błąd pobierania: {name} (Shift+F3 - szczegóły)",
                       CONFLICT: f"Plik już istnieje: {name} (Shift+F3 - zdecyduj)"}[download.state]
        if self.outside:
            return
        if self.settings.sound:
            self.console.write("\x07")
        self.console.flash()

    def show_progress(self):
        """Postęp w tytule okna i na pasku zadań (Windows Terminal)."""
        active = self.queue.active()
        title, taskbar = "MC++", "0;0"
        if active:
            done, total, speed = self.queue.totals()
            percent = min(100, done * 100 // total) if total else None
            title = f"{'' if percent is None else f'{percent}% '}{format_speed(speed)} - MC++"
            taskbar = "3;0" if percent is None else f"1;{percent}"
        if title != self._title:
            self._title = title
            self.console.write(f"\x1b]0;{title}\x07")
        if taskbar != self._taskbar:
            self._taskbar = taskbar
            self.console.write(f"\x1b]9;4;{taskbar}\x07")
        awake = bool(active) or any(d.state == QUEUED for d in self.queue.items)
        if awake != self._awake:    # komputer nie może zasnąć w trakcie pobierania
            self._awake = awake
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if awake else 0x80000000)

    def power_off(self):
        action, deadline = self.queue.after, time.monotonic() + 60
        self.queue.set_after("")
        self.console.write("\x07")
        while (left := deadline - time.monotonic()) > 0:
            self.draw([("Esc", "Anuluj")])
            lines = ["Wszystkie pobierania się zakończyły.", "",
                     f"Za {int(left) + 1} s: {AFTER[action]}."]
            x, y, w = self.open_box(50, 9, "Koniec pracy", S_ERROR)
            for index, line in enumerate(lines):
                self.screen.put(x + 3, y + 2 + index, fit(line, w - 6), S_ERROR)
            self.draw_buttons(x, y + 6, w, ["Anuluj"], 0)
            self.screen.flush()
            if self.read_key(0.5) in ("ESC", "ENTER", "CTRL_C", "BUTTON0"):
                self.status = "Anulowano: komputer pozostanie włączony."
                return
        self.remember()
        power(action)

    # --- pętla główna --------------------------------------------------------

    def run(self):
        watcher = Watcher(self.panels, self.stale)
        watcher.start()
        try:
            self.main_loop()
        finally:
            watcher.stopped.set()

    def main_loop(self):
        while True:
            for panel in self.panels:
                if panel.path in self.stale:
                    panel.refresh()
            self.stale.clear()
            self.draw()
            self.screen.flush()
            key = self.read_key(0.25, mouse=True)
            if key is None or key == "MOD_CHANGE":
                continue
            self.status = ""
            if key in ("F10", "SHIFT_F10") or key == "CTRL_C" and not self.command.text:
                self.prefix = ""
                if key == "SHIFT_F10":
                    self.remember()
                    for download in self.queue.items:
                        download.stop()
                    self.vfs_manager.close_all()
                    self.console.write("\x1b]9;4;0;0\x07")
                    return
                if self.confirm_exit():
                    self.vfs_manager.close_all()
                    return
                continue
            if key == "ENTER" and self.command.text.strip().lower() == "exit":
                self.command = LineEdit()
                if self.confirm_exit():
                    return
                continue
            try:
                self.handle(key)
            except (OSError, OperationError) as exc:
                if isinstance(exc, OperationError):
                    self.status = str(exc)
                    continue
                reason = "Brak dostępu" if isinstance(exc, PermissionError) else "Nie można otworzyć"
                self.status = f"{reason}: {exc.filename or self.panel.path}"

    def confirm_exit(self) -> bool:
        count = len(self.queue.unfinished())
        if count:
            choice = self.dialog("Wyjście", [f"Trwające lub czekające pobierania: {count}.", "",
                                             "Zostaną przerwane. Po ponownym uruchomieniu programu",
                                             "wznowisz je z listy pobrań (Shift+F3)."], ["Wyjdź", "Zostań"])
            if choice != 0:
                return False
        self.remember()
        for download in self.queue.items:
            download.stop()
        self.console.write("\x1b]9;4;0;0\x07")
        return True

    def remember(self):
        def folder(panel: Panel | Path) -> str:
            if isinstance(panel, Path):
                return str(panel)
            path = panel.path
            if panel.in_archive:
                path = split_archive(path)[0].parent
            return str(path or "")
        self.settings.left, self.settings.right = map(folder, self.panels)
        self.settings.tabs = [[path for path in map(folder, tabs) if path] for tabs in self.tabs]
        self.settings.queue = self.queue.dump()
        self.settings.save()

    def handle_mouse(self, event: Mouse):
        panel = next((p for p in self.panels if p.hit(event.x, event.y)), None)
        previous, self.last_click = self.last_click, None
        if event.action == "drag":
            self.drag_marks(event)
            return
        if panel is None:
            return
        if event.action in ("wheel_up", "wheel_down"):
            panel.move(-3 if event.action == "wheel_up" else 3)
            return
        index = panel.index_at(event.y)
        if event.action == "right":
            if index is not None:
                panel.toggle_mark(index)
                name = panel.entries[index].name
                # Dalsze przeciąganie robi to samo, co stało się z pierwszą pozycją.
                self.drag = panel, name == ".." or name in panel.marked, index
            return
        self.active = self.panels.index(panel)
        if index is None:
            return
        panel.cursor = index
        clicked = (self.active, panel.path, panel.current.name)
        # Dwuklik liczy się tylko wtedy, gdy oba kliknięcia trafiły w tę samą pozycję listy
        # (a nie np. pierwsze w przycisk okna, które właśnie się zamknęło).
        if event.double and previous == clicked:
            self.open_entry(panel)
        else:
            self.last_click = clicked

    def drag_marks(self, event: Mouse):
        """Prawy przycisk przeciągany po liście; za jej krawędzią lista się przewija."""
        if self.drag is None:
            return
        panel, on, last = self.drag
        if panel not in self.panels or panel.area is None or last >= len(panel.entries):
            return
        _, top, _, height = panel.area
        if event.y < top:
            index = panel.cursor = max(0, panel.top - 1)
        elif event.y >= top + height:
            index = panel.cursor = min(len(panel.entries) - 1, panel.top + height)
        else:
            index = min(len(panel.entries) - 1, panel.top + event.y - top)
        panel.mark_range(last, index, on)
        self.drag = panel, on, index

    def open_entry(self, panel: Panel):
        entry = panel.current
        if entry is None:
            return
        if entry.name == "..":
            panel.go_up()
            return
        if panel.vfs_provider is not None:
            if entry.is_dir:
                panel.enter()
            elif isinstance(panel.vfs_provider, mc_vfs.RecycleBinVFS):
                self.restore_from_recycle(panel, [entry])
            else:
                self.view_file()
            return
        if panel.panelized is not None:
            if entry.extra_path:
                if entry.extra_path.is_dir():
                    panel.load(entry.extra_path)
                else:
                    os.startfile(entry.extra_path, cwd=entry.extra_path.parent)
                    self.status = f"Uruchomiono: {entry.extra_path.name}"
            return
        name = entry.name.lower()
        if entry.is_dir or (not panel.in_archive and panel.path is not None
                            and mc_vfs.is_browsable_file(panel.path / entry.name)):
            panel.enter()
        elif panel.in_archive:
            self.view_file()
        elif name.endswith(PART_SUFFIX):
            self.resume_part(panel.path / entry.name)
        else:
            os.startfile(panel.path / entry.name, cwd=panel.path)
            self.status = f"Uruchomiono: {entry.name}"

    def handle(self, key: str | Mouse):
        if isinstance(key, Mouse):
            self.prefix = ""
            self.handle_mouse(key)
            return
        if key == "ALT_F4":   # bezwzględnie zabronione
            return
        # Obsługa dwuklawiszowego prefiksu Midnight Commandera (Ctrl+X <klawisz>)
        if self.prefix == "CTRL_X":
            self.prefix = ""
            if key in ("ESC", "CTRL_C"):
                return
            if key.startswith("CTRL_X:"):
                sub = key[7:].upper()
            else:
                sub = key[-1].upper() if key.startswith("CTRL_") and len(key) == 6 else key.upper()
            self.handle_ctrl_x(sub)
            return
        if key.startswith("CTRL_X:"):
            self.handle_ctrl_x(key[7:].upper())
            return

        panel = self.panel
        if self.command_key(key):
            return
        if found := re.fullmatch(r"TAB(\d):(\d+)", key):     # kliknięcie w kartę
            self.active = int(found[1])
            self.show_tab(self.active, int(found[2]))
            return
        moves = {"UP": -1, "DOWN": 1, "PGUP": -self.page, "PGDN": self.page,
                 "HOME": -len(panel.entries), "END": len(panel.entries)}
        commands = {
            # Klasyczny Midnight Commander F1–F10
            "ENTER": lambda: self.open_entry(panel),
            "CTRL_PGDN": lambda: self.enter_or_data_tree(panel),
            "BACKSPACE": panel.go_up,
            "CTRL_PGUP": panel.go_up,
            "F1": self.help,
            "F2": self.user_menu,
            "F3": self.view_file,
            "F4": self.edit_file,
            "F7": self.make_directory,
            "F9": self.pulldown_menu,
            # SHIFT + F1..F10 (MC + Downloader + nowoczesne)
            "SHIFT_F1": self.command_palette,
            "SHIFT_F2": self.new_download,
            "SHIFT_F3": self.downloads,
            "SHIFT_F4": self.new_file_editor,
            "SHIFT_F5": self.copy_as,
            "SHIFT_F6": self.rename,
            "SHIFT_F7": lambda: mc_search.run_fuzzy_finder(self),
            "SHIFT_F8": lambda: self.file_operation(DELETE, "Usuwanie trwale", "Usuń trwale", "Usunięto", force_permanent=True),
            "SHIFT_F9": self.save_config_now,
            # ALT + klawisze (MC — BEZ ALT+F4!)
            "ALT_F1": lambda: self.choose_drive(0),
            "ALT_F2": lambda: self.choose_drive(1),
            "ALT_F3": lambda: self.view_file(raw_mode=True),
            "ALT_F5": self.pack,
            "ALT_F6": self.unpack_current,
            "ALT_F7": self.find_file_or_registry,
            "ALT_?": self.find_file_or_registry,
            "ALT_.": self.toggle_hidden,
            "ALT_,": self.toggle_layout,
            "ALT_I": self.sync_opposite_panel,
            "ALT_O": self.open_in_other_panel,
            "ALT_T": lambda: self.cycle_view_mode(self.active),
            "ALT_C": self.quick_cd,
            "ALT_H": self.choose_command,
            "ALT_S": self.quick_search,
            "ALT_Y": lambda: self.step_history(-1),
            "ALT_U": lambda: self.step_history(1),
            "ALT_SHIFT_H": self.show_dir_history,
            "ALT_+": self.mark_same_extension,
            # CTRL + klawisze (MC + rozszerzenia)
            "CTRL_R": self.refresh,
            "CTRL_L": self.redraw_screen,
            "CTRL_U": self.swap_panels,
            "CTRL_S": self.quick_search,
            "CTRL_BSLASH": self.choose_favorite,
            "CTRL_P": self.command_palette,
            "CTRL_D": self.disk_map,
            "CTRL_K": self.show_lockers,
            "CTRL_Z": self.undo,
            "CTRL_N": self.new_tab,
            "CTRL_W": self.close_tab,
            "CTRL_LEFT": lambda: self.next_tab(-1),
            "CTRL_RIGHT": lambda: self.next_tab(1),
            "CTRL_G": self.new_download,
            "CTRL_J": self.downloads,
            "CTRL_B": self.change_limit,
            "CTRL_SPACE": self.count_size,
            "CTRL_X": self.start_ctrl_x,
            # Skróty jednoliterowe (gdy wiersz poleceń pusty)
            " ": self.count_size,
            "/": self.quick_search,
            "*": panel.invert_marks,
            "+": lambda: self.mark_mask(True),
            "-": lambda: self.mark_mask(False),
            "F12": self.pulldown_menu,
        }
        if key in moves:
            panel.move(moves[key])
        elif key == "TAB":
            self.active = 1 - self.active
        elif key in ("INSERT", "CTRL_T"):
            panel.toggle_mark(panel.cursor)
            panel.move(1)
        elif key in OPERATIONS:
            self.file_operation(*OPERATIONS[key])
        elif key in commands:
            commands[key]()

    def start_ctrl_x(self):
        self.prefix = "CTRL_X"
        self.status = "Prefiks Ctrl+X: Q QuickView | I Info | D PorówKat | V Diff | S Symlink | L Link | C Atryb | J Tło | ! Panelize | F FTP | U Dupl | Y Sync | B Kosz"

    def handle_ctrl_x(self, sub: str):
        actions = {
            "Q": lambda: self.toggle_other_mode("quick_view"),
            "I": lambda: self.toggle_other_mode("info"),
            "D": self.compare_directories_ui,
            "V": self.diff_files_ui,
            "S": lambda: self.create_link_ui("symlink"),
            "L": lambda: self.create_link_ui("hardlink"),
            "C": self.edit_attributes_ui,
            "T": self.insert_tagged_names,
            "P": lambda: self.insert_panel_path(self.panel),
            "R": lambda: self.insert_panel_path(self.other),
            "J": self.show_bg_jobs,
            "!": lambda: mc_search.run_external_panelize(self),
            "A": self.show_active_vfs,
            "H": self.add_current_favorite,
            "E": self.choose_theme,
            "U": lambda: mc_search.run_duplicate_finder(self),
            "Y": self.sync_directories_ui,
            "B": lambda: self.open_recycle_vfs(self.active),
            "F": lambda: self.connect_remote_vfs(self.active),
            "1": lambda: self.open_registry_vfs(self.active),
            "5": lambda: self.open_data_tree_vfs(self.active),
            "7": lambda: mc_sys.run_snapshots_ui(self),
            "K": self.basket_add_selection,
            "G": lambda: mc_organizer.run_basket_ui(self),
            "N": lambda: mc_organizer.run_edit_tags_ui(self),
            "O": lambda: mc_sys.run_acl_manager_ui(self),
            "W": self.open_sql_console,
            "M": lambda: mc_lan.run_lan_share_ui(self),
            "Z": lambda: mc_organizer.run_organizer_ui(self),
        }
        fn = actions.get(sub)
        if fn:
            fn()
        else:
            self.status = f"Nieznany skrót Ctrl+X {sub}"

    def refresh(self):
        for panel in self.panels:
            panel.refresh()

    def real_directory(self, panel: Panel) -> bool:
        """Czy w panelu jest katalog na dysku; jeśli nie, wyjaśnia dlaczego."""
        if panel.path is None:
            self.status = "Najpierw wejdź do katalogu."
        elif panel.in_archive or panel.vfs_provider is not None:
            self.status = "Zawartości archiwum/VFS nie można zmieniać tą operacją."
        elif panel.panelized is not None:
            self.status = "Najpierw wyjdź z trybu Panelize (Backspace)."
        return panel.path is not None and not panel.is_virtual

    # --- karty ---------------------------------------------------------------

    def show_tab(self, side: int, index: int):
        tabs = self.tabs[side]
        if index >= len(tabs):
            return
        item = tabs[index]
        if isinstance(item, Path):
            item = Panel(item, self.settings)     # błąd zostawia dotychczasową kartę
            tabs[index] = item
        elif item is not self.panels[side]:
            item.refresh()
        self.tab[side], self.panels[side] = index, item

    def next_tab(self, step: int):
        side = self.active
        count = len(self.tabs[side])
        if count == 1:
            self.status = "W tym panelu jest jedna karta. Ctrl+N otwiera nową."
            return
        self.show_tab(side, (self.tab[side] + step) % count)

    def new_tab(self):
        side, tabs = self.active, self.tabs[self.active]
        if len(tabs) >= self.MAX_TABS:
            self.status = f"W panelu może być najwyżej {self.MAX_TABS} kart."
            return
        panel = Panel(self.panel.path, self.settings)
        if self.panel.current:
            panel.select(self.panel.current.name)
        tabs.insert(self.tab[side] + 1, panel)
        self.show_tab(side, self.tab[side] + 1)

    def close_tab(self):
        side, tabs = self.active, self.tabs[self.active]
        index = self.tab[side]
        if len(tabs) == 1:
            self.status = "Ostatniej karty nie można zamknąć."
            return
        self.show_tab(side, index - 1 if index else 1)
        del tabs[index]
        self.tab[side] = tabs.index(self.panels[side])

    @staticmethod
    def tab_label(item: Panel | Path) -> str:
        path = item if isinstance(item, Path) else item.path
        return "Dyski" if path is None else path.name or str(path)

    # --- menu i ustawienia ---------------------------------------------------

    def help(self):
        page = 0
        while True:
            title, lines = HELP[page]
            if self.dialog(title, lines, ["Dalej", "Zamknij"]) != 0:
                return
            page = (page + 1) % len(HELP)

    def menu(self):
        items = [
            ("Pobierz adresy z pliku tekstowego pod kursorem", "", self.download_from_file),
            ("Historia pobrań", "", self.show_history),
            ("Limit prędkości", "Ctrl+L", self.change_limit),
            (f"Po zakończeniu pobrań: {AFTER[self.queue.after]}", "", self.choose_after),
            ("Cofnij ostatnią operację", "Ctrl+Z", self.undo),
            ("Mapa zajętości dysku", "Ctrl+U", self.disk_map),
            ("Kto używa pliku", "Ctrl+K", self.show_lockers),
            ("Nowa karta", "Ctrl+N", self.new_tab),
            ("Suma kontrolna pliku", "", self.checksum),
            ("Zmiana nazwy (także wielu plików)", "Shift+F6", self.rename),
            ("Spakuj do ZIP", "Ctrl+P", self.pack),
            ("Rozmiar katalogu", "Spacja", self.count_size),
            ("Zaznacz według maski", "+", lambda: self.mark_mask(True)),
            ("Odznacz według maski", "-", lambda: self.mark_mask(False)),
            ("Szukaj nazwy na liście", "/", self.quick_search),
            ("Sortowanie", "Ctrl+S", self.choose_sort),
            ("Ukryj ukryte pliki" if self.settings.hidden else "Pokaż ukryte pliki", "Ctrl+H",
             self.toggle_hidden),
            ("Ulubione katalogi", "Ctrl+D", self.choose_favorite),
            ("Ostatnie komendy", "Ctrl+E", self.choose_command),
            ("Wyniki komend", "Ctrl+O", self.show_output),
            (f"Powłoka: {SHELLS[self.settings.shell]}", "Ctrl+T", self.change_shell),
            ("Ustawienia", "", self.change_settings),
        ]
        rows = [f"{label:<50}{key:>10}" for label, key, _ in items]
        key, index = self.pick("Menu", lambda: rows, [("Enter", "Wybierz"), ("Esc", "Zamknij")], width=68)
        if key == "ENTER":
            items[index][2]()

    def change_settings(self):
        s = self.settings
        yes = {True: "tak", False: "nie"}

        def number(text: str, low: int, high: int, what: str) -> int:
            if not text.strip().isdigit() or not low <= int(text) <= high:
                raise ValueError(f"{what}: podaj liczbę od {low} do {high}.")
            return int(text)

        def flag(text: str, what: str) -> bool:
            if text.strip().lower() not in ("tak", "nie", "t", "n"):
                raise ValueError(f"{what}: wpisz tak lub nie.")
            return text.strip().lower().startswith("t")

        def apply(values):
            result = (number(values[0], 1, 10, "Pliki naraz"),
                      number(values[1], 1, 16, "Połączenia na plik"),
                      number(values[2], 0, 10_000_000, "Limit prędkości"),
                      flag(values[3], "Ponawianie"), flag(values[4], "Dźwięk"))
            s.parallel, s.segments, s.limit, s.retry, s.sound = result
            s.external_editor = values[5].strip()
            s.natural_sort = flag(values[6], "Sortowanie naturalne")
        values = self.form("Ustawienia", [
            ("Pobierane pliki naraz:", str(s.parallel)), ("Połączenia na jeden plik:", str(s.segments)),
            ("Limit KB/s (0 = brak):", str(s.limit)), ("Ponawianie po błędzie:", yes[s.retry]),
            ("Dźwięk po zakończeniu:", yes[s.sound]),
            ("Zewnętrzny edytor (puste = mcedit):", s.external_editor),
            ("Sortowanie naturalne (2 przed 10):", yes[s.natural_sort])], apply)
        if values:
            self.queue.limiter.limit = s.limit * KB
            for download in self.queue.items:   # obowiązuje od następnego połączenia
                download.segments, download.retries = s.segments, self.queue.options()["retries"]
            s.save()
            self.refresh()
            self.status = "Zapisano ustawienia."

    def change_limit(self):
        def apply(values):
            if not values[0].strip().isdigit():
                raise ValueError("Podaj liczbę KB/s, np. 2048 to 2 MB/s. Zero wyłącza limit.")
            self.settings.limit = int(values[0])
        if self.form("Limit prędkości", [("KB/s (0 = bez limitu):", str(self.settings.limit))], apply):
            self.queue.limiter.limit = self.settings.limit * KB
            self.settings.save()

    def choose_after(self):
        keys = list(AFTER)
        key, index = self.pick("Po zakończeniu wszystkich pobrań", lambda: list(AFTER.values()),
                               [("Enter", "Wybierz"), ("Esc", "Zamknij")],
                               index=keys.index(self.queue.after), width=50)
        if key == "ENTER":
            self.queue.set_after(keys[index])
            self.status = f"Po zakończeniu pobrań: {AFTER[self.queue.after]}."

    def choose_sort(self):
        s, keys = self.settings, list(SORTS)
        key, index = self.pick("Sortowanie (ponowny wybór odwraca)", lambda: [
            f"{label}{(' ↑' if s.reverse else ' ↓') if name == s.sort else ''}"
            for name, label in SORTS.items()], [("Enter", "Wybierz"), ("Esc", "Zamknij")],
            index=keys.index(s.sort), width=50)
        if key == "ENTER":
            s.reverse = not s.reverse if keys[index] == s.sort else False
            s.sort = keys[index]
            s.save()
            self.refresh()

    def toggle_hidden(self):
        self.settings.hidden = not self.settings.hidden
        self.settings.save()
        self.refresh()
        self.status = "Ukryte pliki są widoczne." if self.settings.hidden else "Ukryte pliki są schowane."

    def choose_favorite(self):
        items, index = self.settings.favorites, 0
        while True:
            key, index = self.pick("Ulubione katalogi", lambda: items,
                                   [("Enter", "Otwórz"), ("Insert", "Dodaj bieżący"), ("DEL", "Usuń"),
                                    ("Esc", "Zamknij")], index=index, extra=("INSERT", "DEL"),
                                   empty="Insert doda katalog z aktywnego panelu.", keep_end=True)
            if key == "ESC":
                return
            if key == "INSERT":
                if self.panel.path and str(self.panel.path) not in items:
                    items.append(str(self.panel.path))
            elif items and key == "DEL":
                del items[index]
            elif items:
                self.panel.load(Path(items[index]))
                return
            self.settings.save()

    # --- rysowanie -----------------------------------------------------------

    def _active_topbar_keys(self):
        """Wybiera pasek skrótów zależnie od wciśniętego CTRL / ALT / SHIFT lub prefiksu Ctrl+X."""
        if self.prefix == "CTRL_X":
            return mc_menus.CTRL_X_KEYS, True
        mods = getattr(self.console, "modifiers", frozenset())
        if "CTRL" in mods:
            return mc_menus.CTRL_KEYS, True
        if "ALT" in mods:
            return mc_menus.ALT_KEYS, True
        if "SHIFT" in mods:
            return mc_menus.SHIFT_KEYS, True
        return mc_menus.BASE_KEYS, False

    def draw(self, keys=None):
        screen = self.screen
        screen.begin()
        self.zones = []
        for panel in self.panels:
            panel.area = None
        is_main = keys is None or keys is MAIN_KEYS
        if is_main:
            bar_keys, is_mod = self._active_topbar_keys()
            self.draw_keys(bar_keys, modifier_bar=is_mod)
        else:
            self.draw_keys(keys, modifier_bar=False)
        height = screen.height - 3
        p = self.theme.palette
        if self.settings.horizontal and height >= 12:
            top_h = height // 2
            self.draw_panel_any(self.panels[0], 0, 1, screen.width, top_h, self.active == 0)
            self.draw_panel_any(self.panels[1], 0, 1 + top_h, screen.width, height - top_h, self.active == 1)
        elif screen.width >= 70:
            half = screen.width // 2
            self.draw_panel_any(self.panels[0], 0, 1, half, height, self.active == 0)
            self.draw_panel_any(self.panels[1], half, 1, screen.width - half, height, self.active == 1)
        else:
            self.draw_panel_any(self.panel, 0, 1, screen.width, height, True)
        where = (f"Pobieranie do: {self.panel.path}" if self.panel.path and not self.panel.is_virtual
                 else f"{self.panel.display_title}" if self.panel.is_virtual
                 else "Wybierz dysk")
        text = fit(" " + (self.status or where), screen.width)
        screen.put(0, screen.height - 2, text, p["ALERT"] if self.status else p["STATUS"])
        self.draw_command(is_main)
        active = self.queue.active()
        bg_cnt = self.bg_jobs.active_count()
        badges = []
        if len(self.basket):
            badges.append(f" Koszyk:{len(self.basket)} ")
        if bg_cnt:
            badges.append(f" ⚙{bg_cnt} ")
        if active:
            done, total, speed = self.queue.totals()
            badges.append(f" ↓{len(active)}  {format_percent(done, total)}  {format_speed(speed)} ")
        if badges:
            info = "".join(badges)
            screen.put(max(0, screen.width - len(info)), screen.height - 2, info, p["KEY"])

    def draw_keys(self, keys, modifier_bar: bool = False):
        screen = self.screen
        p = self.theme.palette
        num_style = p["MOD_KEY"] if modifier_bar else p["KEYNUM"]
        lbl_style = p["MOD_LABEL"] if modifier_bar else p["KEY"]
        screen.put(0, 0, " " * screen.width, num_style)
        if not keys:
            return
        norm = [(item[0], item[1], item[2] if len(item) > 2 else KEY_NAMES.get(item[0], item[0].upper()))
                for item in keys]
        needed = [len(key) + len(label) + 1 for key, label, _ in norm]
        spare = (screen.width - sum(needed)) // len(norm)
        if spare < 0:  # wąskie okno: równe, przycięte pola
            needed, spare = [0] * len(norm), max(1, screen.width // len(norm))
        x = 0
        for (key, label, dispatch), width in zip(norm, needed):
            slot = max(len(key) + 1, width + spare)
            screen.put(x + 1, 0, key, num_style)
            screen.put(x + 1 + len(key), 0, fit(label, max(0, slot - len(key) - 1)), lbl_style)
            self.zones.append((x + 1, 0, max(1, slot - 1), dispatch))
            x += slot

    def draw_panel_any(self, panel: Panel, x: int, y_top: int, w: int, h: int, active: bool):
        if panel.view_mode == "quick_view":
            self.draw_quick_view(panel, x, y_top, w, h)
        elif panel.view_mode == "info":
            self.draw_info_panel(panel, x, y_top, w, h)
        elif panel.view_mode == "tree":
            self.draw_tree_panel(panel, x, y_top, w, h, active)
        else:
            self.draw_panel(panel, x, w, h, active, y_top=y_top)

    def draw_quick_view(self, panel: Panel, x: int, y: int, w: int, h: int):
        """MC Quick View (Ctrl+X Q): podgląd na żywo pliku spod kursora w drugim panelu."""
        p = self.theme.palette
        src_panel = self.panels[1 - self.panels.index(panel)]
        entry = src_panel.current
        title = f"Podgląd: {entry.name}" if entry else "Podgląd (Quick View)"
        self.screen.box(x, y, w, h, p["PANEL"], title, p["HEADER"])
        inner_w, inner_h = max(1, w - 2), max(1, h - 2)
        lines: list[str] = []
        if not entry or entry.name == "..":
            lines = ["(Ustaw kursor na pliku w drugim panelu)"]
        elif entry.is_dir:
            lines = [f"Katalog: {entry.name}", "", "Naciśnij Spację lub Ctrl+Spacja", "aby policzyć jego rozmiar."]
        else:
            target = src_panel.entry_path(entry)
            try:
                if src_panel.vfs_provider is not None and hasattr(src_panel.vfs_provider, "read_bytes"):
                    inner = f"{src_panel.vfs_inner}/{entry.name}".strip("/")
                    data = src_panel.vfs_provider.read_bytes(inner, limit=64 * KB)
                    lines = data.decode("utf-8", "replace").splitlines()[:inner_h]
                elif target and target.is_file():
                    smart = mc_tools.smart_render_file(target)
                    if smart:
                        lines = smart.splitlines()[:inner_h]
                    else:
                        data = target.read_bytes()[:32 * KB]
                        if b"\x00" in data[:1024]:
                            for off in range(0, min(len(data), inner_h * 16), 16):
                                chunk = data[off:off + 16]
                                hexp = " ".join(f"{b:02X}" for b in chunk)
                                asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
                                lines.append(f"{off:06X} {hexp:<47} {asc}")
                        else:
                            try:
                                txt = data.decode("utf-8")
                            except UnicodeDecodeError:
                                txt = data.decode("cp1250", "replace")
                            lines = txt.replace("\t", "    ").splitlines()[:inner_h]
                elif target and src_panel.in_archive:
                    arch, info = zip_member(target)
                    with zipfile.ZipFile(arch) as zf:
                        data = zf.read(info)[:32 * KB]
                    lines = data.decode("utf-8", "replace").splitlines()[:inner_h]
            except Exception as exc:
                lines = [f"Nie można odczytać podglądu: {exc}"]
        for i in range(inner_h):
            txt = lines[i] if i < len(lines) else ""
            self.screen.put(x + 1, y + 1 + i, fit(txt, inner_w), p["PANEL"])

    def draw_info_panel(self, panel: Panel, x: int, y: int, w: int, h: int):
        """MC Info Panel (Ctrl+X I): szczegółowe metadane pliku i woluminu."""
        p = self.theme.palette
        src_panel = self.panels[1 - self.panels.index(panel)]
        entry = src_panel.current
        self.screen.box(x, y, w, h, p["PANEL"], "Informacje (Info)", p["HEADER"])
        inner_w, inner_h = max(1, w - 4), max(1, h - 2)
        lines: list[str] = []
        if src_panel.path:
            lines.append(f"Katalog: {src_panel.path}")
            try:
                usage = shutil.disk_usage(src_panel.path)
                pct = usage.free * 100 // usage.total if usage.total else 0
                lines.append(f"Wolne:   {human_size(usage.free)} / {human_size(usage.total)} ({pct}%)")
            except OSError:
                pass
            if src_panel.git_branch:
                lines.append(f"Git:     gałąź {src_panel.git_branch} (zmian: {len(src_panel.git_map)})")
        lines.append("─" * min(inner_w, 46))
        if entry and entry.name != "..":
            lines.append(f"Nazwa:   {entry.name}")
            target = src_panel.entry_path(entry)
            if target and os.path.lexists(target):
                try:
                    st = target.lstat()
                    lines.append(f"Typ:     {'Łącze' if entry.is_link else 'Katalog' if entry.is_dir else 'Plik'}")
                    if entry.link_target:
                        lines.append(f"Cel:     {entry.link_target}" + (" [ZERWANE]" if entry.broken_link else ""))
                    lines.append(f"Rozmiar: {human_size(st.st_size)} ({st.st_size:,} B)")
                    fmt = lambda ts: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
                    lines.append(f"Mod.:    {fmt(st.st_mtime)}")
                    lines.append(f"Utw.:    {fmt(st.st_ctime)}")
                    lines.append(f"Dostęp:  {fmt(st.st_atime)}")
                    attrs = mc_tools.get_win_attrs(target)
                    attr_str = "".join(k if v else "-" for k, v in attrs.items())
                    lines.append(f"Atryb.:  {attr_str} (R=Odczyt H=Ukryty S=Sys A=Arch)")
                    streams = mc_tools.list_ads(target)
                    if streams:
                        lines.append(f"NTFS ADS ({len(streams)}):")
                        for sname, ssz in streams[:4]:
                            lines.append(f"  {sname} ({human_size(ssz)})")
                    ftags = self.tags.get_tags(target)
                    fnote = self.tags.get_note(target)
                    if ftags:
                        lines.append("Tagi:    " + " ".join("#" + t for t in ftags))
                    if fnote:
                        lines.append(f"Notatka: {fnote}")
                except OSError as exc:
                    lines.append(f"Błąd odczytu: {exc}")
            elif entry.vfs_extra:
                lines.append(f"Źródło:  {entry.vfs_extra}")
        for i in range(inner_h):
            txt = lines[i] if i < len(lines) else ""
            self.screen.put(x + 2, y + 1 + i, fit(txt, inner_w), p["HEADER"] if i == 0 else p["PANEL"])

    def draw_tree_panel(self, panel: Panel, x: int, y: int, w: int, h: int, active: bool):
        """Widok drzewa katalogów w panelu (MC Tree View)."""
        p = self.theme.palette
        self.screen.box(x, y, w, h, p["PANEL"], f"Drzewo: {panel.display_title}",
                        p["CURSOR"] if active else p["PANEL"])
        inner_w, inner_h = max(1, w - 2), max(1, h - 2)
        panel.area = (x, y + 1, w, inner_h)
        rows: list[tuple[str, bool]] = []
        if panel.path:
            ancestors = list(reversed(panel.path.parents)) + [panel.path]
            for depth, anc in enumerate(ancestors):
                indent = "  " * min(depth, 8)
                rows.append((f"{indent}{'▼ ' if anc == panel.path else '├─'}{anc.name or str(anc)}", False))
            base_indent = "  " * min(len(ancestors), 8)
            for idx, entry in enumerate(panel.entries):
                if entry.name == "..":
                    continue
                prefix = "├─ " if entry.is_dir else "·  "
                rows.append((f"{base_indent}{prefix}{entry.name}", idx == panel.cursor and active))
        for i in range(inner_h):
            if i < len(rows):
                txt, is_cur = rows[i]
                self.screen.put(x + 1, y + 1 + i, fit(txt, inner_w), p["CURSOR"] if is_cur else p["PANEL"])
            else:
                self.screen.put(x + 1, y + 1 + i, " " * inner_w, p["PANEL"])

    def draw_panel(self, panel: Panel, x: int, w: int, h: int, active: bool, y_top: int = 1):
        screen, y = self.screen, y_top
        p = self.theme.palette
        screen.box(x, y, w, h, p["PANEL"], panel.display_title, p["CURSOR"] if active else p["PANEL"])
        inner = w - 2
        side = self.panels.index(panel)
        tabs = self.tabs[side]
        if len(tabs) > 1:
            y, h = y + 1, h - 1
            screen.put(x + 1, y, " " * inner, p["STATUS"])
            width = min(20, max(6, inner // len(tabs)))
            for index, item in enumerate(tabs):
                look = p["CURSOR"] if index == self.tab[side] else p["STATUS"]
                left = x + 1 + index * width
                screen.put(left, y, fit(f" {index + 1}:{self.tab_label(item)}", width - 1), look)
                self.zones.append((left, y, width - 1, f"TAB{side}:{index}"))

        # Tryb Brief (wielokolumnowy, jak w NC/MC)
        if panel.view_mode == "brief" and inner >= 36:
            cols_n = 3 if inner >= 72 else 2
            col_w = (inner - (cols_n - 1)) // cols_n
            visible = max(1, h - 4)
            per_page = visible * cols_n
            self.page = max(1, per_page - 1)
            panel.area = (x, y + 1, w, visible)
            panel.top = max(0, min(panel.top, max(0, len(panel.entries) - per_page)))
            if panel.cursor < panel.top:
                panel.top = panel.cursor
            elif panel.cursor >= panel.top + per_page:
                panel.top = panel.cursor - per_page + 1
            for r in range(visible):
                for c in range(cols_n):
                    idx = panel.top + c * visible + r
                    cx = x + 1 + c * (col_w + 1)
                    if c > 0:
                        screen.put(cx - 1, y + 1 + r, "│", p["PANEL"])
                    if idx < len(panel.entries):
                        entry = panel.entries[idx]
                        marked = entry.name in panel.marked
                        is_cur = active and idx == panel.cursor
                        look = self.theme.file_color(
                            entry.name, entry.is_dir, marked, is_cur,
                            entry.is_link, entry.broken_link, PART_SUFFIX, self.settings.color_by_type,
                        )
                        label = ("/" if entry.is_dir and entry.name != ".." else "@" if entry.is_link else "") + entry.name
                        screen.put(cx, y + 1 + r, fit(label, col_w), look)
                    else:
                        screen.put(cx, y + 1 + r, " " * col_w, p["PANEL"])
        else:
            columns = [("Rozmiar", 13), ("Data", 14)] if inner >= 52 else \
                      [("Rozmiar", 13)] if inner >= 34 else []
            name_width = inner - sum(width + 1 for _, width in columns)
            bars = []
            position = x + 1 + name_width
            for _, width in columns:
                bars.append(position)
                position += width + 1

            def line(row: int, texts: list[list[str]], look: str, bar_look: str):
                screen.put(x + 1, row, texts[0], look)
                for bar, text in zip(bars, texts[1:]):
                    screen.put(bar, row, "│", bar_look)
                    screen.put(bar + 1, row, text, look)

            arrow = " ↑" if panel.sort_reverse else " ↓"
            sort = panel.sort_by

            def heading(text: str, key: str) -> str:
                return text + arrow if sort == key else text
            titles = [heading("Nazwa", "name") if sort != "ext" else "Typ" + arrow,
                      heading("Rozmiar", "size"), heading("Data", "date")]
            line(y + 1, [fit(titles[0], name_width, "^")] +
                 [fit(title, width, "^") for title, (_, width) in zip(titles[1:], columns)],
                 p["HEADER"], p["PANEL"])

            visible = max(1, h - 5)
            self.page = max(1, visible - 1)
            panel.area = (x, y + 2, w, visible)
            panel.top = max(0, min(panel.top, len(panel.entries) - visible))
            panel.top = min(max(panel.top, panel.cursor - visible + 1), panel.cursor)
            tag_map = self.tags.dir_tag_map(panel.path) if (panel.path and not panel.is_virtual) else {}
            for offset in range(visible):
                index = panel.top + offset
                entry = panel.entries[index] if index < len(panel.entries) else None
                look = bar_look = p["PANEL"]
                texts = [fit("", name_width)] + [fit("", width) for _, width in columns]
                if entry:
                    marked = entry.name in panel.marked
                    is_cur = active and index == panel.cursor
                    look = self.theme.file_color(
                        entry.name, entry.is_dir, marked, is_cur,
                        entry.is_link, entry.broken_link, PART_SUFFIX, self.settings.color_by_type,
                    )
                    if is_cur:
                        bar_look = look
                    size, date = self.describe(entry, panel)
                    disp_name = entry.name
                    if entry.is_link and entry.link_target:
                        disp_name = f"@{entry.name} → {entry.link_target}"
                    elif entry.git_badge and self.settings.git_status:
                        disp_name = f"[{entry.git_badge}] {entry.name}"
                    etags = tag_map.get(entry.name.casefold())
                    if etags:
                        disp_name += " " + " ".join("#" + t for t in etags[:2])
                    texts = [fit(disp_name, name_width), fit(size, 13, ">"), fit(date, 14)]
                line(y + 2 + offset, texts, look, bar_look)

        screen.put(x, y + h - 3, "╟" + "─" * inner + "╢", p["PANEL"])
        entry = panel.current
        if panel.marked:
            total = sum(panel.sizes.get(e.name, 0) if e.is_dir else e.size
                        for e in panel.entries if e.name in panel.marked)
            text = f"Zaznaczono: {len(panel.marked)}, razem {human_size(total)}"
            screen.put(x + 1, y + h - 2, fit(text, inner), p["MARKED"])
        elif entry:
            size, date = self.describe(entry, panel)
            extra = entry.vfs_extra or (f"→ {entry.link_target}" if entry.link_target else "")
            info = "  ".join(filter(None, [size, date]))
            info_width = min(len(info), inner)
            left_text = f"{entry.name}  {extra}".strip() if extra else entry.name
            screen.put(x + 1, y + h - 2, fit(left_text, inner - info_width - 1), p["PANEL"])
            screen.put(x + 1 + inner - info_width, y + h - 2, fit(info, info_width), p["PANEL"])
        if panel.free is not None:
            label = f" wolne: {human_size(panel.free)} "
            if len(label) < inner:
                screen.put(x + w - 2 - len(label), y + h - 1, label, p["PANEL"])

    @staticmethod
    def describe(entry: Entry, panel: Panel) -> tuple[str, str]:
        if panel.path is None:
            return "►DYSK◄", ""
        if entry.name == "..":
            return "►W GÓRĘ◄", ""
        counted = panel.sizes.get(entry.name) if entry.is_dir else entry.size
        size = "►KATALOG◄" if counted is None else human_size(counted)
        try:
            date = time.strftime("%d.%m.%y %H:%M", time.localtime(entry.mtime)) if entry.mtime else ""
        except (OSError, ValueError, OverflowError):
            date = ""
        return size, date

    def draw_buttons(self, x: int, y: int, w: int, buttons: list[str], selected: int):
        p = self.theme.palette
        labels = [f"[ {button} ]" for button in buttons]
        position = x + (w - sum(map(len, labels)) - 2 * (len(labels) - 1)) // 2
        for index, label in enumerate(labels):
            self.screen.put(position, y, label, p["BUTTON_ON"] if index == selected else p["BUTTON"])
            self.zones.append((position, y, len(label), f"BUTTON{index}"))
            position += len(label) + 2

    def open_box(self, w: int, h: int, title: str, look: str) -> tuple[int, int, int]:
        w = min(w, self.screen.width - 2)
        x, y = (self.screen.width - w) // 2, max(1, (self.screen.height - h) // 2)
        self.screen.shadow(x, y, w, h)
        self.screen.box(x, y, w, h, look, title)
        return x, y, w

    # --- okna dialogowe ------------------------------------------------------

    def dialog(self, title: str, lines: list[str], buttons: list[str], error=False) -> int | None:
        """Zwraca numer wybranego przycisku albo None po wciśnięciu ESC."""
        selected = 0
        p = self.theme.palette
        look = p["ERROR"] if error else p["DIALOG"]
        keys = [("←→", "Wybór"), ("Enter", "Zatwierdź"), ("Esc", "Anuluj")]
        while True:
            self.draw(keys)
            width = max(len(title) + 8, sum(len(b) + 6 for b in buttons) + 4,
                        *(len(cells(line)) + 6 for line in lines))
            x, y, w = self.open_box(width, len(lines) + 5, title, look)
            for index, line in enumerate(lines):
                self.screen.put(x + 3, y + 1 + index, fit(line, w - 6), look)
            self.draw_buttons(x, y + len(lines) + 2, w, buttons, selected)
            self.screen.flush()
            key = self.read_key(0.5)
            if key == "MOD_CHANGE":
                continue
            if key and key.startswith("BUTTON"):
                return int(key[6:])
            if key == "ENTER":
                return selected
            if key in ("ESC", "CTRL_C"):
                return None
            selected = self.move_button(key, selected, len(buttons))

    @staticmethod
    def move_button(key: str | None, selected: int, count: int) -> int:
        if key in ("RIGHT", "TAB", "DOWN"):
            return (selected + 1) % count
        if key in ("LEFT", "UP"):
            return (selected - 1) % count
        return selected

    def read_form_key(self, timeout: float) -> str | None:
        """Prawy przycisk myszy wkleja tekst, tak jak zwykle w konsoli."""
        key = self.read_key(timeout, mouse=True)
        if isinstance(key, Mouse):
            return "PASTE" if key.action == "right" else None
        return key

    def form(self, title: str, items: list[tuple], check=None, lines: bool = False,
             note=None, width: int = 90) -> list[str] | None:
        """Okno z polami (napis, wartość[, czy hasło]). None po ESC.

        check(wartości) zgłasza ValueError lub OSError - okno pokazuje wtedy komunikat i zostaje.
        lines=True: tekst z wielu wierszy wklejony w pierwsze pole wraca bez sprawdzania.
        note(wartości) - dodatkowy wiersz informacji.
        """
        edits = [LineEdit(item[1], *item[2:]) for item in items]
        labels = max(len(item[0]) for item in items) + 1
        current, error = 0, ""
        keys = [("↑↓", "Pole")] if len(items) > 1 else []
        keys += [("Ctrl+V", "Wklej"), ("Enter", "Zatwierdź"), ("Esc", "Anuluj")]
        p = self.theme.palette
        while True:
            self.draw(keys)
            x, y, w = self.open_box(width, len(items) + 6, title, p["DIALOG"])
            space = w - 6 - labels
            for index, (item, edit) in enumerate(zip(items, edits)):
                self.screen.put(x + 3, y + 2 + index, item[0], p["DIALOG"])
                edit.draw(self.screen, x + 3 + labels, y + 2 + index, space, index == current,
                          p["FIELD"], p["FIELD_CURSOR"])
                self.zones.append((x + 3, y + 2 + index, w - 6, f"FIELD{index}"))
            row = y + 3 + len(items)
            if error:
                self.screen.put(x + 3, row, fit(error, w - 6), p["ERROR"])
            elif note:
                self.screen.put(x + 3, row, fit(note([e.text for e in edits]), w - 6),
                                p["VALUE"])
            self.screen.flush()

            key = self.read_form_key(0.5)
            while key:  # wklejony tekst przychodzi znak po znaku - rysujemy dopiero po całości
                if key == "MOD_CHANGE":
                    key = self.read_form_key(0)
                    continue
                error = ""
                if key == "ENTER":
                    rest = self.console.drain()
                    values = [edit.text for edit in edits]
                    if lines and current == 0 and rest.strip():
                        return [values[0] + "\n" + rest, *values[1:]]
                    try:
                        if check:
                            check(values)
                        return values
                    except ValueError as exc:
                        error = str(exc)
                    except OSError as exc:
                        error = describe_error(exc)
                elif key in ("ESC", "CTRL_C"):
                    return None
                elif key in ("DOWN", "TAB"):
                    current = (current + 1) % len(items)
                elif key == "UP":
                    current = (current - 1) % len(items)
                elif key.startswith("FIELD"):
                    current = int(key[5:])
                elif key == "PASTE" and lines and current == 0 and \
                        len((text := read_clipboard()).strip().splitlines()) > 1:
                    return [text, *(edit.text for edit in edits[1:])]
                else:
                    edits[current].handle(key)
                key = self.read_form_key(0)

    def pick(self, title: str, rows, keys: list, index: int = 0, extra: tuple = (), width: int = 100,
             empty: str = "Lista jest pusta.", keep_end: bool = False) -> tuple[str, int]:
        """Okno z listą; rows() zwraca aktualne wiersze. Wynik: ENTER, ESC lub klawisz z extra."""
        top = 0
        p = self.theme.palette
        while True:
            texts = rows()
            index = max(0, min(index, len(texts) - 1))
            self.draw(keys)
            visible = max(1, min(max(len(texts), 3), self.screen.height - 8))
            x, y, w = self.open_box(width, visible + 4, title, p["DIALOG"])
            top = max(0, min(top, len(texts) - visible))
            top = min(max(top, index - visible + 1), index)
            for offset, text in enumerate(texts[top:top + visible]):
                number = top + offset
                look = p["BUTTON_ON"] if number == index else p["DIALOG"]
                self.screen.put(x + 2, y + 2 + offset, [" ", *fit(text, w - 6, keep_end=keep_end), " "], look)
                self.zones.append((x + 2, y + 2 + offset, w - 4, f"ROW{number}"))
            if not texts:
                self.screen.put(x + 3, y + 2, fit(empty, w - 6), p["VALUE"])
            self.screen.flush()

            key = self.read_key(0.5, mouse=True)
            if isinstance(key, Mouse):
                key = {"wheel_up": "UP", "wheel_down": "DOWN"}.get(key.action)
            if key is None or key == "MOD_CHANGE":
                continue
            moves = {"UP": -1, "DOWN": 1, "PGUP": -visible, "PGDN": visible,
                     "HOME": -len(texts), "END": len(texts)}
            if key in moves:
                index += moves[key]
            elif key.startswith("ROW"):
                if int(key[3:]) == index:
                    return "ENTER", index
                index = int(key[3:])
            elif key in ("ESC", "CTRL_C"):
                return "ESC", index
            elif key == "ENTER" and texts:
                return "ENTER", index
            elif key.upper() in extra:
                return key.upper(), index

    def progress_tick(self, title: str):
        """Funkcja rysująca postęp operacji; przerywa ją klawiszem DEL lub ESC."""
        last_draw = 0.0

        def tick(operation):
            nonlocal last_draw
            if time.monotonic() - last_draw < 0.1:
                return
            self.draw_operation(operation, title)
            self.screen.flush()
            last_draw = time.monotonic()
            while key := self.read_key(0):
                if key in ("DEL", "ESC", "CTRL_C"):
                    raise Cancelled
        return tick

    def work(self, title: str, current: str, function):
        """Wykonuje function(tick), gdzie tick(zrobione, razem) pokazuje postęp. None = przerwano."""
        shown = types.SimpleNamespace(sources=[current], current=current, items_done=0,
                                      bytes_done=0, bytes_total=0)
        draw = self.progress_tick(title)

        def tick(done: int = 0, total: int = 0):
            shown.bytes_done, shown.bytes_total = done, total
            draw(shown)
        self.busy = True
        try:
            return function(tick)
        except Cancelled:
            self.status = "Przerwano."
            return None
        finally:
            self.busy = False

    # --- wiersz poleceń ------------------------------------------------------

    def current_shell(self) -> str:
        shell = self.settings.shell
        return detect_shell(self.command.text) if shell == "auto" else shell

    def command_directory(self) -> Path | None:
        """Katalog, w którym wykona się komenda; dla archiwum ten, w którym ono leży."""
        panel = self.panel
        return split_archive(panel.path)[0].parent if panel.in_archive else panel.path

    def draw_command(self, active: bool):
        screen, y, text = self.screen, self.screen.height - 1, self.command.text
        p = self.theme.palette
        label = "" if self.settings.shell == "auto" and not text else self.current_shell().upper() + " "
        where = str(self.command_directory() or "")
        limit = max(8, screen.width // 3)
        if len(cells(where)) > limit:
            where = "".join(fit(where, limit, keep_end=True))
        prompt = f"{label}{where}> "
        width = len(cells(prompt))
        screen.put(0, y, " " * screen.width, p["COMMAND"])
        screen.put(0, y, prompt, p["PROMPT"])
        self.zones.append((0, y, width, "CHANGE_SHELL"))
        self.command.draw(screen, width, y, screen.width - width, active, p["COMMAND"], p["COMMAND_CURSOR"])
        if not text:
            screen.put(width + 2, y, "wpisz komendę PowerShell lub cmd (Alt+Enter = nazwa pliku)", p["HINT"])

    def command_key(self, key: str) -> bool:
        """Obsługuje klawisze wiersza poleceń; False = klawisz jest dla panelu."""
        line = self.command
        controls = {
            "ALT_P": lambda: self.recall(1),
            "ALT_N": lambda: self.recall(-1),
            "CTRL_E": lambda: self.recall(1),
            "CTRL_O": self.open_subshell_or_output,
            "ALT_ENTER": self.insert_name,
            "CTRL_F": self.insert_name,
            "CHANGE_SHELL": self.change_shell,
        }
        if key in controls:
            controls[key]()
        elif key == "PASTE":
            self.insert_lines(read_clipboard())
        elif len(key) == 1 and (line.text or key not in " /+-*"):
            line.insert(key)
        elif not line.text:
            return False
        elif key == "ENTER":
            # Dalszy ciąg wklejonego tekstu: niech użytkownik najpierw zobaczy, co się wykona.
            rest = self.console.drain()
            if rest.strip():
                line.position = len(line.text)
                self.insert_lines("\n" + rest)
            else:
                self.run_command(line.text.strip())
        elif key in ("ESC", "CTRL_C"):
            self.command, self.recalled = LineEdit(), 0
        elif key == "TAB":
            self.complete_command()
        elif key in ("BACKSPACE", "DEL", "LEFT", "RIGHT", "HOME", "END"):
            line.handle(key)
        else:
            return False
        return True

    def insert_lines(self, text: str):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        before = self.command.text if text.startswith("\n") else ""
        shell = self.settings.shell if self.settings.shell != "auto" else detect_shell(before + text)
        glue = "; " if shell == "ps" else " & "
        joined = glue.join(lines)
        self.command.insert((glue if before and joined else "") + "".join(c for c in joined if c >= " "))
        if len(lines) + bool(before) > 1:
            self.status = "Wklejono kilka wierszy - sprawdź komendę i naciśnij Enter."

    def recall(self, step: int):
        history = self.settings.commands
        self.recalled = max(0, min(self.recalled + step, len(history)))
        self.command = LineEdit(history[-self.recalled] if self.recalled else "")

    def choose_command(self):
        items = self.settings.commands[::-1]
        key, index = self.pick("Ostatnie komendy", lambda: items,
                               [("Enter", "Wstaw"), ("Esc", "Zamknij")])
        if key == "ENTER":
            self.command = LineEdit(items[index])

    def change_shell(self):
        names = list(SHELLS)
        self.settings.shell = names[(names.index(self.settings.shell) + 1) % len(names)]
        self.settings.save()
        self.status = f"Komendy wykonuje: {SHELLS[self.settings.shell]}."

    def insert_name(self):
        entry = self.panel.current
        if entry and entry.name != "..":
            name = f'"{entry.name}"' if re.search(r"[\s&()';,]", entry.name) else entry.name
            self.command.insert(name + " ")

    def complete_command(self):
        line, base = self.command, self.command_directory()
        if base is None:
            return
        before, after = line.text[:line.position], line.text[line.position:]
        completed, names = complete_name(before, base)
        if completed == before:
            self.status = "Pasuje: " + ", ".join(names) if names else "Brak pasujących plików."
        line.text, line.position = completed + after, len(completed)

    def run_command(self, text: str):
        shell, directory = self.current_shell(), self.command_directory()
        target = change_directory_target(text, directory)
        if target is not None:
            if not target.is_dir():
                self.status = f"Nie ma takiego katalogu: {target}"
                return
            self.panel.load(target)
            self.remember_command(text)
            return
        if directory is None:
            self.status = "Najpierw wejdź do katalogu, w którym komenda ma się wykonać."
            return
        self.remember_command(text)
        self.outside = self.busy = True
        self.console.suspend()
        previous = signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C ma przerwać tylko komendę
        try:
            self.console.write(f"\n{shell.upper()} {directory}> {text}\n")
            try:
                process = subprocess.Popen(shell_command(shell, text), cwd=directory)
                while process.poll() is None:
                    self.tick()     # kolejka pobierania działa dalej
                    time.sleep(0.03)
                if process.returncode:
                    self.console.write(f"\n[kod zakończenia: {process.returncode}]")
            except OSError as exc:
                self.console.write(f"\nNie udało się uruchomić komendy: {describe_error(exc)}")
            self.wait_outside()
        finally:
            signal.signal(signal.SIGINT, previous)
            self.outside = self.busy = False
            self.console.resume()
            self.screen.shown = [None] * self.screen.height
            self.refresh()

    def wait_outside(self):
        self.console.raw_mode()    # najpierw tryb: klasyczna konsola wypisałaby kody kolorów
        self.console.write("\x1b[0m\n[Naciśnij dowolny klawisz, aby wrócić do paneli]")
        self.console.flush_input()
        while not isinstance(self.console.read_key(0.1), str):
            self.tick()
        self.console.write("\r\x1b[2K")

    def show_output(self):
        """Zwykły ekran konsoli z wynikami poprzednich komend."""
        self.outside = self.busy = True
        self.console.suspend()
        try:
            self.wait_outside()
        finally:
            self.outside = self.busy = False
            self.console.resume()
            self.screen.shown = [None] * self.screen.height

    def remember_command(self, text: str):
        self.command, self.recalled = LineEdit(), 0
        commands = self.settings.commands
        if text in commands:
            commands.remove(text)
        # Tak jak w PowerShellu: komendy wyglądające na zawierające hasło nie są zapisywane.
        if not re.search(r"passw|hasł|secret|token|api_?key|credential", text, re.IGNORECASE):
            commands.append(text)
            del commands[:-100]
            self.settings.save()

    # --- operacje na plikach -------------------------------------------------

    def file_operation(self, kind: str, title: str, button: str, summary: str, force_permanent: bool = False):
        panel, other = self.panel, self.other
        entries = panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return

        # 1. Operacje w Koszu (recycle://)
        if isinstance(panel.vfs_provider, mc_vfs.RecycleBinVFS):
            if kind == COPY:
                self.restore_from_recycle(panel, entries, target_dir=other.path if not other.is_virtual else None)
            elif kind == DELETE:
                if self.dialog("Opróżnij wybrane z Kosza",
                               [f"Trwale usunąć {len(entries)} pozycji z Kosza?"],
                               ["Anuluj", "Usuń trwale"], error=True) == 1:
                    for e in entries:
                        try:
                            panel.vfs_provider.purge(e.name)
                        except OSError:
                            pass
                    self.refresh()
                    self.status = f"Trwale usunięto z Kosza: {len(entries)}"
            return

        # 1b. Operacje w Rejestrze Windows (reg://)
        if isinstance(panel.vfs_provider, mc_vfs_extra.RegistryVFS):
            prov = panel.vfs_provider
            if kind == COPY:
                if not self.real_directory(other):
                    return
                cur_inner = panel.vfs_inner
                if len(entries) == 1 and entries[0].is_dir:
                    cur_inner = f"{panel.vfs_inner}/{entries[0].name}".strip("/")
                vals = self.form("Eksport klucza Rejestru do pliku .reg",
                                 [("Nazwa pliku .reg:", f"{(cur_inner.rsplit('/', 1)[-1] or 'rejestr')}.reg")], width=70)
                if vals and vals[0].strip():
                    fname = vals[0].strip()
                    if not fname.lower().endswith(".reg"):
                        fname += ".reg"
                    target = other.path / fname
                    cnt = prov.export_reg(cur_inner, target)
                    self.refresh()
                    other.select(target.name)
                    self.status = f"Wyeksportowano kluczy ({cnt}) do {target.name}"
            elif kind == DELETE:
                if self.dialog("Usuń z Rejestru Windows",
                               [f"Usunąć {len(entries)} pozycji z {panel.display_title}?"],
                               ["Anuluj", "Usuń"], error=True) == 1:
                    for e in entries:
                        try:
                            prov.delete_item(panel.vfs_inner, e.name, e.is_dir)
                        except OSError as exc:
                            self.status = f"Błąd Rejestru: {exc}"
                    self.refresh()
            return

        # 2. Operacje w rozszerzonych archiwach/SQLite/zdalnym VFS
        if panel.vfs_provider is not None:
            prov = panel.vfs_provider
            if isinstance(prov, mc_vfs.RemoteVFS):
                if kind == COPY:
                    if not self.real_directory(other):
                        return
                    if self.dialog("Pobierz ze zdalnego VFS",
                                   [f"{len(entries)} poz. → {shorten(str(other.path))}"],
                                   ["Pobierz", "Anuluj"]) != 0:
                        return
                    errs = []
                    for e in entries:
                        if e.is_dir:
                            errs.append(f"{e.name}: pobieranie katalogów zdalnych przez wejście do środka")
                            continue
                        rpath = "/" + f"{panel.vfs_inner}/{e.name}".strip("/")
                        try:
                            prov.download_file(rpath, other.path / e.name)
                        except OSError as exc:
                            errs.append(f"{e.name}: {exc}")
                    self.refresh()
                    self.status = f"Pobrano: {len(entries) - len(errs)} z {len(entries)}"
                    if errs:
                        self.dialog("Błędy VFS", errs[:8], ["OK"], error=True)
                elif kind == DELETE:
                    if self.dialog("Usuń ze zdalnego VFS", [f"Usunąć {len(entries)} pozycji zdalnie?"],
                                   ["Anuluj", "Usuń"], error=True) == 1:
                        for e in entries:
                            rpath = "/" + f"{panel.vfs_inner}/{e.name}".strip("/")
                            try:
                                prov.delete(rpath, is_dir=e.is_dir)
                            except OSError as exc:
                                self.status = str(exc)
                        self.refresh()
                return
            # Archiwa TAR/GZ/7z/SQLite: F5 rozpakowuje do drugiego panelu
            if kind != COPY:
                self.status = "To archiwum jest tylko do odczytu - F5 rozpakowuje do drugiego panelu."
                return
            if not self.real_directory(other):
                return
            if self.dialog("Rozpakowywanie", [f"{len(entries)} poz. → {shorten(str(other.path))}"],
                           ["Rozpakuj", "Anuluj"]) != 0:
                return
            errs = self.work("Rozpakowywanie", entries[0].name,
                             lambda tick: prov.extract([e.name for e in entries], panel.vfs_inner, other.path, tick))
            self.refresh()
            if errs is not None:
                self.status = f"Rozpakowano: {len(entries)}"
                if errs:
                    self.dialog("Błędy rozpakowywania", errs[:8], ["OK"], error=True)
            return

        # 3. Usuwanie z wnętrza ZIP (F8) oraz dodawanie do ZIP (F5 gdy drugi panel to ZIP!)
        extract = panel.in_archive
        if extract:
            if kind == DELETE:
                archive, inner = split_archive(panel.path)
                if self.dialog("Usuń z archiwum ZIP", [f"Usunąć {len(entries)} poz. z {archive.name}?"],
                               ["Anuluj", "Usuń"], error=True) == 1:
                    removed = mc_vfs.zip_delete_members(archive, [e.name for e in entries], inner)
                    _zip_tree.cache_clear()
                    self.refresh()
                    self.status = f"Usunięto wpisów z ZIP: {removed}"
                return
            if kind != COPY:
                self.real_directory(panel)
                return
            title, button, summary = "Rozpakowywanie", "Rozpakuj", "Rozpakowano"

        # 4. Wysyłanie z lokalnego panelu na zdalny VFS albo dodawanie do otwartego ZIP w drugim panelu
        if kind == COPY and not extract:
            if isinstance(other.vfs_provider, mc_vfs.RemoteVFS):
                if self.dialog("Wyślij na zdalny VFS",
                               [f"{len(entries)} poz. → {other.display_title}"], ["Wyślij", "Anuluj"]) != 0:
                    return
                errs = []
                for e in entries:
                    src = panel.entry_path(e)
                    if not src or src.is_dir():
                        errs.append(f"{e.name}: wysyłanie katalogów nieobsługiwane bezpośrednio")
                        continue
                    rpath = "/" + f"{other.vfs_inner}/{src.name}".strip("/")
                    try:
                        other.vfs_provider.upload_file(src, rpath)
                    except OSError as exc:
                        errs.append(f"{e.name}: {exc}")
                self.refresh()
                self.status = f"Wysłano: {len(entries) - len(errs)} z {len(entries)}"
                if errs:
                    self.dialog("Błędy wysyłania", errs[:8], ["OK"], error=True)
                return
            if other.in_archive:
                archive, inner = split_archive(other.path)
                if self.dialog("Dodaj do archiwum ZIP", [f"Dodać {len(entries)} poz. do {archive.name}?"],
                               ["Dodaj", "Anuluj"]) == 0:
                    srcs = [panel.entry_path(e) for e in entries if panel.entry_path(e)]
                    errs = self.work("Dodawanie do ZIP", archive.name,
                                     lambda tick: mc_vfs.zip_add_files(archive, srcs, inner, tick))
                    _zip_tree.cache_clear()
                    self.refresh()
                    if errs is not None:
                        self.status = f"Dodano do {archive.name}: {len(srcs) - len(errs)}"
                return

        if kind != DELETE:
            if other.path is None or other.is_virtual:
                self.status = "W drugim panelu otwórz katalog docelowy (do ZIP pakuje Alt+F5)."
                return
            if not extract and panel.panelized is None and os.path.samefile(panel.path, other.path):
                self.status = "Oba panele pokazują ten sam katalog - w drugim otwórz docelowy."
                return
        if kind != COPY and self.used_by_download(entries):
            return

        lines = [shorten(e.name) for e in entries[:6]]
        if len(entries) > 6:
            lines.append(f"... oraz {len(entries) - 6} kolejnych")
        base_for_bin = panel.entry_path(entries[0]).parent if panel.panelized else panel.path
        permanent = kind == DELETE and (force_permanent or not has_recycle_bin(base_for_bin))
        buttons = [button, "Anuluj"]
        if permanent:  # bezpieczniejszy przycisk jako domyślny
            buttons = ["Anuluj", "Usuń trwale"]
            reason_line = "UWAGA: wybrano trwałe usuwanie (Shift+F8)." if force_permanent else "UWAGA: ten dysk nie ma Kosza."
            lines += ["", reason_line, "Pliki zostaną usunięte TRWALE."]
        elif kind == DELETE:
            lines += ["", "Pliki trafią do Kosza."]
        else:
            lines += ["", "do katalogu:", shorten(str(other.path))]
        choice = self.dialog(title, lines, buttons, error=permanent)
        if choice is None or buttons[choice] == "Anuluj":
            return
        # Okno mogło być otwarte długo: w tym czasie pobieranie z kolejki mogło ruszyć.
        if kind != COPY and self.used_by_download(entries):
            return

        sources = [panel.entry_path(e) for e in entries if panel.entry_path(e)]
        tick = self.progress_tick(title)
        if extract:
            operation = ExtractOperation(sources, other.path, tick, self.ask_overwrite)
        else:
            names = {source.name.casefold() for source in sources}
            for source in list(sources):
                if (meta := companion(source)) and meta.name.casefold() not in names:
                    sources.append(meta)
            operation = FileOperation(kind, sources, None if kind == DELETE else other.path,
                                      tick, self.ask_overwrite, permanent)
        self.run_operation(operation, entries, summary)

    def used_by_download(self, entries: list[Entry]) -> bool:
        used = next((e for e in entries if self.queue.uses(self.panel.path / e.name)), None)
        if used:
            self.status = f"Trwa pobieranie: {used.name}. Najpierw je przerwij (F4)."
        return used is not None

    def run_operation(self, operation: FileOperation, entries: list[Entry], summary: str):
        self.busy = True
        try:
            operation.run()
        finally:
            self.busy = False
        self.panel.marked -= operation.completed
        if operation.journal:
            self.add_undo(UndoEntry(f"{summary}: " + shorten(", ".join(e.name for e in entries), 50),
                                    operation.journal, operation.overwritten))
        self.refresh()
        count = len(operation.completed & {e.name for e in entries})
        self.status = f"{summary}: {count} z {len(entries)}"
        if operation.cancelled:
            self.status += " (przerwano)"
        if operation.errors:
            lines = [shorten(error, 70) for error in operation.errors[:8]]
            if len(operation.errors) > 8:
                lines.append(f"... oraz {len(operation.errors) - 8} kolejnych")
            self.dialog("Nie wszystko się udało", lines + self.locker_lines(operation.failed), ["OK"],
                        error=True)

    @staticmethod
    def locker_lines(paths: list[Path]) -> list[str]:
        lockers = find_lockers(files_inside(paths))
        lines = [shorten(name, 70) for name in lockers[:6]]
        if len(lockers) > 6:
            lines.append(f"... oraz {len(lockers) - 6} kolejnych")
        return ["", "Tych plików używa:", *lines] if lockers else []

    def show_lockers(self):
        if not self.real_directory(self.panel):
            return
        entries = self.panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return
        paths = [self.panel.path / e.name for e in entries]
        files = files_inside(paths)
        lines = [shorten(", ".join(e.name for e in entries), 70)]
        lines += self.locker_lines(paths) or ["", "Żaden program nie ma otwartych tych plików."]
        if any(e.is_dir for e in entries):
            lines += ["", f"Sprawdzone pliki: {len(files)}{' (pierwsze)' if len(files) >= 1000 else ''}. "
                          "Katalog może też blokować", "program, który został w nim uruchomiony."]
        self.dialog("Kto używa pliku", lines, ["OK"])

    # --- cofanie -------------------------------------------------------------

    def add_undo(self, entry: UndoEntry):
        self.undo_log.append(entry)
        del self.undo_log[:-50]

    def undo(self):
        if not self.undo_log:
            self.status = "Nie ma czego cofnąć (kopiowania i trwałego usuwania program nie cofa)."
            return
        entry = self.undo_log[-1]
        lines = [shorten(entry.label, 70)]
        if entry.lost:
            lines += ["", f"Pliki nadpisane przy tej operacji ({entry.lost}) nie wrócą."]
        choice = self.dialog("Cofnąć operację?", lines, ["Cofnij", "Zapomnij o niej", "Anuluj"])
        if choice == 1:
            self.undo_log.pop()
        if choice != 0:
            return
        used = [step for step in entry.steps if step[0] == "move" and self.queue.uses(step[2])]
        if used or entry.names and any(self.queue.uses(entry.names[0] / new) for _, new in entry.names[1]):
            self.status = "Trwa pobieranie jednego z tych plików. Najpierw je przerwij (F4)."
            return
        if entry.names:
            directory, pairs = entry.names
            for _, new in pairs:
                if not os.path.lexists(directory / new):
                    self.status = f"Nie można cofnąć: nie ma już pliku {new}."
                    return
            taken = {new.casefold() for _, new in pairs}
            for old, _ in pairs:
                if old.casefold() not in taken and os.path.lexists(directory / old):
                    self.status = f"Nie można cofnąć: nazwa {old} jest już zajęta."
                    return
            try:
                rename_all(directory, [(new, old) for old, new in pairs])
            except OSError as exc:
                self.status = f"Nie można cofnąć: {describe_error(exc)}"
                return
            self.undo_log.pop()
            self.refresh()
            self.show_restored([directory / old for old, _ in pairs])
            self.status = "Cofnięto."
            return
        restored = [step[1] for step in entry.steps if step[0] != "mkdir"]
        operation = UndoOperation(entry, self.progress_tick("Cofanie"))
        self.busy = True
        try:
            operation.run()
        finally:
            self.busy = False
        self.undo_log.pop()
        if operation.remaining:
            entry.steps = operation.remaining
            self.undo_log.append(entry)
        self.refresh()
        self.show_restored(restored)
        self.status = "Cofanie przerwano." if operation.cancelled else "Cofnięto."
        if operation.errors:
            self.status = "Nie wszystko udało się cofnąć."
            lines = [shorten(error, 70) for error in operation.errors[:8]]
            if len(operation.errors) > 8:
                lines.append(f"... oraz {len(operation.errors) - 8} kolejnych")
            self.dialog(self.status, lines, ["OK"], error=True)

    def show_restored(self, paths: list[Path]):
        """Ustawia kursor na pierwszej przywróconej pozycji widocznej w panelach."""
        for panel in self.panels:
            for path in paths:
                if path.parent == panel.path and os.path.lexists(path):
                    panel.select(path.name)
                    break

    # --- mapa dysku ----------------------------------------------------------

    def disk_map(self):
        panel = self.panel
        if panel.in_archive:
            self.real_directory(panel)
            return
        root = str(panel.path) if panel.path else panel.current.name
        sizes = self.work("Liczenie zajętości", root, lambda tick: tree_sizes(root, tick))
        if sizes is None:
            return
        folder, index = root, 0
        while True:
            items = []
            try:
                with os.scandir(folder) as found:
                    for item in found:
                        try:
                            info = item.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if not is_link(info):
                            is_dir = stat.S_ISDIR(info.st_mode)
                            items.append((sizes.get(item.path, 0) if is_dir else info.st_size,
                                          item.name, is_dir, item.path))
            except OSError as exc:
                self.status = describe_error(exc)
            items.sort(key=lambda item: (-item[0], item[1].casefold()))
            total = sum(item[0] for item in items)
            rows = []
            for size, name, is_dir, _ in items:
                part = size / total if total else 0
                bar = "█" * round(part * 20)
                rows.append(f"{''.join(fit(name + (chr(92) if is_dir else ''), 48))} {human_size(size):>11} "
                            f"{part * 100:>5.1f}%  {bar:░<20}")
            key, index = self.pick(f"{human_size(total)} - {folder}", lambda: rows,
                                   [("Enter", "Wejdź"), ("Backspace", "Wyżej"), ("P", "Pokaż"),
                                    ("F8", "Usuń"), ("T", "Top50"), ("E", "Puste"), ("X", "WgTypu"),
                                    ("Esc", "Zamknij")],
                                   index=index, extra=("BACKSPACE", "P", "F8", "DEL", "T", "E", "X"), width=106,
                                   empty="Katalog jest pusty.")
            if key == "ESC":
                return
            if key == "BACKSPACE":
                if folder != root:
                    previous, folder = folder, os.path.dirname(folder)
                    index = self.map_index(folder, previous, sizes)
            elif key == "T":
                self._disk_map_top_files(root)
            elif key == "E":
                self._disk_map_empty_dirs(root)
            elif key == "X":
                self._disk_map_by_ext(root)
            elif items and key in ("F8", "DEL"):
                sz, name, is_dir, full_p = items[index]
                if self.dialog("Usuń z mapy dysku", [f"Przenieść do Kosza: {name} ({human_size(sz)})?"],
                               ["Usuń do Kosza", "Anuluj"]) == 0:
                    try:
                        system_delete(Path(full_p), permanent=not has_recycle_bin(Path(full_p)))
                        sizes = self.work("Przeliczanie", root, lambda tick: tree_sizes(root, tick)) or sizes
                        self.refresh()
                    except Exception as exc:
                        self.status = str(exc)
            elif items and key == "P":
                panel.load(Path(folder), select=items[index][1])
                return
            elif items and items[index][2]:
                folder, index = items[index][3], 0

    @staticmethod
    def map_index(folder: str, child: str, sizes: dict[str, int]) -> int:
        """Miejsce podkatalogu na liście folderu, żeby po powrocie kursor stał tam, gdzie był."""
        try:
            with os.scandir(folder) as found:
                items = []
                for item in found:
                    info = item.stat(follow_symlinks=False)
                    if not is_link(info):
                        size = sizes.get(item.path, 0) if stat.S_ISDIR(info.st_mode) else info.st_size
                        items.append((-size, item.name.casefold(), item.path))
            return [path for _, _, path in sorted(items)].index(child)
        except (OSError, ValueError):
            return 0

    def ask_overwrite(self, source: Path | zipfile.ZipInfo, target: Path) -> str:
        def details(item: Path | zipfile.ZipInfo) -> str:
            if isinstance(item, zipfile.ZipInfo):
                year, month, day, hour, minute, _ = item.date_time
                size, date = item.file_size, f"{day:02}.{month:02}.{year % 100:02} {hour:02}:{minute:02}"
            else:
                info = item.stat()
                size, date = info.st_size, time.strftime("%d.%m.%y %H:%M", time.localtime(info.st_mtime))
            return f"{human_size(size)}, {date}"

        choice = self.dialog("Plik już istnieje", [
            shorten(target.name), "", f"Istniejący: {details(target)}", f"Nowy:       {details(source)}",
        ], ["Nadpisz", "Wszystkie", "Pomiń", "Pomiń wszystkie", "Anuluj"])
        if choice in (None, 4):
            raise Cancelled
        return ("yes", "all", "no", "none")[choice]

    def draw_operation(self, operation: FileOperation, title: str):
        self.draw([("DEL", "Przerwij")])
        x, y, w = self.open_box(66, 9, title, S_DIALOG)
        inner = w - 6
        count = len(operation.sources)
        self.screen.put(x + 3, y + 2, fit(operation.current, inner), S_VALUE)
        done, total = operation.bytes_done, operation.bytes_total
        text = f"Pozycja {min(operation.items_done + 1, count)} z {count}"
        if total:
            text += f"    {format_progress(done, total)}"
        else:
            done, total = operation.items_done, count
        bar = inner - 8
        filled = min(bar, bar * done // total)
        self.screen.put(x + 3, y + 4, "█" * filled + "░" * (bar - filled), S_VALUE)
        self.screen.put(x + 3 + bar, y + 4, fit(format_percent(min(done, total), total), 8, ">"), S_DIALOG)
        self.screen.put(x + 3, y + 6, fit(text, inner), S_DIALOG)

    def make_directory(self):
        panel = self.panel
        if isinstance(panel.vfs_provider, mc_vfs_extra.RegistryVFS):
            vals = self.form("Nowy podklucz Rejestru (F7)", [("Nazwa klucza:", "")])
            if vals and vals[0].strip():
                panel.vfs_provider.create_key(panel.vfs_inner, vals[0].strip())
                self.refresh()
                panel.select(vals[0].strip())
            return
        if isinstance(panel.vfs_provider, mc_vfs.RemoteVFS):
            vals = self.form("Nowy katalog (VFS)", [("Nazwa:", "")])
            if vals and vals[0].strip():
                rpath = "/" + f"{panel.vfs_inner}/{vals[0].strip()}".strip("/")
                panel.vfs_provider.mkdir(rpath)
                self.refresh()
                panel.select(vals[0].strip())
            return
        if not self.real_directory(panel):
            return

        def create(values):
            check_filename(values[0])
            (panel.path / values[0]).mkdir()
            self.add_undo(UndoEntry(f"Nowy katalog: {values[0]}", [("mkdir", panel.path / values[0])]))
        values = self.form("Nowy katalog", [("Nazwa:", "")], create)
        if values:
            self.refresh()
            panel.select(values[0])

    def rename(self):
        panel = self.panel
        if isinstance(panel.vfs_provider, mc_vfs.RemoteVFS):
            entry = panel.current
            if not entry or entry.name == "..":
                return
            vals = self.form("Zmiana nazwy (VFS)", [("Nowa nazwa:", entry.name)])
            if vals and vals[0].strip() and vals[0].strip() != entry.name:
                old_p = "/" + f"{panel.vfs_inner}/{entry.name}".strip("/")
                new_p = "/" + f"{panel.vfs_inner}/{vals[0].strip()}".strip("/")
                panel.vfs_provider.rename(old_p, new_p)
                self.refresh()
                panel.select(vals[0].strip())
            return
        if not self.real_directory(panel):
            return
        entries = panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return
        if self.used_by_download(entries):
            return
        many, directory = len(entries) > 1, panel.path
        existing = {name for name in os.listdir(directory)}
        pairs: list[tuple[str, str]] = []

        def plan(values: list[str]) -> list[tuple[str, str]]:
            if many:
                find_t = values[1] if len(values) > 1 else ""
                repl_t = values[2] if len(values) > 2 else ""
                use_re = (values[3].strip().lower().startswith("t")) if len(values) > 3 else False
                case_m = (values[4].strip().lower() if len(values) > 4 else "keep") or "keep"
                if case_m not in ("keep", "lower", "upper", "title"):
                    raise ValueError("Wielkość liter: keep, lower, upper albo title.")
                return mc_tools.plan_advanced_rename(
                    entries, directory, values[0], existing,
                    find_text=find_t, replace_text=repl_t, use_regex=use_re, case_mode=case_m,
                )
            text = values[0]
            name = entries[0].name
            check_filename(text)
            if text.casefold() != name.casefold() and text.casefold() in {n.casefold() for n in existing}:
                raise ValueError("Taka nazwa już istnieje.")
            return [(name, text)] if text != name else []

        def note(values):
            if not many:
                return ""
            try:
                found = plan(values)
                return f"Przykład ({len(found)} zmian): {found[0][0]}  →  {found[0][1]}" if found else "Bez zmian."
            except (ValueError, re.error) as exc:
                return str(exc)

        def apply(values):
            pairs[:] = plan(values)
            if self.used_by_download(entries):
                raise ValueError(self.status)
            try:
                rename_all(directory, pairs)
            except PermissionError as exc:
                users = find_lockers(files_inside([directory / old for old, _ in pairs]))
                if users:
                    raise ValueError(f"Pliku używa: {', '.join(users)}") from exc
                raise
            if pairs:
                self.add_undo(UndoEntry(f"Zmiana nazw: {shorten(pairs[0][0], 30)} → {shorten(pairs[0][1], 30)}"
                                        + (f" i {len(pairs) - 1} kolejnych" if len(pairs) > 1 else ""),
                                        [], names=(directory, list(pairs))))
        if many:
            title = f"Multi-Rename ({len(entries)}): [N] [N1-5] [E] [C] [Y][M][D] [EXIF]"
            fields_spec = [
                ("Wzorzec:", "[N].[E]"),
                ("Szukaj:", ""),
                ("Zamień na:", ""),
                ("Regex (tak/nie):", "nie"),
                ("Litery (keep/lower/upper/title):", "keep"),
            ]
        else:
            title = "Zmiana nazwy"
            fields_spec = [("Nowa nazwa:", entries[0].name)]
        if self.form(title, fields_spec, apply, note=note):
            self.refresh()
            if pairs:
                panel.select(pairs[0][1])
            self.status = f"Zmieniono nazwy: {len(pairs)}"

    def mark_mask(self, on: bool):
        if self.panel.path is None and self.panel.vfs_provider is None:
            return
        values = self.form("Zaznacz według maski" if on else "Odznacz według maski",
                           [("Maska (np. *.zip;*.rar):", "*"),
                            ("Obejmij też katalogi (tak/nie):", "nie")], width=66)
        if values:
            inc_dirs = values[1].strip().lower().startswith("t")
            self.status = f"{'Zaznaczono' if on else 'Odznaczono'}: {self.panel.mark_mask(values[0], on, include_dirs=inc_dirs)}"

    def quick_search(self):
        panel, text = self.panel, ""
        while True:
            self.status = f"Szukaj: {text}_    (↑ ↓ następny, Enter - koniec)"
            self.draw([("↑↓", "Następny"), ("Enter", "Koniec")])
            self.screen.flush()
            key = self.read_key(0.5)
            if key is None:
                continue
            if key in ("UP", "DOWN") and text:
                step = 1 if key == "DOWN" else -1
                panel.find_name(text, panel.cursor + step, step)
            elif key == "BACKSPACE":
                text = text[:-1]
                if text:
                    panel.find_name(text)
            elif len(key) == 1:
                if panel.find_name(text + key):   # litera bez trafienia jest pomijana
                    text += key
            elif key in ("ENTER", "ESC", "CTRL_C"):
                self.status = ""
                return

    def count_size(self):
        panel = self.panel
        entry = panel.current
        if panel.path is None or entry is None or not entry.is_dir or entry.name == "..":
            self.status = "Ustaw kursor na katalogu."
            return
        if panel.in_archive:
            tree, inner = zip_tree(split_archive(panel.path)[0]), split_archive(panel.path / entry.name)[1]
            size = sum(info.file_size for folder, items in tree.items() for info in items.values()
                       if info and (folder == inner or folder.startswith(inner + "/")))
        else:
            size = self.work("Liczenie rozmiaru", entry.name,
                             lambda tick: tree_size(panel.path / entry.name, tick))
        if size is not None:
            panel.sizes[entry.name] = size
            self.status = f"{entry.name}: {human_size(size)}"

    def pack(self, default_ext: str = ".zip"):
        panel, other = self.panel, self.other
        if not self.real_directory(panel) or not self.real_directory(other):
            return
        entries = panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return
        name = entries[0].name if len(entries) == 1 else panel.path.name or "archiwum"
        if len(entries) == 1 and not entries[0].is_dir:
            name = os.path.splitext(name)[0]

        def check(values):
            check_filename(values[0])
            target = other.path / values[0]
            if target.is_dir() or any(target == panel.path / e.name for e in entries):
                raise ValueError("Wybierz inną nazwę archiwum.")
        values = self.form(f"Pakowanie ({len(entries)} poz.): .zip / .tar.gz / .tar.bz2 / .tar.xz",
                           [("Nazwa archiwum:", name + default_ext)], check,
                           note=lambda _: f"Zapis do: {shorten(str(other.path), 72)}")
        if not values:
            return
        raw_name = values[0]
        low = raw_name.lower()
        if not (low.endswith(".zip") or mc_vfs.is_tar_name(low)):
            raw_name += ".zip"
            low = raw_name.lower()
        target = other.path / raw_name
        if target.exists() and self.dialog("Plik już istnieje", [shorten(target.name)],
                                           ["Anuluj", "Nadpisz"]) != 1:
            return
        srcs = [panel.path / e.name for e in entries]
        if mc_vfs.is_tar_name(low):
            comp = "gz" if low.endswith((".tar.gz", ".tgz")) else \
                   "bz2" if low.endswith((".tar.bz2", ".tbz2")) else \
                   "xz" if low.endswith((".tar.xz", ".txz")) else ""
            errs = self.work("Pakowanie TAR", target.name,
                             lambda tick: mc_vfs.pack_tar(srcs, target, comp, tick))
            self.refresh()
            if errs is not None:
                other.select(target.name)
                self.status = f"Spakowano: {len(srcs) - len(errs)} z {len(srcs)}"
                if errs:
                    self.dialog("Błędy pakowania", errs[:8], ["OK"], error=True)
            return
        operation = PackOperation(srcs, target, self.progress_tick("Pakowanie"))
        self.run_operation(operation, entries, "Spakowano")
        if operation.completed:
            other.select(target.name)

    def checksum(self, path: Path | None = None):
        if path is None:
            entry = self.panel.current
            if not self.real_directory(self.panel):
                return
            if entry is None or entry.is_dir:
                self.status = "Ustaw kursor na pliku."
                return
            path = self.panel.path / entry.name
        values = self.form("Suma kontrolna", [("Oczekiwana suma:", "")],
                           lambda values: parse_checksum(values[0]),
                           note=lambda _: "Pole może zostać puste - program tylko pokaże sumy.")
        if values is None:
            return
        expected, size = parse_checksum(values[0]), path.stat().st_size
        names = ["md5", "sha1", "sha256"] + (["sha512"] if len(expected) == 128 else [])
        found = self.work("Liczenie sum", path.name,
                          lambda tick: hash_file(path, names, lambda done: tick(done, size)))
        if found is None:
            return
        lines = [shorten(path.name), "", f"MD5:     {found['md5']}", f"SHA-1:   {found['sha1']}",
                 f"SHA-256: {found['sha256']}"]
        good = expected in found.values()
        if expected:
            lines += ["", "Suma się ZGADZA." if good else "Suma się NIE ZGADZA!"]
        self.dialog("Suma kontrolna", lines, ["OK"], error=bool(expected) and not good)

    # --- podgląd (mcview) ----------------------------------------------------

    def view_path(self, path: Path, raw_mode: bool = False):
        if not path.is_file() and not split_archive(path):
            self.status = "Nie można otworzyć podglądu tej pozycji."
            return
        viewer = Viewer(path, raw_mode=raw_mode)
        try:
            self.view(viewer)
        finally:
            viewer.close()

    def view_file(self, raw_mode: bool = False):
        panel, entry = self.panel, self.panel.current
        if entry is None or entry.is_dir:
            self.status = "Ustaw kursor na pliku."
            return
        if panel.vfs_provider is not None and hasattr(panel.vfs_provider, "read_bytes"):
            inner = f"{panel.vfs_inner}/{entry.name}".strip("/")
            data = panel.vfs_provider.read_bytes(inner)
            viewer = Viewer(None, raw_mode=raw_mode, data=data, name=entry.name)
            try:
                self.view(viewer)
            finally:
                viewer.close()
            return
        target = panel.entry_path(entry)
        if target is None:
            self.status = "Ustaw kursor na pliku."
            return
        viewer = Viewer(target, raw_mode=raw_mode)
        try:
            self.view(viewer)
        finally:
            viewer.close()

    def view(self, viewer: Viewer):
        screen, found = self.screen, None
        p = self.theme.palette
        while True:
            if viewer.follow and viewer.refresh_follow():
                viewer.end(max(1, screen.height - 2))
            screen.begin()
            self.zones = []
            keys_bar = [
                ("F2", "BezZawij" if viewer.wrap else "Zawijaj"),
                ("F3", "Zamknij"),
                ("F4", "Tekst" if viewer.hex else "HEX"),
                ("F5", "Skocz"),
                ("F6", "Follow" if not viewer.follow else "StopFlw"),
                ("F7", "Szukaj"),
                ("F8", "Surowy" if viewer.smart_mode else "Smart") if viewer.smart_available else ("E", "EdytujHEX"),
                ("A+E", "Kodow"),
            ]
            self.draw_keys(keys_bar)
            if viewer.width != screen.width:
                viewer.width = screen.width
            rows, offset = max(1, screen.height - 2), viewer.top
            for line in range(1, rows + 1):
                if offset >= viewer.size:
                    break
                text, following = viewer.row(offset)
                hit = found is not None and offset <= found < following
                screen.put(0, line, fit(text, screen.width), p["MARKED_CURSOR"] if hit else p["PANEL"])
                offset = following
            percent = format_percent(min(offset, viewer.size), viewer.size)
            mode_tag = "HEX" if viewer.hex else ("SMART" if viewer.smart_mode else viewer.encoding)
            flw = " [FOLLOW]" if viewer.follow else ""
            wrp = "" if viewer.wrap else f" [H:{viewer.h_offset}]"
            info = f" {percent}  {human_size(viewer.size)}  {mode_tag}{flw}{wrp} "
            screen.put(0, screen.height - 1, fit(" " + (self.status or viewer.name), screen.width),
                       p["ALERT"] if self.status else p["STATUS"])
            screen.put(max(0, screen.width - len(info)), screen.height - 1, info, p["KEY"])
            screen.flush()

            key = self.read_key(0.3 if viewer.follow else 0.5, mouse=True)
            if key is None or key == "MOD_CHANGE":
                continue
            self.status = ""
            if isinstance(key, Mouse):
                key = {"wheel_up": "WHEEL_UP", "wheel_down": "WHEEL_DOWN"}.get(key.action)
            steps = {"UP": -1, "DOWN": 1, "WHEEL_UP": -3, "WHEEL_DOWN": 3,
                     "PGUP": -(rows - 1), "PGDN": rows - 1}
            if key in ("ESC", "F3", "F10", "CTRL_C"):
                return
            if key in steps:
                if steps[key] < 0 or offset < viewer.size:
                    viewer.scroll(steps[key])
            elif key == "LEFT" and not viewer.wrap:
                viewer.h_offset = max(0, viewer.h_offset - 8)
            elif key == "RIGHT" and not viewer.wrap:
                viewer.h_offset += 8
            elif key == "HOME":
                viewer.top = viewer.h_offset = 0
            elif key == "END":
                viewer.end(rows)
            elif key == "F2":
                viewer.wrap = not viewer.wrap
                viewer.h_offset = 0
            elif key == "F4":
                viewer.toggle_hex()
            elif key == "F5":
                vals = self.form("Przejdź do (linia / 50% / 0xOFFSET)", [("Pozycja:", "")], width=56)
                if vals and vals[0].strip():
                    try:
                        viewer.goto(vals[0])
                    except ValueError:
                        self.status = "Podaj numer linii, np. 120, 50% lub 0x100."
            elif key == "F6":
                viewer.follow = not viewer.follow
                if viewer.follow:
                    viewer.end(rows)
                self.status = "Śledzenie zmian (tail -f) włączone." if viewer.follow else "Śledzenie wyłączone."
            elif key == "F8":
                if viewer.toggle_smart():
                    found = None
                else:
                    self.status = "Brak widoku inteligentnego dla tego typu pliku."
            elif key in ("e", "E") and viewer.hex:
                vals = self.form("Edycja bajtu HEX", [
                    ("Offset HEX (np. 0x0):", f"0x{viewer.top:X}"),
                    ("Nowa wartość bajtu (00-FF):", "00"),
                ], width=54)
                if vals:
                    try:
                        off = int(vals[0].strip(), 16)
                        bval = int(vals[1].strip(), 16)
                        viewer.hex_edit(off, bval)
                        self.status = f"Zapisano bajt 0x{bval:02X} pod adresem 0x{off:X}."
                    except (ValueError, OSError, OperationError) as exc:
                        self.status = str(exc)
            elif key in ("ALT_E", "A+E"):
                encs = mc_editor.ENCODINGS
                k2, idx = self.pick("Kodowanie podglądu", lambda: encs,
                                    [("Enter", "Wybierz"), ("Esc", "Anuluj")], width=44)
                if k2 == "ENTER":
                    viewer.set_encoding(encs[idx])
            elif key in ("F7", "SHIFT_F7", "/"):
                forward = key != "SHIFT_F7"
                values = self.form("Szukanie wstecz" if not forward else "Szukanie w pliku", [
                    ("Szukaj:", self.needle),
                    ("Tryb (tekst / regex / hex):", "hex" if viewer.hex else "tekst"),
                ], width=66)
                if values and values[0]:
                    mode_s = values[1].strip().lower()
                    start = (found + 1 if forward else max(0, found - 1)) if (
                        found is not None and values[0] == self.needle) else viewer.top
                    self.needle = values[0]
                    try:
                        place = self.work("Szukanie", viewer.name, lambda tick: viewer.find(
                            values[0], start, tick, forward=forward,
                            use_regex=mode_s.startswith("r"), hex_bytes=mode_s.startswith("h")))
                    except (ValueError, re.error) as exc:
                        self.status = f"Błędny wzorzec: {exc}"
                        continue
                    if place is not None:
                        found = place
                        viewer.show(place)
                    elif not self.status:
                        self.status = "Nie znaleziono."
                        found = None

    # --- pobieranie ----------------------------------------------------------

    def download_form(self, title: str, download: Download | None = None, url: str = "") -> list[str] | None:
        """Pola: adres (lub cURL / wzorzec [001-050]), suma, start, login, hasło, Referer, Cookie."""
        def check(values):
            raw = values[0].strip()
            if mc_tools.parse_curl(raw) is not None:
                return
            if re.search(r"\[(\d+-\d+|[a-zA-Z]-[a-zA-Z])\]", raw):
                expanded = mc_tools.expand_url_pattern(raw, limit=2)
                normalize_url(expanded[0])
                return
            address, _, _ = split_credentials(values[0])
            normalize_url(address)
            parse_checksum(values[1])
            parse_start(values[2])
            for text in values[5:]:
                try:
                    text.encode("latin-1")
                except UnicodeEncodeError:
                    raise ValueError("Referer i Cookie nie mogą zawierać polskich liter.") from None
        d = download
        return self.form(title, [
            ("Adres / cURL:", d.url if d else url), ("Suma kontrolna:", d.checksum if d else ""),
            ("Start o (GG:MM):", ""), ("Login:", d.login if d else ""),
            ("Hasło:", d.password if d else "", True), ("Referer:", d.referer if d else ""),
            ("Cookie:", d.cookie if d else "", True)], check, lines=d is None,
            note=lambda _: f"Zapis do: {shorten(str(d.directory if d else self.panel.path), 72)}")

    @staticmethod
    def configure(download: Download, values: list[str]):
        address, login, password = split_credentials(values[0])
        download.url = normalize_url(address)
        download.checksum, download.not_before = parse_checksum(values[1]), parse_start(values[2])
        download.login, download.password = values[3] or login, values[4] or password
        download.referer, download.cookie = values[5].strip(), values[6].strip()

    def new_download(self, url: str = ""):
        if not self.real_directory(self.panel):
            return
        values = self.download_form("Pobieranie pliku (URL / cURL / [001-050])", url=url)
        if not values:
            return
        raw = values[0].strip()
        # Import polecenia cURL skopiowanego z DevTools przeglądarki
        if parsed := mc_tools.parse_curl(raw):
            download = Download(parsed.url, self.panel.path, **self.queue.options())
            download.cookie = values[6].strip() or parsed.cookie
            download.referer = values[5].strip() or parsed.referer
            download.login = values[3] or parsed.login
            download.password = values[4] or parsed.password
            download.extra_headers = dict(parsed.headers)
            if parsed.user_agent:
                download.extra_headers["User-Agent"] = parsed.user_agent
            if values[1].strip():
                download.checksum = parse_checksum(values[1])
            if values[2].strip():
                download.not_before = parse_start(values[2])
            self.queue.submit(download, "probe")
            self.watch(download)
            return
        # Wzorzec zakresowy [001-050]
        if "\n" not in raw and re.search(r"\[(\d+-\d+|[a-zA-Z]-[a-zA-Z])\]", raw):
            expanded = mc_tools.expand_url_pattern(raw)
            if len(expanded) > 1:
                self.add_list("\n".join(expanded))
                return
        if "\n" in raw:
            self.add_list(values[0])
            return
        address, _, _ = split_credentials(values[0])
        download = Download(address, self.panel.path, **self.queue.options())
        self.configure(download, values)
        self.queue.submit(download, "probe")
        self.watch(download)

    def add_list(self, text: str):
        urls, bad = parse_url_list(text)
        if not urls:
            self.status = "Nie znaleziono żadnego adresu."
            return
        lines = [shorten(url, 70) for url in urls[:8]]
        if len(urls) > 8:
            lines.append(f"... oraz {len(urls) - 8} kolejnych")
        if bad:
            lines += ["", f"Pominięte wiersze, które nie są adresami: {len(bad)}, np.", shorten(bad[0], 70)]
        lines += ["", "do katalogu:", shorten(str(self.panel.path))]
        if self.dialog(f"Pobieranie: {len(urls)} plików", lines, ["Dodaj do kolejki", "Anuluj"]) != 0:
            return
        for url in urls:
            self.queue.submit(Download(url, self.panel.path, **self.queue.options()), "probe")
        self.downloads()

    def download_from_file(self):
        panel, entry = self.panel, self.panel.current
        if not self.real_directory(panel):
            return
        if entry is None or entry.is_dir or entry.size > 5 * MB:
            self.status = "Ustaw kursor na pliku tekstowym z adresami (po jednym w wierszu)."
            return
        self.add_list((panel.path / entry.name).read_bytes().decode("utf-8", "replace"))

    def resume_part(self, part: Path):
        known = self.queue.find(part.with_name(part.name[:-len(PART_SUFFIX)]))
        if known and known.state in (*ACTIVE, QUEUED, PAUSED, CONFLICT):
            self.watch(known)
            return
        download = known if known and known.can_resume else Download.from_part(part, **self.queue.options())
        if download is None:
            self.status = "Brak danych do wznowienia tego pliku (nie znaleziono pliku .part.json)."
            return
        if known and known is not download:
            self.queue.remove(known)
        self.queue.submit(download, "resume")
        self.watch(download)

    def downloads(self):
        """Lista pobrań: postęp na żywo i sterowanie."""
        index = 0

        def row(d: Download) -> str:
            name = d.target.name if d.target else d.url
            state = STATES[d.state]
            if d.state == QUEUED and d.not_before:
                state = "Start " + time.strftime("%H:%M", time.localtime(d.not_before))
            speed = format_speed(d.speed) if d.state == RUNNING else ""
            percent = "100.0%" if d.state == DONE else format_percent(d.done, d.total)
            size = human_size(d.total) if d.total is not None else "?"
            return (f"{''.join(fit(name, 40))} {percent:>7} {size:>10} {speed:>11}  "
                    f"{state}{': ' + d.message if d.state == ERROR else ''}")
        while True:
            items = self.queue.items
            key, index = self.pick(
                f"Pobrania (limit: {format_speed(self.queue.limiter.limit) if self.queue.limiter.limit else 'brak'}, "
                f"na koniec: {AFTER[self.queue.after]})", lambda: [row(d) for d in items],
                [("Enter", "Szczegóły"), ("P", "Wstrzymaj/wznów"), ("A", "Wznów wszystkie"),
                 ("DEL", "Przerwij/usuń"), ("C", "Wyczyść gotowe"), ("L", "Limit"), ("Esc", "Zamknij")],
                index=index, extra=("P", "PAUSE", "A", "DEL", "C", "L"), width=110,
                empty="Brak pobrań. F2 dodaje plik do pobrania.")
            if key == "ESC":
                self.refresh()
                return
            if key == "L":
                self.change_limit()
            elif key == "A":
                skipped = [d for d in items if d.state in (STOPPED, ERROR) and not self.queue.continue_(d)]
                for download in items:
                    if download.state == PAUSED:
                        download.unpause()
                if skipped:
                    self.status = f"Wymagają decyzji (Enter): {len(skipped)}"
            elif key == "C":
                for download in [d for d in items if d.state == DONE]:
                    self.queue.remove(download)
            elif items:
                download = items[index]
                if key == "ENTER":
                    self.watch(download)
                elif key == "DEL":
                    if download.state in (*ACTIVE, QUEUED, PAUSED):
                        download.stop()
                    else:      # plik .part zostaje na dysku
                        self.queue.remove(download)
                elif download.state == RUNNING:
                    download.pause()
                elif not self.queue.continue_(download) and download.state in (STOPPED, ERROR):
                    self.watch(download)

    def show_history(self):
        index = 0

        def row(item: dict) -> str:
            date = time.strftime("%d.%m.%y %H:%M", time.localtime(item["time"]))
            return (f"{date}  {''.join(fit(item['name'] or item['url'], 44))} "
                    f"{human_size(item['size']):>10}  {item['result']}")
        while True:
            items = self.history.items[::-1]
            key, index = self.pick("Historia pobrań", lambda: [row(item) for item in items],
                                   [("Enter", "Pobierz ponownie"), ("DEL", "Usuń wpis"),
                                    ("F8", "Wyczyść"), ("Esc", "Zamknij")],
                                   index=index, extra=("DEL", "F8"), width=110)
            if key == "ESC":
                return
            if key == "F8":
                if items and self.dialog("Historia", ["Usunąć wszystkie wpisy z historii?"],
                                         ["Anuluj", "Wyczyść"]) == 1:
                    self.history.clear()
            elif items and key == "DEL":
                self.history.remove(items[index])
            elif items:
                self.new_download(items[index]["url"])
                return

    def watch(self, download: Download):
        """Okno pobierania. ESC chowa je, a pobieranie trwa dalej w tle."""
        selected, last_state = 0, None
        while True:
            state = download.state
            if state == CONFLICT:
                if not self.resolve_conflict(download):
                    self.queue.remove(download)
                    break
                continue
            if state != last_state:
                selected, last_state = 0, state
            actions = self.actions(download, state)
            self.draw_download(download, state, [label for label, _ in actions], selected)
            self.screen.flush()

            key = self.read_key(0.1)
            if key is None or download.state != state:
                continue
            if key == "ESC":
                break
            if key.startswith("BUTTON"):
                selected, key = int(key[6:]), "ENTER"
            if not actions:
                if key == "DEL":
                    download.stop()
                elif key in ("PAUSE", "p", "P"):
                    download.unpause() if state == PAUSED else download.pause()
                elif key in ("l", "L"):
                    self.change_limit()
                elif key == "ENTER" and state == WAITING:
                    download.retry_now()
            elif key == "ENTER":
                action = actions[selected][1]
                if action is None:
                    break
                try:
                    if action():
                        break
                except OSError as exc:
                    download.message = describe_error(exc)
            else:
                selected = self.move_button(key, selected, len(actions))

        name = None
        if download.target:
            name = download.target.name if download.state == DONE else download.part.name
        if self.panel.path == download.directory:
            self.panel.refresh(select=name)
        else:
            self.panel.refresh()
        self.other.refresh()

    def actions(self, download: Download, state: str) -> list:
        """Przyciski dostępne w danym stanie: (napis, działanie).

        Brak działania zamyka okno; zamyka je też działanie, które zwraca True.
        """
        def submit(mode: str):
            return lambda: self.queue.submit(download, mode)

        def discard():
            download.discard()
            self.queue.remove(download)
            return True
        if state == DONE:
            return [("OK", None), ("Suma kontrolna", lambda: self.checksum(download.target))]
        if state not in (STOPPED, ERROR):
            return []
        edit = ("Zmień dane", lambda: self.edit_download(download))
        if download.target is None:
            return [("Ponów", submit("probe")), edit, ("Zamknij", None)]
        result = [("Wznów", submit("resume"))] if download.can_resume else []
        result += [("Od nowa", submit("restart")), edit, ("Zamknij", None)]
        if download.part_size():
            result.append(("Usuń część", discard))
        return result

    def edit_download(self, download: Download):
        """Nowy adres, gdy link wygasł, albo poprawione dane logowania - z zachowaniem pobranej części."""
        values = self.download_form("Zmiana danych pobierania", download)
        if values:
            self.configure(download, values)
            mode = "probe" if download.target is None else "resume" if download.part_size() else "restart"
            if mode == "restart" and download.target.exists():
                mode = "probe"      # o nadpisaniu istniejącego pliku decyduje użytkownik
            self.queue.submit(download, mode)

    def resolve_conflict(self, download: Download) -> bool:
        name, size = download.target.name, download.downloaded_size()
        lines, options = [], []
        taken = download.taken

        def submit(mode: str):
            return lambda: self.queue.submit(download, mode)

        def other_name():
            download.use_free_name()
            self.queue.submit(download, "restart")
        if taken:
            lines = ["Ten plik jest już pobierany - inne pobieranie zapisuje:", name]
        elif download.can_resume:
            meta = Meta.load(download.meta_path)
            lines = ["Ten plik był już częściowo pobrany:", name, "",
                     f"Pobrano: {format_progress(size, meta.total)}"]
            options.append(("Wznów", submit("resume")))
        elif download.target.exists():
            lines = ["Plik o tej nazwie już istnieje:", name]
        else:
            lines = ["Istnieje niedokończony plik, którego nie da się wznowić:", download.part.name]
        if not taken:
            options.append(("Nadpisz", submit("restart")))
        options.append(("Inna nazwa", other_name))
        options.append(("Anuluj", None))
        choice = self.dialog("Plik już istnieje", lines, [label for label, _ in options])
        if choice is None or options[choice][1] is None:
            return False
        options[choice][1]()
        return True

    def draw_download(self, download: Download, state: str, buttons: list[str], selected: int):
        if buttons:
            keys = [("←→", "Wybór"), ("Enter", "Zatwierdź"), ("Esc", "Zamknij")]
        else:
            keys = [("Esc", "W tle"), ("DEL", "Przerwij"), ("L", "Limit")]
            if state in (RUNNING, PAUSED):
                keys.insert(1, ("PAUSE/P", "Kontynuuj" if state == PAUSED else "Wstrzymaj"))
            if state == WAITING:
                keys.insert(1, ("Enter", "Ponów teraz"))
        self.draw(keys)
        title = STATES[state]
        look, value = (S_ERROR, S_ERROR_VALUE) if state == ERROR else (S_DIALOG, S_VALUE)
        x, y, w = self.open_box(76, 15, title, look)
        inner = w - 6

        def row(line: int, label: str, text: str, keep_end=False):
            self.screen.put(x + 3, y + line, label, look)
            self.screen.put(x + 14, y + line, fit(text, inner - 11, keep_end=keep_end), value)

        done, total = download.done, download.total
        row(2, "Plik:", download.target.name if download.target else "...")
        row(3, "Adres:", download.url)
        row(4, "Katalog:", str(download.directory), keep_end=True)

        bar = inner - 8
        filled = min(bar, bar * done // total) if total else (bar if state == DONE else 0)
        self.screen.put(x + 3, y + 6, "█" * filled + "░" * (bar - filled), value)
        percent = "100.0%" if state == DONE else format_percent(done, total)
        self.screen.put(x + 3 + bar, y + 6, fit(percent, 8, ">"), look)

        row(8, "Pobrano:", format_progress(done, done if state == DONE else total))
        left = format_size(max(0, total - done), total) if total is not None else "?"
        row(9, "Pozostało:", f"{left}   (czas: {format_eta(download.eta)})" if state == RUNNING else left)
        limit = self.queue.limiter.limit
        row(10, "Prędkość:", (format_speed(download.speed) if state == RUNNING else "-")
            + (f"   (limit: {format_speed(limit)})" if limit else ""))

        if buttons:
            self.screen.put(x + 3, y + 11, fit(download.message, inner), value)
            self.draw_buttons(x, y + 13, w, buttons, selected)
            return
        hint = {QUEUED: "Czeka na zakończenie innych pobierań.", PAUSED: "P - kontynuuj    DEL - przerwij",
                CHECKING: "Liczenie sumy kontrolnej...",
                RUNNING: "ESC - pobieraj w tle    P - wstrzymaj    DEL - przerwij"}.get(state, "")
        if state == QUEUED and download.not_before:
            hint = "Zaplanowany start: " + time.strftime("%d.%m %H:%M", time.localtime(download.not_before))
        if state == WAITING:
            self.screen.put(x + 3, y + 11, fit(download.message, inner), value)
            hint = f"Kolejna próba za {max(0, int(download.retry_at - time.monotonic())) + 1} s"
        self.screen.put(x + 3, y + 12, fit(hint, inner, "^"), look)

    # =========================================================================
    #  Funkcje Midnight Commander+ (Menu F9, Paleta, Edytor, VFS, Diff, Narzędzia)
    # =========================================================================

    def pulldown_menu(self):
        """Górne rozwijane menu w stylu Midnight Commander (F9)."""
        menus = mc_menus.PULLDOWN_MENUS
        cat_idx = 0
        item_idx = 0
        p = self.theme.palette
        while True:
            self.draw(MAIN_KEYS)
            # Pasek kategorii w wierszu y=0
            self.screen.put(0, 0, " " * self.screen.width, p["MENU_BAR"])
            cat_xs: list[int] = []
            cx = 1
            for i, (cname, _) in enumerate(menus):
                label = f"  {cname}  "
                cat_xs.append(cx)
                self.screen.put(cx, 0, label, p["MENU_SEL"] if i == cat_idx else p["MENU_BAR"])
                self.zones.append((cx, 0, len(label), f"MCAT{i}"))
                cx += len(label) + 1
            cname, entries = menus[cat_idx]
            item_idx = max(0, min(item_idx, len(entries) - 1))
            box_w = min(self.screen.width - 2, max(len(lbl) + len(sc) + 7 for lbl, sc, _ in entries))
            vis = min(len(entries), max(1, self.screen.height - 4))
            top = max(0, min(item_idx - vis + 1, len(entries) - vis))
            bx = min(cat_xs[cat_idx], max(0, self.screen.width - box_w - 1))
            by = 1
            self.screen.shadow(bx, by, box_w, vis + 2)
            self.screen.box(bx, by, box_w, vis + 2, p["DIALOG"], cname)
            for off, (lbl, sc, _) in enumerate(entries[top:top + vis]):
                num = top + off
                look = p["MENU_SEL"] if num == item_idx else p["DIALOG"]
                sc_w = len(sc) + 1 if sc else 0
                row_txt = "".join(fit(lbl, box_w - 4 - sc_w)) + (" " + sc if sc else "")
                self.screen.put(bx + 1, by + 1 + off, [" ", *fit(row_txt, box_w - 4), " "], look)
                self.zones.append((bx + 1, by + 1 + off, box_w - 2, f"MITEM{num}"))
            self.screen.flush()

            key = self.read_key(0.5)
            if key is None or key == "MOD_CHANGE":
                continue
            if key in ("ESC", "F9", "F10", "CTRL_C"):
                return
            if key == "LEFT":
                cat_idx = (cat_idx - 1) % len(menus)
                item_idx = 0
            elif key == "RIGHT":
                cat_idx = (cat_idx + 1) % len(menus)
                item_idx = 0
            elif key == "UP":
                item_idx = (item_idx - 1) % len(entries)
            elif key == "DOWN":
                item_idx = (item_idx + 1) % len(entries)
            elif key.startswith("MCAT"):
                cat_idx = int(key[4:])
                item_idx = 0
            elif key.startswith("MITEM"):
                action_id = entries[int(key[5:])][2]
                self.dispatch_action(action_id)
                return
            elif key == "ENTER":
                action_id = entries[item_idx][2]
                self.dispatch_action(action_id)
                return

    def dispatch_action(self, action_id: str):
        """Centralny router akcji dla menu F9, Palety Poleceń i Menu użytkownika."""
        if action_id.startswith(("left:", "right:")):
            side = 0 if action_id.startswith("left:") else 1
            sub = action_id.split(":", 1)[1]
            self.active = side
            {
                "cycle_view": lambda: self.cycle_view_mode(side),
                "quick_view": lambda: self.set_panel_mode(side, "quick_view"),
                "info_panel": lambda: self.set_panel_mode(side, "info"),
                "sort": lambda: self.choose_panel_sort(side),
                "filter": lambda: self.set_panel_filter(side),
                "drives": lambda: self.choose_drive(side),
                "remote": lambda: self.connect_remote_vfs(side),
                "recycle": lambda: self.open_recycle_vfs(side),
                "registry": lambda: self.open_registry_vfs(side),
                "data_tree": lambda: self.open_data_tree_vfs(side),
                "new_tab": self.new_tab,
                "refresh": lambda: self.panels[side].refresh(),
            }.get(sub, lambda: None)()
            return

        table = {
            "view": self.view_file,
            "view_raw": lambda: self.view_file(raw_mode=True),
            "edit": self.edit_file,
            "new_file": self.new_file_editor,
            "copy": lambda: self.file_operation(*OPERATIONS["F5"]),
            "copy_bg": self.copy_in_background,
            "copy_as": self.copy_as,
            "move": lambda: self.file_operation(*OPERATIONS["F6"]),
            "rename": self.rename,
            "mkdir": self.make_directory,
            "delete": lambda: self.file_operation(*OPERATIONS["F8"]),
            "delete_perm": lambda: self.file_operation(DELETE, "Usuwanie trwale", "Usuń trwale", "Usunięto", force_permanent=True),
            "shred": self.shred_ui,
            "symlink": lambda: self.create_link_ui("symlink"),
            "hardlink": lambda: self.create_link_ui("hardlink"),
            "attributes": self.edit_attributes_ui,
            "acl_manager": lambda: mc_sys.run_acl_manager_ui(self),
            "edit_tags": lambda: mc_organizer.run_edit_tags_ui(self),
            "browse_tags": lambda: mc_organizer.run_browse_tags_ui(self),
            "basket_add": self.basket_add_selection,
            "basket_open": lambda: mc_organizer.run_basket_ui(self),
            "sql_console": self.open_sql_console,
            "organize_dir": lambda: mc_organizer.run_organizer_ui(self),
            "snapshots": lambda: mc_sys.run_snapshots_ui(self),
            "lan_share": lambda: mc_lan.run_lan_share_ui(self),
            "split_combine": self.split_combine_ui,
            "encrypt_decrypt": self.encrypt_decrypt_ui,
            "checksum": self.checksum,
            "lockers": self.show_lockers,
            "find_file": lambda: mc_search.run_find_file(self),
            "fuzzy": lambda: mc_search.run_fuzzy_finder(self),
            "panelize": lambda: mc_search.run_external_panelize(self),
            "compare_dirs": self.compare_directories_ui,
            "diff_files": self.diff_files_ui,
            "sync_dirs": self.sync_directories_ui,
            "duplicates": lambda: mc_search.run_duplicate_finder(self),
            "disk_map": self.disk_map,
            "pack": self.pack,
            "unpack": self.unpack_current,
            "zip_test": self.zip_test_ui,
            "swap_panels": self.swap_panels,
            "sync_panel": self.sync_opposite_panel,
            "hotlist": self.choose_favorite,
            "quick_cd": self.quick_cd,
            "dir_history": self.show_dir_history,
            "bg_jobs": self.show_bg_jobs,
            "active_vfs": self.show_active_vfs,
            "undo": self.undo,
            "user_menu": self.user_menu,
            "subshell": self.open_subshell_or_output,
            "cmd_history": self.choose_command,
            "palette": self.command_palette,
            "download": self.new_download,
            "downloads": self.downloads,
            "download_file": self.download_from_file,
            "download_pattern": self.download_pattern_ui,
            "harvest_html": self.harvest_html_ui,
            "download_ext": self.download_ext_ui,
            "dl_history": self.show_history,
            "dl_limit": self.change_limit,
            "dl_after": self.choose_after,
            "dl_clipwatch": self.toggle_clipboard_watch,
            "dl_autoextract": self.toggle_auto_extract,
            "dl_rules": self.manage_download_rules,
            "theme": self.choose_theme,
            "layout_split": self.toggle_layout,
            "toggle_hidden": self.toggle_hidden,
            "toggle_type_colors": self.toggle_type_colors,
            "toggle_git": self.toggle_git_status,
            "change_shell": self.change_shell,
            "settings": self.change_settings,
            "edit_user_menu": self.edit_user_menu_file,
            "save_config": self.save_config_now,
            "help": self.help,
        }
        fn = table.get(action_id)
        if fn:
            fn()

    def command_palette(self):
        """Paleta wszystkich poleceń z wyszukiwaniem rozmytym (Ctrl+P / Shift+F1)."""
        all_cmds = mc_menus.all_palette_commands()
        edit = LineEdit()
        index = 0
        p = self.theme.palette
        while True:
            q = edit.text.strip()
            if q:
                scored = []
                for lbl, sc, aid in all_cmds:
                    sc_val = mc_search.fuzzy_score(q, f"{lbl} {sc}")
                    if sc_val is not None:
                        scored.append((sc_val, lbl, sc, aid))
                scored.sort(key=lambda x: (-x[0], x[1]))
                shown = [(lbl, sc, aid) for _, lbl, sc, aid in scored]
            else:
                shown = all_cmds
            index = max(0, min(index, len(shown) - 1))

            self.draw([("Enter", "Wykonaj"), ("↑↓", "Wybór"), ("Esc", "Zamknij")])
            w = min(100, self.screen.width - 4)
            vis = max(5, min(18, self.screen.height - 9))
            x, y, w = self.open_box(w, vis + 6, f"Paleta poleceń ({len(shown)})", p["DIALOG"])
            self.screen.put(x + 3, y + 2, "Szukaj:", p["DIALOG"])
            edit.draw(self.screen, x + 11, y + 2, w - 14, True, p["FIELD"], p["FIELD_CURSOR"])
            top = max(0, min(index - vis + 1, len(shown) - vis)) if shown else 0
            top = max(0, min(top, index))
            for off, (lbl, sc, _) in enumerate(shown[top:top + vis]):
                num = top + off
                look = p["BUTTON_ON"] if num == index else p["DIALOG"]
                line_txt = f"{''.join(fit(lbl, w - 18))} {sc:>11}"
                self.screen.put(x + 2, y + 4 + off, [" ", *fit(line_txt, w - 6), " "], look)
                self.zones.append((x + 2, y + 4 + off, w - 4, f"PITEM{num}"))
            self.screen.flush()

            key = self.read_key(0.3, mouse=True)
            if key is None or key == "MOD_CHANGE":
                continue
            if isinstance(key, Mouse):
                if key.action == "wheel_up":
                    index = max(0, index - 1)
                elif key.action == "wheel_down":
                    index = min(len(shown) - 1, index + 1)
                continue
            if key in ("ESC", "CTRL_C"):
                return
            if key == "UP":
                index = max(0, index - 1)
            elif key == "DOWN":
                index = min(len(shown) - 1, index + 1)
            elif key == "PGUP":
                index = max(0, index - vis)
            elif key == "PGDN":
                index = min(len(shown) - 1, index + vis)
            elif key.startswith("PITEM") and shown:
                self.dispatch_action(shown[int(key[5:])][2])
                return
            elif key == "ENTER" and shown:
                self.dispatch_action(shown[index][2])
                return
            else:
                edit.handle(key)
                index = 0

    def user_menu(self):
        """Menu użytkownika Midnight Commander (F2) z obsługą makr %f %d %D %t %b %e."""
        items = mc_tools.load_user_menu(self.config_folder)
        extra_keys = tuple(it.get("key", "").upper() for it in items if it.get("key")) + ("F4",)
        rows = lambda: [f"[{it.get('key', ' ')}]  {it.get('label', '')}" for it in items]
        key, idx = self.pick("Menu użytkownika (F2)", rows,
                             [("Enter", "Uruchom"), ("F4", "Edytuj menu"), ("Esc", "Zamknij")],
                             extra=extra_keys, width=78)
        if key == "ESC":
            return
        if key == "F4":
            self.edit_user_menu_file()
            return
        chosen = items[idx]
        if key != "ENTER":
            match = next((it for it in items if it.get("key", "").upper() == key), None)
            if match:
                chosen = match
        action = chosen.get("action", "")
        if action.startswith("builtin:"):
            sub = action[8:]
            if sub == "download":
                self.new_download()
            elif sub == "downloads":
                self.downloads()
            elif sub == "pack_zip":
                self.pack(".zip")
            elif sub == "pack_targz":
                self.pack(".tar.gz")
            elif sub == "diff":
                self.diff_files_ui()
            elif sub == "checksum":
                self.checksum()
            elif sub == "admin_ps":
                mc_tools.run_elevated("powershell.exe", "", self.command_directory())
                self.status = "Uruchomiono PowerShell jako Administrator (UAC)."
            elif sub == "copy_path":
                self.copy_path_to_clipboard()
            return
        cmd_tpl = chosen.get("cmd", "")
        if cmd_tpl:
            cur = self.panel.current.name if (self.panel.current and self.panel.current.name != "..") else ""
            sel = [e.name for e in self.panel.selection()]
            expanded = mc_tools.expand_mc_macros(cmd_tpl, self.command_directory(),
                                                 self.other.path if not self.other.is_virtual else None,
                                                 cur, sel)
            self.run_command(expanded)

    def edit_user_menu_file(self):
        folder = self.config_folder or config_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "user_menu.json"
        if not path.exists():
            mc_tools.save_user_menu(folder, mc_tools.DEFAULT_USER_MENU)
        self.edit_path(path)

    # --- Edytor (mcedit - F4 / Shift+F4) -------------------------------------

    def edit_path(self, path: Path, create_new: bool = False):
        if self.settings.external_editor:
            try:
                subprocess.Popen([self.settings.external_editor, str(path)])
                self.status = f"Otwarto w zewnętrznym edytorze: {path.name}"
                return
            except OSError as exc:
                self.status = f"Błąd zewnętrznego edytora: {exc} - otwieram wbudowany."
        mc_editor.run_editor(self, path, create_new=create_new)
        self.refresh()

    def edit_file(self):
        panel, entry = self.panel, self.panel.current
        if isinstance(panel.vfs_provider, mc_vfs_extra.RegistryVFS):
            self.edit_registry_value(panel, entry)
            return
        if entry is None or entry.is_dir:
            self.status = "Ustaw kursor na pliku do edycji (Shift+F4 tworzy nowy plik)."
            return
        if panel.in_archive or panel.vfs_provider is not None:
            self.status = "Edycja pliku wewnątrz archiwum/VFS nie jest dostępna - najpierw rozpakuj (F5)."
            return
        target = panel.entry_path(entry)
        if target:
            self.edit_path(target)

    def new_file_editor(self):
        """Tworzy nowy plik w aktywnym katalogu i otwiera w mcedit (Shift+F4)."""
        if not self.real_directory(self.panel):
            return
        vals = self.form("Nowy plik (Shift+F4)", [("Nazwa pliku:", "")],
                         lambda v: check_filename(v[0]), width=62)
        if not vals:
            return
        target = self.panel.path / vals[0]
        self.edit_path(target, create_new=not target.exists())
        if target.exists():
            self.panel.select(target.name)

    # --- Operacje panelowe i skróty MC ---------------------------------------

    def copy_as(self):
        """MC Shift+F5: kopiuje plik pod kursorem pod nową nazwą w tym samym katalogu."""
        panel = self.panel
        if not self.real_directory(panel):
            return
        entry = panel.current
        if not entry or entry.name == "..":
            self.status = "Ustaw kursor na pliku lub katalogu."
            return
        src = panel.path / entry.name
        vals = self.form("Kopiuj jako (Shift+F5)", [("Nowa nazwa:", entry.name)],
                         lambda v: check_filename(v[0]), width=66)
        if not vals or vals[0] == entry.name:
            return
        dst = panel.path / vals[0]
        if dst.exists():
            self.status = "Taka nazwa już istnieje."
            return
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        self.refresh()
        panel.select(dst.name)
        self.status = f"Skopiowano jako: {dst.name}"

    def copy_in_background(self):
        """Uruchamia kopiowanie zaznaczonych plików w tle (Background Job)."""
        panel, other = self.panel, self.other
        if not self.real_directory(panel) or not self.real_directory(other):
            return
        entries = panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return
        if os.path.samefile(panel.path, other.path):
            self.status = "Oba panele pokazują ten sam katalog."
            return
        srcs = [panel.path / e.name for e in entries]
        dst = other.path
        title = f"Kopiuj {len(srcs)} poz. → {dst.name}"

        def make_op(tick):
            return FileOperation(COPY, srcs, dst, tick, ask=lambda _s, _t: "yes")

        def on_done(job):
            self.stale.add(dst)
            self.status = f"Zadanie #{job.id} ({job.title}): {job.state}"

        job = self.bg_jobs.submit(title, make_op, on_done=on_done)
        self.status = f"Uruchomiono w tle: #{job.id} {title} (Ctrl+X J - podgląd)"

    def show_bg_jobs(self):
        """Lista operacji plikowych działających w tle (Ctrl+X J)."""
        index = 0
        while True:
            jobs = self.bg_jobs.jobs

            def rows():
                out = []
                for j in jobs:
                    op = j.operation
                    pct = format_percent(op.bytes_done, op.bytes_total) if (op and op.bytes_total) else "-"
                    out.append(f"#{j.id:<3} [{j.state:<9}] {pct:>6}  {j.title}  {j.error}")
                return out

            key, index = self.pick("Zadania w tle (Background Jobs - Ctrl+X J)", rows,
                                   [("P", "Wstrzymaj/Wznów"), ("DEL", "Anuluj"), ("C", "Wyczyść gotowe"), ("Esc", "Zamknij")],
                                   index=index, extra=("P", "DEL", "C"), width=100,
                                   empty="Brak zadań w tle.")
            if key == "ESC":
                return
            if key == "C":
                self.bg_jobs.cleanup_finished()
            elif jobs:
                job = jobs[index]
                if key == "P":
                    job.resume() if job.state == "paused" else job.pause()
                elif key == "DEL":
                    job.cancel()

    def choose_drive(self, side: int):
        """Wybór dysku osobno dla lewego (Alt+F1) lub prawego (Alt+F2) panelu."""
        self.active = side
        panel = self.panels[side]
        drives = list_drives()
        rows = []
        for drv in drives:
            try:
                u = shutil.disk_usage(drv)
                rows.append(f"{drv:<6} wolne: {human_size(u.free):>10} / {human_size(u.total):>10}")
            except OSError:
                rows.append(f"{drv:<6} (niedostępny)")
        cur_anchor = panel.path.anchor if panel.path else ""
        idx = drives.index(cur_anchor) if cur_anchor in drives else 0
        key, sel = self.pick(f"Wybierz dysk ({'Lewy' if side == 0 else 'Prawy'} panel)", lambda: rows,
                             [("Enter", "Otwórz"), ("Esc", "Anuluj")], index=idx, width=54)
        if key == "ENTER" and drives:
            panel.load(Path(drives[sel]))

    def swap_panels(self):
        """MC Ctrl+U: zamienia lewy i prawy panel (wraz z ich kartami) miejscami."""
        self.panels[0], self.panels[1] = self.panels[1], self.panels[0]
        self.tabs[0], self.tabs[1] = self.tabs[1], self.tabs[0]
        self.tab[0], self.tab[1] = self.tab[1], self.tab[0]
        self.status = "Zamieniono panele miejscami."

    def sync_opposite_panel(self):
        """MC Alt+I: otwiera w drugim panelu dokładnie ten sam katalog co w aktywnym."""
        if self.panel.path is None or self.panel.is_virtual:
            self.status = "Nie można zrównać dla panelu wirtualnego."
            return
        self.other.load(self.panel.path)
        self.status = f"Drugi panel: {self.panel.path}"

    def open_in_other_panel(self):
        """MC Alt+O: otwiera katalog lub archiwum spod kursora w drugim panelu."""
        entry = self.panel.current
        if not entry or self.panel.path is None or self.panel.is_virtual:
            return
        target = self.panel.path.parent if entry.name == ".." else (self.panel.path / entry.name)
        if target.is_dir():
            self.other.load(target)
        elif target.is_file() and mc_vfs.is_browsable_file(target):
            self.other.load(self.panel.path, select=entry.name)
            self.other.enter()
        else:
            self.other.load(self.panel.path, select=entry.name)

    def cycle_view_mode(self, side: int):
        """MC Alt+T: przełącza tryb wyświetlania panelu (Pełny / Krótki / Drzewo)."""
        panel = self.panels[side]
        modes = Panel.VIEW_MODES
        nxt = modes[(modes.index(panel.view_mode) + 1) % len(modes)] if panel.view_mode in modes else "full"
        panel.view_mode = nxt
        labels = {"full": "Pełny", "brief": "Krótki (wielokolumnowy)", "tree": "Drzewo katalogów"}
        self.status = f"Tryb widoku panelu: {labels[nxt]}"

    def set_panel_mode(self, side: int, mode: str):
        panel = self.panels[side]
        panel.view_mode = "full" if panel.view_mode == mode else mode
        self.status = f"Tryb panelu: {panel.view_mode}"

    def toggle_other_mode(self, mode: str):
        """MC Ctrl+X Q (Quick View) / Ctrl+X I (Info Panel) w drugim panelu."""
        self.set_panel_mode(1 - self.active, mode)

    def toggle_layout(self):
        """MC Alt+,: przełącza układ paneli pionowy ↔ poziomy."""
        self.settings.horizontal = not self.settings.horizontal
        self.settings.save()
        self.status = "Układ paneli: poziomy (góra/dół)." if self.settings.horizontal else "Układ paneli: pionowy (lewo/prawo)."

    def quick_cd(self):
        """MC Alt+C: szybkie przejście do katalogu (obsługuje ~ i zmienne %ENV%)."""
        vals = self.form("Quick cd (Alt+C)", [("Katalog:", str(self.panel.path or ""))], width=80)
        if not vals or not vals[0].strip():
            return
        raw = os.path.expandvars(os.path.expanduser(vals[0].strip().strip('"')))
        target = Path(raw)
        if not target.is_absolute() and self.panel.path:
            target = (self.panel.path / target).resolve()
        if target.is_dir():
            self.panel.load(target)
        else:
            self.status = f"Nie ma takiego katalogu: {target}"

    def step_history(self, step: int):
        if not self.panel.go_history(step):
            self.status = "Brak dalszej historii katalogów w tym kierunku."

    def show_dir_history(self):
        hist = self.panel.dir_history
        if not hist:
            self.status = "Historia katalogów tego panelu jest pusta."
            return
        rows = [f"{'→ ' if i == self.panel.history_pos else '  '}{p}" for i, p in enumerate(hist)]
        key, idx = self.pick("Historia katalogów panelu (Alt+Y / Alt+U)", lambda: rows,
                             [("Enter", "Otwórz"), ("Esc", "Zamknij")],
                             index=max(0, self.panel.history_pos), keep_end=True)
        if key == "ENTER":
            self.panel.history_pos = idx
            self.panel.load(hist[idx], record_history=False)

    def mark_same_extension(self):
        count = self.panel.mark_same_ext()
        self.status = f"Zaznaczono plików z tym samym rozszerzeniem: +{count}"

    def redraw_screen(self):
        self.screen.shown = [None] * self.screen.height
        self.status = "Odświeżono ekran."

    def save_config_now(self):
        self.remember()
        self.status = "Zapisano konfigurację."

    def add_current_favorite(self):
        if self.panel.path and not self.panel.is_virtual:
            s = str(self.panel.path)
            if s not in self.settings.favorites:
                self.settings.favorites.append(s)
                self.settings.save()
                self.status = f"Dodano do ulubionych (Hotlist): {s}"
            else:
                self.status = "Ten katalog jest już w ulubionych."

    def choose_theme(self):
        keys = list(mc_themes.THEME_NAMES)
        idx = keys.index(self.theme.name) if self.theme.name in keys else 0
        key, sel = self.pick("Motyw kolorystyczny (Theme)",
                             lambda: [f"{mc_themes.THEME_NAMES[k]}" + ("  ✓" if k == self.theme.name else "") for k in keys],
                             [("Enter", "Wybierz"), ("Esc", "Anuluj")], index=idx, width=54)
        if key == "ENTER":
            self.theme.set(keys[sel])
            self.settings.theme = keys[sel]
            self.settings.save()
            self.screen.shown = [None] * self.screen.height
            self.status = f"Motyw: {mc_themes.THEME_NAMES[keys[sel]]}"

    def toggle_type_colors(self):
        self.settings.color_by_type = not self.settings.color_by_type
        self.settings.save()
        self.status = "Kolorowanie wg typów plików: WŁ." if self.settings.color_by_type else "Kolorowanie wg typów: WYŁ."

    def toggle_git_status(self):
        self.settings.git_status = not self.settings.git_status
        self.settings.save()
        self.refresh()
        self.status = "Status Git w panelach: WŁ." if self.settings.git_status else "Status Git: WYŁ."

    def choose_panel_sort(self, side: int):
        """Niezależne sortowanie wybranego panelu (lewego lub prawego)."""
        panel = self.panels[side]
        keys = list(SORTS)
        cur_s, cur_r = panel.sort_by, panel.sort_reverse
        key, index = self.pick(
            f"Sortowanie ({'Lewy' if side == 0 else 'Prawy'} panel)",
            lambda: [f"{label}{(' ↑' if cur_r else ' ↓') if name == cur_s else ''}" for name, label in SORTS.items()],
            [("Enter", "Wybierz"), ("Esc", "Zamknij")],
            index=keys.index(cur_s), width=52,
        )
        if key == "ENTER":
            panel.panel_reverse = (not cur_r) if keys[index] == cur_s else False
            panel.panel_sort = keys[index]
            panel.refresh()

    def set_panel_filter(self, side: int):
        panel = self.panels[side]
        vals = self.form("Filtr widoku panelu (puste = wyłącz)",
                         [("Maska (np. *.py;*.md):", panel.file_filter)], width=64)
        if vals is not None:
            panel.file_filter = vals[0].strip()
            panel.refresh()
            self.status = f"Filtr panelu: {panel.file_filter or 'wyłączony'}"

    # --- Diff, Compare, Sync -------------------------------------------------

    def compare_directories_ui(self):
        """MC Ctrl+X D: porównuje katalogi w obu panelach i zaznacza różnice."""
        if not self.real_directory(self.panels[0]) or not self.real_directory(self.panels[1]):
            return
        modes = [("quick", "Szybkie (rozmiar i data modyfikacji)"),
                 ("size", "Tylko rozmiar plików"),
                 ("thorough", "Dokładne (porównanie zawartości SHA-256)")]
        key, idx = self.pick("Porównaj katalogi (Ctrl+X D)", lambda: [m[1] for m in modes],
                             [("Enter", "Porównaj"), ("Esc", "Anuluj")], width=60)
        if key != "ENTER":
            return
        mode = modes[idx][0]
        res = self.work("Porównywanie", self.panels[0].path.name,
                        lambda tick: mc_diff.compare_directories(self.panels[0].path, self.panels[1].path, mode, tick))
        if res:
            ml, mr, summary = res
            self.panels[0].marked = ml
            self.panels[1].marked = mr
            self.status = summary

    def diff_files_ui(self):
        """MC Ctrl+X V (mcdiff): wizualne porównanie pliku z aktywnego i drugiego panelu."""
        e1, e2 = self.panel.current, self.other.current
        p1 = self.panel.entry_path(e1) if (e1 and not e1.is_dir) else None
        p2 = self.other.entry_path(e2) if (e2 and not e2.is_dir) else None
        if not p1 or not p1.is_file():
            self.status = "Ustaw kursor na pliku w aktywnym panelu."
            return
        # Jeśli w drugim panelu jest plik o tej samej nazwie, a kursor stoi na katalogu/.., dopasuj go!
        if (not p2 or not p2.is_file()) and self.other.path and (self.other.path / p1.name).is_file():
            p2 = self.other.path / p1.name
        if not p2 or not p2.is_file():
            self.status = "W drugim panelu wybierz plik do porównania."
            return
        mc_diff.run_diff_viewer(self, p1, p2)
        self.refresh()

    def sync_directories_ui(self):
        if not self.real_directory(self.panels[0]) or not self.real_directory(self.panels[1]):
            return
        mc_diff.run_sync_dialog(self, self.panels[0].path, self.panels[1].path)

    # --- Linki, Atrybuty, ADS, Split, Encrypt, Shred -------------------------

    def create_link_ui(self, kind: str):
        """MC Ctrl+X S (symlink) / Ctrl+X L (hardlink lub NTFS Junction)."""
        if not self.real_directory(self.panel) or not self.real_directory(self.other):
            return
        entry = self.panel.current
        if not entry or entry.name == "..":
            self.status = "Ustaw kursor na pliku lub katalogu docelowym."
            return
        target = self.panel.path / entry.name
        is_junc = kind == "hardlink" and target.is_dir()
        label = "NTFS Junction" if is_junc else ("Symlink" if kind == "symlink" else "Twardy link (Hardlink)")
        vals = self.form(f"Utwórz {label}", [
            ("Cel:", str(target)),
            ("Nazwa łącza w drugim panelu:", entry.name),
        ], width=78)
        if not vals or not vals[1].strip():
            return
        link_p = self.other.path / vals[1].strip()
        try:
            if kind == "symlink":
                mc_tools.create_symlink(link_p, target)
            elif is_junc:
                mc_tools.create_junction(link_p, target)
            else:
                mc_tools.create_hardlink(link_p, target)
            self.refresh()
            self.other.select(link_p.name)
            self.status = f"Utworzono {label}: {link_p.name}"
        except (OSError, ValueError) as exc:
            self.status = f"Błąd tworzenia łącza: {exc}"

    def edit_attributes_ui(self):
        """MC Ctrl+X C: atrybuty Windows (R/H/S/A), data (touch) oraz strumienie NTFS ADS."""
        if not self.real_directory(self.panel):
            return
        entries = self.panel.selection()
        if not entries:
            self.status = "Najpierw wybierz plik lub katalog."
            return
        first = self.panel.path / entries[0].name
        attrs = mc_tools.get_win_attrs(first)
        streams = mc_tools.list_ads(first)
        yes = {True: "tak", False: "nie"}
        cur_dt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(first.stat().st_mtime))
        vals = self.form(
            f"Atrybuty i NTFS ADS ({len(entries)} poz., ADS: {len(streams)})",
            [
                ("Tylko do odczytu (R) [tak/nie]:", yes[attrs["R"]]),
                ("Ukryty (H) [tak/nie]:", yes[attrs["H"]]),
                ("Systemowy (S) [tak/nie]:", yes[attrs["S"]]),
                ("Archiwalny (A) [tak/nie]:", yes[attrs["A"]]),
                ("Data modyfikacji (YYYY-MM-DD HH:MM:SS lub 'teraz'):", cur_dt),
                ("Odblokuj Zone.Identifier (usuń ADS) [tak/nie]:", "nie"),
            ],
            note=lambda _: ("Strumienie ADS: " + ", ".join(s[0] for s in streams[:4])) if streams else "Brak alternatywnych strumieni NTFS ADS.",
            width=82,
        )
        if not vals:
            return
        new_flags = {k: vals[i].strip().lower().startswith("t") for i, k in enumerate(("R", "H", "S", "A"))}
        dt_str = vals[4].strip()
        new_ts = None
        if dt_str.lower() == "teraz":
            new_ts = time.time()
        elif dt_str != cur_dt:
            try:
                new_ts = time.mktime(time.strptime(dt_str, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                self.status = "Zły format daty (oczekiwano YYYY-MM-DD HH:MM:SS)."
                return
        do_unblock = vals[5].strip().lower().startswith("t")
        for e in entries:
            p = self.panel.path / e.name
            try:
                mc_tools.set_win_attrs(p, new_flags)
                if new_ts is not None:
                    mc_tools.touch_file(p, new_ts)
                if do_unblock:
                    mc_tools.unblock_file(p)
            except OSError as exc:
                self.status = f"Błąd: {exc}"
                return
        self.refresh()
        self.status = f"Zaktualizowano atrybuty dla {len(entries)} poz."

    def split_combine_ui(self):
        if not self.real_directory(self.panel) or not self.real_directory(self.other):
            return
        entry = self.panel.current
        if not entry or entry.is_dir:
            self.status = "Ustaw kursor na pliku."
            return
        src = self.panel.path / entry.name
        ch = self.dialog("Dzielenie / Łączenie plików", [shorten(src.name)],
                         ["Podziel plik (Split)", "Połącz części (.001)", "Anuluj"])
        if ch == 0:
            vals = self.form("Podziel plik", [("Rozmiar części w MB (np. 100):", "100")], width=56)
            if vals and vals[0].strip().isdigit():
                chunk = int(vals[0].strip()) * MB
                parts = self.work("Dzielenie", src.name,
                                  lambda tick: mc_tools.split_file(src, self.other.path, chunk, tick))
                if parts is not None:
                    self.refresh()
                    self.status = f"Podzielono na {len(parts)} części w drugim panelu."
        elif ch == 1:
            try:
                out = self.work("Łączenie", src.name,
                                lambda tick: mc_tools.combine_files(src, self.other.path, tick))
                if out is not None:
                    self.refresh()
                    self.other.select(out.name)
                    self.status = f"Połączono w plik: {out.name}"
            except (OSError, ValueError) as exc:
                self.status = str(exc)

    def encrypt_decrypt_ui(self):
        if not self.real_directory(self.panel):
            return
        entry = self.panel.current
        if not entry or entry.is_dir:
            self.status = "Ustaw kursor na pliku."
            return
        src = self.panel.path / entry.name
        is_enc = src.name.lower().endswith(".enc")
        vals = self.form("Deszyfrowanie pliku" if is_enc else "Szyfrowanie pliku hasłem", [
            ("Hasło:", "", True),
            ("Plik wynikowy:", src.name[:-4] if is_enc else src.name + ".enc"),
        ], width=70)
        if not vals or not vals[0]:
            return
        dst = self.panel.path / vals[1].strip()
        try:
            if is_enc:
                self.work("Deszyfrowanie", src.name, lambda tick: mc_tools.decrypt_file(src, dst, vals[0], tick))
            else:
                self.work("Szyfrowanie", src.name, lambda tick: mc_tools.encrypt_file(src, dst, vals[0], tick))
            self.refresh()
            self.panel.select(dst.name)
            self.status = f"Zapisano: {dst.name}"
        except (OSError, ValueError) as exc:
            self.status = f"Błąd: {exc}"

    def shred_ui(self):
        if not self.real_directory(self.panel):
            return
        entries = self.panel.selection()
        if not entries:
            return
        if self.dialog("Bezpieczne niszczenie (Shred 3x)", [
            f"Liczba pozycji: {len(entries)}", "",
            "UWAGA: dane zostaną 3-krotnie nadpisane losowymi bajtami",
            "i NIE BĘDZIE ich można odzyskać!"
        ], ["Anuluj", "Zniszcz bezpowrotnie"], error=True) != 1:
            return
        for e in entries:
            p = self.panel.path / e.name
            self.work("Niszczenie (Shred)", e.name, lambda tick, path=p: mc_tools.shred_file(path, 3, tick))
        self.refresh()
        self.status = f"Bezpiecznie zniszczono: {len(entries)}"

    # --- Zdalne VFS, Kosz VFS, Archiwa ---------------------------------------

    def connect_remote_vfs(self, side: int):
        """Połączenie ze zdalnym VFS: FTP / FTPS / SFTP / WebDAV / SMB."""
        vals = self.form("Połącz zdalny system plików (VFS)", [
            ("Adres (ftp://, ftps://, sftp://, webdavs:// lub \\\\serwer\\udział):", "ftp://"),
            ("Użytkownik (opcjonalnie):", ""),
            ("Hasło (opcjonalnie):", "", True),
        ], width=84)
        if not vals or not vals[0].strip():
            return
        uri = vals[0].strip()
        if uri.startswith("\\\\"):
            target = Path(uri)
            if target.is_dir():
                self.panels[side].load(target)
            else:
                self.status = f"Nie można otworzyć udziału sieciowego: {uri}"
            return
        if (vals[1] or vals[2]) and "@" not in uri:
            parts = urllib.parse.urlsplit(uri)
            creds = urllib.parse.quote(vals[1], safe="")
            if vals[2]:
                creds += ":" + urllib.parse.quote(vals[2], safe="")
            uri = urllib.parse.urlunsplit((parts.scheme, f"{creds}@{parts.netloc}", parts.path or "/", "", ""))
        try:
            prov, rpath = self.vfs_manager.open(uri)
            self.panels[side].open_vfs(prov, rpath, self.panels[side].path, None)
            self.status = f"Połączono: {prov.label}"
        except (OSError, ValueError) as exc:
            self.status = f"Błąd połączenia VFS: {exc}"

    def open_recycle_vfs(self, side: int):
        """Otwiera Kosz Windows jako wirtualny panel (recycle://)."""
        prov, _ = self.vfs_manager.open("recycle://")
        self.panels[side].open_vfs(prov, "", self.panels[side].path, None)
        self.status = "Kosz Windows (F5/Enter = przywróć, F8 = usuń trwale)"

    def open_registry_vfs(self, side: int):
        """Otwiera Rejestr Windows jako wirtualny panel (reg://, #11)."""
        prov, inner = self.vfs_manager.open("reg://")
        self.panels[side].open_vfs(prov, inner, self.panels[side].path, None)
        self.status = "Rejestr Windows (F3 podgląd, F4 edytuj wartość, F5 eksport .reg, F7 nowy klucz, Alt+F7 szukaj)"

    def edit_registry_value(self, panel: Panel, entry: Entry | None):
        prov = panel.vfs_provider
        if not panel.vfs_inner:
            self.status = "Wejdź najpierw do klucza rejestru."
            return
        default_name = entry.name if (entry and not entry.is_dir and entry.name != "..") else ""
        vals = self.form("Edycja / Nowa wartość Rejestru (F4)", [
            ("Nazwa wartości (puste = Domyślna):", "" if default_name == "(Domyślna)" else default_name),
            ("Typ (REG_SZ / REG_DWORD / REG_QWORD / REG_EXPAND_SZ / REG_BINARY):", "REG_SZ"),
            ("Dane wartości:", ""),
        ], width=84)
        if not vals:
            return
        try:
            prov.set_value(panel.vfs_inner, vals[0], vals[2], vals[1].strip() or "REG_SZ")
            self.refresh()
            self.status = f"Zapisano wartość rejestru: {vals[0] or '(Domyślna)'}"
        except (OSError, ValueError) as exc:
            self.status = f"Błąd zapisu rejestru: {exc}"

    def open_data_tree_vfs(self, side: int):
        """Otwiera plik JSON / XML / TOML pod kursorem jako drzewo VFS (#15)."""
        panel = self.panels[side]
        entry = panel.current
        if not entry or entry.is_dir or panel.path is None or panel.is_virtual:
            self.status = "Ustaw kursor na pliku .json, .xml lub .toml."
            return
        full = panel.path / entry.name
        if not mc_vfs_extra.is_data_tree_file(full):
            self.status = "Obsługiwane formaty drzewa danych: .json, .xml, .toml."
            return
        prov = mc_vfs_extra.DataTreeVFS(full)
        panel.open_vfs(prov, "", panel.path, entry.name)
        self.status = f"Drzewo danych: {entry.name} (Enter = wejdź, F3 = podgląd, F5 = eksport poddrzewa)"

    def enter_or_data_tree(self, panel: Panel):
        """Ctrl+PgDn: wchodzi w katalog, archiwum albo drzewo JSON/XML/TOML."""
        entry = panel.current
        if (entry and not entry.is_dir and panel.path is not None and not panel.is_virtual
                and mc_vfs_extra.is_data_tree_file(panel.path / entry.name)):
            self.open_data_tree_vfs(self.panels.index(panel))
            return
        self.open_entry(panel)

    def find_file_or_registry(self):
        """Alt+F7 / Alt+?: szuka plików na dysku albo kluczy/wartości w Rejestrze Windows."""
        if isinstance(self.panel.vfs_provider, mc_vfs_extra.RegistryVFS):
            if not self.panel.vfs_inner:
                self.status = "Wejdź najpierw do wybranej gałęzi (np. HKEY_CURRENT_USER)."
                return
            vals = self.form("Szukaj w Rejestrze Windows", [("Szukana fraza:", "")], width=68)
            if not vals or not vals[0].strip():
                return
            hits = self.panel.vfs_provider.search(self.panel.vfs_inner, vals[0].strip())
            k, i = self.pick(f"Wyniki w Rejestrze: {len(hits)}", lambda: hits,
                             [("Enter", "Przejdź"), ("Esc", "Zamknij")], width=102,
                             empty="Nie znaleziono pasujących wpisów w Rejestrze.")
            if k == "ENTER" and hits:
                chosen = hits[i]
                folder, _, item_name = chosen.rpartition("/")
                try:
                    self.panel.open_vfs(self.panel.vfs_provider, chosen)
                except OSError:
                    self.panel.open_vfs(self.panel.vfs_provider, folder)
                    self.panel.select(item_name)
            return
        mc_search.run_find_file(self)

    def basket_add_selection(self):
        """Dodaje zaznaczone pliki/katalogi z aktywnego panelu do Koszyka plików (#17)."""
        entries = self.panel.selection()
        if not entries:
            self.status = "Najpierw wybierz lub zaznacz plik."
            return
        paths = [p for e in entries if (p := self.panel.entry_path(e)) is not None and os.path.lexists(p)]
        added = self.basket.add(paths)
        self.status = f"Dodano do Koszyka: +{added} (razem w koszyku: {len(self.basket)}, Ctrl+X G = otwórz)"

    def open_sql_console(self):
        """Otwiera interaktywną konsolę SQL dla pliku SQLite pod kursorem (#25)."""
        panel = self.panel
        if isinstance(panel.vfs_provider, mc_vfs.SQLiteVFS):
            mc_sys.run_sql_console_ui(self, panel.vfs_provider.db_path)
            return
        entry = panel.current
        target = panel.entry_path(entry) if (entry and not entry.is_dir) else None
        if not target or not target.is_file():
            self.status = "Ustaw kursor na pliku bazy danych SQLite (.sqlite / .db)."
            return
        mc_sys.run_sql_console_ui(self, target)

    def restore_from_recycle(self, panel: Panel, entries: list[Entry], target_dir: Path | None = None):
        if not isinstance(panel.vfs_provider, mc_vfs.RecycleBinVFS):
            return
        restored = 0
        errs = []
        for e in entries:
            try:
                panel.vfs_provider.restore(e.name, target_dir=target_dir)
                restored += 1
            except OSError as exc:
                errs.append(f"{e.name}: {exc}")
        self.refresh()
        self.status = f"Przywrócono z Kosza: {restored} z {len(entries)}"
        if errs:
            self.dialog("Błędy przywracania", errs[:8], ["OK"], error=True)

    def show_active_vfs(self):
        """MC Ctrl+X A: lista aktywnych połączeń VFS."""
        while True:
            items = self.vfs_manager.active_list()
            key, idx = self.pick("Aktywne połączenia VFS (Ctrl+X A)",
                                 lambda: [f"{label}  ({key_uri})" for key_uri, label in items],
                                 [("Enter", "Otwórz w panelu"), ("DEL", "Rozłącz"), ("Esc", "Zamknij")],
                                 extra=("DEL",), width=84, empty="Brak aktywnych połączeń VFS.")
            if key == "ESC":
                return
            if not items:
                continue
            k_uri, _ = items[idx]
            if key == "DEL":
                self.vfs_manager.close(k_uri)
                self.status = "Rozłączono VFS."
            elif key == "ENTER":
                prov, rpath = self.vfs_manager.open(k_uri)
                self.panel.open_vfs(prov, rpath, self.panel.path, None)
                return

    def unpack_current(self):
        """Alt+F6: rozpakowuje archiwum spod kursora do drugiego panelu (z obsługą hasła ZIP)."""
        panel, other = self.panel, self.other
        if not self.real_directory(panel) or not self.real_directory(other):
            return
        entry = panel.current
        if not entry or entry.is_dir:
            self.status = "Ustaw kursor na pliku archiwum."
            return
        arch = panel.path / entry.name
        low = arch.name.lower()
        if low.endswith(".zip"):
            try:
                tree = zip_tree(arch)
                names = list(tree.get("", ()))
                op = ExtractOperation([arch / n for n in names], other.path,
                                      self.progress_tick("Rozpakowywanie"), self.ask_overwrite)
                op.run()
                if any("hasłem" in e for e in op.errors):
                    vals = self.form("Archiwum zabezpieczone hasłem", [("Hasło ZIP:", "", True)], width=54)
                    if vals and vals[0]:
                        errs = mc_vfs.zip_extract_with_password(arch, names, "", other.path, vals[0])
                        self.refresh()
                        self.status = "Rozpakowano z hasłem." if not errs else f"Błąd hasła: {errs[0]}"
                        return
                self.refresh()
                self.status = f"Rozpakowano: {len(op.completed)} z {len(names)}"
            except OSError as exc:
                self.status = str(exc)
        elif mc_vfs.is_tar_name(low):
            prov = mc_vfs.TarArchiveVFS(arch)
            names = [e.name for e in prov.listdir("")]
            errs = self.work("Rozpakowywanie TAR", arch.name, lambda tick: prov.extract(names, "", other.path, tick))
            self.refresh()
            if errs is not None:
                self.status = "Rozpakowano TAR." if not errs else f"Błędy: {errs[0]}"
        elif mc_vfs.is_single_comp_name(low):
            prov = mc_vfs.SingleCompressedVFS(arch)
            errs = prov.extract([prov.inner_name], "", other.path)
            self.refresh()
            self.status = "Rozpakowano." if not errs else errs[0]
        elif mc_vfs.is_ext_archive_name(low):
            prov = mc_vfs.ExternalArchiveVFS(arch)
            names = [e.name for e in prov.listdir("")]
            errs = prov.extract(names, "", other.path)
            self.refresh()
            self.status = "Rozpakowano." if not errs else errs[0]
        else:
            self.status = "Nieobsługiwany format archiwum."

    def zip_test_ui(self):
        if not self.real_directory(self.panel):
            return
        entry = self.panel.current
        if not entry or not entry.name.lower().endswith(".zip"):
            self.status = "Ustaw kursor na archiwum .zip."
            return
        arch = self.panel.path / entry.name
        try:
            bad = self.work("Testowanie ZIP", arch.name, lambda _t: mc_vfs.zip_test_integrity(arch))
            if bad is None:
                self.dialog("Test archiwum ZIP", [arch.name, "", "Archiwum jest w 100% poprawne (CRC OK)."], ["OK"])
            else:
                self.dialog("Uszkodzone archiwum ZIP", [arch.name, "", f"Pierwszy uszkodzony plik: {bad}"], ["OK"], error=True)
        except Exception as exc:
            self.dialog("Błąd archiwum", [str(exc)], ["OK"], error=True)

    # --- Zaawansowane funkcje Downloadera ------------------------------------

    def download_pattern_ui(self):
        if not self.real_directory(self.panel):
            return
        vals = self.form("Pobieranie według wzorca zakresowego", [
            ("Wzorzec (np. https://host/plik_[001-010].zip):", ""),
        ], width=84)
        if vals and vals[0].strip():
            urls = mc_tools.expand_url_pattern(vals[0].strip())
            self.add_list("\n".join(urls))

    def harvest_html_ui(self):
        if not self.real_directory(self.panel):
            return
        vals = self.form("Harvester linków ze strony HTML", [
            ("Adres strony (HTTP/HTTPS):", ""),
            ("Filtr rozszerzeń (np. .zip;.iso;.pdf lub puste = wszystkie):", ""),
        ], width=84)
        if not vals or not vals[0].strip():
            return
        try:
            url = normalize_url(vals[0].strip())
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MC++/2.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                html_text = resp.read(8 * MB).decode("utf-8", "replace")
            links = mc_tools.harvest_html_links(html_text, url, vals[1].strip())
            if not links:
                self.status = "Nie znaleziono pasujących linków na stronie."
                return
            self.add_list("\n".join(links))
        except Exception as exc:
            self.status = f"Błąd pobierania strony: {exc}"

    def download_ext_ui(self):
        if not self.real_directory(self.panel):
            return
        tools = mc_tools.detect_external_downloaders()
        if not tools:
            self.dialog("Zewnętrzne narzędzia (yt-dlp / aria2c)", [
                "Nie znaleziono yt-dlp ani aria2c w PATH.", "",
                "Zainstaluj np. 'winget install yt-dlp.yt-dlp' lub 'winget install aria2.aria2',",
                "aby pobierać wideo/audio i torrenty/magnet bezpośrednio stąd."
            ], ["OK"])
            return
        names = list(tools)
        k, idx = self.pick("Wybierz narzędzie zewnętrzne", lambda: [f"{n}  ({tools[n]})" for n in names],
                           [("Enter", "Wybierz"), ("Esc", "Anuluj")], width=74)
        if k != "ENTER":
            return
        tool = names[idx]
        vals = self.form(f"Pobierz przez {tool}", [("URL / link magnet:", "")], width=82)
        if vals and vals[0].strip():
            cmd = f'{tool} "{vals[0].strip()}"'
            self.run_command(cmd)

    def toggle_clipboard_watch(self):
        self.settings.clipboard_watch = not self.settings.clipboard_watch
        self.settings.save()
        self.status = "Monitor schowka (URL): WŁ." if self.settings.clipboard_watch else "Monitor schowka: WYŁ."

    def toggle_auto_extract(self):
        self.settings.auto_extract = not self.settings.auto_extract
        self.settings.save()
        self.status = "Auto-rozpakowywanie po pobraniu: WŁ." if self.settings.auto_extract else "Auto-rozpakowywanie: WYŁ."

    def manage_download_rules(self):
        rules = self.settings.download_rules
        idx = 0
        while True:
            key, idx = self.pick(
                "Reguły katalogów dla pobranych plików",
                lambda: [f"{r['mask']:<20} →  {r['dir']}" for r in rules],
                [("Insert", "Dodaj"), ("DEL", "Usuń"), ("Esc", "Zamknij")],
                index=idx, extra=("INSERT", "DEL"), width=84,
                empty="Insert dodaje regułę, np. *.iso → D:\\ISO",
            )
            if key == "ESC":
                return
            if key == "INSERT":
                vals = self.form("Nowa reguła", [
                    ("Maska (np. *.iso):", "*.iso"),
                    ("Katalog docelowy:", str(self.panel.path or "")),
                ], width=76)
                if vals and vals[0].strip() and vals[1].strip():
                    rules.append({"mask": vals[0].strip(), "dir": vals[1].strip()})
                    self.settings.save()
            elif key == "DEL" and rules:
                del rules[idx]
                self.settings.save()

    # --- Wiersz poleceń, Schowek i Trwały Subshell (Ctrl+O) ------------------

    def insert_tagged_names(self):
        entries = self.panel.selection()
        if not entries:
            return
        joined = " ".join(f'"{e.name}"' if re.search(r"[\s&()';,]", e.name) else e.name for e in entries)
        self.command.insert(joined + " ")

    def insert_panel_path(self, panel: Panel):
        if panel.path and not panel.is_virtual:
            s = str(panel.path)
            self.command.insert((f'"{s}"' if " " in s else s) + " ")

    def copy_path_to_clipboard(self):
        entry = self.panel.current
        if entry and entry.name != "..":
            p = self.panel.entry_path(entry)
            if p:
                mc_editor.write_clipboard(str(p))
                self.status = f"Skopiowano ścieżkę: {shorten(str(p), 60)}"

    def open_subshell_or_output(self):
        """MC Ctrl+O: uruchamia trwałą powłokę (Subshell) z synchronizacją CWD, lub ekran wyników."""
        cwd = self.command_directory()
        if isinstance(self.console, Console) and cwd and cwd.is_dir():
            ch = self.dialog("Powłoka (Ctrl+O)", [
                f"Katalog: {cwd}", "",
                "Trwała powłoka utrzymuje zmienne i synchronizuje katalog po 'exit'.",
            ], ["Ekran wyników", "Trwały PowerShell", "Trwały CMD", "Anuluj"])
            if ch in (None, 3):
                return
            if ch in (1, 2):
                self.outside = self.busy = True
                self.console.suspend()
                try:
                    new_cwd = self.subshell.run_interactive("ps" if ch == 1 else "cmd", cwd)
                finally:
                    self.outside = self.busy = False
                    self.console.resume()
                    self.screen.shown = [None] * self.screen.height
                if new_cwd and new_cwd.is_dir():
                    self.panel.load(new_cwd)
                self.refresh()
                return
        self.show_output()

    # --- Rozszerzenia Mapy Dysku (Top50, Puste katalogi, Wg typu) ------------

    def _disk_map_top_files(self, root: str):
        found: list[tuple[int, str]] = []
        for dirpath, _, files in os.walk(root):
            for fname in files:
                full = os.path.join(dirpath, fname)
                try:
                    found.append((os.path.getsize(full), full))
                except OSError:
                    continue
        found.sort(reverse=True)
        top50 = found[:50]
        k, i = self.pick("Top 50 największych plików",
                         lambda: [f"{human_size(sz):>11}  {''.join(fit(p, 82, keep_end=True))}" for sz, p in top50],
                         [("Enter", "Pokaż w panelu"), ("Esc", "Zamknij")], width=102)
        if k == "ENTER" and top50:
            p = Path(top50[i][1])
            self.panel.load(p.parent, select=p.name)

    def _disk_map_empty_dirs(self, root: str):
        empties: list[str] = []
        for dirpath, dirs, files in os.walk(root):
            if not dirs and not files and dirpath != root:
                empties.append(dirpath)
        k, i = self.pick(f"Puste katalogi ({len(empties)})", lambda: empties,
                         [("Enter", "Otwórz"), ("F8", "Usuń wszystkie"), ("Esc", "Zamknij")],
                         extra=("F8",), width=96, empty="Brak pustych katalogów.")
        if k == "ENTER" and empties:
            self.panel.load(Path(empties[i]))
        elif k == "F8" and empties:
            if self.dialog("Usuń puste katalogi", [f"Usunąć {len(empties)} pustych katalogów?"],
                           ["Usuń", "Anuluj"]) == 0:
                for dpath in empties:
                    try:
                        os.rmdir(dpath)
                    except OSError:
                        pass
                self.refresh()

    def _disk_map_by_ext(self, root: str):
        totals: dict[str, list[int]] = {}
        for dirpath, _, files in os.walk(root):
            for fname in files:
                ext = os.path.splitext(fname.lower())[1] or "(brak)"
                try:
                    sz = os.path.getsize(os.path.join(dirpath, fname))
                except OSError:
                    continue
                rec = totals.setdefault(ext, [0, 0])
                rec[0] += sz
                rec[1] += 1
        ordered = sorted(totals.items(), key=lambda x: -x[1][0])
        self.pick("Zajętość dysku według rozszerzeń",
                  lambda: [f"{ext:<14} {human_size(sz):>12}   ({cnt} plików)" for ext, (sz, cnt) in ordered],
                  [("Esc", "Zamknij")], width=66)


def main() -> int:
    if sys.platform != "win32":
        print("Program działa tylko w systemie Windows.")
        return 1
    settings = Settings.load(config_dir() / "settings.json")
    remembered = settings.left if settings.left and Path(settings.left).is_dir() else os.getcwd()
    start = Path(sys.argv[1] if len(sys.argv) > 1 else remembered).resolve()
    if not start.is_dir():
        print(f"Nie ma takiego katalogu: {start}")
        return 1
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)  # Ctrl+Pause nie może ubić programu
    try:
        with Console() as console:
            App(console, start, settings).run()
    except (RuntimeError, PermissionError) as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
