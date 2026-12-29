"""Porównywanie katalogów (Ctrl+X D), wizualny Diff (mcdiff, Ctrl+X V)
oraz dwukierunkowa synchronizacja katalogów (Ctrl+X Y).
"""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


# =============================================================================
#  Porównywanie katalogów (MC Compare Directories - Ctrl+X D)
# =============================================================================

def compare_directories(left_dir: Path, right_dir: Path, mode: str = "quick",
                        tick=None) -> tuple[set[str], set[str], str]:
    """Porównuje pliki w dwóch katalogach (tryby: 'quick', 'size', 'thorough').

    Zwraca (zaznaczenia_lewy, zaznaczenia_prawy, opis_podsumowania).
    """
    def scan(folder: Path) -> dict[str, os.stat_result]:
        out: dict[str, os.stat_result] = {}
        with os.scandir(folder) as it:
            for item in it:
                try:
                    st = item.stat(follow_symlinks=False)
                    if not item.is_dir(follow_symlinks=False):
                        out[item.name] = st
                except OSError:
                    continue
        return out

    left_map = scan(left_dir)
    right_map = scan(right_dir)
    left_ci = {k.casefold(): k for k in left_map}
    right_ci = {k.casefold(): k for k in right_map}

    mark_left: set[str] = set()
    mark_right: set[str] = set()
    all_keys = sorted(set(left_ci) | set(right_ci))

    for idx, key in enumerate(all_keys):
        if tick:
            tick(idx + 1, len(all_keys))
        lk = left_ci.get(key)
        rk = right_ci.get(key)
        if lk and not rk:
            mark_left.add(lk)
        elif rk and not lk:
            mark_right.add(rk)
        elif lk and rk:
            ls, rs = left_map[lk], right_map[rk]
            if mode == "size":
                if ls.st_size != rs.st_size:
                    mark_left.add(lk)
                    mark_right.add(rk)
            elif mode == "thorough":
                if ls.st_size != rs.st_size or _sha256(left_dir / lk) != _sha256(right_dir / rk):
                    mark_left.add(lk)
                    mark_right.add(rk)
            else:  # quick: rozmiar lub nowsza data (z tolerancją 2s dla FAT/ZIP)
                if ls.st_size != rs.st_size:
                    mark_left.add(lk)
                    mark_right.add(rk)
                elif ls.st_mtime > rs.st_mtime + 2:
                    mark_left.add(lk)
                elif rs.st_mtime > ls.st_mtime + 2:
                    mark_right.add(rk)

    summary = f"Różnice ({mode}): lewy {len(mark_left)}, prawy {len(mark_right)}"
    return mark_left, mark_right, summary


# =============================================================================
#  Wizualny Diff dwóch plików (mcdiff - Ctrl+X V)
# =============================================================================

@dataclass
class DiffRow:
    left_no: int | None
    left_text: str
    right_no: int | None
    right_text: str
    tag: str                 # "equal", "replace", "delete", "insert"
    hunk_index: int | None = None


@dataclass
class DiffHunk:
    tag: str
    i1: int
    i2: int
    j1: int
    j2: int
    row_start: int
    row_end: int


def compute_side_by_side(left_lines: list[str], right_lines: list[str]) -> tuple[list[DiffRow], list[DiffHunk]]:
    sm = difflib.SequenceMatcher(None, left_lines, right_lines)
    rows: list[DiffRow] = []
    hunks: list[DiffHunk] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                rows.append(DiffRow(i1 + offset + 1, left_lines[i1 + offset],
                                    j1 + offset + 1, right_lines[j1 + offset], "equal"))
        else:
            hunk_idx = len(hunks)
            row_start = len(rows)
            l_chunk = left_lines[i1:i2]
            r_chunk = right_lines[j1:j2]
            span = max(len(l_chunk), len(r_chunk))
            for k in range(span):
                l_no = (i1 + k + 1) if k < len(l_chunk) else None
                r_no = (j1 + k + 1) if k < len(r_chunk) else None
                l_txt = l_chunk[k] if k < len(l_chunk) else ""
                r_txt = r_chunk[k] if k < len(r_chunk) else ""
                row_tag = tag
                if tag == "replace":
                    if l_no is None:
                        row_tag = "insert"
                    elif r_no is None:
                        row_tag = "delete"
                rows.append(DiffRow(l_no, l_txt, r_no, r_txt, row_tag, hunk_idx))
            hunks.append(DiffHunk(tag, i1, i2, j1, j2, row_start, len(rows)))
    return rows, hunks


