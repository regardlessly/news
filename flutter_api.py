"""
Flutter Mobile API — REST endpoints for the Senior News Flutter apps.

All articles are pre-filtered at ingestion for senior relevance (health,
CPF/retirement, HDB, cost of living, transport, safety, community events).

News languages: every endpoint takes `lang` (en, zh, ms, ta; default en).
Each language comes from its own publisher — CNA, Lianhe Zaobao, Berita
Harian, Tamil Murasu — and is never machine-translated. The news language is
the senior's own choice, independent of the app language. GET /languages lists
them with their publishers for the app's language picker.

Mounted at /api/mobile/* in server.py.
All responses use a consistent envelope: {"data": ..., "meta": {...}}
OpenAPI schema available at /docs (Swagger UI) or /redoc.
"""
import logging
import threading
import time
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional, List

import database
import sources

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mobile", tags=["Flutter Mobile API"])


# ---------------------------------------------------------------------------
# Response models (drives the OpenAPI schema)
# ---------------------------------------------------------------------------

LangQuery = Query(
    sources.DEFAULT_LANGUAGE,
    pattern="^(" + "|".join(sources.LANGUAGE_CODES) + ")$",
    description="News language: " + ", ".join(
        f"{s.language} ({s.name})" for s in sources.SOURCES),
)


class LanguageInfo(BaseModel):
    language: str = Field(..., example="zh")
    language_label: str = Field(..., example="Chinese")
    language_native: str = Field(..., example="中文")
    source: str = Field(..., example="zaobao")
    source_name: str = Field(..., example="Lianhe Zaobao")
    source_url: str = Field(..., example="https://www.zaobao.com.sg")


class LanguagesResponse(BaseModel):
    data: List[LanguageInfo]
    meta: dict = Field(default_factory=dict)


class ArticleSummary(BaseModel):
    id: int = Field(..., example=42)
    url: str = Field(..., example="https://www.channelnewsasia.com/singapore/...")
    title: str = Field(..., example="Singapore announces new housing policy")
    section: str = Field(..., example="singapore")
    summary: Optional[str] = Field(None, example="The government unveiled...")
    published_at: Optional[str] = Field(None, example="2026-03-16T08:00:00")
    scraped_at: Optional[str] = Field(None, example="2026-03-16T09:15:00")
    language: str = Field("en", example="en")
    source: str = Field("cna", example="cna")
    is_premium: bool = Field(False, description="Subscriber-only at the publisher: show headline and summary; Read more opens the publisher's site.")
    image_url: Optional[str] = Field(None, example="https://cassette.sphdigital.com.sg/image/...")


class ArticleDetail(ArticleSummary):
    full_text: Optional[str] = Field(None, example="Full article body text...")


class PaginationMeta(BaseModel):
    count: int = Field(..., example=30)
    limit: int = Field(..., example=30)
    offset: int = Field(..., example=0)


class ArticleListResponse(BaseModel):
    data: List[ArticleSummary]
    meta: PaginationMeta


class ArticleDetailMeta(BaseModel):
    pass

    class Config:
        extra = "allow"


class ArticleDetailResponse(BaseModel):
    data: ArticleDetail
    meta: dict = Field(default_factory=dict)


class SearchMeta(BaseModel):
    query: str = Field(..., example="housing policy")
    count: int = Field(..., example=5)


class SearchResponse(BaseModel):
    data: List[ArticleSummary]
    meta: SearchMeta


class SectionInfo(BaseModel):
    section: str = Field(..., example="singapore")
    count: int = Field(..., example=25)
    latest: Optional[str] = Field(None, example="2026-03-16T09:15:00")


class SectionsResponse(BaseModel):
    data: List[SectionInfo]
    meta: dict = Field(default_factory=dict)


class DigestArticle(BaseModel):
    id: int = Field(..., example=42)
    title: str = Field(..., example="Singapore announces new housing policy")
    summary: str = Field("", example="The government unveiled...")
    url: str = Field(..., example="https://www.channelnewsasia.com/singapore/...")
    published_at: Optional[str] = Field(None, example="2026-03-16T08:00:00")
    is_premium: bool = Field(False, example=False)
    image_url: Optional[str] = Field(None, example="https://cassette.sphdigital.com.sg/image/...")


