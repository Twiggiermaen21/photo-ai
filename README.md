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

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Dokumentacja API: http://127.0.0.1:8000/docs · Testy: `.venv\Scripts\python -m pytest`

> API przyjmuje dowolne ścieżki z dysku serwera – uruchamiaj je tylko na `127.0.0.1`.

## Etap 1: przepływ

1. `POST /api/archives {"paths": ["D:/zdjecia/2019.zip", ...]}` – archiwum trafia do tabeli `archives` jako `PENDING`. Tabela jest kolejką, więc zlecenia przetrwają restart; przerwane (`PROCESSING`) wracają do kolejki przy starcie.
2. Worker bierze archiwa po kolei i wypakowuje **tylko pliki graficzne** do `data/workspace/extracted/<archive_id>/`. Inne pliki (txt, wideo, `__MACOSX`) są pomijane i liczone w `files_skipped`.
3. Dla każdego pliku (równolegle w puli wątków): SHA-256, pHash (64 bit, liczony po uwzględnieniu orientacji EXIF), wymiary, EXIF `DateTimeOriginal`, GPS, aparat.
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
| GET | `/api/health` | healthcheck |

## Konfiguracja (zmienne środowiskowe)

| Zmienna | Domyślnie |
|---|---|
| `PHOTOAI_DATA_DIR` | `backend/data` |
| `PHOTOAI_DATABASE_URL` | `sqlite:///<data>/photo_ai.db` |
| `PHOTOAI_PHASH_THRESHOLD` | `4` |
| `PHOTOAI_ANALYSIS_THREADS` | `min(8, liczba CPU)` |
| `PHOTOAI_MAX_ARCHIVE_BYTES` | 100 GiB (ochrona przed zip-bombą) |
