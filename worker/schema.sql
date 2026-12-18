-- One row per phone. `record` is the JSON the checker needs: {s: push subscription, p: alert prefs, roam}.
CREATE TABLE IF NOT EXISTS devices (
  id         TEXT PRIMARY KEY,      -- first 12 hex digits of sha256(endpoint), same as the checker's id
  endpoint   TEXT NOT NULL,
  record     TEXT NOT NULL,
  created_at INTEGER NOT NULL,      -- unix seconds
  updated_at INTEGER NOT NULL,
  dead_at    INTEGER                -- set when the push service rejected the subscription (404/410)
);
CREATE INDEX IF NOT EXISTS devices_dead_at ON devices (dead_at);
