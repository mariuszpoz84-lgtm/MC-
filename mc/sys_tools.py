"""Pomysł #25: Interaktywna konsola SQL (Query Runner) dla baz SQLite z eksportem CSV/JSON
Pomysł #26: Menedżer uprawnień NTFS (ACL) i „Take Ownership” (icacls / takeown)
Pomysł #27: Przyrostowe kopie zapasowe na twardych linkach NTFS (Hardlink Snapshots).
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


# =============================================================================
#  #25: Interaktywna konsola SQL (SQLite Query Runner)
# =============================================================================

@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    rowcount: int
    elapsed_ms: float


def run_sqlite_query(db_path: Path, sql: str, read_only: bool = True, limit: int = 2000) -> QueryResult:
    """Wykonuje zapytanie SQL na bazie SQLite i zwraca kolumny + wiersze."""
    t0 = time.monotonic()
    if read_only:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    else:
        con = sqlite3.connect(str(db_path))
    try:
        cur = con.execute(sql)
        if cur.description:
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(limit)
            rc = len(rows)
        else:
            con.commit()
            cols, rows, rc = [], [], cur.rowcount
    finally:
        con.close()
    return QueryResult(cols, rows, rc, (time.monotonic() - t0) * 1000.0)


def list_sqlite_tables(db_path: Path) -> list[str]:
    res = run_sqlite_query(db_path, "SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")
    return [str(r[0]) for r in res.rows]


def export_query_csv(result: QueryResult, target: Path):
    with open(target, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if result.columns:
            w.writerow(result.columns)
        w.writerows(result.rows)


def export_query_json(result: QueryResult, target: Path):
    data = [dict(zip(result.columns, row)) for row in result.rows] if result.columns else []
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run_sql_console_ui(app, db_path: Path):
    """Interaktywna konsola SQL dla baz SQLite (#25) z eksportem do CSV/JSON."""
    try:
        tables = list_sqlite_tables(db_path)
    except (sqlite3.Error, OSError) as exc:
        app.status = f"To nie jest poprawna baza SQLite: {exc}"
        return

    default_sql = f'SELECT * FROM "{tables[0]}" LIMIT 100;' if tables else "SELECT name, type FROM sqlite_master;"
    last_sql = default_sql
    read_only = True
    from mc import host
    fit = host().fit

    while True:
        hint = "Tabele: " + (", ".join(tables[:8]) + ("..." if len(tables) > 8 else "") if tables else "(brak)")
        vals = app.form(
            f"Konsola SQL: {db_path.name} ({'tylko odczyt' if read_only else 'odczyt+zapis'})",
            [
                ("Zapytanie SQL:", last_sql),
                ("Tryb tylko do odczytu (tak/nie):", "tak" if read_only else "nie"),
            ],
            note=lambda _: hint,
            width=96,
        )
        if not vals or not vals[0].strip():
            return
        last_sql = vals[0].strip()
        read_only = vals[1].strip().lower().startswith("t")
        try:
            res = run_sqlite_query(db_path, last_sql, read_only=read_only)
        except sqlite3.Error as exc:
            app.dialog("Błąd SQL", [str(exc)], ["OK"], error=True)
            continue

        if not res.columns:
            app.dialog("Wykonano zapytanie", [f"Zmienionych wierszy: {res.rowcount}", f"Czas: {res.elapsed_ms:.1f} ms"], ["OK"])
            tables = list_sqlite_tables(db_path)
            continue

        # Sformatowana tabela wyników
        widths = [min(28, max(len(str(c)), *(len(str(r[i])) for r in res.rows[:200]))) for i, c in enumerate(res.columns)]
        header = " │ ".join(str(c)[:w].ljust(w) for c, w in zip(res.columns, widths))
        sep = "─┼─".join("─" * w for w in widths)
        table_rows = [header, sep]
        for r in res.rows:
            table_rows.append(" │ ".join(str(r[i] if r[i] is not None else "NULL").replace("\n", " ")[:w].ljust(w)
                                         for i, w in enumerate(widths)))

        while True:
            key, _ = app.pick(
                f"Wynik SQL: {len(res.rows)} wierszy ({res.elapsed_ms:.1f} ms)",
                lambda: table_rows,
                [("C", "Eksport CSV"), ("J", "Eksport JSON"), ("Enter", "Nowe SQL"), ("Esc", "Zamknij")],
                extra=("C", "J"), width=min(116, app.screen.width - 4),
            )
            if key == "ESC":
                return
            if key == "ENTER":
                break
            if key in ("C", "J"):
                ext = ".csv" if key == "C" else ".json"
                out_dir = app.other.path if (app.other.path and not app.other.is_virtual) else db_path.parent
                v2 = app.form(f"Eksport wyniku do {ext.upper()}", [("Nazwa pliku:", f"wynik_sql{ext}")], width=66)
                if v2 and v2[0].strip():
                    target = out_dir / v2[0].strip()
                    if key == "C":
                        export_query_csv(res, target)
                    else:
                        export_query_json(res, target)
                    app.refresh()
                    app.status = f"Wyeksportowano wynik SQL: {target.name}"


# =============================================================================
#  #26: Menedżer uprawnień NTFS (ACL) i „Take Ownership”
# =============================================================================

def _run_win_tool(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="oem", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode, out


def get_ntfs_acl(path: Path) -> list[str]:
    """Zwraca czytelną listę wpisów ACL dla pliku/katalogu (icacls)."""
    code, out = _run_win_tool(["icacls", str(path)])
    if code != 0 and not out:
        return [f"Nie udało się odczytać ACL (kod {code})."]
    return [line.rstrip() for line in out.splitlines() if line.strip()]


def take_ownership(path: Path, recursive: bool = False) -> tuple[bool, str]:
    """Przejmuje własność pliku lub katalogu dla bieżącego użytkownika (takeown)."""
    cmd = ["takeown", "/F", str(path)]
    if recursive and path.is_dir():
        cmd += ["/R", "/D", "Y"]
    code, out = _run_win_tool(cmd)
    return code == 0, out


def reset_acl_inheritance(path: Path, recursive: bool = False) -> tuple[bool, str]:
    """Resetuje uprawnienia NTFS do dziedziczonych z katalogu nadrzędnego (icacls /reset)."""
    cmd = ["icacls", str(path), "/reset"]
    if recursive and path.is_dir():
        cmd.append("/T")
    code, out = _run_win_tool(cmd)
    return code == 0, out


def grant_acl(path: Path, principal: str, rights: str = "F", recursive: bool = False) -> tuple[bool, str]:
    """Nadaje uprawnienia użytkownikowi/grupie (np. F=Pełne, M=Modyfikacja, RX=Odczyt i wykonanie)."""
    grant_spec = f"{principal}:(OI)(CI){rights}" if path.is_dir() else f"{principal}:{rights}"
    cmd = ["icacls", str(path), "/grant", grant_spec]
    if recursive and path.is_dir():
        cmd.append("/T")
    code, out = _run_win_tool(cmd)
    return code == 0, out


def remove_acl(path: Path, principal: str) -> tuple[bool, str]:
    code, out = _run_win_tool(["icacls", str(path), "/remove", principal])
    return code == 0, out


def run_acl_manager_ui(app):
    """Interaktywny menedżer uprawnień NTFS (ACL) i Take Ownership (#26)."""
    if not app.real_directory(app.panel):
        return
    entry = app.panel.current
    if not entry or entry.name == "..":
        app.status = "Ustaw kursor na pliku lub katalogu."
        return
    target = app.panel.path / entry.name
    while True:
        acl_lines = get_ntfs_acl(target)
        key, _ = app.pick(
            f"Uprawnienia NTFS (ACL): {target.name}",
            lambda: acl_lines,
            [("O", "Take Ownership"), ("G", "Nadaj prawa"), ("R", "Usuń wpis"),
             ("I", "Reset dziedzicz."), ("Esc", "Zamknij")],
            extra=("O", "G", "R", "I"), width=102,
        )
        if key == "ESC":
            return
        if key == "O":
            rec = target.is_dir() and app.dialog("Take Ownership",
                                                 [f"Przejąć własność dla {target.name}?"],
                                                 ["Tylko ten obiekt", "Rekurencyjnie (/R)", "Anuluj"])
            if rec == 2 or rec is None:
                continue
            ok, msg = take_ownership(target, recursive=(rec == 1))
            app.dialog("Take Ownership - wynik", msg.splitlines()[:10] or ["Gotowe."], ["OK"], error=not ok)
        elif key == "I":
            if app.dialog("Reset uprawnień NTFS", [f"Zresetować ACL do dziedziczonych dla {target.name}?"],
                          ["Resetuj", "Anuluj"]) == 0:
                ok, msg = reset_acl_inheritance(target, recursive=target.is_dir())
                app.dialog("Reset ACL", msg.splitlines()[:10] or ["Gotowe."], ["OK"], error=not ok)
        elif key == "G":
            cur_user = os.environ.get("USERNAME", "Users")
            vals = app.form("Nadaj uprawnienia NTFS (icacls /grant)", [
                ("Użytkownik lub grupa:", cur_user),
                ("Prawa (F=Pełne, M=Modyfikacja, RX=Odczyt, R=Tylko odczyt):", "M"),
            ], width=78)
            if vals and vals[0].strip() and vals[1].strip():
                ok, msg = grant_acl(target, vals[0].strip(), vals[1].strip().upper(), recursive=target.is_dir())
                app.dialog("icacls /grant", msg.splitlines()[:10] or ["Gotowe."], ["OK"], error=not ok)
        elif key == "R":
            vals = app.form("Usuń uprawnienia użytkownika/grupy", [("Nazwa użytkownika/grupy:", "")], width=68)
            if vals and vals[0].strip():
                ok, msg = remove_acl(target, vals[0].strip())
                app.dialog("icacls /remove", msg.splitlines()[:10] or ["Gotowe."], ["OK"], error=not ok)


# =============================================================================
#  #27: Przyrostowe kopie zapasowe na twardych linkach NTFS (Hardlink Snapshots)
# =============================================================================

@dataclass
class SnapshotStats:
    snapshot_dir: Path
    linked_files: int = 0
    copied_files: int = 0
    saved_bytes: int = 0
    copied_bytes: int = 0
    errors: list[str] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def list_snapshots(backup_root: Path) -> list[Path]:
    """Zwraca istniejące migawki (katalogi YYYY-MM-DD_HHMMSS) od najnowszej."""
    if not backup_root.is_dir():
        return []
    snaps = [p for p in backup_root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    snaps.sort(key=lambda p: p.name, reverse=True)
    return snaps


def create_hardlink_snapshot(source_dir: Path, backup_root: Path, verify_hash: bool = False,
                             label: str = "", tick=None) -> SnapshotStats:
    """Tworzy przyrostową migawkę source_dir wewnątrz backup_root.
    Niezmienione pliki z poprzedniej migawki są łączone twardym linkiem (os.link — 0 dodatkowych bajtów na NTFS!).
    """
    source_dir = source_dir.resolve()
    backup_root = backup_root.resolve()
    if backup_root == source_dir or source_dir in backup_root.parents:
        raise ValueError("Katalog kopii zapasowych nie może leżeć wewnątrz katalogu źródłowego.")
    backup_root.mkdir(parents=True, exist_ok=True)
    prev_snaps = list_snapshots(backup_root)
    prev_dir = prev_snaps[0] if prev_snaps else None

    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    name = f"{stamp}_{label}" if label else stamp
    snap_dir = backup_root / name
    n = 1
    while snap_dir.exists():
        snap_dir = backup_root / f"{name}_{n}"
        n += 1
    snap_dir.mkdir(parents=True)

    stats = SnapshotStats(snap_dir)
    all_files: list[Path] = []
    for dirpath, _, files in os.walk(source_dir):
        for fname in files:
            all_files.append(Path(dirpath) / fname)

    for idx, src in enumerate(all_files):
        rel = src.relative_to(source_dir)
        dst = snap_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            st = src.stat()
            can_link = False
            prev_file = (prev_dir / rel) if prev_dir else None
            if prev_file and prev_file.is_file():
                pst = prev_file.stat()
                if pst.st_size == st.st_size and abs(pst.st_mtime - st.st_mtime) <= 2.0:
                    can_link = (_file_sha256(src) == _file_sha256(prev_file)) if verify_hash else True
            if can_link and prev_file is not None:
                try:
                    os.link(prev_file, dst)
                    stats.linked_files += 1
                    stats.saved_bytes += st.st_size
                except OSError:
                    # Fallback gdyby dysk nie obsługiwał hardlinków (np. FAT32/exFAT)
                    shutil.copy2(src, dst)
                    stats.copied_files += 1
                    stats.copied_bytes += st.st_size
            else:
                shutil.copy2(src, dst)
                stats.copied_files += 1
                stats.copied_bytes += st.st_size
        except OSError as exc:
            stats.errors.append(f"{rel}: {exc}")
        if tick:
            tick(idx + 1, len(all_files))

    # Zapisz metadane migawki
    meta = {
        "source": str(source_dir),
        "created": time.time(),
        "linked_files": stats.linked_files,
        "copied_files": stats.copied_files,
        "saved_bytes": stats.saved_bytes,
        "copied_bytes": stats.copied_bytes,
    }
    try:
        (snap_dir / ".snapshot.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return stats


def restore_snapshot(snapshot_dir: Path, target_dir: Path, tick=None) -> tuple[int, list[str]]:
    """Przywraca wszystkie pliki z migawki do target_dir."""
    files = [p for p in snapshot_dir.rglob("*") if p.is_file() and p.name != ".snapshot.json"]
    done = 0
    errors: list[str] = []
    for idx, src in enumerate(files):
        rel = src.relative_to(snapshot_dir)
        dst = target_dir / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            done += 1
        except OSError as exc:
            errors.append(f"{rel}: {exc}")
        if tick:
            tick(idx + 1, len(files))
    return done, errors


def run_snapshots_ui(app):
    """Interaktywny menedżer przyrostowych kopii zapasowych (Hardlink Snapshots #27)."""
    if not app.real_directory(app.panel) or not app.real_directory(app.other):
        return
    src = app.panel.path
    dst_root = app.other.path / f"_snapshots_{src.name}"
    from mc import host
    human_size = host().human_size

    while True:
        snaps = list_snapshots(dst_root)

        def rows():
            out = []
            for s in snaps:
                meta_p = s / ".snapshot.json"
                info = ""
                if meta_p.is_file():
                    try:
                        m = json.loads(meta_p.read_text("utf-8"))
                        info = f"link: {m.get('linked_files', 0)}, nowe: {m.get('copied_files', 0)}, zaoszcz.: {human_size(m.get('saved_bytes', 0))}"
                    except Exception:
                        pass
                out.append(f"{s.name:<26}  {info}")
            return out

        key, idx = app.pick(
            f"Migawki (Hardlink Snapshots): {src.name} → {dst_root.name}",
            rows,
            [("N", "Nowa migawka"), ("Enter", "Otwórz"), ("R", "Przywróć"), ("DEL", "Usuń"), ("Esc", "Zamknij")],
            extra=("N", "R", "DEL"), width=98,
            empty=f"Brak migawek w {dst_root.name}. Naciśnij N, aby utworzyć pierwszą.",
        )
        if key == "ESC":
            return
        if key == "N":
            vals = app.form("Nowa migawka przyrostowa", [
                ("Katalog źródłowy:", str(src)),
                ("Katalog migawek (na NTFS):", str(dst_root)),
                ("Etykieta (opcjonalna):", ""),
                ("Weryfikuj treść SHA-256 (tak/nie):", "nie"),
            ], width=84)
            if not vals:
                continue
            dst_root = Path(vals[1].strip())
            try:
                stats = app.work("Tworzenie migawki", src.name, lambda tick: create_hardlink_snapshot(
                    Path(vals[0].strip()), dst_root,
                    verify_hash=vals[3].strip().lower().startswith("t"),
                    label=vals[2].strip(), tick=tick,
                ))
            except ValueError as exc:
                app.status = str(exc)
                continue
            if stats:
                app.refresh()
                app.dialog("Utworzono migawkę", [
                    f"Migawka: {stats.snapshot_dir.name}",
                    f"Pliki zlinkowane (hardlink, 0 B): {stats.linked_files} (zaoszczędzono {human_size(stats.saved_bytes)})",
                    f"Pliki skopiowane (nowe/zmienione): {stats.copied_files} ({human_size(stats.copied_bytes)})",
                ], ["OK"])
        elif snaps:
            chosen = snaps[idx]
            if key == "ENTER":
                app.other.load(chosen)
                return
            if key == "R":
                if app.dialog("Przywróć migawkę", [f"Przywrócić {chosen.name} do:", str(src)],
                              ["Przywróć", "Anuluj"]) == 0:
                    res = app.work("Przywracanie migawki", chosen.name,
                                   lambda tick: restore_snapshot(chosen, src, tick))
                    if res:
                        done, errs = res
                        app.refresh()
                        app.status = f"Przywrócono plików z migawki: {done}"
            elif key == "DEL":
                if app.dialog("Usuń migawkę", [f"Usunąć migawkę {chosen.name}?",
                                               "(Inne migawki zachowają swoje pliki dzięki hardlinkom)"],
                              ["Anuluj", "Usuń"], error=True) == 1:
                    shutil.rmtree(chosen, ignore_errors=True)
                    app.refresh()
