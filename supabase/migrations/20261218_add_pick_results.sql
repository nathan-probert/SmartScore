-- Pick-Results: the permanent live record of each day's locked #1 pick per
-- Tims group, for the model and for the simple baselines, so live accuracy
-- can be tracked against the backtest and against hgpg.
--
-- One row per (date, tims, method):
--   * method 'model' - the ML pick, the same player Historic-Picks records;
--   * method 'hgpg' / 'gpg' - the group's top player by that stat, chosen
--     from the same slate at the same moment with the same injury rule.
-- Written by SmartScoreML's final ML run (at the lineup lock), once per
-- date. `scored` stays null until the morning grading step fills it from
-- Player-Snapshots (0 = no goal, 1 = goal). Historic-Picks only keeps ~8
-- days; this table keeps every day (~9 rows a day).
--
-- `source` is 'lock' for rows written at the lock, 'backfill' for rows
-- rebuilt afterwards from Historic-Picks + Player-Snapshots.
--
-- RLS on with no policies, like Player-Snapshots: only the service-role
-- client reads or writes it.
--
-- All statements are idempotent because .github/workflows/deploy.yml pipes
-- every file in this directory through psql on every deploy with no migration
-- history.

CREATE TABLE IF NOT EXISTS "Pick-Results-__ENV__" (
    "date" TEXT NOT NULL,
    "tims" INTEGER NOT NULL,
    "method" TEXT NOT NULL,
    "player_id" BIGINT NOT NULL,
    "name" TEXT,
    "team_name" TEXT,
    "score" DOUBLE PRECISION,
    "scored" INTEGER,
    "artifact" TEXT,
    "source" TEXT NOT NULL DEFAULT 'lock',
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT "Pick-Results-__ENV___pkey" PRIMARY KEY ("date", "tims", "method")
);

CREATE INDEX IF NOT EXISTS "Pick-Results-__ENV___ungraded_idx"
    ON "Pick-Results-__ENV__" ("date")
    WHERE "scored" IS NULL;

ALTER TABLE "Pick-Results-__ENV__" ENABLE ROW LEVEL SECURITY;
