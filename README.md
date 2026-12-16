# Photo AI – porządkowanie zdjęć z archiwów ZIP

Aplikacja do uporządkowania dużego archiwum zdjęć (np. eksportów z Google Photos albo kopii telefonów spakowanych do ZIP-ów). Wszystko działa w Twojej sieci, bez chmury. Program jest lekki i może stać np. na serwerze NAS. Ciężkie modele AI działają na innej maszynie z GPU: modele językowo-wizyjne w LM Studio albo llama-server, a rozpoznawanie twarzy w dołączonym serwerze [face-server/](face-server/) (insightface).

Interfejs ma siedem zakładek, ułożone w kolejności pracy, oraz stronę **Ustawienia**:

1. **Rozpakowanie.** Przeglądasz katalog na serwerze, zaznaczasz archiwa ZIP i dodajesz je do kolejki. Archiwa są rozpakowywane po kolei do folderu wyników z `.env`. Przy rozpakowaniu liczę SHA-256 i pHash, odczytuję EXIF, a identyczne i niemal identyczne zdjęcia odkładam do `Powtorzenia/`.
2. **Odsiew śmieci.** Szybki model VLM ocenia każde zdjęcie. Zrzuty czatów, zdjęcia kartek, paragonów i pustych stron oraz memy trafiają do `Kosz/`. W poczekalni przeglądasz je razem z powtórzeniami. Pomyłki przywracasz przyciskiem **Zachowaj**, a resztę usuwasz na dobre po potwierdzeniu.
3. **Porządkowanie.** Dla czystych zdjęć odczytuję datę z EXIF i miejsce z GPS (offline, GeoNames), a gdy zdjęcie nie ma GPS, dokładny model nazywa scenerię. Twarze wykrywa serwer twarzy na maszynie z GPU, a program grupuje je w osoby (DBSCAN). Przycisk **Utwórz foldery** układa zdjęcia w `Posortowane/Rok/Miesiąc/Miejsce_lub_sceneria/` oraz `Posortowane/Osoby/Osoba_N/`.
4. **Drugi przegląd.** Zdjęcia, które przeszły odsiew, przechodzą jeszcze raz przez dokładny model, tym razem ustawiony na wyłapywanie śmieci: białych kartek, pustych ekranów, zrzutów ekranu, czatów z Messengera, dużych napisów i memów. Zdjęcie trafia do `Kosz/` (i znika z `Posortowane/`), gdy model jest pewny co najmniej na `PHOTOAI_RECHECK_MIN_CONFIDENCE` (domyślnie 0,75). Zdjęcia oznaczone **Zachowaj** są pomijane. Znalezione pliki czekają w poczekalni zakładki 2 pod filtrem **Z drugiego przeglądu**; nic nie jest usuwane bez potwierdzenia.
5. **Druk.** Wybierasz zdjęcia (z filtrem osoby i archiwum) i liczbę odbitek, a program układa je na kartkach A4 do wydruku na zwykłej drukarce: 10 × 15 cm (2 na kartce), 9 × 13 cm (4) albo 13 × 18 cm (2). Zdjęcia są obracane do orientacji odbitki i przycinane do formatu albo zostawiane w całości z białym paskiem. Odbitki stykają się krawędziami, a kreski cięcia leżą na marginesach. Wynikiem jest PDF w dokładnych wymiarach (300 dpi), który drukuje się w skali 100% (nie „Dopasuj do strony”).
6. **Filmy.** Po rozpakowaniu zdjęć program przeszukuje te same ZIP-y pod kątem filmów (`.mp4`, `.mov`, `.3gp`, `.avi`, `.mkv` i inne) – bez AI. Każdy film trafia raz do `Filmy/Wszystkie/` (identyczne filmy z innych ZIP-ów są pomijane), a potem do `Filmy/Posortowane/Rok/Miesiąc/Miejscowość/` jako dowiązanie twarde. Datę bierze z metadanych iPhone'a, z plików `.json` Google Takeout, z nazwy pliku (`VID_20190712_143300.mp4`, `PXL_…`, `VID-20190712-WA0001.mp4`) albo z nagłówka MP4; miejsce – z GPS w pliku lub w Takeout, przez tę samą offline'ową bazę GeoNames co zdjęcia. Filmy bez daty lądują w `Posortowane/Bez_daty/`. Gdy dysk nie obsługuje dowiązań twardych (pendrive z exFAT/FAT32), film jest przenoszony do `Posortowane/` zamiast kopiowany.
7. **Biblioteka.** Wszystkie dobre zdjęcia (z filtrem roku i osoby, od najnowszych albo najstarszych). Kliknięcie otwiera zdjęcie na pełnym ekranie. Po włączeniu **Wybieraj do usunięcia** zaznaczasz zdjęcia (także klawiszem X w przeglądarce) i po potwierdzeniu usuwasz je z `Zdjecia/`, `Posortowane/` i folderów osób; znikają też ich podglądy i twarze. Oryginalne ZIP-y zostają bez zmian.

