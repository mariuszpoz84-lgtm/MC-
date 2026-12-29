"""Wbudowany edytor tekstu w stylu Midnight Commander (mcedit, F4 / Shift+F4)."""

from __future__ import annotations

import codecs
import os
import re
from pathlib import Path

ENCODINGS = ["utf-8", "utf-8-sig", "cp1250", "cp852", "latin-1", "utf-16"]

# Lekkie reguły podświetlania składni wg rozszerzenia
_KEYWORDS = {
    "py": {
        "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
        "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
        "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
        "try", "while", "with", "yield", "match", "case",
    },
    "js": {
        "async", "await", "break", "case", "catch", "class", "const", "continue", "default",
        "delete", "do", "else", "export", "extends", "false", "finally", "for", "from", "function",
        "if", "import", "in", "instanceof", "let", "new", "null", "of", "return", "static",
        "super", "switch", "this", "throw", "true", "try", "typeof", "undefined", "var", "void",
        "while", "yield",
    },
    "c": {
        "auto", "bool", "break", "case", "char", "class", "const", "continue", "default", "do",
        "double", "else", "enum", "extern", "false", "float", "for", "goto", "if", "include",
        "inline", "int", "long", "namespace", "new", "nullptr", "private", "public", "return",
        "short", "signed", "sizeof", "static", "struct", "switch", "template", "this", "true",
        "typedef", "typename", "unsigned", "using", "virtual", "void", "volatile", "while",
    },
    "ps": {
        "begin", "break", "catch", "class", "continue", "do", "else", "elseif", "end", "enum",
        "exit", "filter", "finally", "for", "foreach", "function", "if", "in", "param", "process",
        "return", "switch", "throw", "trap", "try", "until", "using", "while",
    },
    "sql": {
        "select", "from", "where", "insert", "into", "values", "update", "set", "delete",
        "create", "table", "drop", "alter", "join", "left", "right", "inner", "outer", "on",
        "group", "by", "order", "asc", "desc", "limit", "as", "and", "or", "not", "null",
        "primary", "key", "index", "view", "distinct", "having", "union",
    },
}

_EXT_LANG = {
    ".py": "py", ".pyw": "py",
    ".js": "js", ".ts": "js", ".jsx": "js", ".tsx": "js",
    ".c": "c", ".h": "c", ".cpp": "c", ".hpp": "c", ".cs": "c", ".java": "c", ".go": "c", ".rs": "c",
    ".ps1": "ps", ".psm1": "ps",
    ".sql": "sql",
    ".json": "json",
    ".ini": "ini", ".cfg": "ini", ".toml": "ini", ".conf": "ini",
    ".html": "xml", ".htm": "xml", ".xml": "xml", ".svg": "xml",
    ".bat": "bat", ".cmd": "bat",
    ".md": "md",
}

_TOKEN_RE = re.compile(
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b|\b[A-Za-z_]\w*\b)'
)


def detect_lang(path: Path | None) -> str:
    if not path:
        return ""
    return _EXT_LANG.get(path.suffix.lower(), "")


