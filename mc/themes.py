"""Motywy kolorystyczne (Themes) oraz klasyfikacja kolorów plików wg rozszerzeń."""

from __future__ import annotations

import os


def ansi_style(fg: str, bg: str) -> str:
    def rgb(color: str) -> str:
        return ";".join(str(int(color[i:i + 2], 16)) for i in (0, 2, 4))
    return f"\x1b[38;2;{rgb(fg)};48;2;{rgb(bg)}m"


# Klasy rozszerzeń do kolorowania w panelach
EXT_EXEC = {".exe", ".com", ".bat", ".cmd", ".ps1", ".msi", ".vbs", ".wsf", ".scr"}
EXT_ARCHIVE = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz",
               ".7z", ".rar", ".iso", ".cab", ".zst", ".lzma", ".jar", ".whl"}
EXT_MEDIA = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".mp3",
             ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".wma"}
EXT_IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".svg", ".tif", ".tiff", ".psd"}
EXT_DOC = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".rtf", ".txt", ".md", ".csv"}
EXT_CODE = {".py", ".pyw", ".js", ".ts", ".jsx", ".tsx", ".c", ".h", ".cpp", ".hpp", ".cs", ".java",
            ".go", ".rs", ".rb", ".php", ".html", ".htm", ".css", ".scss", ".json", ".yaml", ".yml",
            ".toml", ".xml", ".sql", ".sh", ".ini", ".cfg", ".conf"}


THEME_NAMES = {
    "classic": "Klasyczny (Norton / MC Blue)",
    "dark": "Ciemny (Dark Modern)",
    "dracula": "Dracula",
    "gruvbox": "Gruvbox Dark",
    "solarized": "Solarized Dark",
    "monokai": "Monokai",
    "high_contrast": "Wysoki kontrast",
}


def _build_theme(p: dict[str, tuple[str, str]]) -> dict[str, str]:
    return {k: ansi_style(fg, bg) for k, (fg, bg) in p.items()}


