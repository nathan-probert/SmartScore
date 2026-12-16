-- The goalie of record's decision on Lineups-Actual: W, L or O (an overtime
-- or shootout loss), NULL for a goalie without one and for skaters. Written
-- by the morning Backfill step from the box score (smartscore/actual_lineups.py).
-- SmartScoreML rebuilds the actual starting goalie's season-to-date line
-- (GAA, save %, W-L-OTL record, shutouts, games played) from these rows.
--
-- Idempotent: deploy.yml re-applies every migration on each run.

ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "decision" TEXT;
