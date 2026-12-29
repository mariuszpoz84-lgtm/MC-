"""Definicje pasków skrótów Midnight Commander (normalny, SHIFT, ALT, CTRL, prefiks Ctrl+X),
paska menu górnego (F9 Pull-Down) oraz Palety Poleceń (Ctrl+P / Shift+F1).

UWAGA: Skrót ALT+F4 jest całkowicie zakazany i nigdzie nie występuje.
"""

from __future__ import annotations

# Format elementu paska: (widoczna_etykieta_klawisza, napis, wewnętrzny_klawisz_akcji)

BASE_KEYS: list[tuple[str, str, str]] = [
    ("F1", "Pomoc", "F1"),
    ("F2", "MenuUż", "F2"),
    ("F3", "Podgląd", "F3"),
    ("F4", "Edycja", "F4"),
    ("F5", "Kopiuj", "F5"),
    ("F6", "Przenieś", "F6"),
    ("F7", "Katalog", "F7"),
    ("F8", "Usuń", "F8"),
    ("F9", "Menu", "F9"),
    ("F10", "Wyjdź", "F10"),
]

SHIFT_KEYS: list[tuple[str, str, str]] = [
    ("S+F1", "Paleta", "SHIFT_F1"),
    ("S+F2", "Pobierz", "SHIFT_F2"),
    ("S+F3", "Pobrania", "SHIFT_F3"),
    ("S+F4", "NowyPlik", "SHIFT_F4"),
    ("S+F5", "KopiujJk", "SHIFT_F5"),
    ("S+F6", "ZmieńNaz", "SHIFT_F6"),
    ("S+F7", "Fuzzy", "SHIFT_F7"),
    ("S+F8", "UsuńTrw", "SHIFT_F8"),
    ("S+F9", "ZapiszUs", "SHIFT_F9"),
    ("S+F10", "WyjdźTu", "SHIFT_F10"),
]

# UWAGA: Celowo BRAK ALT+F4 (zamyka okno w Windows)!
ALT_KEYS: list[tuple[str, str, str]] = [
    ("A+F1", "DyskiL", "ALT_F1"),
    ("A+F2", "DyskiP", "ALT_F2"),
    ("A+F3", "PodgSur", "ALT_F3"),
    ("A+F5", "Spakuj", "ALT_F5"),
    ("A+F6", "Rozpakuj", "ALT_F6"),
    ("A+F7", "Szukaj", "ALT_F7"),
    ("A+.", "Ukryte", "ALT_."),
    ("A+I", "Zrównaj", "ALT_I"),
    ("A+O", "W2Panel", "ALT_O"),
    ("A+T", "Widok", "ALT_T"),
    ("A+,", "Układ", "ALT_,"),
    ("A+H", "HistKom", "ALT_H"),
]

CTRL_KEYS: list[tuple[str, str, str]] = [
    ("^U", "Zamień", "CTRL_U"),
    ("^O", "Powłoka", "CTRL_O"),
    ("^R", "Odśwież", "CTRL_R"),
    ("^S", "Szukaj", "CTRL_S"),
    ("^\\", "Ulubione", "CTRL_BSLASH"),
    ("^T", "Zaznacz", "CTRL_T"),
    ("^P", "Paleta", "CTRL_P"),
    ("^D", "MapaDys", "CTRL_D"),
    ("^K", "KtoUżywa", "CTRL_K"),
    ("^Z", "Cofnij", "CTRL_Z"),
    ("^N", "Karta", "CTRL_N"),
    ("^X", "Więcej…", "CTRL_X"),
]

CTRL_X_KEYS: list[tuple[str, str, str]] = [
    ("Q", "QuickVw", "CTRL_X:Q"),
    ("I", "Info", "CTRL_X:I"),
    ("D", "PorówKat", "CTRL_X:D"),
    ("V", "Diff", "CTRL_X:V"),
    ("S", "Symlink", "CTRL_X:S"),
    ("L", "Hardlink", "CTRL_X:L"),
    ("C", "Atrybuty", "CTRL_X:C"),
    ("J", "Tło", "CTRL_X:J"),
    ("!", "Panelize", "CTRL_X:!"),
    ("F", "FTP/SFTP", "CTRL_X:F"),
    ("U", "Duplikat", "CTRL_X:U"),
    ("Y", "Sync", "CTRL_X:Y"),
    ("B", "Kosz", "CTRL_X:B"),
    ("Esc", "Anuluj", "ESC"),
]

