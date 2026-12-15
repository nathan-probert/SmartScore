-- Box score lines on Lineups-Actual: each player's per-game counts next to
-- the actual lineup, written by the same morning Backfill step
-- (smartscore/actual_lineups.py). SmartScoreML copies these rows into its
-- training ledger instead of reading box scores from the NHL itself.
--
-- Skaters: goals, assists, points, shots (shots on goal), power_play_goals,
-- pim. Goalies: shots_against, saves, goals_against (plus goals, assists,
-- pim when the feed has them). Columns a player type does not have stay
-- NULL.
--
-- Idempotent: deploy.yml re-applies every migration on each run.

ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "goals" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "assists" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "points" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "shots" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "power_play_goals" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "pim" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "shots_against" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "saves" INTEGER;
ALTER TABLE "Lineups-Actual-__ENV__" ADD COLUMN IF NOT EXISTS "goals_against" INTEGER;
