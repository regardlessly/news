# Senior News — 3 Apps

Three standalone apps that scrape, display, and let you chat with Singapore news: CNA, Lianhe Zaobao, Berita Harian and Tamil Murasu.

## Apps

| App | Script | Port | Purpose |
|-----|--------|------|---------|
| 1. Fetcher | `python fetch_news.py` | — | Batch-scrape CNA + summarise with DeepSeek |
| 2. Viewer  | `python viewer_server.py` | 8001 | Browse today's news by section |
| 3. Chat    | `python chat_server.py`  | 8002 | Chat with the news as a knowledge base |

All three apps share a single `news.db` SQLite database.

## Setup

### 1. Prerequisites
- Python 3.10+
- A [DeepSeek API key](https://platform.deepseek.com/)

### 2. Install dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure
```bash
cp .env.example .env
# Edit .env and set your DEEPSEEK_API_KEY
```

### 4. Run

**Step 1 — Fetch news** (run once, then schedule daily):
```bash
python fetch_news.py               # every news language
python fetch_news.py --lang zh ms  # only these
```

**Step 2 — View news:**
```bash
python viewer_server.py
# Open http://localhost:8001
```

**Step 3 — Chat:**
```bash
python chat_server.py
# Open http://localhost:8002
```

## News languages

Each news language comes from its own publisher — nothing is machine-translated
(see `sources.py`):

| `lang` | Publisher | How it is pulled |
|---|---|---|
| `en` | CNA | Section pages (Top Stories, Singapore, Asia, World, Business, Sport) |
| `zh` | Lianhe Zaobao | Google News sitemap (`googlenews.xml`) + article JSON-LD |
| `ms` | Berita Harian | same |
| `ta` | Tamil Murasu | same |

- The senior filter picks from titles first, so only the chosen pages are fetched.
- Summaries are written in the article's own language (2-3 sentences).
- Premium (subscriber-only) articles keep only what the publisher shows everyone:
  headline, its public teaser and image. `is_premium: true` tells the app to show
  headline + summary, with Read more opening the publisher's site.
- Page fetches wait 10 s, as the sites' robots.txt asks (`CRAWL_DELAY_SECONDS`).
- Tuning: `SPH_PER_SECTION` (default 10), `SPH_LOOKBACK_HOURS` (default 30).

Mobile API: every `/api/mobile/*` endpoint takes `?lang=en|zh|ms|ta` (default `en`);
`GET /api/mobile/languages` lists the languages with their publishers. The
digest serves each language's latest daily pull; `meta.ready` is `false` while a
language has no news yet. The web viewer and chat stay English (CNA).

## Scheduling

On Railway the fetcher is its own cron service — see `railway.fetcher.toml`
(05:00 SGT daily).

Locally, add to crontab (`crontab -e`) — 5 AM SGT = 21:00 UTC:
```
0 21 * * * cd /path/to/project && /path/to/.venv/bin/python fetch_news.py >> fetch.log 2>&1
```

## Data Retention
Articles older than 7 days are automatically deleted each time `fetch_news.py` runs.

## Architecture

```
news.db (SQLite)
    ↑
    │ read/write
    ├── fetch_news.py   (App 1 — runs standalone, no server)
    │       ├── scraper.py
    │       └── summariser.py → DeepSeek API
    │
    ├── viewer_server.py  (App 2 — FastAPI, port 8001)
    │       └── news_viewer/  (HTML + CSS + JS)
    │
    └── chat_server.py    (App 3 — FastAPI, port 8002)
            ├── chat.py → DeepSeek API
            └── chat_app/   (HTML + CSS + JS)
```
