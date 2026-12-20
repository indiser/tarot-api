from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import random
import re
import time
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Generic, TypeVar
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path as PathParam, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

API_VERSION = "2.0.0"
EXPECTED_CARDS = 78
BASE_DIR = Path(__file__).resolve().parent

log = logging.getLogger("tarot")


# --------------------------------------------------------------------------- settings
@dataclass(frozen=True)
class Settings:
    db_path: Path
    cors_origins: list[str]
    enable_docs: bool
    log_level: str


@lru_cache
def get_settings() -> Settings:
    return Settings(
        db_path=Path(os.getenv("TAROT_DB_PATH", BASE_DIR / "database.json")),
        cors_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()],
        enable_docs=os.getenv("ENABLE_DOCS", "true").lower() in {"1", "true", "yes"},
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )


# --------------------------------------------------------------------------- enums
class CIEnum(str, Enum):
    """Case-insensitive string enum: ?suit=Wands and ?suit=wands both work."""

    @classmethod
    def _missing_(cls, value: object):
        if isinstance(value, str):
            v = value.strip().lower()
            for member in cls:
                if member.value.lower() == v:
                    return member
        return None


class Arcana(CIEnum):
    major = "Major"
    minor = "Minor"


class Suit(CIEnum):
    wands = "wands"
    cups = "cups"
    swords = "swords"
    pentacles = "pentacles"


class Rank(CIEnum):
    ace = "ace"
    two = "two"
    three = "three"
    four = "four"
    five = "five"
    six = "six"
    seven = "seven"
    eight = "eight"
    nine = "nine"
    ten = "ten"
    page = "page"
    knight = "knight"
    queen = "queen"
    king = "king"


class Element(CIEnum):
    fire = "Fire"
    water = "Water"
    earth = "Earth"
    air = "Air"


class Orientation(CIEnum):
    upright = "upright"
    reversed = "reversed"


class Topic(CIEnum):
    general = "general"
    love = "love"
    career = "career"
    finance = "finance"


class SortKey(CIEnum):
    id = "id"
    name = "name"


# --------------------------------------------------------------------------- models
class MeaningBlock(BaseModel):
    meaning: str
    love: str
    career: str
    finance: str | None = None


class Astrology(BaseModel):
    planet: str | None = None
    sign: str | None = None
    decan: int | None = None
    dates: str | None = None
    elemental_dignity: str | None = None


class YesNo(BaseModel):
    upright: str
    reversed: str
    summary: str


class CardRecord(BaseModel):
    id: int
    name: str
    number: int | str
    arcana: str
    suit: str | None = None
    rank: str | None = None
    keywords: list[str]
    upright: MeaningBlock
    reversed: MeaningBlock
    element: str
    astrology: Astrology
    yes_no: YesNo
    traditional_notes: str
    image: str


class Card(CardRecord):
    slug: str


class CardSummary(BaseModel):
    """Light card for list views. Full data via /cards/{id}."""

    id: int
    slug: str
    name: str
    number: int | str
    arcana: str
    suit: str | None = None
    rank: str | None = None
    element: str
    keywords: list[str]
    image: str


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    total: int
    limit: int
    offset: int
    next_offset: int | None
    items: list[T]


class DrawnCard(BaseModel):
    orientation: Orientation
    reading: MeaningBlock
    yes_no_answer: str
    card: Card


class PositionedCard(DrawnCard):
    position: int
    position_name: str
    position_description: str


class DailyReading(DrawnCard):
    date: dt.date


class YesNoReading(BaseModel):
    answer: str
    summary: str
    orientation: Orientation
    card: Card


class MeaningResponse(BaseModel):
    card_id: int
    name: str
    orientation: Orientation
    topic: Topic
    text: str


class SpreadPosition(BaseModel):
    position: int
    name: str
    description: str


class Spread(BaseModel):
    slug: str
    name: str
    description: str
    positions: list[SpreadPosition]


class SpreadReading(BaseModel):
    spread: Spread
    seed: str | None
    drawn_at: dt.datetime
    cards: list[PositionedCard]


class Meta(BaseModel):
    name: str
    version: str
    cards: int
    data_version: str
    facets: dict[str, dict[str, int]]
    spreads: list[str]