def _read_lines(path: Path) -> tuple[list[str], str]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError:
        text = raw.decode("cp1250", "replace")
        enc = "cp1250"
    return text.splitlines(), enc


def run_diff_viewer(app, left_path: Path, right_path: Path):
    """Pełnoekranowy wizualny Diff (mcdiff) z opcją scalania bloków (merge)."""
    left_lines, left_enc = _read_lines(left_path)
    right_lines, right_enc = _read_lines(right_path)
    left_mod = right_mod = False
    top = 0
    hunk_cursor = 0
    unified = False
    status = ""

    from mc import host
    _h = host()
    Mouse, fit = _h.Mouse, _h.fit

    while True:
        rows, hunks = compute_side_by_side(left_lines, right_lines)
        if hunks:
            hunk_cursor = max(0, min(hunk_cursor, len(hunks) - 1))
        screen = app.screen
        screen.begin()
        app.zones = []
        app.draw_keys([
            ("F2", "Zapisz"), ("F4", "Unified" if not unified else "2-Kolumny"),
            ("N", "NastRóżn"), ("P", "PoprzRóżn"), ("→", "KopiujL→P"), ("←", "KopiujP→L"),
            ("F10", "Zamknij"),
        ])
        p = app.theme.palette
        visible = max(1, screen.height - 3)
        half = screen.width // 2

        # Nagłówki kolumn
        l_hdr = f" {left_path.name}{' *' if left_mod else ''}"
        r_hdr = f" {right_path.name}{' *' if right_mod else ''}"
        if not unified:
            screen.put(0, 1, fit(l_hdr, half), p["HEADER"])
            screen.put(half, 1, fit(r_hdr, screen.width - half), p["HEADER"])
        else:
            screen.put(0, 1, fit(f" Unified Diff: {l_hdr} ↔ {r_hdr}", screen.width), p["HEADER"])

        if unified:
            u_lines = list(difflib.unified_diff(left_lines, right_lines,
                                                fromfile=left_path.name, tofile=right_path.name, lineterm=""))
            if not u_lines:
                u_lines = ["(Pliki są identyczne)"]
            top = max(0, min(top, max(0, len(u_lines) - visible)))
            for idx in range(visible):
                y = 2 + idx
                i = top + idx
                if i < len(u_lines):
                    line = u_lines[i]
                    st = p["DIFF_ADD"] if line.startswith("+") else p["DIFF_DEL"] if line.startswith("-") else \
                         p["DIFF_CHG"] if line.startswith("@@") else p["DIFF_EQ"]
                    screen.put(0, y, fit(line, screen.width), st)
                else:
                    screen.put(0, y, " " * screen.width, p["PANEL"])
        else:
            top = max(0, min(top, max(0, len(rows) - visible)))
            active_hunk = hunks[hunk_cursor] if hunks else None
            for idx in range(visible):
                y = 2 + idx
                i = top + idx
                if i >= len(rows):
                    screen.put(0, y, " " * screen.width, p["PANEL"])
                    continue
                row = rows[i]
                is_active = active_hunk is not None and row.hunk_index == hunk_cursor
                if row.tag == "equal":
                    ls = rs = p["DIFF_EQ"]
                elif row.tag == "delete":
                    ls, rs = p["DIFF_DEL"], p["PANEL"]
                elif row.tag == "insert":
                    ls, rs = p["PANEL"], p["DIFF_ADD"]
                else:
                    ls = rs = p["DIFF_CHG"]
                marker = "▶" if is_active else " "
                l_num = f"{row.left_no:>4} " if row.left_no is not None else "     "
                r_num = f"{row.right_no:>4} " if row.right_no is not None else "     "
                screen.put(0, y, fit(marker + l_num + row.left_text.replace("\t", "    "), half - 1), ls)
                screen.put(half - 1, y, "│", p["HEADER"] if is_active else p["PANEL"])
                screen.put(half, y, fit(" " + r_num + row.right_text.replace("\t", "    "), screen.width - half), rs)

        info = status or (f"Różnice: {len(hunks)} (aktywna: {hunk_cursor + 1}/{len(hunks)})" if hunks else "Pliki są identyczne.")
        screen.put(0, screen.height - 1, fit(" " + info, screen.width), p["ALERT"] if status else p["STATUS"])
        screen.flush()

        key = app.read_key(0.3, mouse=True)
        if key is None or key == "MOD_CHANGE":
            continue
        status = ""
        if isinstance(key, Mouse):
            if key.action == "wheel_up":
                top = max(0, top - 3)
            elif key.action == "wheel_down":
                top += 3
            continue
        if key in ("ESC", "F10", "CTRL_C"):
            if left_mod or right_mod:
                ch = app.dialog("Niezapisane zmiany", ["Zapisać zmodyfikowane pliki przed zamknięciem?"],
                                ["Zapisz", "Nie zapisuj", "Anuluj"])
                if ch == 0:
                    if left_mod:
                        left_path.write_text("\n".join(left_lines) + "\n", encoding=left_enc)
                    if right_mod:
                        right_path.write_text("\n".join(right_lines) + "\n", encoding=right_enc)
                    break
                if ch == 1:
                    break
            else:
                break
        elif key == "F2":
            if left_mod:
                left_path.write_text("\n".join(left_lines) + "\n", encoding=left_enc)
                left_mod = False
            if right_mod:
                right_path.write_text("\n".join(right_lines) + "\n", encoding=right_enc)
                right_mod = False
            status = "Zapisano zmiany."
        elif key == "F4":
            unified = not unified
            top = 0
        elif key == "UP":
            top = max(0, top - 1)
        elif key == "DOWN":
            top += 1
        elif key == "PGUP":
            top = max(0, top - visible)
        elif key == "PGDN":
            top += visible
        elif key == "HOME":
            top = 0
        elif key == "END":
            top = len(rows)
        elif key in ("n", "N") and hunks:
            hunk_cursor = (hunk_cursor + 1) % len(hunks)
            top = max(0, hunks[hunk_cursor].row_start - 2)
        elif key in ("p", "P") and hunks:
            hunk_cursor = (hunk_cursor - 1) % len(hunks)
            top = max(0, hunks[hunk_cursor].row_start - 2)
        elif key in ("RIGHT", "F5") and hunks:
            h = hunks[hunk_cursor]
            right_lines[h.j1:h.j2] = left_lines[h.i1:h.i2]
            right_mod = True
            status = "Przeniesiono blok: Lewy → Prawy."
        elif key == "LEFT" and hunks:
            h = hunks[hunk_cursor]
            left_lines[h.i1:h.i2] = right_lines[h.j1:h.j2]
            left_mod = True
            status = "Przeniesiono blok: Prawy → Lewy."


