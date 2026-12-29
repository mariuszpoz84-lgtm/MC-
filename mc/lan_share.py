"""Pomysł #4: Jednoklikowy serwer HTTP/WebDAV do udostępniania katalogu w sieci LAN
z opcjonalnym hasłem, podglądem aktywnych pobrań/logu oraz kodem QR w znakach Unicode.
"""

from __future__ import annotations

import base64
import html
import http.server
import mimetypes
import os
import shutil
import socket
import socketserver
import threading
import time
import urllib.parse
from collections import deque
from pathlib import Path


# =============================================================================
#  Generator kodów QR (ISO/IEC 18004, tryb Byte, korekcja L, wersje 1-6)
#  Czysty Python, zero zewnętrznych zależności!
# =============================================================================

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf():
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf()


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor:
            for j, g in enumerate(gen):
                rem[i + j] ^= _gf_mul(g, factor)
    return rem[len(data):]


# (wersja, pojemność_bajtów_L, total_data_cw, ec_per_block, num_blocks, align_coords)
_QR_SPECS = [
    (1, 17, 19, 7, 1, []),
    (2, 32, 34, 10, 1, [6, 18]),
    (3, 53, 55, 15, 1, [6, 22]),
    (4, 78, 80, 20, 1, [6, 26]),
    (5, 106, 108, 26, 1, [6, 30]),
    (6, 134, 136, 18, 2, [6, 34]),
]

# Prekomputowane 15-bitowe ciągi formatu dla ECC L (01) i masek 0..7 (z maską XOR 0x5412)
_FORMAT_BITS_L = [
    0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976
]


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Koduje tekst (np. URL LAN) w macierz QR (True = czarny moduł)."""
    payload = text.encode("utf-8")
    spec = next((s for s in _QR_SPECS if len(payload) <= s[1]), None)
    if spec is None:
        payload = payload[:_QR_SPECS[-1][1]]
        spec = _QR_SPECS[-1]
    version, _, data_cw, ec_len, num_blocks, aligns = spec
    size = 17 + 4 * version

    # Strumień bitów: tryb Byte (0100), długość (8 bitów), dane, terminator
    bits: list[int] = [0, 1, 0, 0]
    for b in range(7, -1, -1):
        bits.append((len(payload) >> b) & 1)
    for byte in payload:
        for b in range(7, -1, -1):
            bits.append((byte >> b) & 1)
    max_bits = data_cw * 8
    bits.extend([0] * min(4, max_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        codewords.append(v)
    pad = [0xEC, 0x11]
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pad[pi % 2])
        pi += 1

    # Podział na bloki i kody korekcji Reed-Solomon
    blk_len = data_cw // num_blocks
    data_blocks = [codewords[i * blk_len:(i + 1) * blk_len] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(blk, ec_len) for blk in data_blocks]
    interleaved: list[int] = []
    for i in range(blk_len):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ec_len):
        for ec in ec_blocks:
            interleaved.append(ec[i])

    # Rysowanie wzorców funkcyjnych
    mat = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool):
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            func[r][c] = True

    def finder(r0: int, c0: int):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    on = (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4))
                else:
                    on = False
                set_func(r, c, on)

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)

    # Linie taktowania (timing patterns)
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Wzorce wyrównania (alignment)
    for ar in aligns:
        for ac in aligns:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_func(ar + dr, ac + dc, max(abs(dr), abs(dc)) != 1)

    # Rezerwacja obszarów formatu + dark module
    for i in range(9):
        if not func[8][i]:
            set_func(8, i, False)
        if not func[i][8]:
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)
    set_func(size - 8, 8, True)

    # Wpisanie bitów danych zygzakiem
    all_bits = [(cw >> b) & 1 for cw in interleaved for b in range(7, -1, -1)]
    bi = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows_iter = range(size - 1, -1, -1) if up else range(size)
        for r in rows_iter:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    val = bool(all_bits[bi]) if bi < len(all_bits) else False
                    bi += 1
                    # Maska 0: (r + c) % 2 == 0
                    mat[r][c] = val ^ ((r + c) % 2 == 0)
        col -= 2
        up = not up

    # Wpisanie formatu (ECC L, Maska 0)
    fmt = _FORMAT_BITS_L[0]
    for i in range(6):
        mat[8][i] = bool((fmt >> (14 - i)) & 1)
    mat[8][7] = bool((fmt >> 8) & 1)
    mat[8][8] = bool((fmt >> 7) & 1)
    mat[7][8] = bool((fmt >> 6) & 1)
    for i in range(6):
        mat[5 - i][8] = bool((fmt >> (5 - i)) & 1)
    for i in range(8):
        mat[8][size - 8 + i] = bool((fmt >> (7 - i)) & 1)
    for i in range(7):
        mat[size - 1 - i][8] = bool((fmt >> (14 - i)) & 1)

    return mat


def render_qr_unicode(text: str, border: int = 2) -> list[str]:
    """Renderuje kod QR przy użyciu półbloków Unicode (▀ ▄ █ spacja) — 2 wiersze QR = 1 wiersz konsoli."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    full = [[False] * (n + 2 * border) for _ in range(border)]
    for row in mat:
        full.append([False] * border + row + [False] * border)
    full.extend([[False] * (n + 2 * border) for _ in range(border)])

    # W terminalu ciemnym biały blok (█) to jasne tło, spacja to ciemny moduł QR (odwrócony kontrast jest czytelniejszy!)
    lines: list[str] = []
    for y in range(0, len(full), 2):
        top = full[y]
        bot = full[y + 1] if y + 1 < len(full) else [False] * len(top)
        chars = []
        for t, b in zip(top, bot):
            # True = czarny piksel QR (puste/ciemne w terminalu), False = białe tło QR (pełny blok █)
            if not t and not b:
                chars.append("█")
            elif not t and b:
                chars.append("▀")
            elif t and not b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return lines


