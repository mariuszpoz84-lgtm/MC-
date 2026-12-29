# MC++

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6)
![Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20only)-brightgreen)
![Interface](https://img.shields.io/badge/UI-Terminal%20TUI%20%2B%20Mouse-orange)

**MC++** to zaawansowany, dwupanelowy menedżer plików dla systemu Windows w stylu **Midnight Commandera**, wzbogacony o wielosegmentowy menedżer pobierania plików z internetu, wbudowany edytor kodu (`mcedit`), wizualny diff i merge (`mcdiff`), serwer udostępniania w sieci LAN z kodem QR, wirtualne systemy plików (VFS — w tym Rejestr Windows, SQLite, JSON/XML/TOML, FTP/SFTP/WebDAV, Kosz), silnik porządkowania katalogów oraz przyrostowe kopie zapasowe na twardych linkach NTFS.

Całość działa w **czystym Pythonie 3.10+ bez żadnych zewnętrznych bibliotek** — wykorzystuje wyłącznie bibliotekę standardową Pythona oraz natywne Win32 API (`ctypes`).

---

## Spis treści

- [Wymagania i uruchomienie](#wymagania-i-uruchomienie)
- [Najważniejsze możliwości](#najważniejsze-możliwości)
- [Skróty klawiszowe (Midnight Commander+)](#skróty-klawiszowe-midnight-commander)
- [Obsługa myszy](#obsługa-myszy)
- [Przykłady użycia](#przykłady-użycia)
- [Struktura projektu](#struktura-projektu)
- [Konfiguracja i prywatność](#konfiguracja-i-prywatność)

---

## Wymagania i uruchomienie

- **System operacyjny:** Windows 10 / 11 (zalecany **Windows Terminal**, działa też w PowerShell i `cmd.exe`)
- **Python:** 3.10 lub nowszy (zalecany 3.11+ dla pełnej obsługi TOML przez `tomllib`)
- **Zewnętrzne zależności:** **brak** (opcjonalnie program automatycznie wykrywa `7z.exe`, `tar.exe`, `sftp.exe`, `git`, `yt-dlp` i `aria2c`, jeśli są dostępne w `PATH`)

### Uruchomienie

```bat
python MC++.py
```

Możesz też podać katalog startowy jako argument albo uruchomić gotowy skrypt:

```bat
python MC++.py D:\Projekty
```

lub kliknąć dwukrotnie plik **`MC++.bat`**. Bez podanego katalogu program otwiera ostatnio używane ścieżki i karty.

---

## Najważniejsze możliwości

### 1. Interfejs, panele i nawigacja
- **Dwupanelowy TUI z pełną obsługą myszy** i podwójnym buforowaniem ekranu (płynne odświeżanie tylko zmienionych wierszy, pełna obsługa znaków Unicode).
- **Dynamiczny pasek skrótów u góry:** przytrzymanie `SHIFT`, `ALT`, `CTRL` lub wciśnięcie prefiksu `Ctrl+X` na żywo zmienia górny pasek, pokazując aktualnie dostępne skróty (każdy element jest klikalny myszą).
- **Skróty zgodne z Midnight Commanderem** z całkowitą blokadą `Alt+F4` (aby nigdy nie zamykał okna) oraz ochroną polskiego `AltGr` (polskie znaki `ą ć ę ł ń ó ś ź ż` działają bez zakłóceń).
- **Górne rozwijane menu Pull-Down (`F9`)** oraz **Paleta Poleceń (`Ctrl+P` / `Shift+F1`)** z wyszukiwaniem rozmytym po wszystkich funkcjach programu.
- **Karty (Tabs):** do 9 kart na każdy panel (`Ctrl+N`, `Ctrl+W`, `Ctrl+←/→`), zapamiętywanych między uruchomieniami.
- **Niezależna konfiguracja paneli:** osobne sortowanie (nazwa, typ, rozmiar, data, sortowanie naturalne), osobny filtr widoku maską (np. `*.py;*.md`) oraz osobna historia odwiedzonych katalogów (`Alt+Y` / `Alt+U`).
- **Tryby wyświetlania paneli:** Pełny, Krótki wielokolumnowy (*Brief*), Drzewo katalogów (`Alt+T`), **Quick View** z podglądem na żywo (`Ctrl+X Q`), **Info Panel** ze szczegółami pliku, ADS i tagami (`Ctrl+X I`) oraz przełączanie układu pionowego i poziomego (`Alt+,`).
- **7 motywów kolorystycznych:** *Classic (Norton/MC Blue)*, *Dark Modern*, *Dracula*, *Gruvbox Dark*, *Solarized Dark*, *Monokai*, *Wysoki kontrast* + kolorowanie plików według rozszerzeń.
- **Integracja z Git:** nazwa aktywnej gałęzi w nagłówku panelu oraz znaczniki statusu `[M]`, `[?]`, `[A]`, `[D]` przy plikach.
- **Automatyczne odświeżanie katalogów w tle** (*Watcher* z adaptacyjnym opóźnieniem dla wolnych dysków sieciowych).

### 2. Operacje na plikach, wyszukiwanie i analiza dysku
- **Natywne operacje Windows:** kopiowanie (`F5` przez `CopyFileExW` z zachowaniem dat, atrybutów i strumieni NTFS ADS oraz atomowym zapisem), Kopiuj jako (`Shift+F5`), przenoszenie (`F6`), tworzenie katalogu (`F7`), usuwanie do Kosza (`F8`) i trwałe usuwanie (`Shift+F8`).
- **Zadania plikowe w tle (`Ctrl+X J`):** uruchamianie długich operacji kopiowania w tle z możliwością wstrzymania, wznowienia i anulowania.
- **Cofanie operacji (`Ctrl+Z`):** historia do 50 operacji (przenoszenie, zmiany nazw, nowe katalogi oraz przywracanie plików z Kosza `$Recycle.Bin`).
- **Multi-Rename Tool (`Shift+F6`):** masowa zmiana nazw z wzorcami `[N]`, `[N1-5]`, `[E]`, `[C]`, `[Y]`, `[M]`, `[D]`, `[EXIF]`, szukaniem i zamianą (także Regex), zmianą wielkości liter, atomowym wycofywaniem w razie błędu i zamianą nazw miejscami.
- **Wyszukiwanie plików i treści (`Alt+F7` / `Alt+?`):** rekurencyjne szukanie po nazwie/masce/regexie, **grep w treści plików**, filtrowanie rozmiaru (`>10MB`, `<500KB`), daty modyfikacji, przeszukiwanie archiwów ZIP oraz **Panelize** (przerzucenie wyników do panelu jako wirtualnej listy plików).
- **External Panelize (`Ctrl+X !`):** uruchamianie dowolnej komendy PowerShell/CMD (np. `git status`, `git ls-files`) i ładowanie zwróconych ścieżek bezpośrednio do panelu.
- **Fuzzy Finder (`Shift+F7`):** szybkie wyszukiwanie rozmyte plików w całym drzewie katalogów w stylu `fzf`.
- **Porównywanie i synchronizacja:** porównywanie katalogów (`Ctrl+X D` — szybkie, po rozmiarze, dokładne SHA-256), wizualny dwukolumnowy **Diff i Merge (`mcdiff`, `Ctrl+X V`)** oraz dwukierunkowa/lustrzana **synchronizacja katalogów (`Ctrl+X Y`)** z edytowalnym planem przed wykonaniem.
- **Interaktywna Mapa zajętości dysku (`Ctrl+D`):** działanie w stylu `ncdu` z usuwaniem bezpośrednio z mapy, listą **Top 50 największych plików**, wyszukiwarką **pustych katalogów** i zestawieniem zajętości **według rozszerzeń**.
- **Wyszukiwarka duplikatów (`Ctrl+X U`):** 3-etapowe wykrywanie identycznych plików (rozmiar → szybki hash 8 KB → pełny SHA-256) z automatycznym zaznaczaniem kopii do usunięcia.
- **Kto używa pliku (`Ctrl+K`):** wykrywanie procesów blokujących plik lub katalog przez Windows Restart Manager (`rstrtmgr.dll`).

### 3. System Windows, bezpieczeństwo i kopie zapasowe
- **Dowiązania (`Ctrl+X S` / `Ctrl+X L`):** tworzenie symlinków, twardych linków (Hardlink) oraz **NTFS Junction Points** (bez uprawnień administratora) z wyświetlaniem celu i oznaczaniem zerwanych łączy.
- **Atrybuty, daty i NTFS ADS (`Ctrl+X C`):** edycja atrybutów `R/H/S/A`, zmiana daty modyfikacji (`touch`), podgląd alternatywnych strumieni danych NTFS (ADS) oraz usuwanie blokady pobranych plików (`Zone.Identifier`).
- **Menedżer uprawnień NTFS (ACL) i Take Ownership (`Ctrl+X O`):** czytelny podgląd wpisów `icacls`, przejmowanie własności (`takeown`, także rekurencyjnie), nadawanie/usuwanie uprawnień i resetowanie dziedziczenia.
- **Narzędzia kryptograficzne i plikowe:** dzielenie i łączenie dużych plików (**Split / Combine**), uwierzytelnione szyfrowanie i deszyfrowanie hasłem (**PBKDF2-HMAC-SHA256 + CTR + HMAC**), bezpieczne 3-krotne niszczenie (**Shred**) oraz liczenie i weryfikacja sum kontrolnych (**MD5, SHA-1, SHA-256, SHA-512**).
- **Przyrostowe kopie zapasowe na hardlinkach (`Ctrl+X 7`):** wersjonowane migawki katalogów (`YYYY-MM-DD_HHMMSS`), w których niezmienione pliki są linkowane twardym linkiem NTFS (0 dodatkowych bajtów na dysku, z automatycznym fallbackiem na FAT32), ze statystykami zaoszczędzonego miejsca i przywracaniem.

### 4. Edytor (`mcedit`), Podgląd (`mcview`) i Konsola SQL
- **Wbudowany edytor tekstu `mcedit` (`F4` / `Shift+F4`):** podświetlanie składni (Python, JS/TS, C/C++/C#, PowerShell, Batch, SQL, JSON, INI/TOML, XML/HTML, Markdown), cofanie/ponawianie (Undo/Redo), operacje na blokach (`F3`/`F5`/`F6`/`F8`), szukaj i zamień z regexem, numeracja linii, przełączanie kodowań (`UTF-8`, `UTF-8-SIG`, `CP1250`, `CP852`, `Latin-1`, `UTF-16`) i końców linii (`CRLF`/`LF`), obsługa schowka oraz opcja podpięcia zewnętrznego edytora.
- **Rozszerzony podgląd `mcview` (`F3` / `Alt+F3` surowy):** strumieniowy odczyt dużych plików, tryb tekstowy i **HEX z edycją bajtów**, przełączanie zawijania wierszy (`F2`) z przewijaniem poziomym, skok do linii/procentu/offsetu HEX (`F5`), szukanie w przód/wstecz/regex/sekwencje bajtów HEX (`F7`/`Shift+F7`), wybór kodowania (`Alt+E`) i tryb **`tail -f`** (`F6`).
- **Inteligentny podgląd (*Smart View*, `F8` w podglądzie):** automatyczne formatowanie JSON, XML, CSV/TSV, HTML, schematów baz SQLite, nagłówków binarnych PE/EXE/DLL oraz wymiarów i daty EXIF obrazów (PNG, JPEG, GIF, BMP).
- **Interaktywna konsola SQL (`Ctrl+X W`):** uruchamianie zapytań SQL na bazach `.sqlite`/`.db` (domyślnie bezpieczny tryb tylko do odczytu z opcją zapisu), podpowiedź listy tabel, sformatowana tabela wyników i eksport do **CSV** lub **JSON**.

### 5. Wirtualne systemy plików (VFS)
- **Archiwa ZIP:** przeglądanie, podgląd, rozpakowywanie (`F5` / `Alt+F6`), pakowanie (`Alt+F5`), **dodawanie plików do otwartego ZIP (`F5`)**, **usuwanie z ZIP (`F8`)**, test integralności CRC oraz rozpakowywanie archiwów na hasło.
- **Archiwa TAR i inne:** natywne przeglądanie, podgląd, rozpakowywanie i pakowanie `.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`, `.tar.xz`, `.gz`, `.bz2`, `.xz` oraz obsługa `.7z`, `.rar`, `.iso` (przez `7z.exe` lub Windows `tar.exe`).
- **Zdalne systemy plików (`Ctrl+X F`):** **FTP**, **FTPS**, **SFTP**, **WebDAV / WebDAVS** oraz udziały sieciowe **SMB / UNC** + rejestr aktywnych połączeń VFS (`Ctrl+X A`).
- **Kosz Windows jako panel (`recycle://`, `Ctrl+X B`):** przeglądanie usuniętych plików z oryginalną ścieżką, selektywne przywracanie (`F5`/`Enter`) i opróżnianie (`F8`).
- **Rejestr Windows jako VFS (`reg://`, `Ctrl+X 1`):** przeglądanie kluczy i wartości, podgląd (`F3`), edycja (`F4`), tworzenie kluczy (`F7`), usuwanie (`F8`), wyszukiwanie (`Alt+F7`) i eksport gałęzi do `.reg` (`F5`).
- **Przeglądarka JSON / XML / TOML jako drzewa VFS (`Ctrl+X 5` / `Ctrl+PgDn`):** nawigacja po strukturze pliku jak po katalogach i eksport wybranych poddrzew.
- **Przeglądarka SQLite jako VFS:** wejście w `.sqlite`/`.db` pokazuje tabele jako wirtualne pliki CSV.

### 6. Organizacja i produktywność
- **Koszyk plików (*File Basket*, `Ctrl+X K` / `Ctrl+X G`):** zbieranie plików z różnych katalogów i dysków do jednego koszyka, a następnie jedno zbiorcze kopiowanie, przenoszenie, pakowanie do ZIP lub panelizacja.
- **Tagi i notatki (`Ctrl+X N`):** kolorowe `#tagi` i notatki zapisywane w lokalnej bazie SQLite, wyświetlane bezpośrednio w panelu i *Info Panel*, z możliwością panelizacji wszystkich plików o wybranym tagu.
- **Silnik porządkowania katalogów („Watch & Organize”, `Ctrl+X Z`):** sortowanie zdjęć do `RRRR/MM` wg EXIF, segregacja wg kategorii, archiwizacja starych logów (`> N dni`) do ZIP, własne reguły (maska + wiek + rozmiar) — zawsze z obowiązkowym podglądem planu **Dry-Run** przed wykonaniem.

### 7. Silnik pobierania, udostępnianie LAN i powłoka
- **Wielosegmentowy menedżer pobierania HTTP(S) (`Shift+F2` / `Shift+F3`):** równoległe pobieranie fragmentami na plikach rzadkich NTFS, bezpieczne wstrzymywanie i wznawianie (`Range`, `If-Range`, `ETag`, pliki `.part`), automatyczne ponawianie, globalny limit prędkości (`Ctrl+B`), weryfikacja sum kontrolnych, postęp na pasku zadań Windows Terminal, zapis kolejki i historia pobrań.
- **Zaawansowane źródła pobierania:** listy URL, import z pliku, parser **„Copy as cURL”** z DevTools przeglądarki (bash i cmd), wzorce zakresowe `[001-050]`, harvester linków ze stron HTML, wykrywanie `yt-dlp` i `aria2c`, harmonogram startu (`GG:MM`), auto-rozpakowywanie, reguły katalogów wg masek, monitor schowka oraz uśpienie/wyłączenie komputera po zakończeniu.
- **Udostępnianie katalogu w sieci LAN (`Ctrl+X M`):** jednoklikowy serwer HTTP/WebDAV z opcjonalnym hasłem, logiem pobrań na żywo i **kodem QR w znakach Unicode** (skanowalnym bezpośrednio z terminala przez telefon).
- **Wiersz poleceń i trwała powłoka (`Ctrl+O`):** automatyczne rozpoznawanie PowerShell i CMD, dopełnianie `Tab`, historia komend (`Alt+H` / `Alt+P` / `Alt+N`), wstawianie nazw i ścieżek (`Alt+Enter`, `Ctrl+X P/R/T`), konfigurowalne **Menu użytkownika (`F2`)** z makrami (`%f`, `%d`, `%D`, `%t`, `%b`, `%e`), uruchamianie jako Administrator (UAC) oraz trwały Subshell z synchronizacją katalogu po wyjściu (`exit`).

---

## Skróty klawiszowe (Midnight Commander+)

> **Uwaga:** Przytrzymanie klawisza `SHIFT`, `ALT` albo `CTRL` na głównym ekranie natychmiast wyświetla odpowiedni zestaw skrótów na górnym pasku. Skrót `Alt+F4` jest celowo zablokowany i nigdzie nie jest używany.

### Podstawowy pasek (F1–F10)
| Skrót | Działanie |
|---|---|
| `F1` | Pomoc |
| `F2` | Menu użytkownika (*User Menu* z makrami MC) |
| `F3` | Podgląd pliku (`mcview`) |
| `F4` | Edycja pliku (`mcedit` lub zewnętrzny edytor) |
| `F5` | Kopiuj / Rozpakuj / Dodaj do otwartego ZIP / Eksport `.reg` |
| `F6` | Przenieś |
| `F7` | Nowy katalog (także na FTP/SFTP/WebDAV i w Rejestrze) |
| `F8` | Usuń do Kosza (lub z archiwum ZIP / VFS / Rejestru) |
| `F9` | Górne rozwijane menu Pull-Down (*Lewy / Plik / Polecenie / Pobieranie / Opcje / Prawy*) |
| `F10` | Wyjście (z potwierdzeniem przy aktywnych pobraniach) |
| `Tab` | Przełącz aktywny panel |
| `Insert` / `Ctrl+T` | Zaznacz / odznacz plik i przejdź niżej |
| `+` / `-` / `*` | Zaznacz wg maski / Odznacz wg maski / Odwróć zaznaczenie |
| `Spacja` / `Ctrl+Spacja` | Policz rozmiar katalogu pod kursorem |

### Skróty z `SHIFT`
| Skrót | Działanie |
|---|---|
| `Shift+F1` | Paleta wszystkich poleceń |
| `Shift+F2` | Pobierz plik (URL, cURL, lista, wzorzec `[001-050]`) |
| `Shift+F3` | Lista i kolejka pobrań |
| `Shift+F4` | Utwórz nowy plik i otwórz w `mcedit` |
| `Shift+F5` | Kopiuj plik pod nową nazwą w tym samym katalogu |
| `Shift+F6` | Zmień nazwę / Multi-Rename Tool |
| `Shift+F7` | Fuzzy Finder (`fzf`) |
| `Shift+F8` | Usuń trwale (z pominięciem Kosza) |
| `Shift+F9` | Zapisz konfigurację |
| `Shift+F10` | Szybkie wyjście |

### Skróty z `ALT` (bez `Alt+F4`)
| Skrót | Działanie |
|---|---|
| `Alt+F1` / `Alt+F2` | Wybór dysku dla lewego / prawego panelu |
| `Alt+F3` | Podgląd surowy (bez *Smart View*) |
| `Alt+F5` | Spakuj do archiwum (`.zip`, `.tar.gz`, `.tar.bz2`, `.tar.xz`) |
| `Alt+F6` | Rozpakuj archiwum pod kursorem (obsługuje hasła ZIP) |
| `Alt+F7` / `Alt+?` | Rekurencyjne wyszukiwanie plików i treści (lub szukanie w Rejestrze) |
| `Alt+.` | Pokaż / ukryj pliki ukryte |
| `Alt+,` | Układ paneli pionowy ↔ poziomy |
| `Alt+I` | Otwórz ten sam katalog w drugim panelu |
| `Alt+O` | Otwórz katalog / archiwum spod kursora w drugim panelu |
| `Alt+T` | Zmień tryb widoku panelu (*Pełny / Brief / Drzewo*) |
| `Alt+C` | Szybkie przejście do katalogu (*Quick cd*) |
| `Alt+H` | Lista historii komend (`Alt+P` / `Alt+N` — poprzednia / następna) |
| `Alt+Y` / `Alt+U` | Historia katalogów panelu: Wstecz / Dalej (`Alt+Shift+H` — lista) |
| `Alt+Enter` | Wstaw nazwę pliku spod kursora do wiersza poleceń |
| `Alt++` | Zaznacz wszystkie pliki o tym samym rozszerzeniu |

### Skróty z `CTRL`
| Skrót | Działanie |
|---|---|
| `Ctrl+U` | Zamień panele miejscami |
| `Ctrl+O` | Trwała powłoka (Subshell PowerShell/CMD) / ekran wyników komend |
| `Ctrl+R` / `Ctrl+L` | Odśwież panele / Przerysuj ekran |
| `Ctrl+S` / `/` | Szybkie szukanie nazwy w aktywnym panelu |
| `Ctrl+\` | Ulubione katalogi (*Hotlist*) |
| `Ctrl+P` | Paleta poleceń (fuzzy) |
| `Ctrl+D` | Interaktywna Mapa zajętości dysku (`ncdu`) |
| `Ctrl+K` | Kto używa pliku (Windows Restart Manager) |
| `Ctrl+Z` | Cofnij ostatnią operację (Undo) |
| `Ctrl+N` / `Ctrl+W` | Nowa karta / Zamknij kartę (`Ctrl+←` / `Ctrl+→` — zmiana karty) |
| `Ctrl+G` / `Ctrl+J` / `Ctrl+B` | Pobierz plik / Lista pobrań / Limit prędkości |
| `Ctrl+PgUp` / `Ctrl+PgDn` | Katalog wyżej / Wejdź w katalog, archiwum lub drzewo JSON/XML/TOML |

### Prefiks `Ctrl+X` (dwuklawiszowe skróty MC+)
| Skrót | Działanie |
|---|---|
| `Ctrl+X Q` / `Ctrl+X I` | Quick View / Info Panel w drugim panelu |
| `Ctrl+X D` / `Ctrl+X V` | Porównaj katalogi / Wizualny Diff i Merge (`mcdiff`) |
| `Ctrl+X Y` / `Ctrl+X U` | Synchronizacja katalogów / Wyszukiwarka duplikatów |
| `Ctrl+X S` / `Ctrl+X L` | Utwórz Symlink / Hardlink lub NTFS Junction |
| `Ctrl+X C` / `Ctrl+X O` | Atrybuty, touch i NTFS ADS / Uprawnienia NTFS (ACL) i Take Ownership |
| `Ctrl+X J` / `Ctrl+X !` | Zadania w tle (Background Jobs) / External Panelize |
| `Ctrl+X F` / `Ctrl+X A` | Połącz FTP/FTPS/SFTP/WebDAV / Aktywne połączenia VFS |
| `Ctrl+X B` / `Ctrl+X 1` | Kosz Windows (`recycle://`) / Rejestr Windows (`reg://`) |
| `Ctrl+X 5` / `Ctrl+X W` | Otwórz drzewo JSON/XML/TOML / Konsola SQL (SQLite) |
| `Ctrl+X K` / `Ctrl+X G` | Dodaj do Koszyka plików / Otwórz Koszyk plików |
| `Ctrl+X N` / `Ctrl+X Z` | Tagi i notatki / Porządkowanie katalogu (*Watch & Organize*) |
| `Ctrl+X 7` / `Ctrl+X M` | Kopie zapasowe na hardlinkach / Serwer LAN (HTTP/WebDAV + QR) |
| `Ctrl+X E` / `Ctrl+X H` | Motyw kolorystyczny / Dodaj katalog do ulubionych |
| `Ctrl+X P` / `R` / `T` | Wstaw ścieżkę aktywnego panelu / drugiego panelu / zaznaczonych plików |

---

## Obsługa myszy

- **Lewy klik:** wybór pliku i aktywacja panelu, przełączanie kart, klikanie przycisków w oknach dialogowych oraz pozycji górnego paska skrótów (również pasków modyfikatorów).
- **Dwuklik lewym:** wejście do katalogu/archiwum lub uruchomienie pliku.
- **Prawy klik i przeciąganie:** zaznaczanie/odznaczanie pojedynczych pozycji oraz całych zakresów z automatycznym przewijaniem listy; w polach formularzy prawy klik wkleja tekst ze schowka.
- **Kółko myszy:** przewijanie list, podglądu (`mcview`), edytora (`mcedit`) i widoku diff (`mcdiff`).

---

## Przykłady użycia

### Udostępnienie pliku na telefon w sieci Wi-Fi (QR Code)
1. Wejdź do katalogu z plikiem.
2. Naciśnij `Ctrl+X M` (lub `F9 → Polecenie → Udostępnij katalog w LAN`).
3. Zatwierdź port (domyślnie `8080`, opcjonalnie ustaw hasło).
4. Zeskanuj wyświetlony w terminalu **kod QR** aparatem telefonu i pobierz plik bezpośrednio w przeglądarce.
5. Naciśnij `Esc`, `F10` lub `Q`, aby wyłączyć serwer.

### Pobieranie pliku zabezpieczonego ciasteczkami z przeglądarki
1. W DevTools przeglądarki (zakładka *Network*) kliknij prawym na żądanie i wybierz **Copy as cURL**.
2. W MC++ naciśnij `Shift+F2`, wklej skopiowane polecenie `curl` (`Ctrl+V`) i naciśnij `Enter`.
3. Program automatycznie wyciągnie adres URL, nagłówki `Cookie`, `Referer`, `User-Agent` i dane logowania.

### Przyrostowa kopia zapasowa katalogu na NTFS
1. W lewym panelu otwórz katalog źródłowy, w prawym katalog docelowy kopii.
2. Naciśnij `Ctrl+X 7` i wybierz `N` (*Nowa migawka*).
3. Przy kolejnych migawkach niezmienione pliki są linkowane twardym linkiem NTFS i nie zajmują dodatkowego miejsca na dysku.

---

## Struktura projektu

```text
MC++.py             Główny punkt wejścia: silnik TUI, obsługa Win32, panele, mcview, silnik pobierania
MC++.bat            Skrypt szybkiego uruchomienia w Windows
mc/
  __init__.py       Rejestr głównego modułu hosta (obsługa nazwy MC++.py)
  menus.py          Definicje pasków MC (Normal/SHIFT/ALT/CTRL/Ctrl+X), menu F9 i Palety Poleceń
  themes.py         7 motywów kolorystycznych i klasyfikacja kolorów plików wg rozszerzeń
  editor.py         Wbudowany edytor tekstu mcedit (podświetlanie składni, Undo/Redo, regex)
  diff.py           Porównywanie katalogów, wizualny diff/merge (mcdiff) i synchronizacja (Sync Dirs)
  search.py         Find File + grep, External Panelize, Fuzzy Finder (fzf) i wykrywanie duplikatów
  vfs.py            Archiwa TAR/GZ/BZ2/XZ/7z/RAR/ISO, zapis/test/hasła ZIP, FTP/FTPS/SFTP/WebDAV, SQLite, Kosz
  vfs_extra.py      Rejestr Windows jako VFS (reg://) oraz drzewo JSON / XML / TOML jako VFS
  lan_share.py      Serwer LAN HTTP/WebDAV oraz generator kodów QR w znakach Unicode
  organizer.py      Koszyk plików (File Basket), Tagi/notatki SQLite oraz Watch & Organize
  sys_tools.py      Konsola SQL dla SQLite, Menedżer NTFS ACL (icacls/takeown) i Hardlink Snapshots
  tools.py          Parser cURL, wzorce URL, HTML harvester, Multi-Rename, linki/ADS/Split/Encrypt/Shred, Git, Smart View, Background Jobs
  subshell.py       Trwała powłoka PowerShell/CMD (Ctrl+O) z synchronizacją katalogu roboczego
```

---

## Konfiguracja i prywatność

- Pliki ustawień zapisywane są w **`%APPDATA%\MC++`** (można nadpisać zmienną środowiskową `MCPP_HOME`):
  - `settings.json` — ustawienia, karty, ulubione, historia komend, reguły pobierania i niezakończona kolejka,
  - `history.jsonl` — historia pobrań,
  - `user_menu.json` — własne pozycje Menu użytkownika (`F2`),
  - `tags.sqlite` — baza tagów i notatek (tworzona dopiero po dodaniu pierwszego tagu lub notatki).
- **Prywatność:** hasła logowania i ciasteczka (`Cookie`) **nigdy nie są zapisywane na dysku**, a polecenia w wierszu poleceń zawierające słowa kluczowe wskazujące na sekrety (`password`, `hasło`, `token`, `secret`, `api_key`, `credential`) są automatycznie pomijane w historii.