# --------------------------------------------------------------------------- spreads
def _spread(slug: str, name: str, description: str, positions: list[tuple[str, str]]) -> Spread:
    return Spread(
        slug=slug,
        name=name,
        description=description,
        positions=[SpreadPosition(position=i, name=n, description=d) for i, (n, d) in enumerate(positions, 1)],
    )


SPREADS: dict[str, Spread] = {
    s.slug: s
    for s in (
        _spread("single", "Single Card", "One card for a quick answer or focus of the day.",
                [("Focus", "The core message right now")]),
        _spread("three-card", "Past, Present, Future", "Classic timeline reading.",
                [("Past", "What led here"), ("Present", "Where things stand"), ("Future", "Where things are heading")]),
        _spread("mind-body-spirit", "Mind, Body, Spirit", "Check-in on the whole self.",
                [("Mind", "Thoughts and mental state"), ("Body", "Physical and practical life"), ("Spirit", "Inner purpose and intuition")]),
        _spread("situation-action-outcome", "Situation, Action, Outcome", "Decision-making spread.",
                [("Situation", "The current circumstances"), ("Action", "What to do"), ("Outcome", "Likely result of that action")]),
        _spread("relationship", "Relationship", "Five cards on a connection between two people.",
                [("You", "Your energy in the relationship"), ("Them", "Their energy in the relationship"),
                 ("Foundation", "What binds you"), ("Challenge", "What strains it"), ("Potential", "Where it can go")]),
        _spread("horseshoe", "Horseshoe", "Seven cards for a broad look at a situation.",
                [("Past", "Influences from the past"), ("Present", "The current situation"), ("Hidden influences", "What you cannot see yet"),
                 ("Obstacles", "What blocks you"), ("External influences", "People and forces around you"),
                 ("Advice", "Suggested approach"), ("Outcome", "Probable result")]),
        _spread("celtic-cross", "Celtic Cross", "Ten cards, the most detailed traditional spread.",
                [("Present", "The heart of the matter"), ("Challenge", "What crosses you"), ("Foundation", "Root cause or basis"),
                 ("Recent past", "What is passing away"), ("Conscious goal", "What you aim for"), ("Near future", "What comes next"),
                 ("Self", "Your attitude and position"), ("External influences", "Environment and other people"),
                 ("Hopes and fears", "What you want and dread"), ("Outcome", "Where it all leads")]),
    )
}


# --------------------------------------------------------------------------- data store
def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@dataclass(frozen=True)
class _Index:
    arcana: str
    suit: str
    rank: str
    element: str
    planet: str
    sign: str
    name: str
    keywords: tuple[str, ...]
    body: str


class CardStore:
    """Immutable in-memory deck. Loaded and validated once at startup."""

    def __init__(self, path: Path) -> None:
        raw = path.read_bytes()
        self.etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
        records = json.loads(raw)["cards"]

        cards = tuple(Card.model_validate({**r, "slug": slugify(r["name"])}) for r in records)
        if len(cards) != EXPECTED_CARDS:
            raise RuntimeError(f"Expected {EXPECTED_CARDS} cards, found {len(cards)}")
        if len({c.id for c in cards}) != len(cards) or len({c.slug for c in cards}) != len(cards):
            raise RuntimeError("Duplicate card id or slug in database")

        self.cards = cards
        self.summaries = {c.id: CardSummary.model_validate(c, from_attributes=True) for c in cards}
        self.by_id = {c.id: c for c in cards}
        self.by_slug = {c.slug: c for c in cards}
        self._idx = {
            c.id: _Index(
                arcana=c.arcana.lower(),
                suit=(c.suit or "").lower(),
                rank=(c.rank or "").lower(),
                element=c.element.lower(),
                planet=(c.astrology.planet or "").lower(),
                sign=(c.astrology.sign or "").lower(),
                name=c.name.lower(),
                keywords=tuple(k.lower() for k in c.keywords),
                body=" ".join(
                    (c.upright.meaning, c.reversed.meaning, c.upright.love, c.upright.career,
                     c.reversed.love, c.reversed.career)
                ).lower(),
            )
            for c in cards
        }
        self.facets: dict[str, dict[str, int]] = {
            "arcana": dict(Counter(c.arcana for c in cards)),
            "suit": dict(Counter(c.suit for c in cards if c.suit)),
            "rank": dict(Counter(c.rank for c in cards if c.rank)),
            "element": dict(Counter(c.element for c in cards)),
        }

    def _score(self, idx: _Index, c: Card, tokens: list[str]) -> int:
        total = 0
        for t in tokens:
            if t in idx.name or t == idx.suit or t == idx.rank:
                total += 3
            elif any(t in k for k in idx.keywords):
                total += 2
            elif t in idx.body:
                total += 1
            else:
                return 0  # every token must match somewhere
        return total

    def filter(
        self,
        *,
        arcana: Arcana | None = None,
        suit: Suit | None = None,
        rank: Rank | None = None,
        element: Element | None = None,
        planet: str | None = None,
        sign: str | None = None,
        keyword: str | None = None,
        q: str | None = None,
    ) -> list[Card]:
        planet = planet.strip().lower() if planet else None
        sign = sign.strip().lower() if sign else None
        keyword = keyword.strip().lower() if keyword else None
        tokens = q.lower().split() if q else []

        scored: list[tuple[int, Card]] = []
        for c in self.cards:
            i = self._idx[c.id]
            if arcana and i.arcana != arcana.value.lower():
                continue
            if suit and i.suit != suit.value:
                continue
            if rank and i.rank != rank.value:
                continue
            if element and i.element != element.value.lower():
                continue
            if planet and i.planet != planet:
                continue
            if sign and i.sign != sign:
                continue
            if keyword and not any(keyword in k for k in i.keywords):
                continue
            score = 0
            if tokens:
                score = self._score(i, c, tokens)
                if score == 0:
                    continue
            scored.append((score, c))
        if tokens:
            scored.sort(key=lambda s: (-s[0], s[1].id))
        return [c for _, c in scored]


