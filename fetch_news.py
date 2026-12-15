#!/usr/bin/env python3
"""
App 1 — News Fetcher (batch script)

Pulls senior-relevant news for every news language, each from its own
publisher (see sources.py), and summarises it in that language:

    en  CNA               section pages
    zh  Lianhe Zaobao     Google News sitemap
    ms  Berita Harian     Google News sitemap
    ta  Tamil Murasu      Google News sitemap

Usage:
    python fetch_news.py               # every language
    python fetch_news.py --lang zh ms  # only these

Run once a day around 5-6 AM SGT (the app's digest is ready by morning).
On Railway this runs as a cron service — see railway.fetcher.toml.
"""
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Set

import database
import scraper
import sph_scraper
import summariser
from sources import CNA, LANGUAGE_CODES, SECTION_LABELS, SOURCES, NewsSource

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# CNA keeps its previous limit. The SPH papers list ~48 hours in their sitemap;
# only articles newer than the lookback are considered, and each page fetch
# waits the sites' 10 s crawl delay, so the per-section cap bounds run time
# (Zaobao: 6 sections x 10 = at most ~10 minutes).
CNA_PER_SECTION = 20
SPH_PER_SECTION = int(os.environ.get("SPH_PER_SECTION", "10"))
SPH_LOOKBACK_HOURS = int(os.environ.get("SPH_LOOKBACK_HOURS", "30"))


def _select_senior(articles: List[Dict], per_section: int) -> List[Dict]:
    """Keep the most senior-relevant articles of each section (by title)."""
    by_section: Dict[str, List[Dict]] = {}
    for art in articles:
        by_section.setdefault((art.get("section") or "other").lower(), []).append(art)

    kept: List[Dict] = []
    for section, arts in by_section.items():
        label = SECTION_LABELS.get(section, section.title())
        selected = summariser.select_senior_articles(label, arts, top_n=per_section)
        logger.info(f"  {label}: {len(selected)} of {len(arts)} kept")
        kept.extend(selected)
    return kept


def _insert(articles: List[Dict]) -> int:
    inserted = 0
    for art in articles:
        try:
            database.insert_article(
                url=art["url"],
                title=art["title"],
                section=art["section"],
                # Premium articles carry only the publisher's public teaser.
                full_text=art.get("full_text") or art.get("teaser") or "",
                published_at=art.get("published_at"),
                language=art.get("language", "en"),
                source=art.get("source", "cna"),
                is_premium=bool(art.get("is_premium")),
                image_url=art.get("image_url"),
            )
            inserted += 1
        except Exception as e:
            # Most likely a duplicate URL (UNIQUE constraint)
            logger.debug(f"Skipped (duplicate or error): {art.get('url')} — {e}")
    return inserted


def ingest_cna(existing_urls: Set[str]) -> int:
    """CNA: scrape every section page, then keep the senior-relevant articles."""
    def progress(current, total, url):
        if current % 10 == 0 or current == total:
            logger.info(f"  Progress: {current}/{total} articles processed")

    raw = scraper.scrape_all(existing_urls=existing_urls, progress_callback=progress)
    logger.info(f"[cna] Scraped {len(raw)} new articles")
    if not raw:
        return 0
    return _insert(_select_senior(raw, CNA_PER_SECTION))


def ingest_sph(src: NewsSource, existing_urls: Set[str]) -> int:
    """SPH papers: pick from sitemap titles first, then fetch only those pages."""
    since = datetime.now(timezone.utc) - timedelta(hours=SPH_LOOKBACK_HOURS)
    candidates = sph_scraper.list_recent(src, since=since, existing_urls=existing_urls)
    if not candidates:
        return 0
    picked = _select_senior(candidates, SPH_PER_SECTION)
    logger.info(f"[{src.source}] Fetching {len(picked)} articles...")
    return _insert(sph_scraper.fetch_articles(picked))


def main(languages: List[str]) -> None:
    start = time.time()
    logger.info("=" * 60)
    logger.info(f"News fetch started at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} — languages: {', '.join(languages)}")
    logger.info("=" * 60)

    database.init_db()
    deleted = database.delete_old_articles(days=7)
    logger.info(f"Pruned {deleted} articles older than 7 days")
    existing_urls = database.get_all_urls()
    logger.info(f"Existing articles in DB: {len(existing_urls)}")

    # One publisher failing (site down, layout change) must not stop the others.
    results: Dict[str, str] = {}
    for src in SOURCES:
        if src.language not in languages:
            continue
        logger.info(f"--- {src.language_label} · {src.name} ---")
        try:
            n = ingest_cna(existing_urls) if src is CNA else ingest_sph(src, existing_urls)
            results[src.language] = f"{n} inserted"
        except Exception as e:
            logger.exception(f"[{src.source}] Ingest failed: {e}")
            results[src.language] = f"FAILED ({e.__class__.__name__})"

    # Summarise every article still missing a summary, in its own language
    to_summarise = database.get_unsummarised_articles()
    if to_summarise:
        logger.info(f"Summarising {len(to_summarise)} articles with DeepSeek...")
        stats = summariser.summarise_batch(
            articles=to_summarise,
            update_fn=database.update_summary,
            delay_seconds=0.5,
        )
        logger.info(f"Summarisation: {stats['success']} succeeded, {stats['failed']} failed")
    else:
        logger.info("All articles already have summaries.")

    # Embed English articles for the chat's semantic search (PostgreSQL only)
    if database.USE_PG:
        to_embed = database.get_articles_without_embedding()
        if to_embed:
            logger.info(f"Embedding {len(to_embed)} articles with OpenAI...")
            texts = [f"{a['title']}. {a['summary']}" for a in to_embed]
            try:
                vectors = summariser.embed_texts(texts)
                for art, vec in zip(to_embed, vectors):
                    database.update_embedding(art["id"], vec)
                logger.info(f"Embedded {len(to_embed)} articles.")
            except Exception as e:
                logger.error(f"Embedding failed: {e}")

    elapsed = time.time() - start
    logger.info("=" * 60)
    logger.info(f"DONE in {elapsed:.1f}s | " + " | ".join(f"{k}: {v}" for k, v in results.items()))
    logger.info("=" * 60)

    if results and all(v.startswith("FAILED") for v in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch senior-relevant news for each language.")
    parser.add_argument("--lang", nargs="+", choices=LANGUAGE_CODES, default=LANGUAGE_CODES,
                        help="News languages to fetch (default: all)")
    main(parser.parse_args().lang)