# =============================================================================
#  Wielowątkowy serwer HTTP + podstawowy WebDAV do udostępniania katalogu w LAN
# =============================================================================

def detect_lan_ip() -> str:
    """Wykrywa lokalny adres IP komputera w sieci LAN (fallback 127.0.0.1)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class LANShareServer:
    """Udostępnia wskazany katalog przez HTTP + podstawowy WebDAV w sieci LAN."""

    def __init__(self, root: Path, port: int = 8080, password: str = "", allow_upload: bool = False):
        self.root = root.resolve()
        self.port = port
        self.password = password
        self.allow_upload = allow_upload
        self.logs: deque[str] = deque(maxlen=200)
        self.active_transfers = 0
        self.total_bytes = 0
        self._lock = threading.Lock()
        self._server: _ThreadedHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.ip = detect_lan_ip()

    @property
    def url(self) -> str:
        return f"http://{self.ip}:{self.port}/"

    @property
    def running(self) -> bool:
        return self._server is not None

    def _log(self, msg: str):
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            self.logs.append(f"[{stamp}] {msg}")

    def start(self):
        if self._server is not None:
            return
        share = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _check_auth(self) -> bool:
                if not share.password:
                    return True
                auth = self.headers.get("Authorization", "")
                if auth.startswith("Basic "):
                    try:
                        decoded = base64.b64decode(auth[6:]).decode("utf-8", "replace")
                        _, _, pwd = decoded.partition(":")
                        if pwd == share.password:
                            return True
                    except Exception:
                        pass
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="MC++ LAN Share"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False

            def _resolve(self) -> Path | None:
                rel = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path).lstrip("/")
                target = (share.root / Path(*[p for p in rel.split("/") if p and p not in (".", "..")])).resolve()
                if target != share.root and share.root not in target.parents:
                    return None
                return target

            def do_OPTIONS(self):
                self.send_response(200)
                self.send_header("Allow", "OPTIONS, GET, HEAD, PROPFIND" + (", PUT, MKCOL, DELETE" if share.allow_upload else ""))
                self.send_header("DAV", "1")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_PROPFIND(self):
                if not self._check_auth():
                    return
                target = self._resolve()
                if not target or not target.exists():
                    self.send_error(404)
                    return
                items = [target]
                if target.is_dir() and self.headers.get("Depth", "1") != "0":
                    try:
                        items.extend(sorted(target.iterdir(), key=lambda p: p.name.casefold()))
                    except OSError:
                        pass
                parts = ['<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">']
                for p in items:
                    rel = "/" + p.relative_to(share.root).as_posix() if p != share.root else "/"
                    if p.is_dir() and not rel.endswith("/"):
                        rel += "/"
                    href = urllib.parse.quote(rel, safe="/")
                    if p.is_dir():
                        prop = "<D:resourcetype><D:collection/></D:resourcetype>"
                    else:
                        sz = p.stat().st_size if p.exists() else 0
                        prop = f"<D:resourcetype/><D:getcontentlength>{sz}</D:getcontentlength>"
                    parts.append(f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>{prop}</D:prop>"
                                 f"<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")
                parts.append("</D:multistatus>")
                body = "".join(parts).encode("utf-8")
                self.send_response(207)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                share._log(f"{self.client_address[0]} PROPFIND {self.path}")

            def do_PUT(self):
                if not self._check_auth():
                    return
                if not share.allow_upload:
                    self.send_error(403, "Zapis wyłączony")
                    return
                target = self._resolve()
                if not target:
                    self.send_error(403)
                    return
                length = int(self.headers.get("Content-Length", "0") or "0")
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "wb") as f:
                    rem = length
                    while rem > 0:
                        chunk = self.rfile.read(min(65536, rem))
                        if not chunk:
                            break
                        f.write(chunk)
                        rem -= len(chunk)
                self.send_response(201)
                self.send_header("Content-Length", "0")
                self.end_headers()
                share._log(f"{self.client_address[0]} PUT {target.name} ({length} B)")

            def do_MKCOL(self):
                if not self._check_auth() or not share.allow_upload:
                    self.send_error(403)
                    return
                target = self._resolve()
                if not target:
                    self.send_error(403)
                    return
                target.mkdir(parents=True, exist_ok=True)
                self.send_response(201)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self):
                self._serve_get(head_only=True)

            def do_GET(self):
                self._serve_get(head_only=False)

            def _serve_get(self, head_only: bool):
                if not self._check_auth():
                    return
                target = self._resolve()
                if not target or not target.exists():
                    self.send_error(404)
                    return
                if target.is_dir():
                    rel_title = "/" + target.relative_to(share.root).as_posix() if target != share.root else "/"
                    rows = []
                    if target != share.root:
                        rows.append('<li><a href="../">📁 ..</a></li>')
                    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
                        href = urllib.parse.quote(item.name) + ("/" if item.is_dir() else "")
                        icon = "📁" if item.is_dir() else "📄"
                        sz = "" if item.is_dir() else f" ({item.stat().st_size:,} B)"
                        rows.append(f'<li><a href="{href}">{icon} {html.escape(item.name)}</a>{sz}</li>')
                    page = (
                        f"<!doctype html><html><head><meta charset='utf-8'>"
                        f"<title>LAN Share: {html.escape(rel_title)}</title>"
                        f"<style>body{{font-family:sans-serif;max-width:860px;margin:24px auto;background:#111;color:#eee}}"
                        f"a{{color:#5ff;text-decoration:none}}li{{margin:6px 0}}</style></head>"
                        f"<body><h2>📂 {html.escape(rel_title)}</h2><ul>{''.join(rows)}</ul></body></html>"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(page)
                    share._log(f"{self.client_address[0]} GET {rel_title}")
                    return
                size = target.stat().st_size
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                if head_only:
                    return
                share._log(f"{self.client_address[0]} ↓ {target.name} ({size:,} B)")
                with share._lock:
                    share.active_transfers += 1
                try:
                    with open(target, "rb") as f:
                        while buf := f.read(256 * 1024):
                            self.wfile.write(buf)
                            with share._lock:
                                share.total_bytes += len(buf)
                except OSError:
                    pass
                finally:
                    with share._lock:
                        share.active_transfers -= 1

        self._server = _ThreadedHTTPServer(("0.0.0.0", self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._log(f"Serwer uruchomiony: {self.url} ({self.root})")

    def stop(self):
        if self._server is not None:
            srv, self._server = self._server, None
            srv.shutdown()
            srv.server_close()
            self._log("Serwer zatrzymany.")


def run_lan_share_ui(app):
    """Interaktywne okno serwera LAN HTTP/WebDAV z kodem QR i logiem na żywo."""
    if not app.real_directory(app.panel):
        return
    vals = app.form("Udostępnij katalog w sieci LAN (HTTP + WebDAV)", [
        ("Port TCP (0 = losowy wolny):", "8080"),
        ("Hasło dostępu (puste = bez hasła):", "", True),
        ("Zezwól na zapis WebDAV PUT/MKCOL (tak/nie):", "nie"),
    ], width=78)
    if not vals:
        return
    if not vals[0].strip().isdigit():
        app.status = "Port musi być liczbą (np. 8080)."
        return
    port = int(vals[0].strip())
    allow_upload = vals[2].strip().lower().startswith("t")
    srv = LANShareServer(app.panel.path, port=port, password=vals[1], allow_upload=allow_upload)
    try:
        srv.start()
    except OSError as exc:
        app.status = f"Nie można uruchomić serwera na porcie {port}: {exc}"
        return

    from mc import host
    _h = host()
    fit, human_size = _h.fit, _h.human_size
    qr_lines = render_qr_unicode(srv.url, border=1)
    p = app.theme.palette
    try:
        while True:
            app.draw([("Esc/F10", "Zatrzymaj serwer")])
            w = min(app.screen.width - 4, 112)
            h = min(app.screen.height - 3, max(len(qr_lines) + 6, 22))
            x, y, w = app.open_box(w, h, f"Serwer LAN: {srv.url}", p["DIALOG"])
            qr_w = len(qr_lines[0]) if qr_lines else 0
            # Lewa kolumna: kod QR
            for i, qline in enumerate(qr_lines):
                if y + 2 + i < y + h - 1:
                    app.screen.put(x + 2, y + 2 + i, qline, p["COMMAND"])
            # Prawa kolumna: informacje i log pobrań na żywo
            rx = x + 4 + qr_w
            rw = max(10, x + w - 2 - rx)
            info_lines = [
                f"URL:      {srv.url}",
                f"Katalog:  {srv.root}",
                f"Hasło:    {'TAK (użytkownik dowolny)' if srv.password else 'brak (otwarty)'}",
                f"WebDAV:   {'Odczyt + Zapis' if srv.allow_upload else 'Tylko odczyt'}",
                f"Aktywne:  {srv.active_transfers}   Wysłano: {human_size(srv.total_bytes)}",
                "─" * min(rw, 50),
                "Log połączeń:",
            ]
            with srv._lock:
                recent = list(srv.logs)[-(max(1, h - 10)):]
            for i, line in enumerate(info_lines + recent):
                if y + 2 + i < y + h - 1:
                    app.screen.put(rx, y + 2 + i, fit(line, rw), p["VALUE"] if i < 5 else p["DIALOG"])
            app.screen.flush()
            key = app.read_key(0.3)
            if key in ("ESC", "F10", "CTRL_C", "q", "Q"):
                break
    finally:
        srv.stop()
        app.status = "Serwer LAN zatrzymany."