class DigestGroup(BaseModel):
    section: str = Field(..., example="singapore")
    label: str = Field(..., example="Singapore")
    articles: List[DigestArticle]


class DigestMeta(BaseModel):
    total: int = Field(..., example=120)
    ready: bool = Field(True, description="False until this language has a digest: show \"Preparing … news\" and keep showing English meanwhile.")
    building: bool = Field(False)
    built_at: Optional[str] = Field(None, example="2026-12-15T22:05:00+00:00")
    language: str = Field("en", example="zh")
    language_label: str = Field("English", example="Chinese")
    language_native: str = Field("English", example="中文")
    source: str = Field("cna", example="zaobao")
    source_name: str = Field("CNA", example="Lianhe Zaobao")
    source_url: str = Field("https://www.channelnewsasia.com", example="https://www.zaobao.com.sg")


class DigestResponse(BaseModel):
    data: List[DigestGroup]
    meta: DigestMeta


class StatusData(BaseModel):
    articles_today: int = Field(..., example=45)
    articles_week: int = Field(..., example=312)
    last_scraped: Optional[str] = Field(None, example="2026-03-16T09:15:00")


class StatusResponse(BaseModel):
    data: StatusData
    meta: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _envelope(data, **meta):
    return {"data": data, "meta": meta}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/articles",
    response_model=ArticleListResponse,
    summary="List senior-relevant articles",
    description="Paginated list of senior-relevant articles with optional section filter. All articles are pre-filtered at ingestion for topics seniors care about. Returns lightweight fields suitable for list/card views.",
)
def list_articles(
    section: Optional[str] = Query(None, description="Filter by section: singapore, asia, world, business, sport"),
    days: int = Query(1, ge=1, le=7, description="Look back N days"),
    limit: int = Query(30, ge=1, le=100, description="Max articles to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    lang: str = LangQuery,
):
    articles = database.get_articles(
        section=section if section and section != "all" else None,
        days=days,
        limit=limit,
        offset=offset,
        language=lang,
    )
    return _envelope(articles, count=len(articles), limit=limit, offset=offset)


@router.get(
    "/articles/{article_id}",
    response_model=ArticleDetailResponse,
    summary="Get article detail",
    description="Full article including body text. Use for article detail / reader view.",
    responses={404: {"description": "Article not found"}},
)
def get_article(article_id: int):
    article = database.get_article_by_id(article_id)
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    return _envelope(article)


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Search senior-relevant articles",
    description="Keyword search across senior-relevant article titles (weighted 3x) and body text. Returns results ranked by relevance.",
)
def search_articles(
    q: str = Query(..., min_length=1, description="Search query"),
    days: int = Query(7, ge=1, le=30, description="Search window in days"),
    limit: int = Query(20, ge=1, le=50, description="Max results"),
    lang: str = LangQuery,
):
    results = database.search_articles(query=q, days=days, limit=limit, language=lang)
    return _envelope(results, query=q, count=len(results))


@router.get(
    "/sections",
    response_model=SectionsResponse,
    summary="List sections",
    description="Available news sections with today's article counts. Use for tab/filter UI.",
)
def get_sections(lang: str = LangQuery):
    return _envelope(database.get_sections_summary(language=lang))


@router.get(
    "/languages",
    response_model=LanguagesResponse,
    summary="List news languages",
    description="News languages with the publisher that supplies each one, for the app's news language picker.",
)
def get_languages():
    return _envelope([sources.source_info(s) for s in sources.SOURCES],
                     default=sources.DEFAULT_LANGUAGE)


# ---------------------------------------------------------------------------
# Mobile digest cache — one per language, pre-built in background, refreshed hourly
# ---------------------------------------------------------------------------

def _empty_cache() -> dict:
    return {"groups": [], "total": 0, "ready": False, "built_at": None}


_mobile_digest_cache: dict = {lang: _empty_cache() for lang in sources.LANGUAGE_CODES}
_mobile_cache_building = False
_mobile_cache_lock = threading.Lock()