def highlight_line(line: str, lang: str) -> list[tuple[str, str]]:
    """Zwraca segmenty (tekst, token_koloru) dla jednego wiersza."""
    if not lang or not line:
        return [(line, "PANEL")]
    # Komentarze całoliniowe lub od znaku
    comment_prefix = {"py": "#", "ps": "#", "ini": "#", "js": "//", "c": "//", "sql": "--"}.get(lang)
    code_part, comment_part = line, ""
    if lang == "bat" and re.match(r"^\s*(rem\b|::)", line, re.IGNORECASE):
        return [(line, "SYN_COM")]
    if lang == "md":
        if line.lstrip().startswith("#"):
            return [(line, "SYN_KW")]
        if line.lstrip().startswith((">", "-", "*", "+")):
            return [(line, "SYN_STR")]
        return [(line, "PANEL")]
    if lang == "ini":
        stripped = line.lstrip()
        if stripped.startswith((";", "#")):
            return [(line, "SYN_COM")]
        if stripped.startswith("[") and stripped.rstrip().endswith("]"):
            return [(line, "SYN_KW")]
    if comment_prefix:
        # Proste szukanie komentarza poza napisami
        in_q = ""
        i = 0
        while i < len(line):
            ch = line[i]
            if in_q:
                if ch == "\\" and i + 1 < len(line):
                    i += 2
                    continue
                if ch == in_q:
                    in_q = ""
            else:
                if ch in ('"', "'"):
                    in_q = ch
                elif line.startswith(comment_prefix, i):
                    code_part, comment_part = line[:i], line[i:]
                    break
            i += 1

    kws = _KEYWORDS.get(lang, set())
    ci_lang = lang in ("ps", "sql")
    out: list[tuple[str, str]] = []
    pos = 0
    for m in _TOKEN_RE.finditer(code_part):
        if m.start() > pos:
            out.append((code_part[pos:m.start()], "PANEL"))
        tok = m.group(0)
        if tok[0] in ('"', "'"):
            out.append((tok, "SYN_STR"))
        elif tok[0].isdigit():
            out.append((tok, "SYN_NUM"))
        elif lang == "json" and tok in ("true", "false", "null"):
            out.append((tok, "SYN_KW"))
        elif (tok.lower() if ci_lang else tok) in kws:
            out.append((tok, "SYN_KW"))
        else:
            out.append((tok, "PANEL"))
        pos = m.end()
    if pos < len(code_part):
        out.append((code_part[pos:], "PANEL"))
    if comment_part:
        out.append((comment_part, "SYN_COM"))
    return out