_RAW_THEMES: dict[str, dict[str, tuple[str, str]]] = {
    "classic": {
        "PANEL": ("55FFFF", "0000AA"),
        "DIR": ("FFFFFF", "0000AA"),
        "PART": ("55FF55", "0000AA"),
        "MARKED": ("FFFF55", "0000AA"),
        "MARKED_CURSOR": ("FFFF55", "006060"),
        "HEADER": ("FFFF55", "0000AA"),
        "CURSOR": ("000000", "00AAAA"),
        "KEYNUM": ("AAAAAA", "000000"),
        "KEY": ("000000", "00AAAA"),
        "MOD_KEY": ("FFFF55", "000000"),
        "MOD_LABEL": ("000000", "55FF55"),
        "STATUS": ("AAAAAA", "000000"),
        "ALERT": ("FFFF55", "000000"),
        "SHADOW": ("555555", "000000"),
        "DIALOG": ("000000", "AAAAAA"),
        "VALUE": ("0000AA", "AAAAAA"),
        "ERROR": ("FFFFFF", "AA0000"),
        "ERROR_VALUE": ("FFFF55", "AA0000"),
        "FIELD": ("FFFFFF", "0000AA"),
        "FIELD_CURSOR": ("0000AA", "FFFFFF"),
        "COMMAND": ("FFFFFF", "000000"),
        "COMMAND_CURSOR": ("000000", "FFFFFF"),
        "PROMPT": ("55FF55", "000000"),
        "HINT": ("555555", "000000"),
        "BUTTON": ("000000", "00AAAA"),
        "BUTTON_ON": ("FFFFFF", "000000"),
        "EXEC": ("55FF55", "0000AA"),
        "ARCHIVE": ("FF55FF", "0000AA"),
        "MEDIA": ("FFAA55", "0000AA"),
        "IMAGE": ("AAFFAA", "0000AA"),
        "DOC": ("DDDDDD", "0000AA"),
        "CODE": ("88DDFF", "0000AA"),
        "LINK": ("00FFFF", "0000AA"),
        "BROKEN_LINK": ("FF5555", "0000AA"),
        "DIFF_ADD": ("55FF55", "004400"),
        "DIFF_DEL": ("FF8888", "550000"),
        "DIFF_CHG": ("FFFF55", "444400"),
        "DIFF_EQ": ("CCCCCC", "0000AA"),
        "SYN_KW": ("FFFF55", "0000AA"),
        "SYN_STR": ("55FF55", "0000AA"),
        "SYN_COM": ("AAAAAA", "0000AA"),
        "SYN_NUM": ("FF88FF", "0000AA"),
        "SYN_SEL": ("000000", "FFFF55"),
        "LINENUM": ("AAAAAA", "000077"),
        "GIT_MOD": ("FFAA55", "0000AA"),
        "GIT_NEW": ("55FF55", "0000AA"),
        "MENU_BAR": ("000000", "00AAAA"),
        "MENU_SEL": ("FFFFFF", "000000"),
    },
    "dark": {
        "PANEL": ("D4D4D4", "1E1E1E"),
        "DIR": ("569CD6", "1E1E1E"),
        "PART": ("4EC9B0", "1E1E1E"),
        "MARKED": ("DCDCAA", "1E1E1E"),
        "MARKED_CURSOR": ("DCDCAA", "264F78"),
        "HEADER": ("9CDCFE", "1E1E1E"),
        "CURSOR": ("FFFFFF", "094771"),
        "KEYNUM": ("858585", "141414"),
        "KEY": ("E0E0E0", "2D2D30"),
        "MOD_KEY": ("DCDCAA", "141414"),
        "MOD_LABEL": ("141414", "4EC9B0"),
        "STATUS": ("CCCCCC", "007ACC"),
        "ALERT": ("FFFF55", "141414"),
        "SHADOW": ("333333", "0C0C0C"),
        "DIALOG": ("E0E0E0", "252526"),
        "VALUE": ("9CDCFE", "252526"),
        "ERROR": ("FFFFFF", "A1260D"),
        "ERROR_VALUE": ("FFFF55", "A1260D"),
        "FIELD": ("FFFFFF", "3C3C3C"),
        "FIELD_CURSOR": ("1E1E1E", "FFFFFF"),
        "COMMAND": ("FFFFFF", "141414"),
        "COMMAND_CURSOR": ("141414", "FFFFFF"),
        "PROMPT": ("4EC9B0", "141414"),
        "HINT": ("6A6A6A", "141414"),
        "BUTTON": ("FFFFFF", "0E639C"),
        "BUTTON_ON": ("141414", "4EC9B0"),
        "EXEC": ("6A9955", "1E1E1E"),
        "ARCHIVE": ("C586C0", "1E1E1E"),
        "MEDIA": ("CE9178", "1E1E1E"),
        "IMAGE": ("4EC9B0", "1E1E1E"),
        "DOC": ("D4D4D4", "1E1E1E"),
        "CODE": ("9CDCFE", "1E1E1E"),
        "LINK": ("4FC1FF", "1E1E1E"),
        "BROKEN_LINK": ("F44747", "1E1E1E"),
        "DIFF_ADD": ("B5CEA8", "1E3A1E"),
        "DIFF_DEL": ("F48771", "4B1818"),
        "DIFF_CHG": ("DCDCAA", "3D3D1A"),
        "DIFF_EQ": ("CCCCCC", "1E1E1E"),
        "SYN_KW": ("569CD6", "1E1E1E"),
        "SYN_STR": ("CE9178", "1E1E1E"),
        "SYN_COM": ("6A9955", "1E1E1E"),
        "SYN_NUM": ("B5CEA8", "1E1E1E"),
        "SYN_SEL": ("FFFFFF", "264F78"),
        "LINENUM": ("858585", "181818"),
        "GIT_MOD": ("E2C08D", "1E1E1E"),
        "GIT_NEW": ("73C991", "1E1E1E"),
        "MENU_BAR": ("CCCCCC", "2D2D30"),
        "MENU_SEL": ("FFFFFF", "094771"),
    },
    "dracula": {
        "PANEL": ("F8F8F2", "282A36"),
        "DIR": ("BD93F9", "282A36"),
        "PART": ("50FA7B", "282A36"),
        "MARKED": ("F1FA8C", "282A36"),
        "MARKED_CURSOR": ("F1FA8C", "44475A"),
        "HEADER": ("8BE9FD", "282A36"),
        "CURSOR": ("282A36", "BD93F9"),
        "KEYNUM": ("6272A4", "1E1F29"),
        "KEY": ("F8F8F2", "44475A"),
        "MOD_KEY": ("F1FA8C", "1E1F29"),
        "MOD_LABEL": ("282A36", "50FA7B"),
        "STATUS": ("F8F8F2", "1E1F29"),
        "ALERT": ("F1FA8C", "1E1F29"),
        "SHADOW": ("44475A", "191A21"),
        "DIALOG": ("F8F8F2", "343746"),
        "VALUE": ("8BE9FD", "343746"),
        "ERROR": ("F8F8F2", "FF5555"),
        "ERROR_VALUE": ("F1FA8C", "FF5555"),
        "FIELD": ("F8F8F2", "44475A"),
        "FIELD_CURSOR": ("282A36", "F8F8F2"),
        "COMMAND": ("F8F8F2", "1E1F29"),
        "COMMAND_CURSOR": ("1E1F29", "F8F8F2"),
        "PROMPT": ("50FA7B", "1E1F29"),
        "HINT": ("6272A4", "1E1F29"),
        "BUTTON": ("282A36", "8BE9FD"),
        "BUTTON_ON": ("282A36", "FF79C6"),
        "EXEC": ("50FA7B", "282A36"),
        "ARCHIVE": ("FF79C6", "282A36"),
        "MEDIA": ("FFB86C", "282A36"),
        "IMAGE": ("8BE9FD", "282A36"),
        "DOC": ("F8F8F2", "282A36"),
        "CODE": ("8BE9FD", "282A36"),
        "LINK": ("8BE9FD", "282A36"),
        "BROKEN_LINK": ("FF5555", "282A36"),
        "DIFF_ADD": ("50FA7B", "1F3D2B"),
        "DIFF_DEL": ("FF5555", "4B2229"),
        "DIFF_CHG": ("F1FA8C", "434224"),
        "DIFF_EQ": ("F8F8F2", "282A36"),
        "SYN_KW": ("FF79C6", "282A36"),
        "SYN_STR": ("F1FA8C", "282A36"),
        "SYN_COM": ("6272A4", "282A36"),
        "SYN_NUM": ("BD93F9", "282A36"),
        "SYN_SEL": ("F8F8F2", "44475A"),
        "LINENUM": ("6272A4", "21222C"),
        "GIT_MOD": ("FFB86C", "282A36"),
        "GIT_NEW": ("50FA7B", "282A36"),
        "MENU_BAR": ("F8F8F2", "44475A"),
        "MENU_SEL": ("282A36", "BD93F9"),
    },
    "gruvbox": {
        "PANEL": ("EBDBB2", "282828"),
        "DIR": ("83A598", "282828"),
        "PART": ("B8BB26", "282828"),
        "MARKED": ("FABD2F", "282828"),
        "MARKED_CURSOR": ("FABD2F", "504945"),
        "HEADER": ("FE8019", "282828"),
        "CURSOR": ("282828", "D79921"),
        "KEYNUM": ("928374", "1D2021"),
        "KEY": ("EBDBB2", "3C3836"),
        "MOD_KEY": ("FABD2F", "1D2021"),
        "MOD_LABEL": ("282828", "B8BB26"),
        "STATUS": ("EBDBB2", "1D2021"),
        "ALERT": ("FABD2F", "1D2021"),
        "SHADOW": ("504945", "1D2021"),
        "DIALOG": ("EBDBB2", "3C3836"),
        "VALUE": ("83A598", "3C3836"),
        "ERROR": ("FBF1C7", "CC241D"),
        "ERROR_VALUE": ("FABD2F", "CC241D"),
        "FIELD": ("FBF1C7", "504945"),
        "FIELD_CURSOR": ("282828", "FBF1C7"),
        "COMMAND": ("EBDBB2", "1D2021"),
        "COMMAND_CURSOR": ("1D2021", "EBDBB2"),
        "PROMPT": ("B8BB26", "1D2021"),
        "HINT": ("928374", "1D2021"),
        "BUTTON": ("282828", "83A598"),
        "BUTTON_ON": ("282828", "FE8019"),
        "EXEC": ("B8BB26", "282828"),
        "ARCHIVE": ("D3869B", "282828"),
        "MEDIA": ("FE8019", "282828"),
        "IMAGE": ("8EC07C", "282828"),
        "DOC": ("EBDBB2", "282828"),
        "CODE": ("83A598", "282828"),
        "LINK": ("8EC07C", "282828"),
        "BROKEN_LINK": ("FB4934", "282828"),
        "DIFF_ADD": ("B8BB26", "2E3B1F"),
        "DIFF_DEL": ("FB4934", "4B1F1F"),
        "DIFF_CHG": ("FABD2F", "46391C"),
        "DIFF_EQ": ("EBDBB2", "282828"),
        "SYN_KW": ("FB4934", "282828"),
        "SYN_STR": ("B8BB26", "282828"),
        "SYN_COM": ("928374", "282828"),
        "SYN_NUM": ("D3869B", "282828"),
        "SYN_SEL": ("FBF1C7", "504945"),
        "LINENUM": ("928374", "1D2021"),
        "GIT_MOD": ("FE8019", "282828"),
        "GIT_NEW": ("B8BB26", "282828"),
        "MENU_BAR": ("EBDBB2", "3C3836"),
        "MENU_SEL": ("282828", "D79921"),
    },
    "solarized": {
        "PANEL": ("839496", "002B36"),
        "DIR": ("268BD2", "002B36"),
        "PART": ("859900", "002B36"),
        "MARKED": ("B58900", "002B36"),
        "MARKED_CURSOR": ("B58900", "073642"),
        "HEADER": ("2AA198", "002B36"),
        "CURSOR": ("FDF6E3", "073642"),
        "KEYNUM": ("586E75", "001E26"),
        "KEY": ("93A1A1", "073642"),
        "MOD_KEY": ("B58900", "001E26"),
        "MOD_LABEL": ("002B36", "2AA198"),
        "STATUS": ("93A1A1", "073642"),
        "ALERT": ("B58900", "001E26"),
        "SHADOW": ("586E75", "001E26"),
        "DIALOG": ("93A1A1", "073642"),
        "VALUE": ("2AA198", "073642"),
        "ERROR": ("FDF6E3", "DC322F"),
        "ERROR_VALUE": ("B58900", "DC322F"),
        "FIELD": ("FDF6E3", "002B36"),
        "FIELD_CURSOR": ("002B36", "FDF6E3"),
        "COMMAND": ("93A1A1", "001E26"),
        "COMMAND_CURSOR": ("001E26", "FDF6E3"),
        "PROMPT": ("859900", "001E26"),
        "HINT": ("586E75", "001E26"),
        "BUTTON": ("002B36", "2AA198"),
        "BUTTON_ON": ("002B36", "B58900"),
        "EXEC": ("859900", "002B36"),
        "ARCHIVE": ("D33682", "002B36"),
        "MEDIA": ("CB4B16", "002B36"),
        "IMAGE": ("2AA198", "002B36"),
        "DOC": ("93A1A1", "002B36"),
        "CODE": ("268BD2", "002B36"),
        "LINK": ("2AA198", "002B36"),
        "BROKEN_LINK": ("DC322F", "002B36"),
        "DIFF_ADD": ("859900", "073626"),
        "DIFF_DEL": ("DC322F", "3D1B1D"),
        "DIFF_CHG": ("B58900", "3B3212"),
        "DIFF_EQ": ("839496", "002B36"),
        "SYN_KW": ("859900", "002B36"),
        "SYN_STR": ("2AA198", "002B36"),
        "SYN_COM": ("586E75", "002B36"),
        "SYN_NUM": ("D33682", "002B36"),
        "SYN_SEL": ("FDF6E3", "073642"),
        "LINENUM": ("586E75", "073642"),
        "GIT_MOD": ("CB4B16", "002B36"),
        "GIT_NEW": ("859900", "002B36"),
        "MENU_BAR": ("93A1A1", "073642"),
        "MENU_SEL": ("002B36", "2AA198"),
    },
    "monokai": {
        "PANEL": ("F8F8F2", "272822"),
        "DIR": ("66D9EF", "272822"),
        "PART": ("A6E22E", "272822"),
        "MARKED": ("E6DB74", "272822"),
        "MARKED_CURSOR": ("E6DB74", "49483E"),
        "HEADER": ("FD971F", "272822"),
        "CURSOR": ("272822", "A6E22E"),
        "KEYNUM": ("75715E", "1E1F1C"),
        "KEY": ("F8F8F2", "3E3D32"),
        "MOD_KEY": ("E6DB74", "1E1F1C"),
        "MOD_LABEL": ("272822", "66D9EF"),
        "STATUS": ("F8F8F2", "1E1F1C"),
        "ALERT": ("E6DB74", "1E1F1C"),
        "SHADOW": ("49483E", "171814"),
        "DIALOG": ("F8F8F2", "3E3D32"),
        "VALUE": ("66D9EF", "3E3D32"),
        "ERROR": ("F8F8F2", "F92672"),
        "ERROR_VALUE": ("E6DB74", "F92672"),
        "FIELD": ("F8F8F2", "49483E"),
        "FIELD_CURSOR": ("272822", "F8F8F2"),
        "COMMAND": ("F8F8F2", "1E1F1C"),
        "COMMAND_CURSOR": ("1E1F1C", "F8F8F2"),
        "PROMPT": ("A6E22E", "1E1F1C"),
        "HINT": ("75715E", "1E1F1C"),
        "BUTTON": ("272822", "66D9EF"),
        "BUTTON_ON": ("272822", "F92672"),
        "EXEC": ("A6E22E", "272822"),
        "ARCHIVE": ("AE81FF", "272822"),
        "MEDIA": ("FD971F", "272822"),
        "IMAGE": ("66D9EF", "272822"),
        "DOC": ("F8F8F2", "272822"),
        "CODE": ("66D9EF", "272822"),
        "LINK": ("66D9EF", "272822"),
        "BROKEN_LINK": ("F92672", "272822"),
        "DIFF_ADD": ("A6E22E", "2D3B1A"),
        "DIFF_DEL": ("F92672", "4B1A2B"),
        "DIFF_CHG": ("E6DB74", "454120"),
        "DIFF_EQ": ("F8F8F2", "272822"),
        "SYN_KW": ("F92672", "272822"),
        "SYN_STR": ("E6DB74", "272822"),
        "SYN_COM": ("75715E", "272822"),
        "SYN_NUM": ("AE81FF", "272822"),
        "SYN_SEL": ("F8F8F2", "49483E"),
        "LINENUM": ("75715E", "1E1F1C"),
        "GIT_MOD": ("FD971F", "272822"),
        "GIT_NEW": ("A6E22E", "272822"),
        "MENU_BAR": ("F8F8F2", "3E3D32"),
        "MENU_SEL": ("272822", "A6E22E"),
    },
    "high_contrast": {
        "PANEL": ("FFFFFF", "000000"),
        "DIR": ("FFFF00", "000000"),
        "PART": ("00FF00", "000000"),
        "MARKED": ("00FFFF", "000000"),
        "MARKED_CURSOR": ("000000", "00FFFF"),
        "HEADER": ("FFFF00", "000000"),
        "CURSOR": ("000000", "FFFFFF"),
        "KEYNUM": ("FFFFFF", "000000"),
        "KEY": ("000000", "FFFF00"),
        "MOD_KEY": ("00FF00", "000000"),
        "MOD_LABEL": ("000000", "00FF00"),
        "STATUS": ("FFFFFF", "000000"),
        "ALERT": ("FFFF00", "000000"),
        "SHADOW": ("444444", "000000"),
        "DIALOG": ("000000", "FFFFFF"),
        "VALUE": ("0000AA", "FFFFFF"),
        "ERROR": ("FFFFFF", "CC0000"),
        "ERROR_VALUE": ("FFFF00", "CC0000"),
        "FIELD": ("FFFFFF", "000000"),
        "FIELD_CURSOR": ("000000", "FFFF00"),
        "COMMAND": ("FFFFFF", "000000"),
        "COMMAND_CURSOR": ("000000", "FFFFFF"),
        "PROMPT": ("00FF00", "000000"),
        "HINT": ("888888", "000000"),
        "BUTTON": ("000000", "00FFFF"),
        "BUTTON_ON": ("000000", "FFFF00"),
        "EXEC": ("00FF00", "000000"),
        "ARCHIVE": ("FF00FF", "000000"),
        "MEDIA": ("FFAA00", "000000"),
        "IMAGE": ("00FFFF", "000000"),
        "DOC": ("FFFFFF", "000000"),
        "CODE": ("88DDFF", "000000"),
        "LINK": ("00FFFF", "000000"),
        "BROKEN_LINK": ("FF0000", "000000"),
        "DIFF_ADD": ("00FF00", "003300"),
        "DIFF_DEL": ("FF4444", "440000"),
        "DIFF_CHG": ("FFFF00", "333300"),
        "DIFF_EQ": ("FFFFFF", "000000"),
        "SYN_KW": ("FFFF00", "000000"),
        "SYN_STR": ("00FF00", "000000"),
        "SYN_COM": ("AAAAAA", "000000"),
        "SYN_NUM": ("FF00FF", "000000"),
        "SYN_SEL": ("000000", "FFFF00"),
        "LINENUM": ("AAAAAA", "000000"),
        "GIT_MOD": ("FFAA00", "000000"),
        "GIT_NEW": ("00FF00", "000000"),
        "MENU_BAR": ("000000", "FFFFFF"),
        "MENU_SEL": ("000000", "FFFF00"),
    },
}

