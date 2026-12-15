-- Lineups-Actual: what actually happened in each completed game, the answer
-- key for the projected lineups the pipeline stores on Player-Snapshots
-- (lineup_unit / pp_unit) and the projected starters (opp_goalie_*).
--
-- One row per player who dressed, written by the morning Backfill step
-- (smartscore/actual_lineups.py):
--   * skaters: lineup_unit F1-F4 / D1-D3 and pp_unit PP1/PP2, rebuilt from the
--     NHL shift chart; lineup_status ACTUAL (NULL until the shift chart is
--     published - the step re-checks the last 3 days);
--   * goalies: started = the box score's starter flag.
--
-- Small: ~40 rows per game, ~55k rows per season.
--
-- RLS on with no policies, like Player-Snapshots: only the service-role
-- client reads or writes it.
--
-- All statements are idempotent because .github/workflows/deploy.yml pipes
-- every file in this directory through psql on every deploy with no migration
-- history.

CREATE TABLE IF NOT EXISTS "Lineups-Actual-__ENV__" (
    "date" TEXT NOT NULL,
    "game_id" BIGINT NOT NULL,
    "player_id" BIGINT NOT NULL,
    "name" TEXT,
    "team_abbrev" TEXT,
    "opponent_abbrev" TEXT,
    "position" TEXT,
    "lineup_unit" TEXT,
    "lineup_position_group" TEXT,
    "pp_unit" TEXT,
    "lineup_status" TEXT,
    "started" BOOLEAN,
    "toi_min" DOUBLE PRECISION,
    CONSTRAINT "Lineups-Actual-__ENV___pkey" PRIMARY KEY ("game_id", "player_id")
);

CREATE INDEX IF NOT EXISTS "Lineups-Actual-__ENV___date_idx"
    ON "Lineups-Actual-__ENV__" ("date");

ALTER TABLE "Lineups-Actual-__ENV__" ENABLE ROW LEVEL SECURITY;
