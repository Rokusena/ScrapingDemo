"""
Shared raw_listings writes for every scraper.

Rules (see webapp/supabase/migrations/011_listing_is_active.sql):
  * New listing   → inserted with scraped_at = now (first time we saw it). The matcher's
                    daily window is "listings first seen on the latest scrape day".
  * Known listing → only last_seen_at = now and is_active = true are refreshed, so
                    scraped_at keeps meaning "first seen".
  * After a COMPLETE crawl of a source, anything of that source not seen in the crawl
    is set is_active = false (deactivate_unseen).
  * Sources whose scraper only sees the newest listings go inactive after N days
    without being seen (deactivate_older_than).
Nothing is deleted: matches reference raw_listings with ON DELETE CASCADE.
"""

import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger("gaukdarba.listings_store")

INSERT_BATCH = 100
TOUCH_BATCH = 200          # job_ids per UPDATE ... WHERE job_id IN (...)
MIN_SEEN_RATIO = 0.5       # refuse to deactivate if the crawl saw < 50% of active listings


def load_source_ids(supabase, source: str) -> set[str]:
    """All job_ids stored for one source (paginated past the 1000-row API cap)."""
    ids: set[str] = set()
    offset = 0
    while True:
        rows = (
            supabase.table("raw_listings")
            .select("job_id")
            .eq("source", source)
            .range(offset, offset + 999)
            .execute()
            .data or []
        )
        ids.update(r["job_id"] for r in rows)
        if len(rows) < 1000:
            return ids
        offset += 1000


def save_listings(supabase, listings: list[dict], existing_ids: set[str], now_utc: str) -> int:
    """Insert new listings, refresh last_seen_at/is_active on known ones. Returns #new."""
    unique: dict[str, dict] = {}
    for l in listings:
        unique.setdefault(l["job_id"], l)

    new = [l for jid, l in unique.items() if jid not in existing_ids]
    seen = [jid for jid in unique if jid in existing_ids]

    for i in range(0, len(new), INSERT_BATCH):
        chunk = [
            {**l, "scraped_at": now_utc, "last_seen_at": now_utc, "is_active": True}
            for l in new[i: i + INSERT_BATCH]
        ]
        supabase.table("raw_listings").upsert(chunk, on_conflict="job_id").execute()

    for i in range(0, len(seen), TOUCH_BATCH):
        (supabase.table("raw_listings")
            .update({"last_seen_at": now_utc, "is_active": True})
            .in_("job_id", seen[i: i + TOUCH_BATCH])
            .execute())

    existing_ids.update(l["job_id"] for l in new)
    return len(new)


def _iso_z(dt: datetime) -> str:
    """UTC timestamp without '+' (safe inside PostgREST or_() filters)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _count(supabase, source: str, **filters) -> int:
    q = supabase.table("raw_listings").select("id", count="exact").eq("source", source)
    if "active" in filters:
        q = q.eq("is_active", filters["active"])
    if "seen_since" in filters:
        q = q.gte("last_seen_at", filters["seen_since"])
    return q.limit(1).execute().count or 0


def deactivate_unseen(supabase, source: str, crawl_started: datetime) -> int:
    """After a complete crawl: listings of `source` not seen since crawl_started → inactive."""
    since = _iso_z(crawl_started)
    active_before = _count(supabase, source, active=True)
    seen = _count(supabase, source, seen_since=since)
    if active_before and seen < MIN_SEEN_RATIO * active_before:
        log.warning("%s: crawl saw only %d of %d active listings — NOT deactivating "
                    "(probably a partial/broken crawl)", source, seen, active_before)
        return 0
    res = (
        supabase.table("raw_listings")
        .update({"is_active": False})
        .eq("source", source)
        .eq("is_active", True)
        .or_(f"last_seen_at.is.null,last_seen_at.lt.{since}")
        .execute()
    )
    n = len(res.data or [])
    log.info("%s: %d seen in today's crawl, %d marked inactive", source, seen, n)
    return n


def deactivate_older_than(supabase, sources: list[str], days: int) -> int:
    """Listings of `sources` not seen for `days` days → inactive."""
    cutoff = _iso_z(datetime.now(timezone.utc) - timedelta(days=days))
    total = 0
    for source in sources:
        res = (
            supabase.table("raw_listings")
            .update({"is_active": False})
            .eq("source", source)
            .eq("is_active", True)
            .or_(f"last_seen_at.is.null,last_seen_at.lt.{cutoff}")
            .execute()
        )
        n = len(res.data or [])
        total += n
        if n:
            log.info("%s: %d listings not seen for %d days marked inactive", source, n, days)
    return total
