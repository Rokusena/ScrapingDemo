-- Migration 011: active / inactive listings
--
-- Instead of deleting stale listings (which cascaded into users' matches and
-- wiped tracked statuses), listings are flagged inactive:
--   * cvbankas, unicorns — the daily scraper crawls every page; anything not
--     seen in that day's complete crawl is set is_active = false.
--   * cvonline, cvmarket, uzt — the scraper only sees the newest listings, so
--     they go inactive after 30 days without being seen.
-- The matcher only considers active listings, and the dashboard hides matches
-- whose listing is inactive (History still shows them).

ALTER TABLE raw_listings
  ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true;

CREATE INDEX IF NOT EXISTS raw_listings_active_idx
  ON raw_listings (is_active, source, last_seen_at);

-- One-off initial cleanup: not seen for a week → inactive.
UPDATE raw_listings
  SET is_active = false
  WHERE coalesce(last_seen_at, scraped_at) < now() - interval '7 days';
