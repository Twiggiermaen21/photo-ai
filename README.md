# Photo AI – porządkowanie zdjęć z archiwów ZIP

```
photo-ai/
├── backend/                     # FastAPI + SQLite
│   ├── app/
│   │   ├── main.py              # fabryka aplikacji, start/stop workera (lifespan)
│   │   ├── config.py            # ustawienia (zmienne PHOTOAI_*)
│   │   ├── db.py                # silnik SQLite (WAL), sesje
│   │   ├── models.py            # tabele: archives, photos + statusy
│   │   ├── schemas.py           # modele Pydantic dla API
│   │   ├── api/                 # endpointy REST (/api/...)
│   │   │   ├── archives.py
│   │   │   ├── photos.py
│   │   │   └── stats.py
│   │   ├── services/            # logika bez zależności od HTTP
│   │   │   ├── extractor.py     # bezpieczne wypakowanie ZIP (zip-slip, limit rozmiaru)
│   │   │   ├── imaging.py       # SHA-256, pHash, EXIF (data, GPS, aparat)
│   │   │   └── dedup.py         # indeks duplikatów + decyzje DUPLICATE
│   │   └── worker/
│   │       └── ingest.py        # asynchroniczny worker (Etap 1)
│   ├── tests/
│   ├── data/                    # (generowane) baza + workspace/{extracted,duplicates}
│   └── requirements*.txt
└── frontend/                    # UI – kolejne etapy (patrz frontend/README.md)
```

## Uruchomienie

Baza danych to **PostgreSQL 17**. Do pracy lokalnej uruchom ją w kontenerze. Port 5433 jest wybrany po to, żeby nie kolidować z PostgreSQL zainstalowanym w systemie:

```powershell
docker run -d --name photoai-postgres --restart unless-stopped `
  -e POSTGRES_USER=photoai -e POSTGRES_PASSWORD=photoai -e POSTGRES_DB=photoai `
  -p 127.0.0.1:5433:5432 -v photoai-pgdata:/var/lib/postgresql/data postgres:17-alpine

cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Inną bazę wskazuje się przez `PHOTOAI_DATABASE_URL`, np. `postgresql+psycopg://user:haslo@host:5432/photoai`.

Dokumentacja API jest pod http://127.0.0.1:8000/docs.

Testy uruchamia `.venv\Scripts\python -m pytest`. Domyślnie korzystają z bazy `photoai_test` w tym samym kontenerze: zakładają ją same i czyszczą przed każdym testem. Ustawienie `PHOTOAI_TEST_DATABASE_URL=sqlite` przełącza je na szybki SQLite, który nie wymaga Dockera.

### Token API

API przyjmuje dowolne ścieżki z dysku serwera, więc uruchamiaj je tylko na `127.0.0.1`. Wszystkie endpointy poza `/api/health` wymagają nagłówka `X-API-Token`:

- z `PHOTOAI_API_TOKEN`, a jeśli zmienna nie jest ustawiona – z pliku `backend/data/api_token`, generowanego przy pierwszym starcie;
- w `/docs` token wpisuje się przyciskiem **Authorize**.

```powershell
$h = @{ "X-API-Token" = (Get-Content backend\data\api_token) }
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/archives -Headers $h `
  -ContentType application/json -Body '{"paths": ["D:/zdjecia/2019.zip"]}'
```

Nagłówek niestandardowy plus brak CORS sprawiają, że skrypt na obcej stronie w przeglądarce nie wywoła API (CSRF, DNS rebinding) – nawet bez znajomości tokenu.

## Etap 1: przepływ

1. `POST /api/archives {"paths": ["D:/zdjecia/2019.zip", ...]}` – archiwum trafia do tabeli `archives` jako `PENDING`. Tabela jest kolejką, więc zlecenia przetrwają restart; przerwane (`PROCESSING`) wracają do kolejki przy starcie.
2. Worker bierze archiwa po kolei i wypakowuje **tylko pliki graficzne** do `data/workspace/extracted/<archive_id>/`. Inne pliki (txt, wideo, `__MACOSX`) są pomijane: liczone w `files_skipped`, a rozkład wg rozszerzeń (`skipped_extensions`, np. `{".mp4": 12, ".mov": 3}`) trafia do archiwum, logu i sumarycznie do `/api/stats` – pod planowanie modułu wideo.
3. Dla każdego pliku (równolegle w puli wątków): SHA-256, pHash (64 bit, liczony po uwzględnieniu orientacji EXIF), wymiary, EXIF `DateTimeOriginal`, GPS, aparat. Pliki wieloklatkowe (HEIC z serii/Live Photo) są analizowane po klatce głównej.
4. Deduplikacja (sekwencyjnie, w kolejności z archiwum):
   - ten sam SHA-256 → `DUPLICATE` / `EXACT`,
   - odległość Hamminga pHash ≤ 4 (`PHOTOAI_PHASH_THRESHOLD`) → `DUPLICATE` / `NEAR`,
   - duplikat jest przenoszony do `data/workspace/duplicates/<archive_id>/`, a `duplicate_of_id` wskazuje oryginał.
   - Jeśli nowe zdjęcie jest **lepszą wersją** istniejącego (więcej pikseli → ma datę EXIF → większy plik), a istniejące ma jeszcze status `NEW`, role się zamieniają: nowe zostaje oryginałem, stare idzie do duplikatów.
5. Pozostałe zdjęcia mają status `NEW` i są wejściem do kolejnych etapów (`TRASH_CANDIDATE`, `PHOTO_ANALYZED`, `KEPT`, `DELETED`).

Wyszukiwanie podobnych pHash nie porównuje z całą bazą: indeks w pamięci dzieli hash na 5 fragmentów (przy progu 4 co najmniej jeden musi się zgadzać), więc działa szybko także przy setkach tysięcy zdjęć.

## API

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/api/archives` | dodaj ścieżki ZIP do kolejki (zwraca `queued` i `rejected` z powodem) |
| GET | `/api/archives?status=` | lista archiwów z postępem |
| GET | `/api/archives/{id}` | szczegóły + liczba zdjęć wg statusu |
| POST | `/api/archives/{id}/retry` | ponów archiwum `FAILED` |
| GET | `/api/photos?status=&archive_id=&limit=&offset=` | lista zdjęć |
| GET | `/api/photos/{id}` | zdjęcie + jego duplikaty |
| GET | `/api/stats` | stan bazy i workera |
| GET | `/api/health` | healthcheck (bez tokenu) |

## Konfiguracja (zmienne środowiskowe)

| Zmienna | Domyślnie |
|---|---|
| `PHOTOAI_DATA_DIR` | `backend/data` |
| `PHOTOAI_DATABASE_URL` | `sqlite:///<data>/photo_ai.db` |
| `PHOTOAI_PHASH_THRESHOLD` | `4` |
| `PHOTOAI_ANALYSIS_THREADS` | `min(8, liczba CPU)` |
| `PHOTOAI_MAX_ARCHIVE_BYTES` | 100 GiB (ochrona przed zip-bombą) |
| `PHOTOAI_API_TOKEN` | generowany do `<data>/api_token` |

Schemat bazy: nowe kolumny są dodawane automatycznie przy starcie (migracja addytywna w `db.py`). Przy zmianie typów lub usuwaniu kolumn trzeba będzie przejść na Alembic.