Oryginalne pliki ZIP nigdy nie są zmieniane.

**Porządki na koniec** (zakładka 1, pod opisem folderów): gdy wszystko jest już w `Posortowane/` i `Filmy/Posortowane/`, możesz usunąć kopie robocze z `Zdjecia/` i `Filmy/Wszystkie/` oraz podglądy (miniatury) w katalogu danych programu. Zdjęcia jeszcze nieposortowane zostają, a `Kosz/`, `Powtorzenia/` i `Nieczytelne/` czekają na Twoją decyzję w zakładce 2. Program pokazuje, ile miejsca faktycznie się zwolni: przy dowiązaniach twardych kopia w `Zdjecia/` to ten sam plik co w `Posortowane/`, więc jej usunięcie tylko porządkuje foldery. Biblioteka, druk i przeglądanie działają dalej na plikach z `Posortowane/`. Sprzątanie jest niedostępne, dopóki program pracuje.

## Ustawienia w aplikacji

Wszystko, co da się ustawić w `.env` (adresy i modele serwerów AI, folder wyników, katalogi z ZIP-ami, progi duplikatów i twarzy, ponawianie), można też zmienić na stronie **Ustawienia**. Zmiany zapisują się w bazie (tabela `settings`) i mają pierwszeństwo przed `.env`:

**zmienione w aplikacji → `.env` / zmienne środowiska → wartość domyślna**

- Przy każdym polu widać, skąd pochodzi wartość. **Przywróć** usuwa zmianę z bazy i wraca do wartości z `.env` albo domyślnej.
- Zmiana działa od razu, bez restartu programu. Zmiana serwera AI uruchamia ponownie tylko etap, którego dotyczy. Przerwane w tym czasie zdjęcia wracają do kolejki. Rozpakowanie nie jest przerywane, nowe wartości obowiązują od następnego archiwum.
- **Sprawdź połączenie** sprawdza adres wpisany w formularzu jeszcze przed zapisaniem. Dla LM Studio i llama-server pokazuje listę modeli na serwerze, a dla serwera twarzy informuje, czy działa na GPU i czy token jest poprawny.
- Klucze i tokeny nie są odsyłane do przeglądarki. Pole pokazuje tylko, czy są ustawione.
- Adres bazy, katalog danych, token API i katalogi montowane w Dockerze zmienia się tylko w `.env`, bo bez nich program nie wystartuje. Strona pokazuje je tylko do odczytu.

## Folder wyników

```
<PHOTOAI_OUTPUT_DIR>/                np. /home/ja/Zdjecia/PhotoAI
├── Oczekujace/<archiwum>/...        świeżo rozpakowane, czekają na odsiew
├── Zdjecia/<archiwum>/...           prawdziwe zdjęcia (po odsiewie lub „Zachowaj”)
├── Kosz/
│   ├── Zrzuty_ekranu/<archiwum>/...
│   ├── Notatki_i_paragony/<archiwum>/...
│   └── Memy_i_grafiki/<archiwum>/...
├── Powtorzenia/<archiwum>/...       kopie 1:1 i niemal identyczne ujęcia
├── Nieczytelne/<archiwum>/...       pliki, których nie da się otworzyć
└── Posortowane/
    ├── 2019/07/Gdansk/IMG_0001.jpg
    ├── 2019/08/plaza/IMG_0154.jpg
    ├── Bez_daty/las/...
    └── Osoby/Osoba_1/...            nazwa folderu zmienia się po nadaniu imienia w UI
```