# Menu górne Pull-Down (MC F9): lista (nazwa_kategorii, [(etykieta, skrót, id_akcji), ...])
PULLDOWN_MENUS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Lewy", [
        ("Tryb widoku (Pełny / Krótki / Drzewo)", "Alt+T", "left:cycle_view"),
        ("Szybki podgląd (Quick View)", "Ctrl+X Q", "left:quick_view"),
        ("Panel informacji (Info)", "Ctrl+X I", "left:info_panel"),
        ("Sortowanie lewego panelu...", "", "left:sort"),
        ("Filtr widoku lewego panelu...", "", "left:filter"),
        ("Dyski (lewy panel)", "Alt+F1", "left:drives"),
        ("Połącz FTP / SFTP / WebDAV...", "Ctrl+X F", "left:remote"),
        ("Otwórz Kosz (Recycle Bin VFS)", "Ctrl+X B", "left:recycle"),
        ("Otwórz Rejestr Windows (reg://)", "Ctrl+X 1", "left:registry"),
        ("Otwórz JSON/XML/TOML jako drzewo VFS", "Ctrl+X 5", "left:data_tree"),
        ("Nowa karta", "Ctrl+N", "left:new_tab"),
        ("Odśwież panel", "Ctrl+R", "left:refresh"),
    ]),
    ("Plik", [
        ("Podgląd pliku (mcview)", "F3", "view"),
        ("Podgląd surowy (bez formatowania)", "Alt+F3", "view_raw"),
        ("Edycja pliku (mcedit)", "F4", "edit"),
        ("Nowy plik w edytorze", "Shift+F4", "new_file"),
        ("Kopiuj", "F5", "copy"),
        ("Kopiuj w tle (Background)", "", "copy_bg"),
        ("Kopiuj jako (w bieżącym katalogu)", "Shift+F5", "copy_as"),
        ("Przenieś", "F6", "move"),
        ("Zmień nazwę / Multi-Rename", "Shift+F6", "rename"),
        ("Nowy katalog", "F7", "mkdir"),
        ("Usuń do Kosza", "F8", "delete"),
        ("Usuń trwale (bez Kosza)", "Shift+F8", "delete_perm"),
        ("Zniszcz bezpiecznie (Shred 3x)", "", "shred"),
        ("Utwórz dowiązanie symboliczne (Symlink)", "Ctrl+X S", "symlink"),
        ("Utwórz twardy link / Junction", "Ctrl+X L", "hardlink"),
        ("Atrybuty, daty (touch) i strumienie ADS", "Ctrl+X C", "attributes"),
        ("Uprawnienia NTFS (ACL) i Take Ownership", "Ctrl+X O", "acl_manager"),
        ("Tagi i notatki do pliku (#tagi)", "Ctrl+X N", "edit_tags"),
        ("Przeglądaj / Panelize według tagu", "", "browse_tags"),
        ("Dodaj zaznaczone do Koszyka plików", "Ctrl+X K", "basket_add"),
        ("Otwórz Koszyk plików (File Basket)", "Ctrl+X G", "basket_open"),
        ("Konsola SQL (SQLite Query Runner)", "Ctrl+X W", "sql_console"),
        ("Podziel plik (Split) / Połącz (Combine)", "", "split_combine"),
        ("Zaszyfruj / Odszyfruj plik hasłem", "", "encrypt_decrypt"),
        ("Suma kontrolna (MD5 / SHA-1 / SHA-256)", "", "checksum"),
        ("Kto używa pliku (Lockers)", "Ctrl+K", "lockers"),
    ]),
    ("Polecenie", [
        ("Szukaj plików i treści (Find File)", "Alt+F7", "find_file"),
        ("Fuzzy Finder plików (fzf)", "Shift+F7", "fuzzy"),
        ("External Panelize (wynik komendy → panel)", "Ctrl+X !", "panelize"),
        ("Porównaj katalogi (Compare Dirs)", "Ctrl+X D", "compare_dirs"),
        ("Porównaj pliki (Wizualny Diff / Merge)", "Ctrl+X V", "diff_files"),
        ("Synchronizacja katalogów (Sync Dirs)", "Ctrl+X Y", "sync_dirs"),
        ("Wyszukaj duplikaty plików", "Ctrl+X U", "duplicates"),
        ("Porządkowanie katalogu (Watch & Organize)", "Ctrl+X Z", "organize_dir"),
        ("Kopie zapasowe na hardlinkach (Snapshots)", "Ctrl+X 7", "snapshots"),
        ("Udostępnij katalog w LAN (HTTP/WebDAV + QR)", "Ctrl+X M", "lan_share"),
        ("Mapa zajętości dysku (ncdu)", "Ctrl+D", "disk_map"),
        ("Spakuj do archiwum (ZIP / TAR.GZ / TAR.XZ)", "Alt+F5", "pack"),
        ("Rozpakuj archiwum", "Alt+F6", "unpack"),
        ("Test integralności archiwum ZIP", "", "zip_test"),
        ("Zamień panele miejscami (Swap)", "Ctrl+U", "swap_panels"),
        ("Zrównaj panele (ten sam katalog)", "Alt+I", "sync_panel"),
        ("Ulubione katalogi (Hotlist)", "Ctrl+\\", "hotlist"),
        ("Szybkie cd (Quick cd)", "Alt+C", "quick_cd"),
        ("Historia katalogów panelu", "Alt+Y/U", "dir_history"),
        ("Zadania plikowe w tle (Background Jobs)", "Ctrl+X J", "bg_jobs"),
        ("Aktywne połączenia VFS", "Ctrl+X A", "active_vfs"),
        ("Cofnij ostatnią operację (Undo)", "Ctrl+Z", "undo"),
        ("Menu użytkownika (User Menu)", "F2", "user_menu"),
        ("Powłoka / wyniki komend (Subshell)", "Ctrl+O", "subshell"),
        ("Ostatnie komendy", "Alt+H", "cmd_history"),
        ("Paleta wszystkich poleceń", "Ctrl+P", "palette"),
    ]),
    ("Pobieranie", [
        ("Pobierz plik (URL / cURL / lista)", "Shift+F2", "download"),
        ("Lista i kolejka pobrań", "Shift+F3", "downloads"),
        ("Pobierz adresy z pliku pod kursorem", "", "download_file"),
        ("Pobierz wzorzec zakresowy [001-050]", "", "download_pattern"),
        ("Wyciągnij linki ze strony HTML (Harvester)", "", "harvest_html"),
        ("Pobierz przez yt-dlp / aria2c (jeśli obecne)", "", "download_ext"),
        ("Historia pobrań", "", "dl_history"),
        ("Limit prędkości", "Ctrl+B", "dl_limit"),
        ("Po zakończeniu pobrań (uśpij / wyłącz)", "", "dl_after"),
        ("Przełącz monitor schowka (auto-wykrywanie URL)", "", "dl_clipwatch"),
        ("Auto-rozpakowywanie po pobraniu (tak/nie)", "", "dl_autoextract"),
        ("Reguły katalogów wg rozszerzeń", "", "dl_rules"),
    ]),
    ("Opcje", [
        ("Motyw kolorystyczny (Theme)...", "Ctrl+X E", "theme"),
        ("Układ paneli: pionowy / poziomy", "Alt+,", "layout_split"),
        ("Pokaż / ukryj pliki ukryte", "Alt+.", "toggle_hidden"),
        ("Kolorowanie plików wg rozszerzeń", "", "toggle_type_colors"),
        ("Status Git w panelach (gałąź / zmiany)", "", "toggle_git"),
        ("Powłoka wiersza poleceń (Auto / PS / CMD)", "", "change_shell"),
        ("Ustawienia pobierania i edytora...", "", "settings"),
        ("Edytuj plik Menu użytkownika (user_menu.json)", "", "edit_user_menu"),
        ("Zapisz konfigurację", "Shift+F9", "save_config"),
        ("Pomoc (skróty klawiszowe MC)", "F1", "help"),
    ]),
    ("Prawy", [
        ("Tryb widoku (Pełny / Krótki / Drzewo)", "Alt+T", "right:cycle_view"),
        ("Szybki podgląd (Quick View)", "Ctrl+X Q", "right:quick_view"),
        ("Panel informacji (Info)", "Ctrl+X I", "right:info_panel"),
        ("Sortowanie prawego panelu...", "", "right:sort"),
        ("Filtr widoku prawego panelu...", "", "right:filter"),
        ("Dyski (prawy panel)", "Alt+F2", "right:drives"),
        ("Połącz FTP / SFTP / WebDAV...", "Ctrl+X F", "right:remote"),
        ("Otwórz Kosz (Recycle Bin VFS)", "Ctrl+X B", "right:recycle"),
        ("Otwórz Rejestr Windows (reg://)", "Ctrl+X 1", "right:registry"),
        ("Otwórz JSON/XML/TOML jako drzewo VFS", "Ctrl+X 5", "right:data_tree"),
        ("Nowa karta", "Ctrl+N", "right:new_tab"),
        ("Odśwież panel", "Ctrl+R", "right:refresh"),
    ]),
]


def all_palette_commands() -> list[tuple[str, str, str]]:
    """Zwraca spłaszczoną listę wszystkich komend do Palety Poleceń (Ctrl+P / Shift+F1)."""
    seen: set[str] = set()
    out: list[tuple[str, str, str]] = []
    for cat, entries in PULLDOWN_MENUS:
        for label, shortcut, action_id in entries:
            if action_id in seen:
                continue
            seen.add(action_id)
            out.append((f"[{cat}] {label}", shortcut, action_id))
    return out