THEMES: dict[str, dict[str, str]] = {name: _build_theme(spec) for name, spec in _RAW_THEMES.items()}


class ThemeManager:
    """Zarządza aktywnym motywem kolorystycznym."""

    def __init__(self, name: str = "classic"):
        self.name = name if name in THEMES else "classic"

    def set(self, name: str):
        if name in THEMES:
            self.name = name

    @property
    def palette(self) -> dict[str, str]:
        return THEMES[self.name]

    def get(self, token: str) -> str:
        return THEMES[self.name][token]

    def file_color(self, name: str, is_dir: bool, marked: bool = False, cursor: bool = False,
                   is_link: bool = False, broken: bool = False, part_suffix: str = ".part",
                   color_by_type: bool = True) -> str:
        p = self.palette
        if cursor:
            return p["MARKED_CURSOR"] if marked else p["CURSOR"]
        if marked:
            return p["MARKED"]
        if broken:
            return p["BROKEN_LINK"]
        if is_link:
            return p["LINK"]
        if is_dir:
            return p["DIR"]
        low = name.lower()
        if low.endswith(part_suffix):
            return p["PART"]
        if not color_by_type:
            return p["PANEL"]
        ext = os.path.splitext(low)[1]
        if ext in EXT_EXEC:
            return p["EXEC"]
        if ext in EXT_ARCHIVE:
            return p["ARCHIVE"]
        if ext in EXT_MEDIA:
            return p["MEDIA"]
        if ext in EXT_IMAGE:
            return p["IMAGE"]
        if ext in EXT_CODE:
            return p["CODE"]
        if ext in EXT_DOC:
            return p["DOC"]
        return p["PANEL"]