`<archiwum>` to nazwa pliku ZIP. Wewnątrz zachowana jest struktura katalogów z archiwum. Plik przenosi się między folderami razem ze zmianą statusu. `Posortowane/` zawiera twarde dowiązania do plików z `Zdjecia/`, więc nie zajmuje dodatkowego miejsca. Jeśli system plików nie obsługuje dowiązań, pliki są kopiowane.

Gdy `PHOTOAI_OUTPUT_DIR` nie jest ustawiony, folder `PhotoAI/` powstaje obok każdego wybranego ZIP-a.

## Docker na Linuksie (zalecane)

```bash
git clone https://github.com/Twiggiermaen21/photo-ai.git
cd photo-ai
cp .env.example .env
nano .env                  # PHOTOS_DIR, OUTPUT_DIR, PUID/PGID, adresy modeli AI
mkdir -p "$(grep ^OUTPUT_DIR .env | cut -d= -f2)"
docker compose up -d --build
docker compose exec app cat /data/api_token     # token do wpisania w UI
```

Aktualizacja do nowej wersji: `git pull && docker compose up -d --build`. Baza i ustawienia zostają w wolumenach.

Po starcie UI jest pod http://127.0.0.1:8473.

- `PHOTOS_DIR` to katalogi z archiwami ZIP. Kilka rozdziel przecinkiem i weź całość w cudzysłów: `PHOTOS_DIR="/media/ja/NOSNIK USB/google drive, /home/ja/Pobrane"`.
  - Katalogi muszą leżeć w `/media`, `/home` albo `/mnt`. Docker montuje te trzy katalogi komputera tylko do odczytu (w kontenerze `/host/media`, `/host/home`, `/host/mnt`). Program pokazuje z nich tylko foldery wpisane w `PHOTOS_DIR` albo w Ustawieniach, ale sam kontener ma do nich dostęp.
  - Dla dysków USB wpisz `/media/<użytkownik>`. Widać wtedy każdy podłączony dysk, również taki, który podłączysz po uruchomieniu kontenera.
  - W Ustawieniach i w zakładce 1 wpisujesz ścieżki z komputera (np. `/media/ja/NOSNIK USB/google drive`), a program sam zamienia je na ścieżki w kontenerze.
  - Archiwa dodane w starszej wersji (montaż `/mnt/zdjecia`) program przy starcie odnajduje w nowych katalogach i poprawia ich ścieżki w bazie.
- `OUTPUT_DIR` to folder wyników, w kontenerze `/mnt/wyniki`. Utwórz go przed pierwszym startem, inaczej Docker założy go jako root.
- `PUID`/`PGID` (wynik `id -u` i `id -g`) to właściciel plików tworzonych w folderze wyników.
- Baza PostgreSQL 17 działa w osobnym kontenerze `db` z wolumenem `pgdata`. Token i podglądy leżą w wolumenie `appdata`.
- Aplikacja działa jako jeden proces, bo worker w tle jest częścią aplikacji. Nie uruchamiaj kilku replik.
- `APP_BIND=0.0.0.0` udostępnia UI w sieci LAN. Token jest wtedy nadal wymagany, ale połączenie nie jest szyfrowane, więc w niezaufanej sieci postaw przed aplikacją reverse proxy z HTTPS.

Aktualizacja: `git pull && docker compose up -d --build`. Schemat bazy uzupełnia się sam przy starcie.

## Maszyna z AI (GPU)

Program łączy się z trzema usługami w LAN. Wszystkie mogą działać na jednym komputerze z kartą graficzną:

| Usługa | Do czego | Ustawienia w `.env` programu |
|---|---|---|
| szybki model VLM (LM Studio / llama-server) | zakładka 2: odsiew śmieci | `PHOTOAI_TRIAGE_HOST`, `_PORT`, `_MODEL` |
| dokładny model VLM | zakładka 3: sceneria zdjęć bez GPS | `PHOTOAI_ANALYSIS_HOST`, `_PORT`, `_MODEL` |
| serwer twarzy [face-server/](face-server/) | zakładka 3: wykrywanie twarzy i wektory cech | `PHOTOAI_FACES_HOST`, `_PORT`, `_TOKEN` |

### Serwer twarzy

