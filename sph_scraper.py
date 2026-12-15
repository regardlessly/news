"""
Scraper for the SPH Media papers: Lianhe Zaobao (zh), Berita Harian (ms) and
Tamil Murasu (ta).

All three sites publish a Google News sitemap (googlenews.xml) listing the
last ~48 hours of articles with title, date and image, and every article page
carries a schema.org NewsArticle JSON-LD block that says whether it is free
(isAccessibleForFree). So one scraper serves all three:

  1. list_recent()    reads the sitemap: no article page is fetched yet, so the
                      senior filter can pick from titles first.
  2. parse_article()  fetches only the picked pages.

Premium (subscriber-only) articles: we keep only what the publisher shows
everyone — headline, the JSON-LD description (its standfirst) and image. The
body is never stored, and the app's Read more opens the publisher's site.

robots.txt on these sites asks for Crawl-delay: 10, which CRAWL_DELAY follows.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from lxml import etree

import scraper as cna_scraper  # reuse its retrying session factory
from sources import NewsSource

logger = logging.getLogger(__name__)

CRAWL_DELAY = float(os.environ.get("CRAWL_DELAY_SECONDS", "10"))
REQUEST_TIMEOUT = 20
MIN_PARAGRAPH_CHARS = 20  # CJK sentences are short in characters

_NS = {
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
    "image": "http://www.google.com/schemas/sitemap-image/1.1",
}

# Article body containers, most specific first.
_BODY_SELECTORS = (
    '[data-testid="article-body"]',   # Berita Harian, Tamil Murasu
    ".articleBody",                    # Lianhe Zaobao
    '[itemprop="articleBody"]',
    "article",
)

# Newsletter / tip-off boilerplate that sits inside some article bodies.
_BOILERPLATE_MARKERS = (
    "Langgani ringkasan percuma",
    "Anda ada maklumat mengenai",
    "Dengan mendaftar, saya menerima",
    "Judul berita terbitan SPH Media",
    "bhnews@sph.com.sg",
    "tmnews@sph.com.sg",
    "zbnews@sph.com.sg",
)

_session: Optional[requests.Session] = None


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        _session = cna_scraper.make_session()
        # The CNA session sends a CNA Referer; these are other sites.
        _session.headers.pop("Referer", None)
    return _session


def _get(url: str) -> Optional[requests.Response]:
    try:
        resp = _get_session().get(url, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp
    except requests.RequestException as e:
        logger.warning(f"Failed to fetch {url}: {e}")
        return None


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def section_for_url(src: NewsSource, url: str) -> Optional[str]:
    """Canonical section for an article URL, or None when its path is skipped."""
    path = urlparse(url).path.strip("/")
    best = None
    for prefix, section in src.section_map.items():
        if path == prefix or path.startswith(prefix + "/"):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, section)
    return best[1] if best else None


def list_recent(
    src: NewsSource,
    since: datetime,
    existing_urls: Set[str],
) -> List[Dict[str, Any]]:
    """
    Articles from the publisher's news sitemap published after `since`, in an
    allowed section and not already stored. Newest first.
    """
    resp = _get(src.news_sitemap)
    if resp is None:
        return []

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    try:
        root = etree.fromstring(resp.content, parser=parser)
    except etree.XMLSyntaxError as e:
        logger.warning(f"[{src.source}] Bad sitemap XML: {e}")
        return []

    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    total = 0
    for node in root.findall("sm:url", _NS):
        total += 1
        url = (node.findtext("sm:loc", default="", namespaces=_NS) or "").strip()
        url = url.split("?")[0].split("#")[0]
        if not url or url in seen or url in existing_urls:
            continue
        section = section_for_url(src, url)
        if not section:
            continue
        title = (node.findtext("news:news/news:title", default="", namespaces=_NS) or "").strip()
        published = node.findtext("news:news/news:publication_date", default="", namespaces=_NS)
        published_dt = _parse_date(published)
        if not title or published_dt is None or published_dt < since:
            continue
        image = node.findtext("image:image/image:loc", default=None, namespaces=_NS)
        seen.add(url)
        out.append({
            "url": url,
            "title": " ".join(title.split()),
            "published_at": published_dt.isoformat(),
            "image_url": image.strip() if image else None,
            "section": section,
            "language": src.language,
            "source": src.source,
        })

    out.sort(key=lambda a: a["published_at"], reverse=True)
    logger.info(f"[{src.source}] Sitemap: {total} entries, {len(out)} new in allowed sections since {since.isoformat()}")
    return out


def _news_article_ld(soup: BeautifulSoup) -> Optional[Dict[str, Any]]:
    for sc in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(sc.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            if isinstance(item, dict) and item.get("@type") in ("NewsArticle", "Article", "ReportageNewsArticle"):
                return item
    return None


def _is_free(ld: Optional[Dict[str, Any]]) -> bool:
    """isAccessibleForFree comes as a bool or as the string "True"/"False".
    Missing means free (the sites only add it with a value)."""
    if not ld or "isAccessibleForFree" not in ld:
        return True
    value = ld["isAccessibleForFree"]
    if isinstance(value, str):
        return value.strip().lower() != "false"
    return bool(value)


def _ld_image(ld: Optional[Dict[str, Any]]) -> Optional[str]:
    if not ld:
        return None
    image = ld.get("image")
    if isinstance(image, list) and image:
        image = image[0]
    if isinstance(image, dict):
        return image.get("url")
    return image if isinstance(image, str) else None


def _body_text(soup: BeautifulSoup) -> str:
    for selector in _BODY_SELECTORS:
        el = soup.select_one(selector)
        if not el:
            continue
        paragraphs = []
        for p in el.find_all("p"):
            # No separator: inline links already carry their own spacing in
            # Malay/Tamil, and Chinese must not gain spaces around them.
            text = " ".join(p.get_text().split())
            if len(text) < MIN_PARAGRAPH_CHARS:
                continue
            if any(m in text for m in _BOILERPLATE_MARKERS):
                continue
            paragraphs.append(text)
        if paragraphs:
            return "\n\n".join(paragraphs)
    return ""


def _meta(soup: BeautifulSoup, prop: str) -> Optional[str]:
    tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
    value = tag.get("content", "").strip() if tag else ""
    return value or None


def parse_article(candidate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Fetch one article picked from list_recent() and complete it with
    full_text (free articles only), teaser, is_premium and image_url.
    """
    resp = _get(candidate["url"])
    if resp is None:
        return None
    soup = BeautifulSoup(resp.text, "lxml")
    ld = _news_article_ld(soup)

    teaser = ((ld or {}).get("description") or _meta(soup, "og:description") or "").strip()
    # BH prefixes its descriptions with "Berita - ".
    for prefix in ("Berita - ",):
        if teaser.startswith(prefix):
            teaser = teaser[len(prefix):].strip()

    is_premium = not _is_free(ld)
    full_text = "" if is_premium else _body_text(soup)
    if not full_text and not teaser:
        logger.debug(f"No usable content at {candidate['url']}")
        return None

    return {
        **candidate,
        "title": candidate.get("title") or (ld or {}).get("headline") or _meta(soup, "og:title") or "",
        "teaser": teaser,
        "full_text": full_text,
        "is_premium": is_premium,
        "image_url": candidate.get("image_url") or _ld_image(ld) or _meta(soup, "og:image"),
        "published_at": candidate.get("published_at") or (ld or {}).get("datePublished"),
    }


def fetch_articles(candidates: List[Dict[str, Any]], progress_callback=None) -> List[Dict[str, Any]]:
    """Fetch and parse the picked candidates, honouring the crawl delay."""
    results: List[Dict[str, Any]] = []
    for i, cand in enumerate(candidates, 1):
        if i > 1:
            time.sleep(CRAWL_DELAY)
        if progress_callback:
            progress_callback(current=i, total=len(candidates), url=cand["url"])
        art = parse_article(cand)
        if art:
            results.append(art)
            flag = " [premium]" if art["is_premium"] else ""
            logger.info(f"[{cand['source']}] [{i}/{len(candidates)}] OK{flag}: {art['title'][:60]}")
        else:
            logger.info(f"[{cand['source']}] [{i}/{len(candidates)}] Skipped: {cand['url']}")
    return results