# --------------------------------------------------------------------------- draw helpers
def make_rng(seed: str | None) -> random.Random:
    """No seed: OS entropy. Seed: deterministic and stable across Python versions."""
    if not seed:
        return random.SystemRandom()
    return random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest(), "big"))


def to_drawn(card: Card, reverse: bool) -> DrawnCard:
    return DrawnCard(
        orientation=Orientation.reversed if reverse else Orientation.upright,
        reading=card.reversed if reverse else card.upright,
        yes_no_answer=card.yes_no.reversed if reverse else card.yes_no.upright,
        card=card,
    )


def draw(rng: random.Random, pool: list[Card] | tuple[Card, ...], k: int, reversals: bool) -> list[DrawnCard]:
    picked = rng.sample(list(pool), k)
    return [to_drawn(c, reversals and rng.random() < 0.5) for c in picked]


# --------------------------------------------------------------------------- dependencies
def get_store(request: Request) -> CardStore:
    return request.app.state.store


StoreDep = Annotated[CardStore, Depends(get_store)]
SeedQ = Annotated[str | None, Query(min_length=1, max_length=64, description="Same seed gives same draw.")]
ReversalsQ = Annotated[bool, Query(description="Include reversed cards (50% chance each).")]

STATIC_CC = "public, max-age=3600, stale-while-revalidate=86400"


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    return etag.removeprefix("W/") in {t.strip().removeprefix("W/") for t in header.split(",")}


def static_cache(request: Request, response: Response) -> None:
    """Deck data never changes between deploys: ETag + public cache, 304 on match."""
    etag = request.app.state.store.etag
    headers = {"ETag": etag, "Cache-Control": STATIC_CC}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        raise HTTPException(status_code=304, headers=headers)
    response.headers.update(headers)


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def short_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "public, max-age=300"


STATIC = Depends(static_cache)
NO_STORE = Depends(no_store)
SHORT = Depends(short_cache)


# --------------------------------------------------------------------------- routes
router = APIRouter(prefix="/v1")


@router.get("/meta", response_model=Meta, tags=["meta"], dependencies=[STATIC])
def meta(store: StoreDep) -> Meta:
    return Meta(
        name="Tarot API",
        version=API_VERSION,
        cards=len(store.cards),
        data_version=store.etag.removeprefix('W/"').rstrip('"'),
        facets=store.facets,
        spreads=list(SPREADS),
    )