# =============================================================================
#  Synchronizacja katalogów (Sync Dirs - Ctrl+X Y)
# =============================================================================

@dataclass
class SyncItem:
    rel: str
    action: str          # "copy_right", "copy_left", "delete_right", "equal", "skip"
    left_size: int | None
    right_size: int | None
    left_mtime: float | None
    right_mtime: float | None


def plan_sync(left_dir: Path, right_dir: Path, mask: str = "*", mirror: bool = False,
              compare_content: bool = False, tick=None) -> list[SyncItem]:
    """Tworzy plan synchronizacji drzew katalogów left_dir <-> right_dir."""
    patterns = [m.strip().casefold() for m in mask.split(";") if m.strip()] or ["*"]

    def collect(root: Path) -> dict[str, tuple[int, float]]:
        result: dict[str, tuple[int, float]] = {}
        for dirpath, _, files in os.walk(root):
            for fname in files:
                if not any(fnmatch.fnmatchcase(fname.casefold(), p) for p in patterns):
                    continue
                full = Path(dirpath) / fname
                try:
                    st = full.stat()
                    rel = full.relative_to(root).as_posix()
                    result[rel] = (st.st_size, st.st_mtime)
                except OSError:
                    continue
                if tick:
                    tick()
        return result

    l_files = collect(left_dir)
    r_files = collect(right_dir)
    l_ci = {k.casefold(): k for k in l_files}
    r_ci = {k.casefold(): k for k in r_files}
    items: list[SyncItem] = []

    for key in sorted(set(l_ci) | set(r_ci)):
        lk = l_ci.get(key)
        rk = r_ci.get(key)
        if lk and not rk:
            ls, lm = l_files[lk]
            items.append(SyncItem(lk, "copy_right", ls, None, lm, None))
        elif rk and not lk:
            rs, rm = r_files[rk]
            action = "delete_right" if mirror else "copy_left"
            items.append(SyncItem(rk, action, None, rs, None, rm))
        elif lk and rk:
            ls, lm = l_files[lk]
            rs, rm = r_files[rk]
            same = (ls == rs) and (
                (_sha256(left_dir / lk) == _sha256(right_dir / rk)) if compare_content else abs(lm - rm) <= 2
            )
            if same:
                items.append(SyncItem(lk, "equal", ls, rs, lm, rm))
            elif lm >= rm or mirror:
                items.append(SyncItem(lk, "copy_right", ls, rs, lm, rm))
            else:
                items.append(SyncItem(lk, "copy_left", ls, rs, lm, rm))
    return items