Serwer twarzy to mała usługa HTTP z modelem insightface buffalo_l (ok. 300 MB, pobierany przy pierwszym starcie). Dostaje zmniejszone zdjęcie (do 1600 px, `PHOTOAI_FACES_MAX_SIDE`) i zwraca ramki twarzy oraz wektory cech. Niczego nie zapisuje. Grupowanie twarzy w osoby odbywa się w programie, a zdjęcia nie opuszczają Twojej sieci.

Na maszynie z GPU NVIDIA i Dockerem (z NVIDIA Container Toolkit):

```bash
cd face-server
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # wpisz jako FACE_SERVER_TOKEN
docker compose up -d --build
curl http://127.0.0.1:8100/health      # "status": "ok", "providers": ["CUDAExecutionProvider", ...]
```

Bez Dockera, np. na Windowsie obok LM Studio:

```powershell
cd face-server
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt "onnxruntime-gpu[cuda,cudnn]"   # bez GPU: onnxruntime
$env:FACE_SERVER_TOKEN = "<ten sam sekret>"
.venv\Scripts\python -m uvicorn server:app --host 0.0.0.0 --port 8100
```

W `.env` programu ustaw `PHOTOAI_FACES_HOST` na adres tej maszyny i `PHOTOAI_FACES_TOKEN` na ten sam sekret. Bez GPU serwer działa na CPU, tylko wolniej. Gdy serwer twarzy nie odpowiada, analiza w zakładce 3 czeka, a zdjęcia zostają w kolejce. Bez rozpoznawania twarzy ustaw `PHOTOAI_FACES_ENABLED=false`.

API serwera: `GET /health` (bez tokenu) oraz `POST /v1/faces` z obrazem JPEG/PNG w treści i nagłówkiem `Authorization: Bearer <token>`. Odpowiedź ma postać `{"width", "height", "model", "faces": [{"bbox": [x1, y1, x2, y2], "det_score", "embedding": "<base64 512×float32>"}]}`.

## Modele VLM

Oba modele to dowolne modele wizyjne udostępniane przez API zgodne z OpenAI (`/v1/chat/completions`), np. Qwen2.5-VL w LM Studio. Adresy ustawia się na stronie **Ustawienia**, w `.env` (`PHOTOAI_TRIAGE_*`, `PHOTOAI_ANALYSIS_*`) albo na górze [backend/app/config.py](backend/app/config.py).

| Zmienna | Rola | Domyślnie |
|---|---|---|
| `PHOTOAI_TRIAGE_HOST` / `_PORT` / `_MODEL` | zakładka 2: szybki odsiew | `192.168.1.50`, `1234`, `qwen2.5-vl-3b-instruct` |
| `PHOTOAI_ANALYSIS_HOST` / `_PORT` / `_MODEL` | zakładka 3: sceneria bez GPS | `192.168.1.50`, `1234`, `qwen2.5-vl-7b-instruct` |
| `PHOTOAI_TRIAGE_CONCURRENCY`, `PHOTOAI_ANALYSIS_CONCURRENCY` | równoległe żądania | `2`, `1` |
| `PHOTOAI_TRIAGE_MAX_SIDE`, `PHOTOAI_ANALYSIS_MAX_SIDE` | dłuższy bok obrazu wysyłanego do modelu | `768`, `1024` |
| `PHOTOAI_TRIAGE_ENABLED`, `PHOTOAI_ANALYSIS_ENABLED`, `PHOTOAI_FACES_ENABLED` | wyłączenie etapu | `true` |
| `PHOTOAI_VIDEOS_ENABLED` | zakładka 6: szukanie filmów w archiwach | `true` |
| `PHOTOAI_TIMEZONE` | strefa, na którą przeliczam czas nagrania filmów zapisany w UTC | `Europe/Warsaw` |
| `PHOTOAI_RECHECK_MIN_CONFIDENCE` | zakładka 4: minimalna pewność modelu, żeby przenieść zdjęcie do kosza | `0.75` |