class EditorBuffer:
    """Bufor edytora tekstu z Undo/Redo, zaznaczaniem bloków i wyszukiwaniem/zamianą."""

    MAX_UNDO = 200

    def __init__(self, path: Path | None = None, text: str | None = None):
        self.path = path
        self.encoding = "utf-8"
        self.eol = "\r\n"
        self.lines: list[str] = [""]
        self.row = 0
        self.col = 0
        self.top = 0
        self.left = 0
        self.modified = False
        self.show_line_numbers = True
        self.lang = detect_lang(path)
        self.anchor: tuple[int, int] | None = None
        self._undo: list[tuple[list[str], int, int]] = []
        self._redo: list[tuple[list[str], int, int]] = []
        if text is not None:
            self._load_text(text)
        elif path and path.exists():
            self.load(path)

    def _load_text(self, text: str):
        self.eol = "\r\n" if "\r\n" in text else ("\n" if "\n" in text else "\r\n")
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if not self.lines:
            self.lines = [""]

    def load(self, path: Path):
        raw = path.read_bytes()
        if raw.startswith(codecs.BOM_UTF8):
            self.encoding = "utf-8-sig"
            text = raw.decode("utf-8-sig", "replace")
        elif raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
            self.encoding = "utf-16"
            text = raw.decode("utf-16", "replace")
        else:
            try:
                text = raw.decode("utf-8")
                self.encoding = "utf-8"
            except UnicodeDecodeError:
                text = raw.decode("cp1250", "replace")
                self.encoding = "cp1250"
        self._load_text(text)
        self.path = path
        self.lang = detect_lang(path)
        self.modified = False
        self.row = self.col = self.top = self.left = 0
        self.anchor = None
        self._undo.clear()
        self._redo.clear()

    def save(self, path: Path | None = None):
        target = path or self.path
        if target is None:
            raise ValueError("Nie podano ścieżki pliku.")
        content = self.eol.join(self.lines)
        data = content.encode(self.encoding, "replace")
        tmp = target.with_name(target.name + ".tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        self.path = target
        self.lang = detect_lang(target)
        self.modified = False

    def _snapshot(self):
        self._undo.append((list(self.lines), self.row, self.col))
        if len(self._undo) > self.MAX_UNDO:
            del self._undo[:-self.MAX_UNDO]
        self._redo.clear()

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append((list(self.lines), self.row, self.col))
        self.lines, self.row, self.col = self._undo.pop()
        self.anchor = None
        self.modified = True
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append((list(self.lines), self.row, self.col))
        self.lines, self.row, self.col = self._redo.pop()
        self.anchor = None
        self.modified = True
        return True

    def clamp(self):
        self.row = max(0, min(self.row, len(self.lines) - 1))
        self.col = max(0, min(self.col, len(self.lines[self.row])))

    def selection_bounds(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self.anchor is None:
            return None
        a, b = self.anchor, (self.row, self.col)
        if a == b:
            return None
        return (a, b) if a < b else (b, a)

    def get_selected_text(self) -> str:
        bounds = self.selection_bounds()
        if not bounds:
            return ""
        (r1, c1), (r2, c2) = bounds
        if r1 == r2:
            return self.lines[r1][c1:c2]
        parts = [self.lines[r1][c1:]]
        parts.extend(self.lines[r1 + 1:r2])
        parts.append(self.lines[r2][:c2])
        return "\n".join(parts)

    def delete_selection(self, record: bool = True) -> bool:
        bounds = self.selection_bounds()
        if not bounds:
            return False
        if record:
            self._snapshot()
        (r1, c1), (r2, c2) = bounds
        prefix = self.lines[r1][:c1]
        suffix = self.lines[r2][c2:]
        self.lines[r1:r2 + 1] = [prefix + suffix]
        self.row, self.col = r1, c1
        self.anchor = None
        self.modified = True
        return True

    def insert_text(self, text: str):
        if not text:
            return
        self._snapshot()
        if self.selection_bounds():
            self.delete_selection(record=False)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        parts = text.split("\n")
        cur = self.lines[self.row]
        before, after = cur[:self.col], cur[self.col:]
        if len(parts) == 1:
            self.lines[self.row] = before + parts[0] + after
            self.col += len(parts[0])
        else:
            new_lines = [before + parts[0], *parts[1:-1], parts[-1] + after]
            self.lines[self.row:self.row + 1] = new_lines
            self.row += len(parts) - 1
            self.col = len(parts[-1])
        self.modified = True

    def newline(self):
        self._snapshot()
        if self.selection_bounds():
            self.delete_selection(record=False)
        cur = self.lines[self.row]
        before, after = cur[:self.col], cur[self.col:]
        indent = re.match(r"[ \t]*", before).group(0)
        self.lines[self.row:self.row + 1] = [before, indent + after]
        self.row += 1
        self.col = len(indent)
        self.modified = True

    def backspace(self):
        if self.selection_bounds():
            self.delete_selection()
            return
        if self.col == 0 and self.row == 0:
            return
        self._snapshot()
        if self.col > 0:
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col - 1] + line[self.col:]
            self.col -= 1
        else:
            prev = self.lines[self.row - 1]
            cur = self.lines.pop(self.row)
            self.row -= 1
            self.col = len(prev)
            self.lines[self.row] = prev + cur
        self.modified = True

    def delete_char(self):
        if self.selection_bounds():
            self.delete_selection()
            return
        line = self.lines[self.row]
        if self.col < len(line):
            self._snapshot()
            self.lines[self.row] = line[:self.col] + line[self.col + 1:]
            self.modified = True
        elif self.row + 1 < len(self.lines):
            self._snapshot()
            self.lines[self.row] = line + self.lines.pop(self.row + 1)
            self.modified = True

    def delete_line(self):
        self._snapshot()
        if len(self.lines) == 1:
            self.lines[0] = ""
            self.col = 0
        else:
            self.lines.pop(self.row)
            self.clamp()
        self.anchor = None
        self.modified = True

    def indent(self, unindent: bool = False):
        self._snapshot()
        bounds = self.selection_bounds()
        if bounds:
            r1, r2 = bounds[0][0], bounds[1][0]
            for r in range(r1, r2 + 1):
                if unindent:
                    if self.lines[r].startswith("    "):
                        self.lines[r] = self.lines[r][4:]
                    elif self.lines[r].startswith("\t"):
                        self.lines[r] = self.lines[r][1:]
                else:
                    self.lines[r] = "    " + self.lines[r]
            self.clamp()
        elif unindent:
            line = self.lines[self.row]
            if line.startswith("    "):
                self.lines[self.row] = line[4:]
                self.col = max(0, self.col - 4)
            elif line.startswith("\t"):
                self.lines[self.row] = line[1:]
                self.col = max(0, self.col - 1)
        else:
            self.insert_text("    ")
            return
        self.modified = True

    def move(self, drow: int = 0, dcol: int = 0, extend: bool = False):
        if extend and self.anchor is None:
            self.anchor = (self.row, self.col)
        elif not extend:
            self.anchor = None
        if drow:
            self.row = max(0, min(self.row + drow, len(self.lines) - 1))
            self.col = min(self.col, len(self.lines[self.row]))
        if dcol:
            if dcol < 0:
                for _ in range(-dcol):
                    if self.col > 0:
                        self.col -= 1
                    elif self.row > 0:
                        self.row -= 1
                        self.col = len(self.lines[self.row])
            else:
                for _ in range(dcol):
                    if self.col < len(self.lines[self.row]):
                        self.col += 1
                    elif self.row + 1 < len(self.lines):
                        self.row += 1
                        self.col = 0

    def word_move(self, direction: int, extend: bool = False):
        if extend and self.anchor is None:
            self.anchor = (self.row, self.col)
        elif not extend:
            self.anchor = None
        line = self.lines[self.row]
        if direction < 0:
            if self.col == 0 and self.row > 0:
                self.row -= 1
                self.col = len(self.lines[self.row])
                return
            i = self.col
            while i > 0 and not (line[i - 1].isalnum() or line[i - 1] == "_"):
                i -= 1
            while i > 0 and (line[i - 1].isalnum() or line[i - 1] == "_"):
                i -= 1
            self.col = i
        else:
            if self.col >= len(line) and self.row + 1 < len(self.lines):
                self.row += 1
                self.col = 0
                return
            i = self.col
            while i < len(line) and (line[i].isalnum() or line[i] == "_"):
                i += 1
            while i < len(line) and not (line[i].isalnum() or line[i] == "_"):
                i += 1
            self.col = i

    def select_all(self):
        self.anchor = (0, 0)
        self.row = len(self.lines) - 1
        self.col = len(self.lines[-1])

    def copy_block_here(self) -> bool:
        text = self.get_selected_text()
        if not text:
            return False
        self.anchor = None
        self.insert_text(text)
        return True

    def move_block_here(self) -> bool:
        bounds = self.selection_bounds()
        if not bounds:
            return False
        text = self.get_selected_text()
        target = (self.row, self.col)
        self._snapshot()
        # Skoryguj pozycję docelową jeśli znajduje się po usuwanym bloku
        (r1, c1), (r2, c2) = bounds
        if r1 <= target[0] <= r2 and not (target < (r1, c1) or target > (r2, c2)):
            return False
        self.delete_selection(record=False)
        tr, tc = target
        if tr > r2:
            tr -= (r2 - r1)
        elif tr == r2 and tc >= c2:
            tr = r1
            tc = c1 + (tc - c2)
        self.row, self.col = tr, tc
        self.clamp()
        # Wstaw bez drugiego snapshotu
        parts = text.split("\n")
        cur = self.lines[self.row]
        before, after = cur[:self.col], cur[self.col:]
        if len(parts) == 1:
            self.lines[self.row] = before + parts[0] + after
            self.col += len(parts[0])
        else:
            self.lines[self.row:self.row + 1] = [before + parts[0], *parts[1:-1], parts[-1] + after]
            self.row += len(parts) - 1
            self.col = len(parts[-1])
        self.modified = True
        return True

    def find(self, query: str, forward: bool = True, use_regex: bool = False,
             case_sensitive: bool = False) -> bool:
        if not query:
            return False
        flags = 0 if case_sensitive else re.IGNORECASE
        pat = re.compile(query if use_regex else re.escape(query), flags)
        total = len(self.lines)
        if forward:
            order = [(self.row, self.col + 1)] + [(r, 0) for r in range(self.row + 1, total)] + [
                (r, 0) for r in range(0, self.row + 1)]
            for r, start_c in order:
                m = pat.search(self.lines[r], start_c)
                if m:
                    self.anchor = (r, m.start())
                    self.row, self.col = r, m.end()
                    return True
        else:
            for r in list(range(self.row, -1, -1)) + list(range(total - 1, self.row, -1)):
                limit = self.col if r == self.row else len(self.lines[r])
                matches = list(pat.finditer(self.lines[r][:limit]))
                if matches:
                    m = matches[-1]
                    self.anchor = (r, m.start())
                    self.row, self.col = r, m.end()
                    return True
        return False

    def replace_all(self, query: str, replacement: str, use_regex: bool = False,
                    case_sensitive: bool = False) -> int:
        if not query:
            return 0
        flags = 0 if case_sensitive else re.IGNORECASE
        pat = re.compile(query if use_regex else re.escape(query), flags)
        repl = replacement if use_regex else (lambda _m: replacement)
        count = 0
        new_lines = []
        for line in self.lines:
            updated, n = pat.subn(repl, line)
            count += n
            new_lines.append(updated)
        if count:
            self._snapshot()
            self.lines = new_lines
            self.clamp()
            self.anchor = None
            self.modified = True
        return count


def write_clipboard(text: str):
    """Zapisuje tekst do schowka Windows."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    user32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    encoded = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return
    try:
        user32.EmptyClipboard()
        handle = k32.GlobalAlloc(0x0042, len(encoded))
        if not handle:
            return
        ptr = k32.GlobalLock(handle)
        if ptr:
            ctypes.memmove(ptr, encoded, len(encoded))
            k32.GlobalUnlock(handle)
            user32.SetClipboardData(13, handle)  # CF_UNICODETEXT
    finally:
        user32.CloseClipboard()


def run_editor(app, path: Path | None, create_new: bool = False):
    """Uruchamia pełnoekranowy edytor mcedit wewnątrz aplikacji App."""
    buf = EditorBuffer(path if not create_new else None)
    if create_new:
        buf.path = path
        buf.lang = detect_lang(path)
    last_query = ""
    last_regex = False
    status = "Nowy plik" if create_new else ""

    base_keys = [
        ("F1", "Pomoc"), ("F2", "Zapisz"), ("F3", "Zaznacz"), ("F4", "Zamień"),
        ("F5", "KopiujBl"), ("F6", "PrzenBl"), ("F7", "Szukaj"), ("F8", "UsuńBl"),
        ("F9", "Kodow"), ("F10", "Wyjdź"),
    ]
    ctrl_keys = [
        ("^S", "Zapisz"), ("^Z", "Cofnij"), ("^Y", "Ponów"), ("^A", "Wszystko"),
        ("^C", "Kopiuj"), ("^X", "Wytnij"), ("^V", "Wklej"), ("^G", "DoLinii"),
        ("^K", "UsuńWiersz"), ("^L", "Numery"),
    ]
    shift_keys = [
        ("S+F2", "ZapiszJako"), ("S+F7", "SzukajWst"), ("S+Tab", "CofnijWcięcie"),
        ("S+↑↓←→", "Zaznaczaj"), ("Esc", "Wyjdź"),
    ]
    alt_keys = [
        ("A+L", "DoLinii"), ("A+E", "Kodowanie"), ("A+R", "EOL CRLF/LF"), ("A+N", "Numery"),
    ]

    def current_keys():
        mods = getattr(app.console, "modifiers", frozenset())
        if "CTRL" in mods:
            return ctrl_keys
        if "SHIFT" in mods:
            return shift_keys
        if "ALT" in mods:
            return alt_keys
        return base_keys

    def ensure_visible(rows: int, text_w: int):
        if buf.row < buf.top:
            buf.top = buf.row
        elif buf.row >= buf.top + rows:
            buf.top = buf.row - rows + 1
        if buf.col < buf.left:
            buf.left = buf.col
        elif buf.col >= buf.left + text_w:
            buf.left = buf.col - text_w + 1

    def save_as():
        nonlocal status
        default = str(buf.path.name if buf.path else "nowy.txt")
        base_dir = buf.path.parent if buf.path else (app.panel.path or Path.cwd())
        vals = app.form("Zapisz jako", [("Nazwa pliku:", default)], width=70)
        if not vals or not vals[0].strip():
            return False
        target = Path(vals[0].strip())
        if not target.is_absolute():
            target = base_dir / target
        try:
            buf.save(target)
            status = f"Zapisano: {target.name}"
            return True
        except OSError as exc:
            status = f"Błąd zapisu: {exc}"
            return False

    def do_save() -> bool:
        nonlocal status
        if buf.path is None:
            return save_as()
        try:
            buf.save()
            status = f"Zapisano: {buf.path.name}"
            return True
        except OSError as exc:
            status = f"Błąd zapisu: {exc}"
            return False

    screen = app.screen
    from mc import host
    _h = host()
    Mouse, fit, read_clipboard = _h.Mouse, _h.fit, _h.read_clipboard

    while True:
        screen.begin()
        app.zones = []
        app.draw_keys(current_keys())
        rows = max(1, screen.height - 2)
        gutter = (len(str(len(buf.lines))) + 2) if buf.show_line_numbers else 0
        text_w = max(10, screen.width - gutter)
        ensure_visible(rows, text_w)

        p = app.theme.palette
        sel = buf.selection_bounds()

        for y_off in range(rows):
            line_idx = buf.top + y_off
            y = 1 + y_off
            if line_idx >= len(buf.lines):
                if gutter:
                    screen.put(0, y, " " * gutter, p["LINENUM"])
                screen.put(gutter, y, " " * text_w, p["PANEL"])
                continue
            if gutter:
                num = f"{line_idx + 1:>{gutter - 1}} "
                screen.put(0, y, num, p["LINENUM"])
            line = buf.lines[line_idx]
            segments = highlight_line(line, buf.lang)
            # Rysuj znak po znaku w oknie [buf.left : buf.left + text_w]
            char_styles: list[tuple[str, str]] = []
            for seg_text, tok in segments:
                st = p[tok]
                for ch in seg_text:
                    char_styles.append((ch, st))
            for col_off in range(text_w):
                c_idx = buf.left + col_off
                if c_idx < len(char_styles):
                    ch, st = char_styles[c_idx]
                    if ch == "\t":
                        ch = " "
                else:
                    ch, st = " ", p["PANEL"]
                if sel:
                    (r1, c1), (r2, c2) = sel
                    in_sel = (r1 < line_idx < r2) or (r1 == r2 == line_idx and c1 <= c_idx < c2) or (
                        r1 == line_idx < r2 and c_idx >= c1) or (r1 < line_idx == r2 and c_idx < c2)
                    if in_sel:
                        st = p["SYN_SEL"]
                if line_idx == buf.row and c_idx == buf.col:
                    st = p["CURSOR"]
                screen.put(gutter + col_off, y, ch, st)

        # Dolny pasek statusu edytora
        name = buf.path.name if buf.path else "(nowy plik)"
        mod = " *" if buf.modified else ""
        eol_label = "CRLF" if buf.eol == "\r\n" else "LF"
        left_info = f" {status or (name + mod)}"
        right_info = f" W:{buf.row + 1}/{len(buf.lines)} K:{buf.col + 1}  {buf.encoding} {eol_label} {buf.lang or 'txt'} "
        screen.put(0, screen.height - 1, fit(left_info, screen.width), p["ALERT"] if status else p["STATUS"])
        if len(right_info) < screen.width:
            screen.put(screen.width - len(right_info), screen.height - 1, right_info, p["KEY"])
        screen.flush()

        key = app.read_key(0.25, mouse=True)
        if key is None or key == "MOD_CHANGE":
            continue
        status = ""

        if isinstance(key, Mouse):
            if key.action == "wheel_up":
                buf.top = max(0, buf.top - 3)
            elif key.action == "wheel_down":
                buf.top = min(max(0, len(buf.lines) - 1), buf.top + 3)
            elif key.action == "left" and 1 <= key.y < screen.height - 1:
                buf.row = min(len(buf.lines) - 1, buf.top + key.y - 1)
                buf.col = min(len(buf.lines[buf.row]), buf.left + max(0, key.x - gutter))
                buf.anchor = None
            continue

        if key in ("F10", "ESC"):
            if buf.modified:
                choice = app.dialog("Niezapisane zmiany", [f"Plik: {name}", "", "Zapisać zmiany przed wyjściem?"],
                                    ["Zapisz", "Nie zapisuj", "Anuluj"])
                if choice == 0:
                    if do_save():
                        break
                elif choice == 1:
                    break
            else:
                break
        elif key == "F1":
            app.dialog("Pomoc - Edytor (mcedit)", [
                "F2 / Ctrl+S          Zapisz plik    |  Shift+F2   Zapisz jako",
                "F3 / Shift+Strzałki  Zaznacz blok   |  Ctrl+A     Zaznacz wszystko",
                "F5 / F6 / F8         Kopiuj / Przenieś / Usuń zaznaczony blok",
                "F7 / Shift+F7        Szukaj / Szukaj wstecz",
                "F4                   Szukaj i zamień (z obsługą regex)",
                "Ctrl+Z / Ctrl+Y      Cofnij / Ponów",
                "Ctrl+C / X / V       Schowek (Kopiuj / Wytnij / Wklej)",
                "Ctrl+G / Alt+L       Skocz do linii |  Ctrl+K     Usuń linię",
                "F9 / Alt+E           Zmień kodowanie / końce linii (CRLF/LF)",
                "Ctrl+L / Alt+N       Pokaż / ukryj numery linii",
                "F10 / Esc            Wyjście z edytora",
            ], ["OK"])
        elif key in ("F2", "CTRL_S"):
            do_save()
        elif key == "SHIFT_F2":
            save_as()
        elif key == "F3":
            if buf.anchor is None:
                buf.anchor = (buf.row, buf.col)
                status = "Zaznaczanie bloku włączone."
            else:
                buf.anchor = None
                status = "Zaznaczanie wyłączone."
        elif key == "F4":
            vals = app.form("Szukaj i zamień", [
                ("Szukaj:", last_query),
                ("Zamień na:", ""),
                ("Regex (tak/nie):", "tak" if last_regex else "nie"),
            ], width=70)
            if vals and vals[0]:
                last_query = vals[0]
                last_regex = vals[2].strip().lower().startswith("t")
                try:
                    n = buf.replace_all(vals[0], vals[1], use_regex=last_regex)
                    status = f"Zamieniono wystąpień: {n}"
                except re.error as exc:
                    status = f"Błędny regex: {exc}"
        elif key == "F5":
            if buf.copy_block_here():
                status = "Skopiowano blok."
        elif key == "F6":
            if buf.move_block_here():
                status = "Przeniesiono blok."
        elif key in ("F7", "SHIFT_F7"):
            forward = key == "F7"
            vals = app.form("Szukaj wstecz" if not forward else "Szukaj", [
                ("Tekst:", last_query),
                ("Regex (tak/nie):", "tak" if last_regex else "nie"),
            ], width=64)
            if vals and vals[0]:
                last_query = vals[0]
                last_regex = vals[1].strip().lower().startswith("t")
                try:
                    if not buf.find(last_query, forward=forward, use_regex=last_regex):
                        status = "Nie znaleziono."
                except re.error as exc:
                    status = f"Błędny regex: {exc}"
        elif key == "F8":
            if buf.selection_bounds():
                buf.delete_selection()
                status = "Usunięto blok."
            else:
                buf.delete_line()
        elif key in ("F9", "ALT_E"):
            idx = ENCODINGS.index(buf.encoding) if buf.encoding in ENCODINGS else 0
            k2, sel_i = app.pick("Kodowanie i końce linii", lambda: [
                *[f"Kodowanie: {enc}" + ("  ✓" if enc == buf.encoding else "") for enc in ENCODINGS],
                f"Końce linii: CRLF (Windows)" + ("  ✓" if buf.eol == "\r\n" else ""),
                f"Końce linii: LF (Unix)" + ("  ✓" if buf.eol == "\n" else ""),
            ], [("Enter", "Wybierz"), ("Esc", "Zamknij")], index=idx, width=54)
            if k2 == "ENTER":
                if sel_i < len(ENCODINGS):
                    buf.encoding = ENCODINGS[sel_i]
                    buf.modified = True
                    status = f"Kodowanie: {buf.encoding}"
                elif sel_i == len(ENCODINGS):
                    buf.eol = "\r\n"
                    buf.modified = True
                else:
                    buf.eol = "\n"
                    buf.modified = True
        elif key == "ALT_R":
            buf.eol = "\n" if buf.eol == "\r\n" else "\r\n"
            buf.modified = True
            status = f"Końce linii: {'CRLF' if buf.eol == '\r\n' else 'LF'}"
        elif key in ("CTRL_G", "ALT_L"):
            vals = app.form("Przejdź do linii", [("Numer linii:", str(buf.row + 1))], width=44)
            if vals and vals[0].strip().isdigit():
                buf.row = max(0, min(int(vals[0].strip()) - 1, len(buf.lines) - 1))
                buf.col = 0
                buf.anchor = None
        elif key in ("CTRL_L", "ALT_N"):
            buf.show_line_numbers = not buf.show_line_numbers
        elif key == "CTRL_Z":
            status = "Cofnięto." if buf.undo() else "Brak operacji do cofnięcia."
        elif key == "CTRL_Y":
            status = "Ponowiono." if buf.redo() else "Brak operacji do ponowienia."
        elif key == "CTRL_A":
            buf.select_all()
        elif key == "CTRL_C":
            txt = buf.get_selected_text() or buf.lines[buf.row]
            write_clipboard(txt)
            status = "Skopiowano do schowka."
        elif key == "CTRL_X":
            txt = buf.get_selected_text()
            if txt:
                write_clipboard(txt)
                buf.delete_selection()
                status = "Wycięto do schowka."
            else:
                write_clipboard(buf.lines[buf.row] + "\n")
                buf.delete_line()
                status = "Wycięto wiersz."
        elif key in ("PASTE", "CTRL_V"):
            buf.insert_text(read_clipboard())
        elif key == "CTRL_K":
            buf.delete_line()
        elif key == "UP":
            buf.move(-1, 0)
        elif key == "DOWN":
            buf.move(1, 0)
        elif key == "LEFT":
            buf.move(0, -1)
        elif key == "RIGHT":
            buf.move(0, 1)
        elif key == "SHIFT_UP":
            buf.move(-1, 0, extend=True)
        elif key == "SHIFT_DOWN":
            buf.move(1, 0, extend=True)
        elif key == "SHIFT_LEFT":
            buf.move(0, -1, extend=True)
        elif key == "SHIFT_RIGHT":
            buf.move(0, 1, extend=True)
        elif key == "CTRL_LEFT":
            buf.word_move(-1)
        elif key == "CTRL_RIGHT":
            buf.word_move(1)
        elif key == "PGUP":
            buf.move(-rows, 0)
        elif key == "PGDN":
            buf.move(rows, 0)
        elif key == "HOME":
            buf.anchor = None
            buf.col = 0
        elif key == "END":
            buf.anchor = None
            buf.col = len(buf.lines[buf.row])
        elif key == "SHIFT_HOME":
            if buf.anchor is None:
                buf.anchor = (buf.row, buf.col)
            buf.col = 0
        elif key == "SHIFT_END":
            if buf.anchor is None:
                buf.anchor = (buf.row, buf.col)
            buf.col = len(buf.lines[buf.row])
        elif key == "CTRL_HOME":
            buf.anchor = None
            buf.row = buf.col = 0
        elif key == "CTRL_END":
            buf.anchor = None
            buf.row = len(buf.lines) - 1
            buf.col = len(buf.lines[-1])
        elif key == "ENTER":
            buf.newline()
        elif key == "BACKSPACE":
            buf.backspace()
        elif key == "DEL":
            buf.delete_char()
        elif key == "TAB":
            buf.indent(False)
        elif key == "SHIFT_TAB":
            buf.indent(True)
        elif isinstance(key, str) and len(key) == 1:
            buf.insert_text(key)
