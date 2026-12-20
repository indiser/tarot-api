# 🃏 Tarot API

A production-ready REST API serving the complete 78-card Rider-Waite tarot deck — cards, meanings, draws, spreads, daily card, and yes/no readings.

Built with **FastAPI 0.168+** · **Python 3.13** · **Pydantic v2** · **Uvicorn**

---

## Features

- **78-card dataset** — full Rider-Waite deck with upright/reversed meanings across general, love, career, and finance topics
- **Astrological metadata** — planet, zodiac sign, decan, dates, and elemental dignities per card
- **7 built-in spreads** — Single, Three-Card, Celtic Cross, Horseshoe, Relationship, and more
- **Deterministic draws** — seed any draw for reproducible results
- **Daily card** — stable per-user, per-day card with optional personal seed
- **Full-text search** — ranked token search across names, keywords, and meanings
- **Faceted filtering** — filter by arcana, suit, rank, element, planet, or zodiac sign
- **ETag caching** — static deck data served with `public, max-age=3600` + 304 support
- **Structured errors** — consistent `{ error: { code, message, request_id } }` envelope
- **Request tracing** — every response carries `X-Request-ID` and `X-Response-Time-ms`

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run the server
uvicorn main:app --reload

# Or directly
python main.py
```

API is available at `https://tarot-api-zeta.vercel.app`  
Interactive docs at `https://tarot-api-zeta.vercel.app/docs`

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `TAROT_DB_PATH` | `./database.json` | Path to the card database |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins |
| `ENABLE_DOCS` | `true` | Enable `/docs` and `/openapi.json` |
| `LOG_LEVEL` | `INFO` | Python logging level |
| `PORT` | `8000` | Port when run via `__main__` |

---

## API Reference

All endpoints are prefixed with `/v1`.

### Meta

```
GET /v1/meta
```
Returns API version, card count, data ETag, facet counts, and available spread slugs.

```
GET /health     → { status: "ok" }
GET /ready      → { status: "ready", cards: 78 }
```

---

### Cards

```
GET /v1/cards
```

List cards with optional filtering and pagination.

| Parameter | Type | Description |
|---|---|---|
| `arcana` | `Major` \| `Minor` | Filter by arcana |
| `suit` | `wands` \| `cups` \| `swords` \| `pentacles` | Filter by suit |
| `rank` | `ace` … `king` | Filter by rank |
| `element` | `Fire` \| `Water` \| `Earth` \| `Air` | Filter by element |
| `planet` | string | Astrological planet, e.g. `Venus` |
| `sign` | string | Zodiac sign, e.g. `Aries` |
| `keyword` | string | Substring match on keywords |
| `q` | string | Full-text search — all words must match |
| `sort` | `id` \| `name` | Sort order |
| `limit` | int (1–100) | Page size, default `20` |
| `offset` | int | Pagination offset |

```
GET /v1/cards/{id}              → full Card object
GET /v1/cards/slug/{slug}       → full Card object by slug
GET /v1/cards/batch?ids=0,1,22  → list of full Card objects
GET /v1/cards/{id}/meaning      → single meaning text
```

`/v1/cards/{id}/meaning` parameters:

| Parameter | Default | Description |
|---|---|---|
| `orientation` | `upright` | `upright` or `reversed` |
| `topic` | `general` | `general`, `love`, `career`, `finance` |

---

### Draw

```
GET /v1/cards/random
```

Draw one or more random cards from the full deck or a filtered subset.

| Parameter | Default | Description |
|---|---|---|
| `count` | `1` | Number of cards to draw (1–78) |
| `arcana` | — | Restrict pool by arcana |
| `suit` | — | Restrict pool by suit |
| `element` | — | Restrict pool by element |
| `reversals` | `true` | Include reversed orientations |
| `seed` | — | Deterministic seed string (1–64 chars) |

```
GET /v1/daily               → today's card (stable per day)
GET /v1/yes-no              → single yes/no reading
```

`/v1/daily` accepts `date` (YYYY-MM-DD), `seed`, and `reversals`.

---

### Spreads

```
GET /v1/spreads                     → list all spreads
GET /v1/spreads/{slug}              → spread definition
GET /v1/spreads/{slug}/draw         → perform a spread reading
```

Available spread slugs:

| Slug | Name | Cards |
|---|---|---|
| `single` | Single Card | 1 |
| `three-card` | Past, Present, Future | 3 |
| `mind-body-spirit` | Mind, Body, Spirit | 3 |
| `situation-action-outcome` | Situation, Action, Outcome | 3 |
| `relationship` | Relationship | 5 |
| `horseshoe` | Horseshoe | 7 |
| `celtic-cross` | Celtic Cross | 10 |