- Obrazy są zmniejszane w pamięci, a pliki na dysku zostają nietknięte.
- Odpowiedź jest wymuszana jako JSON przez `response_format` z `json_schema`. Gdy serwer tego nie obsługuje, aplikacja przełącza się na sam prompt i parsuje odpowiedź.
- Gdy serwer AI przestaje odpowiadać (np. zerwany LAN albo wyłączony komputer z GPU), żądanie jest ponawiane z rosnącym odstępem, a potem etap robi przerwę i wraca sam. Postęp jest zapisany w bazie, więc nic nie ginie.

## Słaby komputer (np. laptop z 4 GB RAM)

Program bez modeli AI jest lekki. Zmierzone zużycie pamięci:

| Co | RAM |
|---|---|
| program po starcie | ok. 90 MB |
| + baza miast do GPS (ładowana przy pierwszym zdjęciu z GPS) | ok. 235 MB |
| + rozpakowanie (4 zdjęcia 12 Mpx naraz) | ok. 260 MB |
| grupowanie 30 000 twarzy (w tym jedna osoba na 12 000) | szczyt ok. 245 MB, ok. 11 s |
| PostgreSQL | ok. 100–150 MB |

Wskazówki:

- **System:** użyj Linuksa. Docker Desktop na Windowsie sam zajmuje 1–2 GB.
- **Przeglądarka:** otwieraj UI z innego urządzenia w sieci (`APP_BIND=0.0.0.0`), zamiast trzymać Chrome na tym samym laptopie.
- **Wątki:** ustaw `PHOTOAI_ANALYSIS_THREADS=2`.
- **Grupowanie twarzy:** przy dużej liczbie twarzy program przelicza osoby rzadziej (co 10% nowych twarzy) i zawsze na końcu kolejki.
- **Dysk:** rozpakowane zdjęcia zajmują tyle, co zawartość ZIP-ów. Folder wyników (`OUTPUT_DIR`) można ustawić na dysk zewnętrzny.

## Uruchomienie bez Dockera (programowanie)

```bash
# baza (port 5433, żeby nie kolidować z PostgreSQL zainstalowanym w systemie)
docker run -d --name photoai-postgres --restart unless-stopped \
  -e POSTGRES_USER=photoai -e POSTGRES_PASSWORD=photoai -e POSTGRES_DB=photoai \
  -p 127.0.0.1:5433:5432 -v photoai-pgdata:/var/lib/postgresql/data postgres:17-alpine

cp .env.example .env        # backend sam wczytuje .env z katalogu głównego albo backend/

cd backend
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt          # Windows: .venv\Scripts\pip
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8473

cd ../frontend
npm install
npm run dev                 # http://127.0.0.1:5173, /api przekierowane na :8473
```

Po `npm run build` backend serwuje gotowy frontend z `frontend/dist` pod `/`. Dokumentacja API jest pod `/docs`.

Testy uruchamiasz poleceniem `.venv/bin/python -m pytest` w katalogu `backend/`. Korzystają z bazy `photoai_test` w kontenerze, którą same zakładają i czyszczą. Z `PHOTOAI_TEST_DATABASE_URL=sqlite` używają SQLite i nie potrzebują Dockera. Model AI zastępuje w testach lokalny serwer z fałszywymi odpowiedziami.

## Bezpieczeństwo

- Wszystkie endpointy poza `/api/health` wymagają nagłówka `X-API-Token`. Token pochodzi z `PHOTOAI_API_TOKEN` albo jest generowany do `<data>/api_token`. Własny nagłówek i brak CORS blokują żądania ze skryptów na obcych stronach (CSRF, DNS rebinding).
- UI pozwala przeglądać i importować tylko katalogi z `PHOTOAI_BROWSE_ROOTS`. Domyślnie jest to katalog domowy, a w Dockerze katalogi z `PHOTOS_DIR`. Kontener ma dostęp do całych `/media`, `/home` i `/mnt` komputera, ale tylko do odczytu; zapisywać może wyłącznie w `OUTPUT_DIR`. Ścieżki spoza tych katalogów są odrzucane, zanim serwer sprawdzi, czy w ogóle istnieją.
- Przy rozpakowaniu aplikacja chroni przed zip-slip (ścieżki `../`, absolutne) i zip-bombą (limit `PHOTOAI_MAX_ARCHIVE_BYTES`, domyślnie 100 GiB).
- Trwale usunąć można tylko pliki z poczekalni (kosz, powtórzenia, nieczytelne), i tylko z `confirm: true`. Serwer sprawdza status każdego pliku sam, niezależnie od tego, co przyśle UI.
- Nagłówki CSP i `frame-ancestors 'none'` chronią UI.