def _build_mobile_digest(language: str) -> dict:
    """Group the language's latest daily pull by section (articles are already
    senior-filtered and summarised at ingestion — no AI calls here)."""
    articles = database.get_latest_batch(language=language, hours=24, limit=200)

    raw_groups: dict = {}
    for art in articles:
        s = (art.get("section") or "other").lower()
        raw_groups.setdefault(s, []).append(art)

    ordered = [s for s in sources.SECTION_ORDER if s in raw_groups]
    extra = [s for s in raw_groups if s not in sources.SECTION_ORDER]

    result = []
    for s in ordered + extra:
        digest_articles = [{
            "id":           art["id"],
            "title":        art["title"],
            "summary":      art.get("summary") or "",
            "url":          art["url"],
            "published_at": art.get("published_at"),
            "is_premium":   bool(art.get("is_premium")),
            "image_url":    art.get("image_url"),
        } for art in raw_groups[s]]
        if digest_articles:
            result.append({
                "section": s,
                "label": sources.SECTION_LABELS.get(s, s.title()),
                "articles": digest_articles,
            })

    total = sum(len(g["articles"]) for g in result)
    return {"groups": result, "total": total}


def _refresh_mobile_digest() -> list:
    """Rebuild every language's digest; skip if a rebuild is already running.

    Returns the languages whose build failed.
    """
    global _mobile_cache_building
    with _mobile_cache_lock:
        if _mobile_cache_building:
            return []
        _mobile_cache_building = True

    failed = []
    try:
        for lang in sources.LANGUAGE_CODES:
            try:
                payload = _build_mobile_digest(lang)
            except Exception as e:
                logger.error(f"Mobile digest cache build failed for '{lang}': {e}")
                failed.append(lang)
                continue
            with _mobile_cache_lock:
                _mobile_digest_cache[lang] = {
                    "groups":   payload["groups"],
                    "total":    payload["total"],
                    # A language with nothing pulled yet is "preparing".
                    "ready":    payload["total"] > 0,
                    "built_at": datetime.now(timezone.utc).isoformat(),
                }
            logger.info(f"Mobile digest cache [{lang}] — {len(payload['groups'])} sections, {payload['total']} articles.")
    finally:
        with _mobile_cache_lock:
            _mobile_cache_building = False
    return failed


def _mobile_digest_loop():
    """Refresh cache on startup, then every 60 minutes.

    This thread starts when the module is imported, which can be before the
    server has run init_db(), so it makes sure the schema (including the
    language columns) is there first. A failed language is retried after a
    minute instead of an hour.
    """
    try:
        database.init_db()
    except Exception as e:
        logger.error(f"Mobile digest: init_db failed: {e}")
    while True:
        failed = _refresh_mobile_digest()
        time.sleep(60 if failed else 3600)


# Start background thread
_mobile_bg = threading.Thread(target=_mobile_digest_loop, daemon=True)
_mobile_bg.start()


@router.get(
    "/digest",
    response_model=DigestResponse,
    summary="Get senior news digest",
    description=(
        "Senior-relevant articles in the chosen news language, grouped by section "
        "(Singapore, Asia, World, Business, Sport, Lifestyle), from that language's "
        "latest daily pull. Served from a background cache refreshed hourly — no AI "
        "calls at request time. meta.ready is false while a language has no news yet; "
        "meta names the publisher."
    ),
)
def get_digest(lang: str = LangQuery):
    info = sources.source_info(sources.get_source(lang))
    with _mobile_cache_lock:
        cache = _mobile_digest_cache[lang]
        return _envelope(
            cache["groups"],
            total=cache["total"],
            ready=cache["ready"],
            building=_mobile_cache_building,
            built_at=cache["built_at"],
            **info,
        )


@router.get(
    "/status",
    response_model=StatusResponse,
    summary="API status",
    description="Health check endpoint returning article counts and last scrape timestamp.",
)
def get_status():
    return _envelope({
        "articles_today": database.get_article_count(days=1),
        "articles_week":  database.get_article_count(days=7),
        "last_scraped":   database.get_last_scraped(),
    }, last_scraped_by_language={
        lang: database.get_last_scraped(language=lang) for lang in sources.LANGUAGE_CODES
    })