def execute_sync(left_dir: Path, right_dir: Path, items: list[SyncItem], tick=None) -> tuple[int, list[str]]:
    done = 0
    errors: list[str] = []
    todo = [it for it in items if it.action in ("copy_right", "copy_left", "delete_right")]
    for idx, it in enumerate(todo):
        lp = left_dir / Path(*it.rel.split("/"))
        rp = right_dir / Path(*it.rel.split("/"))
        try:
            if it.action == "copy_right":
                rp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(lp, rp)
                done += 1
            elif it.action == "copy_left":
                lp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(rp, lp)
                done += 1
            elif it.action == "delete_right":
                rp.unlink(missing_ok=True)
                done += 1
        except OSError as exc:
            errors.append(f"{it.rel}: {exc}")
        if tick:
            tick(idx + 1, len(todo))
    return done, errors


def run_sync_dialog(app, left_dir: Path, right_dir: Path):
    """Interaktywne okno synchronizacji katalogów z podglądem strzałek i edycją planu."""
    vals = app.form("Synchronizacja katalogów", [
        ("Maska plików:", "*"),
        ("Tryb lustrzany L→P (usuwa nadmiar w P, tak/nie):", "nie"),
        ("Porównaj zawartość SHA-256 (tak/nie):", "nie"),
    ], width=76)
    if not vals:
        return
    mask = vals[0].strip() or "*"
    mirror = vals[1].strip().lower().startswith("t")
    by_content = vals[2].strip().lower().startswith("t")

    items = app.work("Analiza katalogów", left_dir.name,
                     lambda tick: plan_sync(left_dir, right_dir, mask, mirror, by_content, lambda: tick(0, 0)))
    if items is None:
        return
    show_equal = False
    index = 0
    from mc import host
    _h = host()
    fit, human_size = _h.fit, _h.human_size

    arrows = {"copy_right": "  →  ", "copy_left": "  ←  ", "delete_right": "  ✕P ", "equal": "  =  ", "skip": "  ·  "}
    cycle = ["copy_right", "copy_left", "delete_right", "skip"]

    while True:
        shown = [it for it in items if show_equal or it.action != "equal"]

        def make_rows():
            out = []
            for it in shown:
                ls = human_size(it.left_size) if it.left_size is not None else "-"
                rs = human_size(it.right_size) if it.right_size is not None else "-"
                out.append(f"{''.join(fit(it.rel, 52))} {ls:>10} {arrows[it.action]} {rs:>10}")
            return out

        todo_cnt = sum(1 for it in items if it.action in ("copy_right", "copy_left", "delete_right"))
        key, index = app.pick(
            f"Synchronizacja ({todo_cnt} do wykonania, {'Lustro' if mirror else '2-stronna'})",
            make_rows,
            [("F5/Enter", "Synchronizuj"), ("Spacja", "Zmień kierunek"), ("E", "Pokaż równe"), ("Esc", "Zamknij")],
            index=index, extra=("F5", " ", "E"), width=104,
            empty="Katalogi są w pełni zsynchronizowane.",
        )
        if key == "ESC":
            return
        if key == "E":
            show_equal = not show_equal
        elif key == " " and shown:
            it = shown[index]
            cur = cycle.index(it.action) if it.action in cycle else 0
            nxt = cycle[(cur + 1) % len(cycle)]
            if nxt == "copy_right" and it.left_size is None:
                nxt = "copy_left"
            if nxt == "copy_left" and it.right_size is None:
                nxt = "delete_right" if it.right_size is not None else "skip"
            if nxt == "delete_right" and it.right_size is None:
                nxt = "skip"
            it.action = nxt
        elif key in ("ENTER", "F5"):
            if not todo_cnt:
                app.status = "Brak plików do synchronizacji."
                return
            if app.dialog("Potwierdź synchronizację", [f"Liczba operacji do wykonania: {todo_cnt}"],
                          ["Wykonaj", "Anuluj"]) == 0:
                res = app.work("Synchronizacja", left_dir.name,
                               lambda tick: execute_sync(left_dir, right_dir, items, tick))
                if res:
                    done, errs = res
                    app.refresh()
                    app.status = f"Zsynchronizowano plików: {done}"
                    if errs:
                        app.dialog("Błędy synchronizacji", errs[:10], ["OK"], error=True)
                return
