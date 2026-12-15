"""
News languages and the publisher that supplies each one.

Every news language comes from that language's own paper — nothing is
machine-translated. The app shows the publisher next to each language, so the
display fields here are what seniors see.
"""
from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class NewsSource:
    language: str             # ISO code the app sends as ?lang=
    language_label: str       # Language name in English
    language_native: str      # Language name in its own script
    source: str               # Stable id stored on each article
    name: str                 # Publisher name shown in the app
    homepage: str
    # SPH sites only: the Google News sitemap that lists recent articles, and
    # URL path prefix → canonical section (the longest matching prefix wins).
    # Paths no prefix matches are skipped: videos, shorts, forum letters,
    # horse racing, entertainment, zodiac...
    news_sitemap: str = ""
    section_map: Dict[str, str] = field(default_factory=dict)


CNA = NewsSource(
    language="en",
    language_label="English",
    language_native="English",
    source="cna",
    name="CNA",
    homepage="https://www.channelnewsasia.com",
)

ZAOBAO = NewsSource(
    language="zh",
    language_label="Chinese",
    language_native="中文",
    source="zaobao",
    name="Lianhe Zaobao",
    homepage="https://www.zaobao.com.sg",
    news_sitemap="https://www.zaobao.com.sg/googlenews.xml",
    section_map={
        "news/singapore": "singapore",
        "news/sea": "asia",
        "news/china": "asia",
        "news/world": "world",
        "news/sports": "sport",
        "finance/singapore": "business",
        "finance/world": "business",
        "lifestyle/health": "lifestyle",
        "lifestyle/culture": "lifestyle",
        "lifestyle/feature": "lifestyle",
        "lifestyle/history-heritage": "lifestyle",
    },
)

BERITA_HARIAN = NewsSource(
    language="ms",
    language_label="Malay",
    language_native="Bahasa Melayu",
    source="beritaharian",
    name="Berita Harian",
    homepage="https://www.beritaharian.sg",
    news_sitemap="https://www.beritaharian.sg/googlenews.xml",
    section_map={
        "singapura": "singapore",
        "malaysia": "asia",
        "dunia": "world",
        "ekonomi-kerja": "business",
        "sukan": "sport",
        "gaya-hidup": "lifestyle",
        "bahasa-budaya": "lifestyle",
    },
)

TAMIL_MURASU = NewsSource(
    language="ta",
    language_label="Tamil",
    language_native="தமிழ்",
    source="tamilmurasu",
    name="Tamil Murasu",
    homepage="https://www.tamilmurasu.com.sg",
    news_sitemap="https://www.tamilmurasu.com.sg/googlenews.xml",
    section_map={
        "singapore": "singapore",
        "community": "singapore",
        "india": "asia",
        "tamilnadu": "asia",
        "world": "world",
        "business": "business",
        "sports": "sport",
        "lifestyle": "lifestyle",
    },
)

SOURCES: List[NewsSource] = [CNA, ZAOBAO, BERITA_HARIAN, TAMIL_MURASU]
BY_LANGUAGE: Dict[str, NewsSource] = {s.language: s for s in SOURCES}
LANGUAGE_CODES: List[str] = [s.language for s in SOURCES]
DEFAULT_LANGUAGE = "en"

# Section order and labels for the digest. Labels stay in English: the app
# localises them by `section` id, following the app language.
SECTION_ORDER = ["singapore", "asia", "world", "business", "sport", "lifestyle"]
SECTION_LABELS = {
    "singapore": "Singapore",
    "asia": "Asia",
    "world": "World",
    "business": "Business",
    "sport": "Sport",
    "lifestyle": "Lifestyle",
}


def get_source(language: str) -> NewsSource:
    return BY_LANGUAGE.get(language, BY_LANGUAGE[DEFAULT_LANGUAGE])


def source_info(src: NewsSource) -> dict:
    """The publisher fields the API returns alongside a language."""
    return {
        "language": src.language,
        "language_label": src.language_label,
        "language_native": src.language_native,
        "source": src.source,
        "source_name": src.name,
        "source_url": src.homepage,
    }