@router.get("/cards", response_model=Page[CardSummary], tags=["cards"], dependencies=[STATIC])
def list_cards(
    store: StoreDep,
    arcana: Arcana | None = None,
    suit: Suit | None = None,
    rank: Rank | None = None,
    element: Element | None = None,
    planet: Annotated[str | None, Query(max_length=32, description="Astrological planet, e.g. Venus")] = None,
    sign: Annotated[str | None, Query(max_length=32, description="Zodiac sign, e.g. Aries")] = None,
    keyword: Annotated[str | None, Query(max_length=64, description="Substring match on keywords")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=100, description="Search name, suit, keywords, meanings. All words must match.")] = None,
    sort: SortKey | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[CardSummary]:
    cards = store.filter(arcana=arcana, suit=suit, rank=rank, element=element,
                         planet=planet, sign=sign, keyword=keyword, q=q)
    if sort is SortKey.name:
        cards.sort(key=lambda c: c.name)
    elif sort is SortKey.id:
        cards.sort(key=lambda c: c.id)
    total = len(cards)
    window = cards[offset : offset + limit]
    nxt = offset + limit if offset + limit < total else None
    return Page[CardSummary](
        total=total, limit=limit, offset=offset, next_offset=nxt,
        items=[store.summaries[c.id] for c in window],
    )


# Fixed paths MUST be declared before /cards/{card_id}.
@router.get("/cards/random", response_model=list[DrawnCard], tags=["draw"], dependencies=[NO_STORE])
def random_cards(
    store: StoreDep,
    count: Annotated[int, Query(ge=1, le=78)] = 1,
    arcana: Arcana | None = None,
    suit: Suit | None = None,
    element: Element | None = None,
    reversals: ReversalsQ = True,
    seed: SeedQ = None,
) -> list[DrawnCard]:
    pool = store.filter(arcana=arcana, suit=suit, element=element)
    if count > len(pool):
        raise HTTPException(status_code=400, detail=f"Only {len(pool)} cards match filters; requested {count}")
    return draw(make_rng(seed), pool, count, reversals)


@router.get("/cards/batch", response_model=list[Card], tags=["cards"], dependencies=[STATIC])
def batch_cards(
    store: StoreDep,
    ids: Annotated[str, Query(min_length=1, max_length=400, description="Comma-separated ids, e.g. 0,1,22")],
) -> list[Card]:
    try:
        wanted = list(dict.fromkeys(int(p) for p in ids.split(",") if p.strip()))
    except ValueError:
        raise HTTPException(status_code=422, detail="ids must be comma-separated integers")
    if not wanted or len(wanted) > len(store.cards):
        raise HTTPException(status_code=422, detail=f"Provide 1 to {len(store.cards)} ids")
    missing = [i for i in wanted if i not in store.by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"Cards not found: {missing}")
    return [store.by_id[i] for i in wanted]


@router.get("/cards/slug/{slug}", response_model=Card, tags=["cards"], dependencies=[STATIC])
def get_card_by_slug(slug: str, store: StoreDep) -> Card:
    card = store.by_slug.get(slug.strip().lower())
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


@router.get("/cards/{card_id}", response_model=Card, tags=["cards"], dependencies=[STATIC])
def get_card(card_id: Annotated[int, PathParam(ge=0)], store: StoreDep) -> Card:
    card = store.by_id.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


@router.get("/cards/{card_id}/meaning", response_model=MeaningResponse, tags=["cards"], dependencies=[STATIC])
def card_meaning(
    card_id: Annotated[int, PathParam(ge=0)],
    store: StoreDep,
    orientation: Orientation = Orientation.upright,
    topic: Topic = Topic.general,
) -> MeaningResponse:
    card = store.by_id.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    block = card.reversed if orientation is Orientation.reversed else card.upright
    text = block.meaning if topic is Topic.general else getattr(block, topic.value)
    if text is None:
        raise HTTPException(status_code=404, detail=f"No {topic.value} reading for this card")
    return MeaningResponse(card_id=card.id, name=card.name, orientation=orientation, topic=topic, text=text)


@router.get("/daily", response_model=DailyReading, tags=["draw"], dependencies=[SHORT])
def daily_card(
    store: StoreDep,
    date: Annotated[dt.date | None, Query(description="YYYY-MM-DD, default today UTC")] = None,
    seed: Annotated[str | None, Query(min_length=1, max_length=64, description="Per-user key, e.g. a user id. Same user and day gives same card.")] = None,
    reversals: ReversalsQ = True,
) -> DailyReading:
    day = date or dt.datetime.now(dt.timezone.utc).date()
    rng = make_rng(f"daily:{day.isoformat()}:{seed or ''}")
    drawn = draw(rng, store.cards, 1, reversals)[0]
    return DailyReading(**drawn.model_dump(), date=day)


