# Frontend (planowany)

Etap 1 nie ma jeszcze UI – całość obsługuje REST API backendu (`/api`, dokumentacja pod `/docs`).

Proponowana struktura (Vite + TypeScript, framework do wyboru):

```
frontend/
├── src/
│   ├── api/          # klient REST (typy generowane z /openapi.json)
│   ├── views/
│   │   ├── Archives  # dodawanie ścieżek ZIP, postęp przetwarzania
│   │   ├── Review    # przegląd NEW / TRASH_CANDIDATE, decyzje KEPT / DELETED
│   │   └── Duplicates# porównanie duplikatów z oryginałem
│   └── components/
└── package.json
```

Do podglądu miniatur backend będzie potrzebował endpointu serwującego pliki (np. `GET /api/photos/{id}/thumbnail`).