## Statusy zdjęć

| Status | Znaczenie | Folder |
|---|---|---|
| `NEW` | rozpakowane, czeka na odsiew (z `error` = nieczytelne) | `Oczekujace/`, `Nieczytelne/` |
| `DUPLICATE` | kopia lub niemal identyczne ujęcie innego zdjęcia | `Powtorzenia/` |
| `TRASH_CANDIDATE` | zrzut ekranu, kartka, mem – czeka na decyzję | `Kosz/...` |
| `PHOTO` | prawdziwe zdjęcie, czeka na analizę | `Zdjecia/` |
| `ANALYZED` | ma datę, miejsce lub sceneria i twarze | `Zdjecia/` (+ `Posortowane/`) |
| `KEPT` | zachowane ręcznie z poczekalni, trafia do analizy | `Zdjecia/` |
| `DELETED` | usunięte z dysku, zostaje wpis w bazie | – |

Duplikaty wykrywa SHA-256 (kopie 1:1) oraz odległość Hamminga pHash ≤ `PHOTOAI_PHASH_THRESHOLD` (domyślnie 4). Indeks pHash w pamięci nie porównuje każdego zdjęcia z całą bazą, więc działa także przy setkach tysięcy zdjęć. Jeśli nowsza kopia jest lepsza (więcej pikseli, data EXIF, większy plik), a starsza nie przeszła jeszcze odsiewu, role się zamieniają.