@router.get("/yes-no", response_model=YesNoReading, tags=["draw"], dependencies=[NO_STORE])
def yes_no(store: StoreDep, reversals: ReversalsQ = True, seed: SeedQ = None) -> YesNoReading:
    d = draw(make_rng(seed), store.cards, 1, reversals)[0]
    return YesNoReading(answer=d.yes_no_answer, summary=d.card.yes_no.summary,
                        orientation=d.orientation, card=d.card)


@router.get("/spreads", response_model=list[Spread], tags=["spreads"], dependencies=[STATIC])
def list_spreads() -> list[Spread]:
    return list(SPREADS.values())


def _spread_or_404(slug: str) -> Spread:
    spread = SPREADS.get(slug.strip().lower())
    if spread is None:
        raise HTTPException(status_code=404, detail=f"Unknown spread. Available: {list(SPREADS)}")
    return spread


@router.get("/spreads/{slug}", response_model=Spread, tags=["spreads"], dependencies=[STATIC])
def get_spread(slug: str) -> Spread:
    return _spread_or_404(slug)


@router.get("/spreads/{slug}/draw", response_model=SpreadReading, tags=["spreads", "draw"], dependencies=[NO_STORE])
def draw_spread(slug: str, store: StoreDep, reversals: ReversalsQ = True, seed: SeedQ = None) -> SpreadReading:
    spread = _spread_or_404(slug)
    drawn = draw(make_rng(seed), store.cards, len(spread.positions), reversals)
    cards = [
        PositionedCard(**d.model_dump(), position=p.position, position_name=p.name, position_description=p.description)
        for d, p in zip(drawn, spread.positions)
    ]
    return SpreadReading(spread=spread, seed=seed, drawn_at=dt.datetime.now(dt.timezone.utc), cards=cards)


# --------------------------------------------------------------------------- app factory
_RID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")


def _error(status: int, message: str, request: Request, headers: dict[str, str] | None = None, details=None) -> JSONResponse:
    body: dict = {"error": {"code": status, "message": message, "request_id": getattr(request.state, "request_id", None)}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status, headers=headers)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = CardStore(settings.db_path)  # bad data = crash at boot, not at 3am
        log.info("loaded %d cards from %s", len(app.state.store.cards), settings.db_path)
        yield

    app = FastAPI(
        title="Tarot API",
        version=API_VERSION,
        description="Rider-Waite tarot deck: cards, meanings, draws, spreads, daily card, yes/no.",
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "ETag"],
        max_age=86400,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        if not _RID_RE.fullmatch(rid):
            rid = uuid.uuid4().hex
        request.state.request_id = rid
        # Blank params (?topic=&orientation=) mean "not set", not "invalid enum".
        qs = request.scope.get("query_string", b"")
        if qs.endswith(b"=") or b"=&" in qs:
            pairs = [(k, v) for k, v in parse_qsl(qs.decode(), keep_blank_values=True) if v != ""]
            request.scope["query_string"] = urlencode(pairs).encode()
        start = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = rid
        response.headers["X-Response-Time-ms"] = f"{ms:.1f}"
        response.headers["X-Content-Type-Options"] = "nosniff"
        log.info("%s %s %d %.1fms rid=%s", request.method, request.url.path, response.status_code, ms, rid)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code in (204, 304):  # no body allowed
            return Response(status_code=exc.status_code, headers=exc.headers)
        return _error(exc.status_code, str(exc.detail), request, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return _error(422, "Invalid request parameters", request, details=details)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception):
        log.exception("unhandled error rid=%s", getattr(request.state, "request_id", None))
        return _error(500, "Internal server error", request)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"name": "Tarot API", "version": API_VERSION, "docs": "/docs" if settings.enable_docs else "disabled"}

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, str]:
        """Liveness: process is up."""
        return {"status": "ok"}

    @app.get("/ready", tags=["meta"])
    def ready(request: Request) -> dict[str, int | str]:
        """Readiness: deck loaded."""
        store = getattr(request.app.state, "store", None)
        if store is None:
            raise HTTPException(status_code=503, detail="Deck not loaded")
        return {"status": "ready", "cards": len(store.cards)}

    app.include_router(router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))