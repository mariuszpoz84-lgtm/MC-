"""Rekurencyjne wyszukiwanie plików i treści (Alt+F7 / Alt+?), Panelize (Ctrl+X !),
Fuzzy Finder (Shift+F7) oraz Wyszukiwarka duplikatów (Ctrl+X U).
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SearchResult:
    path: Path
    rel_path: str
    size: int
    mtime: float
    match_line: int | None = None
    match_text: str = ""


def parse_size_filter(expr: str):
    """Parsuje wyrażenie rozmiaru, np. '>10MB', '<=500KB', '=0'. Zwraca predykat (size) -> bool."""
    expr = expr.strip()
    if not expr:
        return lambda _s: True
    m = re.fullmatch(r"(>=|<=|>|<|=)?\s*(\d+(?:\.\d+)?)\s*(b|kb|k|mb|m|gb|g)?", expr, re.IGNORECASE)
    if not m:
        raise ValueError("Filtr rozmiaru: np. >10MB, <500KB, >=1GB")
    op = m.group(1) or ">="
    val = float(m.group(2))
    unit = (m.group(3) or "b").lower()
    mult = {"b": 1, "k": 1024, "kb": 1024, "m": 1024 ** 2, "mb": 1024 ** 2,
            "g": 1024 ** 3, "gb": 1024 ** 3}[unit]
    limit = int(val * mult)
    return {
        ">": lambda s: s > limit,
        ">=": lambda s: s >= limit,
        "<": lambda s: s < limit,
        "<=": lambda s: s <= limit,
        "=": lambda s: s == limit,
    }[op]


def _search_file_content(path: Path, pat: re.Pattern, max_bytes: int = 16 * 1024 * 1024) -> tuple[int, str] | None:
    try:
        if path.stat().st_size > max_bytes:
            return None
        with open(path, "rb") as f:
            sample = f.read(4096)
            if b"\x00" in sample:
                return None  # pomijamy pliki binarne
            rest = f.read()
        data = sample + rest
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1250", "replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if pat.search(line):
                return lineno, line.strip()[:120]
    except OSError:
        return None
    return None


def find_files(root: Path, name_pattern: str = "*", regex_name: bool = False,
               content_pattern: str = "", regex_content: bool = False,
               case_sensitive: bool = False, size_expr: str = "",
               max_age_days: float | None = None, search_archives: bool = False,
               tick=None, limit: int = 5000) -> list[SearchResult]:
    """Rekurencyjnie wyszukuje pliki (i opcjonalnie zawartość / archiwa ZIP)."""
    size_ok = parse_size_filter(size_expr)
    min_mtime = (time.time() - max_age_days * 86400) if max_age_days is not None else None
    flags = 0 if case_sensitive else re.IGNORECASE

    name_pat = None
    globs: list[str] = []
    if regex_name:
        name_pat = re.compile(name_pattern or ".*", flags)
    else:
        globs = [g.strip() for g in (name_pattern or "*").split(";") if g.strip()] or ["*"]

    content_pat = None
    if content_pattern:
        content_pat = re.compile(content_pattern if regex_content else re.escape(content_pattern), flags)

    def name_matches(fname: str) -> bool:
        if name_pat:
            return bool(name_pat.search(fname))
        target = fname if case_sensitive else fname.casefold()
        return any(fnmatch.fnmatchcase(target, g if case_sensitive else g.casefold()) for g in globs)

    results: list[SearchResult] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fname in filenames:
            if len(results) >= limit:
                return results
            scanned += 1
            if tick and scanned % 50 == 0:
                tick(scanned, 0)
            full = Path(dirpath) / fname
            try:
                st = full.stat()
            except OSError:
                continue
            if search_archives and fname.lower().endswith(".zip") and not content_pat:
                try:
                    with zipfile.ZipFile(full) as zf:
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            inner_name = info.filename.rsplit("/", 1)[-1]
                            if name_matches(inner_name) and size_ok(info.file_size):
                                rel = f"{full.relative_to(root).as_posix()}/{info.filename}"
                                results.append(SearchResult(full / Path(*info.filename.split("/")),
                                                            rel, info.file_size, st.st_mtime))
                except (OSError, zipfile.BadZipFile):
                    pass
            if not name_matches(fname):
                continue
            if not size_ok(st.st_size):
                continue
            if min_mtime is not None and st.st_mtime < min_mtime:
                continue
            m_line, m_text = None, ""
            if content_pat:
                hit = _search_file_content(full, content_pat)
                if not hit:
                    continue
                m_line, m_text = hit
            rel = full.relative_to(root).as_posix()
            results.append(SearchResult(full, rel, st.st_size, st.st_mtime, m_line, m_text))
    return results


# =============================================================================
#  Fuzzy Finder (fzf-style - Shift+F7)
# =============================================================================

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "$RECYCLE.BIN", "System Volume Information"}


def fuzzy_score(query: str, text: str) -> int | None:
    """Zwraca wynik dopasowania rozmytego (wyższy = lepszy) albo None gdy nie pasuje."""
    if not query:
        return 0
    q = query.casefold()
    t = text.casefold()
    qi = 0
    score = 0
    prev_match = -2
    for ti, ch in enumerate(t):
        if qi < len(q) and ch == q[qi]:
            score += 10
            if ti == prev_match + 1:
                score += 15  # ciągłe dopasowanie
            if ti == 0 or t[ti - 1] in "/\\_-. ":
                score += 12  # początek słowa / segmentu
            prev_match = ti
            qi += 1
    if qi != len(q):
        return None
    # Preferuj krótsze nazwy i trafienia w samej nazwie pliku
    base = os.path.basename(t)
    if q in base:
        score += 30
    return score - len(t) // 4


def fuzzy_collect(root: Path, limit: int = 12000, tick=None) -> list[str]:
    paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            full = Path(dirpath) / fname
            try:
                paths.append(full.relative_to(root).as_posix())
            except ValueError:
                continue
            if len(paths) >= limit:
                return paths
            if tick and len(paths) % 200 == 0:
                tick(len(paths), 0)
    return paths


# =============================================================================
#  Wyszukiwarka duplikatów (Ctrl+X U)
# =============================================================================

@dataclass
class DuplicateGroup:
    size: int
    sha256: str
    paths: list[Path]

    @property
    def wasted(self) -> int:
        return self.size * (len(self.paths) - 1)


def _quick_hash(path: Path, size: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read(4096))
        if size > 8192:
            f.seek(size - 4096)
            h.update(f.read(4096))
    return h.hexdigest()


def _full_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while data := f.read(1024 * 1024):
            h.update(data)
    return h.hexdigest()


def find_duplicates(roots: list[Path], min_size: int = 1, tick=None) -> list[DuplicateGroup]:
    """3-etapowe szukanie duplikatów: rozmiar -> szybki hash 8KB -> pełny SHA-256."""
    by_size: dict[int, list[Path]] = {}
    seen_real: set[str] = set()
    scanned = 0
    for root in roots:
        for dirpath, _, files in os.walk(root):
            for fname in files:
                full = Path(dirpath) / fname
                key = os.path.normcase(os.path.abspath(full))
                if key in seen_real:
                    continue
                seen_real.add(key)
                try:
                    st = full.stat()
                except OSError:
                    continue
                if st.st_size >= min_size:
                    by_size.setdefault(st.st_size, []).append(full)
                scanned += 1
                if tick and scanned % 100 == 0:
                    tick(scanned, 0)

    candidates = [(sz, paths) for sz, paths in by_size.items() if len(paths) > 1]
    groups: list[DuplicateGroup] = []
    for idx, (sz, paths) in enumerate(candidates):
        if tick:
            tick(idx + 1, len(candidates))
        by_quick: dict[str, list[Path]] = {}
        for p in paths:
            try:
                by_quick.setdefault(_quick_hash(p, sz), []).append(p)
            except OSError:
                continue
        for q_paths in by_quick.values():
            if len(q_paths) < 2:
                continue
            by_full: dict[str, list[Path]] = {}
            for p in q_paths:
                try:
                    by_full.setdefault(_full_hash(p), []).append(p)
                except OSError:
                    continue
            for digest, dup_paths in by_full.items():
                if len(dup_paths) > 1:
                    groups.append(DuplicateGroup(sz, digest, sorted(dup_paths)))
    groups.sort(key=lambda g: g.wasted, reverse=True)
    return groups


# =============================================================================
#  Interfejsy TUI dla wyszukiwania, Panelize, Fuzzy i Duplikatów
# =============================================================================

def run_find_file(app):
    """Okno wyszukiwania plików i treści (Alt+F7 / Alt+?) z funkcją Panelize."""
    panel = app.panel
    if not app.real_directory(panel):
        return
    root = panel.path

    def check(vals):
        if vals[2].strip().lower().startswith("t") and vals[0]:
            re.compile(vals[0])
        if vals[4].strip().lower().startswith("t") and vals[3]:
            re.compile(vals[3])
        parse_size_filter(vals[5])
        if vals[6].strip():
            float(vals[6].strip())

    vals = app.form("Szukaj plików (Find File)", [
        ("Nazwa / maska (np. *.py;*.txt):", "*"),
        ("Katalog startowy:", str(root)),
        ("Regex w nazwie (tak/nie):", "nie"),
        ("Zawartość pliku (grep):", ""),
        ("Regex w treści (tak/nie):", "nie"),
        ("Rozmiar (np. >10MB, <500KB):", ""),
        ("Zmienione w ciągu N dni:", ""),
        ("Szukaj też w ZIP (tak/nie):", "nie"),
    ], check, width=88)
    if not vals:
        return

    search_root = Path(vals[1].strip()) if vals[1].strip() else root
    if not search_root.is_dir():
        app.status = f"Nie ma takiego katalogu: {search_root}"
        return
    max_days = float(vals[6].strip()) if vals[6].strip() else None
    results = app.work(
        "Wyszukiwanie", search_root.name,
        lambda tick: find_files(
            search_root,
            name_pattern=vals[0].strip() or "*",
            regex_name=vals[2].strip().lower().startswith("t"),
            content_pattern=vals[3],
            regex_content=vals[4].strip().lower().startswith("t"),
            size_expr=vals[5],
            max_age_days=max_days,
            search_archives=vals[7].strip().lower().startswith("t"),
            tick=tick,
        ),
    )
    if results is None:
        return
    from mc import host
    _h = host()
    fit, human_size = _h.fit, _h.human_size

    def make_rows():
        out = []
        for r in results:
            extra = f"  :{r.match_line} {r.match_text}" if r.match_line else ""
            out.append(f"{''.join(fit(r.rel_path, 52))} {human_size(r.size):>10}{extra}")
        return out

    index = 0
    while True:
        key, index = app.pick(
            f"Wyniki wyszukiwania: {len(results)} poz.",
            make_rows,
            [("Enter", "Przejdź"), ("P", "Panelize"), ("F3", "Podgląd"), ("F4", "Edytuj"), ("Esc", "Zamknij")],
            index=index, extra=("P", "F3", "F4"), width=112,
            empty="Nie znaleziono pasujących plików.",
        )
        if key == "ESC":
            return
        if not results:
            continue
        item = results[index]
        if key == "P":
            real_paths = [r.path for r in results if r.path.exists()]
            if real_paths:
                panel.set_panelize(f"Wyniki: {vals[0].strip() or '*'} ({len(real_paths)})", real_paths)
                app.status = f"Panelize: {len(real_paths)} pozycji w aktywnym panelu."
            return
        if key == "ENTER":
            if item.path.parent.is_dir():
                panel.load(item.path.parent, select=item.path.name)
            return
        if key == "F3":
            app.view_path(item.path)
        elif key == "F4":
            app.edit_path(item.path)


def run_external_panelize(app):
    """External Panelize (Ctrl+X !) — wynik komendy shella trafia jako lista plików do panelu."""
    panel = app.panel
    if not app.real_directory(panel):
        return
    presets = [
        ("Pliki zmodyfikowane w Git", "git status --porcelain"),
        ("Pliki śledzone przez Git", "git ls-files"),
        ("Pliki .py w drzewie (dir /s /b)", "dir /s /b *.py"),
        ("Największe pliki (PowerShell)", "Get-ChildItem -Recurse -File | Sort-Object Length -Desc | Select-Object -First 50 -Expand FullName"),
        ("Własna komenda...", ""),
    ]
    k, idx = app.pick("External Panelize (Ctrl+X !)", lambda: [f"{a:<38} {b}" for a, b in presets],
                      [("Enter", "Uruchom"), ("Esc", "Anuluj")], width=96)
    if k != "ENTER":
        return
    cmd = presets[idx][1]
    if not cmd:
        vals = app.form("External Panelize", [("Komenda (zwraca ścieżki po jednej w wierszu):", "")], width=84)
        if not vals or not vals[0].strip():
            return
        cmd = vals[0].strip()
    from mc import host
    _h = host()
    detect_shell, shell_command = _h.detect_shell, _h.shell_command
    sh = detect_shell(cmd)
    proc = subprocess.run(shell_command(sh, cmd), cwd=panel.path, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    paths: list[Path] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if cmd.startswith("git status"):
            line = line[3:].strip().strip('"')
        p = Path(line)
        if not p.is_absolute():
            p = panel.path / p
        if p.exists():
            paths.append(p)
    if not paths:
        app.status = "Komenda nie zwróciła żadnych istniejących ścieżek."
        return
    panel.set_panelize(f"Panelize: {cmd[:35]}", paths)
    app.status = f"Panelize: załadowano {len(paths)} pozycji."


def run_fuzzy_finder(app):
    """Szybki Fuzzy Finder plików w stylu fzf (Shift+F7)."""
    panel = app.panel
    if not app.real_directory(panel):
        return
    root = panel.path
    all_paths = app.work("Indeksowanie plików", root.name, lambda tick: fuzzy_collect(root, tick=tick))
    if all_paths is None:
        return

    from mc import host
    _h = host()
    LineEdit, Mouse, fit = _h.LineEdit, _h.Mouse, _h.fit
    edit = LineEdit()
    index = 0
    while True:
        query = edit.text.strip()
        if query:
            scored = []
            for p in all_paths:
                sc = fuzzy_score(query, p)
                if sc is not None:
                    scored.append((sc, p))
            scored.sort(key=lambda x: (-x[0], x[1]))
            matches = [p for _, p in scored[:200]]
        else:
            matches = all_paths[:200]
        index = max(0, min(index, len(matches) - 1))

        screen = app.screen
        app.draw([("Enter", "Przejdź"), ("F3", "Podgląd"), ("F4", "Edytuj"), ("Esc", "Zamknij")])
        w = min(104, screen.width - 4)
        vis = max(5, min(20, screen.height - 9))
        x, y, w = app.open_box(w, vis + 6, f"Fuzzy Finder ({len(matches)}/{len(all_paths)})", app.theme.get("DIALOG"))
        screen.put(x + 3, y + 2, "Filtr:", app.theme.get("DIALOG"))
        edit.draw(screen, x + 10, y + 2, w - 13, True, app.theme.get("FIELD"), app.theme.get("FIELD_CURSOR"))
        top = max(0, min(index - vis + 1, len(matches) - vis)) if matches else 0
        top = max(0, min(top, index))
        for off, rel in enumerate(matches[top:top + vis]):
            num = top + off
            look = app.theme.get("BUTTON_ON") if num == index else app.theme.get("DIALOG")
            screen.put(x + 2, y + 4 + off, [" ", *fit(rel, w - 6, keep_end=True), " "], look)
        screen.flush()

        key = app.read_key(0.3, mouse=True)
        if key is None or key == "MOD_CHANGE":
            continue
        if isinstance(key, Mouse):
            if key.action == "wheel_up":
                index = max(0, index - 1)
            elif key.action == "wheel_down":
                index = min(len(matches) - 1, index + 1)
            continue
        if key in ("ESC", "CTRL_C"):
            return
        if key == "UP":
            index = max(0, index - 1)
        elif key == "DOWN":
            index = min(len(matches) - 1, index + 1)
        elif key == "PGUP":
            index = max(0, index - vis)
        elif key == "PGDN":
            index = min(len(matches) - 1, index + vis)
        elif key == "ENTER" and matches:
            target = root / Path(*matches[index].split("/"))
            panel.load(target.parent, select=target.name)
            return
        elif key == "F3" and matches:
            app.view_path(root / Path(*matches[index].split("/")))
        elif key == "F4" and matches:
            app.edit_path(root / Path(*matches[index].split("/")))
        else:
            edit.handle(key)
            index = 0


def run_duplicate_finder(app):
    """Interaktywna wyszukiwarka duplikatów plików (Ctrl+X U)."""
    panel = app.panel
    if not app.real_directory(panel):
        return
    roots = [panel.path]
    if app.other.path and not app.other.in_archive and app.other.path != panel.path:
        ch = app.dialog("Szukaj duplikatów", [
            f"Aktywny panel: {panel.path}",
            f"Drugi panel:   {app.other.path}",
        ], ["Tylko aktywny", "Oba panele", "Anuluj"])
        if ch in (None, 2):
            return
        if ch == 1:
            roots.append(app.other.path)

    groups = app.work("Szukanie duplikatów", panel.path.name,
                      lambda tick: find_duplicates(roots, min_size=1, tick=tick))
    if groups is None:
        return
    if not groups:
        app.status = "Nie znaleziono żadnych duplikatów."
        return

    from mc import host
    _h = host()
    fit, human_size, system_delete = _h.fit, _h.human_size, _h.system_delete

    flat: list[tuple[int, Path, int]] = []  # (group_idx, path, size)
    for gi, grp in enumerate(groups):
        for p in grp.paths:
            flat.append((gi, p, grp.size))
    marked: set[Path] = set()
    index = 0

    def auto_mark(keep: str):
        marked.clear()
        for grp in groups:
            ordered = sorted(grp.paths, key=lambda p: p.stat().st_mtime if p.exists() else 0)
            keep_p = ordered[0] if keep == "oldest" else ordered[-1]
            for p in grp.paths:
                if p != keep_p:
                    marked.add(p)

    while True:
        total_wasted = sum(g.wasted for g in groups)

        def make_rows():
            rows = []
            for gi, p, sz in flat:
                mark = "[X]" if p in marked else "[ ]"
                rows.append(f"{mark} #{gi + 1:<3} {human_size(sz):>10}  {''.join(fit(str(p), 76, keep_end=True))}")
            return rows

        key, index = app.pick(
            f"Duplikaty: {len(groups)} grup (do odzyskania: {human_size(total_wasted)}, zazn.: {len(marked)})",
            make_rows,
            [("Spacja", "Zaznacz"), ("O", "Zostaw najst."), ("N", "Zostaw najn."),
             ("F8", "Usuń zazn."), ("Enter", "Pokaż"), ("Esc", "Zamknij")],
            index=index, extra=(" ", "O", "N", "F8", "DEL"), width=106,
        )
        if key == "ESC":
            return
        if key == " " and flat:
            p = flat[index][1]
            marked ^= {p}
        elif key == "O":
            auto_mark("oldest")
        elif key == "N":
            auto_mark("newest")
        elif key == "ENTER" and flat:
            p = flat[index][1]
            panel.load(p.parent, select=p.name)
            return
        elif key in ("F8", "DEL") and marked:
            if app.dialog("Usuń duplikaty", [f"Przenieść do Kosza zaznaczone duplikaty ({len(marked)})?"],
                          ["Usuń do Kosza", "Anuluj"]) == 0:
                removed = 0
                for p in list(marked):
                    try:
                        system_delete(p, permanent=False)
                        marked.discard(p)
                        removed += 1
                    except Exception:
                        pass
                flat = [(gi, p, sz) for gi, p, sz in flat if p.exists()]
                app.refresh()
                app.status = f"Usunięto duplikatów: {removed}"
                if not flat:
                    return