## API

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/api/browse?path=&recursive=` | katalogi i ZIP-y w lokalizacji (bez `path`: katalogi startowe) |
| POST | `/api/archives` | dodaj ZIP-y do kolejki (`queued`, `rejected` z powodem) |
| GET | `/api/archives` | kolejka z postępem |
| GET | `/api/archives/{id}` | szczegóły archiwum, liczba zdjęć wg statusu |
| POST | `/api/archives/{id}/retry` | ponów archiwum zakończone błędem |
| DELETE | `/api/archives/{id}` | usuń z kolejki archiwum, które jeszcze czeka |
| GET | `/api/pipeline` | stan etapów: kolejki, szybkość, bieżący plik, błędy AI, folder wyników |
| POST | `/api/pipeline/pause`, `/resume` | wstrzymanie i wznowienie (stan przetrwa restart) |
| POST | `/api/pipeline/retry-failed-triage` | ponów pliki, dla których model zwracał błędny JSON |
| POST | `/api/pipeline/organize` | utwórz `Posortowane/` |
| POST | `/api/pipeline/redetect-faces` | wykryj twarze jeszcze raz na przeanalizowanych zdjęciach |
| POST | `/api/pipeline/recluster` | pogrupuj twarze od nowa |
| GET | `/api/recheck` | stan drugiego przeglądu: ile sprawdzono, ile znaleziono śmieci |
| POST | `/api/recheck/start` | sprawdź dobre zdjęcia (`{"only_unchecked": true}` – tylko niesprawdzone) |
| POST | `/api/recheck/stop` | wyczyść kolejkę drugiego przeglądu |
| GET | `/api/videos/summary` | filmy: ile znaleziono, z datą, z miejscem, powtórzenia, foldery, błędy archiwów |
| GET | `/api/videos?filter=` | lista filmów (`all`, `no_date`, `no_place`, `duplicates`) |
| POST | `/api/videos/rescan` | przeszukaj wszystkie rozpakowane archiwa jeszcze raz (dochodzą tylko brakujące filmy) |
| GET | `/api/finish` | co można posprzątać: pliki i rozmiar każdego folderu, ile miejsca się zwolni |
| POST | `/api/finish` | usuń kopie robocze (`photos`, `videos`) i podglądy (`thumbnails`), `confirm: true` |
| GET | `/api/library` | liczba dobrych zdjęć wg roku |
| POST | `/api/library/delete` | usuń trwale wybrane dobre zdjęcia (`{"ids": [...], "confirm": true}`) |
| GET | `/api/print/formats` | rozmiary odbitek i ich układ na kartce A4 (mm) |
| POST | `/api/print/pdf` | PDF z odbitkami (`items: [{id, copies}]`, `format`: `10x15`/`9x13`/`13x18`, `fit`: `fill`/`fit`, `cut_marks`) |
| GET | `/api/review?filter=`, `/counts`, `/ids` | poczekalnia (`all`, `SCREENSHOT_CHAT`, `DOCUMENT_NOTE`, `MEME_OTHER`, `DUPLICATE`, `UNREADABLE`, `RECHECK`) |
| POST | `/api/review/keep` | zachowaj wskazane pliki |
| POST | `/api/review/delete` | usuń trwale (`{"ids": [...], "confirm": true}`) |
| GET | `/api/photos?status=&archive_id=&person_id=&year=&undated=&sort=` | lista zdjęć (`status` można podać kilka razy, `sort`: `added`, `taken`, `taken_desc`) |
| GET | `/api/photos/{id}`, `/thumbnail?size=320\|1280` | szczegóły (twarze, duplikaty) i podgląd |
| GET | `/api/duplicate-groups` | grupy duplikatów |
| GET / PATCH | `/api/persons`, `/api/persons/{id}` | osoby i zmiana nazwy |
| GET | `/api/stats` | liczniki |
| GET / PUT | `/api/settings` | ustawienia ze źródłem wartości; zapis `{"changes": {...}, "reset": [...]}` |
| POST | `/api/settings/test` | sprawdź serwer AI (`target`: `triage`, `analysis`, `faces`) |
| GET | `/api/health` | healthcheck (bez tokenu) |

## Pozostała konfiguracja

Poza pierwszymi dwiema i ostatnią wszystkie te wartości można też zmienić na stronie **Ustawienia**.

| Zmienna | Domyślnie |
|---|---|
| `PHOTOAI_DATA_DIR` | `backend/data`, w Dockerze `/data` |
| `PHOTOAI_DATABASE_URL` | `postgresql+psycopg://photoai:photoai@127.0.0.1:5433/photoai` |
| `PHOTOAI_BROWSE_ROOTS` | katalog domowy (kilka: rozdziel przecinkiem) |
| `PHOTOAI_OUTPUT_DIR` | brak, czyli folder `PhotoAI/` obok każdego ZIP-a |
| `PHOTOAI_HELPER_DIR_NAME` | `PhotoAI` |
| `PHOTOAI_PHASH_THRESHOLD` | `4` |
| `PHOTOAI_ANALYSIS_THREADS` | `min(8, liczba CPU)` |
| `PHOTOAI_MAX_ARCHIVE_BYTES` | 100 GiB |
| `PHOTOAI_FACE_MIN_SCORE`, `PHOTOAI_FACE_MIN_SIZE_PX` | `0.6`, `40` (twarze mniej pewne lub mniejsze są pomijane) |
| `PHOTOAI_FACE_CLUSTER_EPS`, `PHOTOAI_PERSON_MIN_PHOTOS` | `0.5`, `2` |
| `PHOTOAI_AI_RETRIES`, `PHOTOAI_AI_OFFLINE_COOLDOWN` | `4`, `30` s |
| `PHOTOAI_API_TOKEN` | generowany do `<data>/api_token` |

Schemat bazy: brakujące kolumny są dodawane automatycznie przy starcie. Przy zmianie typów lub usuwaniu kolumn trzeba będzie przejść na Alembic.

## Struktura

```
photo-ai/
├── backend/app/
│   ├── config.py        ustawienia, adresy modeli AI, wczytywanie .env
│   ├── settings_registry.py  ustawienia zmieniane w aplikacji: opisy, walidacja, zapis w bazie
│   ├── models.py        tabele: archives, photos, persons, faces, app_state, settings
│   ├── api/             endpointy REST
│   ├── services/        rozpakowanie, hashe/EXIF, duplikaty, VLM, twarze, układ folderów
│   └── worker/          etapy w tle: ingest → triage → analysis, recheck (drugi przegląd), videos (filmy)
├── face-server/         serwer twarzy (insightface) dla maszyny z GPU
├── frontend/src/        React + Vite + Tailwind: App.tsx, views/{Extract,Cleanup,Organize,Recheck,PrintSheets,Videos,Library,Settings}.tsx
├── Dockerfile
└── docker-compose.yml
```
