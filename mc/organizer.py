"""Pomysł #17: Koszyk plików (File Basket / Staging Shelf)
Pomysł #18: Tagi i notatki do plików (lokalna baza SQLite + panelizacja po tagu)
Pomysł #19: Silnik porządkowania katalogów („Watch & Organize” z podglądem dry-run).
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import sqlite3
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from mc import tools as mc_tools


# =============================================================================
#  #17: Koszyk plików (File Basket / Staging Shelf)
# =============================================================================

class FileBasket:
    """Zbiera pliki/katalogi z różnych miejsc i dysków do jednej zbiorczej operacji."""

    def __init__(self):
        self.items: list[Path] = []

    def _key(self, p: Path) -> str:
        return os.path.normcase(os.path.abspath(p))

    def add(self, paths: list[Path]) -> int:
        existing = {self._key(p) for p in self.items}
        added = 0
        for p in paths:
            k = self._key(p)
            if k not in existing and os.path.lexists(p):
                self.items.append(p)
                existing.add(k)
                added += 1
        return added

    def remove(self, path: Path):
        k = self._key(path)
        self.items = [p for p in self.items if self._key(p) != k]

    def prune(self):
        self.items = [p for p in self.items if os.path.lexists(p)]

    def clear(self):
        self.items.clear()

    def __len__(self) -> int:
        return len(self.items)


def run_basket_ui(app):
    """Interaktywne okno Koszyka plików (zbiorcze Kopiuj / Przenieś / Spakuj / Usuń / Panelize)."""
    basket = app.basket
    basket.prune()
    from mc import host
    _h = host()
    COPY, DELETE, MOVE = _h.COPY, _h.DELETE, _h.MOVE
    Entry, FileOperation, PackOperation = _h.Entry, _h.FileOperation, _h.PackOperation
    fit, human_size = _h.fit, _h.human_size

    idx = 0
    while True:
        def rows():
            out = []
            for p in basket.items:
                try:
                    sz = "<KAT>" if p.is_dir() else human_size(p.stat().st_size)
                except OSError:
                    sz = "?"
                out.append(f"{sz:>10}  {''.join(fit(str(p), 84, keep_end=True))}")
            return out

        key, idx = app.pick(
            f"Koszyk plików ({len(basket)} poz.)",
            rows,
            [("F5", "Kopiuj tu"), ("F6", "Przenieś tu"), ("A+F5", "Spakuj ZIP"),
             ("P", "Panelize"), ("DEL", "Usuń z kosz."), ("C", "Wyczyść"), ("Esc", "Zamknij")],
            index=idx, extra=("F5", "F6", "ALT_F5", "A+F5", "P", "DEL", "C"), width=104,
            empty="Koszyk jest pusty. Dodaj pliki z dowolnych katalogów (Menu / Paleta / Ctrl+X K).",
        )
        if key == "ESC":
            return
        if key == "C":
            basket.clear()
            continue
        if not basket.items:
            continue
        if key == "DEL":
            del basket.items[idx]
            continue
        if key == "P":
            app.panel.set_panelize(f"Koszyk plików ({len(basket)})", list(basket.items))
            app.status = f"Panelize koszyka: {len(basket)} poz."
            return
        if not app.real_directory(app.panel):
            continue
        dst = app.panel.path
        if key in ("F5", "F6"):
            kind = COPY if key == "F5" else MOVE
            label = "Kopiowanie z koszyka" if kind == COPY else "Przenoszenie z koszyka"
            if app.dialog(label, [f"{len(basket)} poz. → {dst}"], ["Wykonaj", "Anuluj"]) == 0:
                op = FileOperation(kind, list(basket.items), dst, app.progress_tick(label), app.ask_overwrite)
                entries = [Entry(p.name, p.is_dir()) for p in basket.items]
                app.run_operation(op, entries, "Skopiowano" if kind == COPY else "Przeniesiono")
                if kind == MOVE:
                    basket.prune()
                return
        elif key in ("ALT_F5", "A+F5"):
            vals = app.form("Spakuj zawartość koszyka do ZIP", [("Nazwa archiwum:", "koszyk.zip")], width=66)
            if vals and vals[0].strip():
                name = vals[0].strip()
                if not name.lower().endswith(".zip"):
                    name += ".zip"
                target = dst / name
                op = PackOperation(list(basket.items), target, app.progress_tick("Pakowanie koszyka"))
                entries = [Entry(p.name, p.is_dir()) for p in basket.items]
                app.run_operation(op, entries, "Spakowano")
                return


# =============================================================================
#  #18: Tagi i notatki do plików (SQLite)
# =============================================================================

PRESET_TAGS = ["ważne", "do_sprawdzenia", "archiwum", "praca", "media", "ulubione"]


class TagStore:
    """Przechowuje kolorowe tagi i notatki dla plików/katalogów w lokalnej bazie SQLite."""

    def __init__(self, db_path: Path | None):
        self.db_path = db_path
        self._ready = False

    def _ensure_db(self) -> bool:
        if not self.db_path:
            return False
        if not self._ready:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path))
            try:
                con.execute("CREATE TABLE IF NOT EXISTS tags (path TEXT NOT NULL, tag TEXT NOT NULL, PRIMARY KEY (path, tag))")
                con.execute("CREATE TABLE IF NOT EXISTS notes (path TEXT PRIMARY KEY, note TEXT NOT NULL)")
                con.commit()
            finally:
                con.close()
            self._ready = True
        return True

    def _exists(self) -> bool:
        return bool(self.db_path and self.db_path.is_file())

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    @staticmethod
    def _norm(path: Path) -> str:
        return os.path.normcase(os.path.abspath(path))

    def set_tags(self, path: Path, tags: list[str]):
        if not self._ensure_db():
            return
        norm = self._norm(path)
        clean = sorted({t.strip().lstrip("#").lower() for t in tags if t.strip().lstrip("#")})
        con = self._connect()
        try:
            con.execute("DELETE FROM tags WHERE path = ?", (norm,))
            con.executemany("INSERT OR IGNORE INTO tags (path, tag) VALUES (?, ?)", [(norm, t) for t in clean])
            con.commit()
        finally:
            con.close()

    def add_tag(self, path: Path, tag: str):
        t = tag.strip().lstrip("#").lower()
        if not t or not self._ensure_db():
            return
        con = self._connect()
        try:
            con.execute("INSERT OR IGNORE INTO tags (path, tag) VALUES (?, ?)", (self._norm(path), t))
            con.commit()
        finally:
            con.close()

    def get_tags(self, path: Path) -> list[str]:
        if not self._exists():
            return []
        con = self._connect()
        try:
            rows = con.execute("SELECT tag FROM tags WHERE path = ? ORDER BY tag", (self._norm(path),)).fetchall()
            return [r[0] for r in rows]
        finally:
            con.close()

    def set_note(self, path: Path, note: str):
        note = note.strip()
        if not note and not self._exists():
            return
        if not self._ensure_db():
            return
        norm = self._norm(path)
        con = self._connect()
        try:
            if note:
                con.execute("INSERT OR REPLACE INTO notes (path, note) VALUES (?, ?)", (norm, note))
            else:
                con.execute("DELETE FROM notes WHERE path = ?", (norm,))
            con.commit()
        finally:
            con.close()

    def get_note(self, path: Path) -> str:
        if not self._exists():
            return ""
        con = self._connect()
        try:
            row = con.execute("SELECT note FROM notes WHERE path = ?", (self._norm(path),)).fetchone()
            return row[0] if row else ""
        finally:
            con.close()

    def all_tags(self) -> list[tuple[str, int]]:
        if not self._exists():
            return []
        con = self._connect()
        try:
            return con.execute("SELECT tag, COUNT(*) FROM tags GROUP BY tag ORDER BY COUNT(*) DESC, tag").fetchall()
        finally:
            con.close()

    def files_with_tag(self, tag: str) -> list[Path]:
        if not self._exists():
            return []
        con = self._connect()
        try:
            rows = con.execute("SELECT path FROM tags WHERE tag = ? ORDER BY path", (tag.strip().lstrip("#").lower(),)).fetchall()
            return [Path(r[0]) for r in rows if os.path.lexists(r[0])]
        finally:
            con.close()

    def dir_tag_map(self, directory: Path) -> dict[str, list[str]]:
        """Zwraca {nazwa_pliku_casefold: [tagi]} dla plików w podanym katalogu."""
        if not self._exists():
            return {}
        prefix = self._norm(directory).rstrip("\\") + "\\"
        con = self._connect()
        try:
            rows = con.execute("SELECT path, tag FROM tags WHERE path LIKE ?", (prefix + "%",)).fetchall()
        finally:
            con.close()
        out: dict[str, list[str]] = {}
        for full, tag in rows:
            rest = full[len(prefix):]
            if "\\" not in rest:
                out.setdefault(rest.casefold(), []).append(tag)
        return out


def run_edit_tags_ui(app):
    """Edycja tagów i notatki dla zaznaczonych plików (#18)."""
    if not app.real_directory(app.panel):
        return
    entries = app.panel.selection()
    if not entries:
        app.status = "Najpierw wybierz plik lub katalog."
        return
    first = app.panel.path / entries[0].name
    cur_tags = app.tags.get_tags(first)
    cur_note = app.tags.get_note(first)
    vals = app.form(
        f"Tagi i notatka ({len(entries)} poz.)",
        [
            ("Tagi (oddzielone przecinkiem):", ", ".join(cur_tags)),
            ("Notatka / komentarz:", cur_note),
        ],
        note=lambda _: "Przykłady: " + ", ".join("#" + t for t in PRESET_TAGS),
        width=80,
    )
    if vals is None:
        return
    tag_list = [t for t in vals[0].split(",") if t.strip()]
    for e in entries:
        p = app.panel.path / e.name
        app.tags.set_tags(p, tag_list)
        if len(entries) == 1 or vals[1].strip():
            app.tags.set_note(p, vals[1])
    app.refresh()
    app.status = f"Zapisano tagi dla {len(entries)} poz."


def run_browse_tags_ui(app):
    """Przeglądanie wszystkich tagów i Panelize plików z wybranym tagiem (#18)."""
    tags = app.tags.all_tags()
    key, idx = app.pick(
        "Wszystkie tagi (Enter = Panelize w aktywnym panelu)",
        lambda: [f"#{t:<28} ({cnt} plików)" for t, cnt in tags],
        [("Enter", "Panelize"), ("Esc", "Zamknij")],
        width=64, empty="Brak przypisanych tagów. Użyj Menu → Plik → Tagi i notatki.",
    )
    if key == "ENTER" and tags:
        chosen = tags[idx][0]
        paths = app.tags.files_with_tag(chosen)
        if not paths:
            app.status = f"Brak istniejących plików z tagiem #{chosen}."
            return
        app.panel.set_panelize(f"Tag: #{chosen} ({len(paths)})", paths)
        app.status = f"Panelize #{chosen}: {len(paths)} poz."


# =============================================================================
#  #19: Silnik porządkowania katalogów („Watch & Organize”)
# =============================================================================

@dataclass
class OrganizeAction:
    source: Path
    kind: str            # "move", "zip_archive"
    destination: Path
    reason: str


def plan_organize(directory: Path, mode: str, mask: str = "*", min_age_days: float = 0.0,
                  min_size_kb: int = 0, target_subdir: str = "") -> list[OrganizeAction]:
    """Tworzy plan porządkowania (dry-run) dla katalogu według wybranej reguły:
    - 'photos_exif': zdjęcia (.jpg/.jpeg/.png/.heic) -> RRRR/MM wg daty EXIF (lub mtime)
    - 'by_category': automatyczne podfoldery (Dokumenty, Obrazy, Wideo, Audio, Archiwa, Instalatory, Kod)
    - 'archive_old': pakuje pliki pasujące do maski i starsze niż min_age_days do archiwum ZIP
    - 'move_rule': przenosi pliki pasujące do maski + wieku + rozmiaru do target_subdir
    """
    now = time.time()
    patterns = [m.strip().casefold() for m in mask.split(";") if m.strip()] or ["*"]
    actions: list[OrganizeAction] = []

    categories = {
        "Dokumenty": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".odt", ".rtf", ".csv"},
        "Obrazy": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tif", ".tiff"},
        "Wideo": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"},
        "Audio": {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus"},
        "Archiwa": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".iso"},
        "Instalatory": {".exe", ".msi", ".msix", ".bat", ".cmd"},
        "Kod": {".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".sql", ".ps1", ".c", ".cpp", ".h"},
    }

    for item in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
        if not item.is_file():
            continue
        try:
            st = item.stat()
        except OSError:
            continue
        age_days = (now - st.st_mtime) / 86400.0
        if age_days < min_age_days:
            continue
        if st.st_size < min_size_kb * 1024:
            continue
        if not any(fnmatch.fnmatchcase(item.name.casefold(), p) for p in patterns):
            continue
        ext = item.suffix.lower()

        if mode == "photos_exif":
            if ext not in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"):
                continue
            exif = mc_tools.read_jpeg_exif_date(item) if ext in (".jpg", ".jpeg") else ""
            if exif and len(exif) >= 7:
                yyyy, mm = exif[:4], exif[5:7]
                src_lbl = f"EXIF {exif}"
            else:
                tm = time.localtime(st.st_mtime)
                yyyy, mm = f"{tm.tm_year:04d}", f"{tm.tm_mon:02d}"
                src_lbl = f"Data {yyyy}-{mm}"
            dest = directory / yyyy / mm / item.name
            actions.append(OrganizeAction(item, "move", dest, src_lbl))
        elif mode == "by_category":
            folder = next((cat for cat, exts in categories.items() if ext in exts), None)
            if folder:
                actions.append(OrganizeAction(item, "move", directory / folder / item.name, folder))
        elif mode == "archive_old":
            stamp = time.strftime("%Y-%m-%d")
            arch_name = target_subdir.strip() or f"archiwum_{stamp}.zip"
            if not arch_name.lower().endswith(".zip"):
                arch_name += ".zip"
            actions.append(OrganizeAction(item, "zip_archive", directory / arch_name, f"wiek {age_days:.0f} dni"))
        elif mode == "move_rule":
            dest_dir = Path(target_subdir.strip()) if Path(target_subdir.strip()).is_absolute() else (
                directory / (target_subdir.strip() or "Posortowane"))
            actions.append(OrganizeAction(item, "move", dest_dir / item.name, f"reguła {mask}"))
    return actions


def execute_organize(actions: list[OrganizeAction], tick=None) -> tuple[int, list[str]]:
    done = 0
    errors: list[str] = []
    zip_groups: dict[Path, list[Path]] = {}
    moves: list[OrganizeAction] = []
    for act in actions:
        if act.kind == "zip_archive":
            zip_groups.setdefault(act.destination, []).append(act.source)
        else:
            moves.append(act)

    total = len(actions)
    step = 0
    for act in moves:
        try:
            act.destination.parent.mkdir(parents=True, exist_ok=True)
            dest = act.destination
            # Unikaj nadpisania istniejącego pliku
            n = 1
            while dest.exists():
                dest = dest.with_name(f"{act.destination.stem} ({n}){act.destination.suffix}")
                n += 1
            shutil.move(str(act.source), str(dest))
            done += 1
        except OSError as exc:
            errors.append(f"{act.source.name}: {exc}")
        step += 1
        if tick:
            tick(step, total)

    for arch_path, files in zip_groups.items():
        try:
            arch_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(arch_path, "a", zipfile.ZIP_DEFLATED) as zf:
                for src in files:
                    zf.write(src, src.name)
            for src in files:
                src.unlink(missing_ok=True)
                done += 1
                step += 1
                if tick:
                    tick(step, total)
        except OSError as exc:
            errors.append(f"{arch_path.name}: {exc}")
    return done, errors


def run_organizer_ui(app):
    """Interaktywny kreator porządkowania katalogu („Watch & Organize”) z podglądem dry-run."""
    if not app.real_directory(app.panel):
        return
    directory = app.panel.path
    presets = [
        ("photos_exif", "Sortuj zdjęcia do RRRR/MM (wg daty EXIF lub modyfikacji)"),
        ("by_category", "Posegreguj pliki wg kategorii (Dokumenty, Obrazy, Wideo, Archiwa...)"),
        ("archive_old", "Spakuj stare pliki/logi (> N dni) do jednego archiwum ZIP i usuń oryginały"),
        ("move_rule", "Własna reguła: przenieś wg maski, wieku (dni) i rozmiaru (KB)"),
    ]
    k, idx = app.pick(f"Porządkowanie katalogu: {directory.name}", lambda: [p[1] for p in presets],
                      [("Enter", "Dalej"), ("Esc", "Anuluj")], width=82)
    if k != "ENTER":
        return
    mode = presets[idx][0]
    mask, age_days, size_kb, subdir = "*", 0.0, 0, ""
    if mode == "archive_old":
        vals = app.form("Archiwizacja starych plików", [
            ("Maska plików (np. *.log;*.txt):", "*.log"),
            ("Starsze niż (dni):", "30"),
            ("Nazwa archiwum ZIP:", f"stare_{time.strftime('%Y-%m-%d')}.zip"),
        ], width=72)
        if not vals:
            return
        mask = vals[0].strip() or "*"
        age_days = float(vals[1].strip() or "0")
        subdir = vals[2].strip()
    elif mode == "move_rule":
        vals = app.form("Własna reguła porządkowania", [
            ("Maska plików (np. *.pdf;*.docx):", "*"),
            ("Starsze niż (dni, 0 = dowolne):", "0"),
            ("Większe niż (KB, 0 = dowolne):", "0"),
            ("Podkatalog lub pełna ścieżka docelowa:", "Posortowane"),
        ], width=76)
        if not vals:
            return
        mask = vals[0].strip() or "*"
        age_days = float(vals[1].strip() or "0")
        size_kb = int(vals[2].strip() or "0")
        subdir = vals[3].strip()

    plan = plan_organize(directory, mode, mask, age_days, size_kb, subdir)
    if not plan:
        app.status = "Brak plików pasujących do wybranej reguły."
        return
    from mc import host
    fit = host().fit

    rows = [f"{''.join(fit(a.source.name, 34))}  →  {''.join(fit(str(a.destination.relative_to(directory)) if a.destination.is_relative_to(directory) else str(a.destination), 44))}  [{a.reason}]"
            for a in plan]
    k2, _ = app.pick(f"Podgląd planu porządkowania (Dry-Run: {len(plan)} plików)", lambda: rows,
                     [("Enter/F5", "Wykonaj plan"), ("Esc", "Anuluj")], extra=("F5",), width=106)
    if k2 in ("ENTER", "F5"):
        res = app.work("Porządkowanie", directory.name, lambda tick: execute_organize(plan, tick))
        if res:
            done, errs = res
            app.refresh()
            app.status = f"Uporządkowano plików: {done} z {len(plan)}"
            if errs:
                app.dialog("Błędy porządkowania", errs[:8], ["OK"], error=True)