---

## Response Shapes

### Card (full)

```jsonc
{
  "id": 0,
  "slug": "the-fool",
  "name": "The Fool",
  "number": 0,
  "arcana": "Major",
  "suit": null,
  "rank": null,
  "element": "Air",
  "keywords": ["beginnings", "innocence", "spontaneity", "free spirit", "adventure"],
  "upright": {
    "meaning": "...",
    "love": "...",
    "career": "...",
    "finance": "..."
  },
  "reversed": { ... },
  "astrology": {
    "planet": "Uranus",
    "sign": "Aquarius",
    "decan": null,
    "dates": null,
    "elemental_dignity": null
  },
  "yes_no": {
    "upright": "yes",
    "reversed": "no",
    "summary": "A yes for the leap itself; the landing is not shown yet"
  },
  "traditional_notes": "...",
  "image": "https://ik.imagekit.io/h3grqt0fh/images/00-TheFool.webp"
}
```

### Paginated List

```jsonc
{
  "total": 78,
  "limit": 20,
  "offset": 0,
  "next_offset": 20,
  "items": [ /* CardSummary[] */ ]
}
```

### Spread Reading

```jsonc
{
  "spread": { "slug": "three-card", "name": "Past, Present, Future", ... },
  "seed": null,
  "drawn_at": "2025-01-01T00:00:00Z",
  "cards": [
    {
      "position": 1,
      "position_name": "Past",
      "position_description": "What led here",
      "orientation": "upright",
      "reading": { "meaning": "...", "love": "...", "career": "...", "finance": "..." },
      "yes_no_answer": "yes",
      "card": { /* full Card */ }
    }
  ]
}
```

### Error

```jsonc
{
  "error": {
    "code": 404,
    "message": "Card not found",
    "request_id": "a1b2c3d4e5f6..."
  }
}
```

---

## Caching Strategy

| Endpoint type | Cache-Control | ETag |
|---|---|---|
| Card data, spreads, meta | `public, max-age=3600, stale-while-revalidate=86400` | ✅ |
| Daily card | `public, max-age=300` | — |
| Random draws, yes/no | `no-store` | — |

The deck ETag is a SHA-256 of `database.json` computed once at startup. Clients can send `If-None-Match` to receive a `304 Not Modified` on unchanged data.

---

## Data Model

The deck is loaded from `database.json` at startup. If the file contains anything other than exactly **78 cards** with unique IDs and slugs, the server refuses to start.

Card IDs:
- `0–21` — Major Arcana (The Fool → The World)
- `22–35` — Wands (Ace → King)
- `36–49` — Cups (Ace → King)
- `50–63` — Swords (Ace → King)
- `64–77` — Pentacles (Ace → King)

---

## Project Structure

```
tarot-api/
├── main.py          # Application — settings, models, store, routes, factory
├── database.json    # 78-card Rider-Waite dataset
├── pyproject.toml   # Project metadata and dependencies
├── requirements.txt # Pinned runtime dependencies
└── .env             # Local environment overrides (not committed)
```

---

## Roadmap

A few directions this project could naturally grow into:

- **Authentication & rate limiting** — API key issuance, per-key quotas, and abuse protection via a middleware layer or a gateway like Kong
- **Thoth & Marseille decks** — the data model already supports multiple decks; a `deck` query parameter and a second `database_thoth.json` would be enough to ship it
- **Journaling endpoint** — `POST /v1/journal` to persist a reading with user notes, backed by a lightweight SQLite or Postgres store
- **WebSocket live draws** — stream a card flip animation event over WS for frontend integrations that want real-time feel
- **i18n meanings** — the `MeaningBlock` schema is a natural fit for a `lang` query parameter once translated datasets exist
- **OpenAPI SDK generation** — the `/openapi.json` endpoint is already live; a CI step to publish typed clients for TypeScript and Python is a small addition
- **Deck image CDN versioning** — tie image URLs to the data ETag so cache-busting is automatic on deck updates

---

## Contact

Questions, bug reports, or collaboration proposals are welcome.

| | |
|---|---|
| Email | `indiser01@gmail.com` |
| Issues | Open a GitHub issue on this repository |
| Pull requests | Welcomed — please open an issue first to align on scope |

For security disclosures please email directly rather than opening a public issue.

---

## License

MIT

---

*The cards have been laid. The reading is yours to interpret — may your queries return 200 and your reversals be few.*
