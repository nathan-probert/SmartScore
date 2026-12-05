from unittest.mock import patch

from email_utility import get_html_and_text
from service import attach_game_links, build_gamecenter_url_map

SCHEDULE = {
    "gameWeek": [
        {
            "date": "2026-12-01",
            "games": [
                {
                    "id": 2026020436,
                    "homeTeam": {
                        "abbrev": "DET",
                        "placeName": {"default": "Detroit"},
                        "commonName": {"default": "Red Wings"},
                    },
                    "awayTeam": {
                        "abbrev": "CGY",
                        "placeName": {"default": "Calgary"},
                        "commonName": {"default": "Flames"},
                    },
                }
            ],
        }
    ]
}


def test_build_gamecenter_url_map_covers_both_teams():
    urls = build_gamecenter_url_map(SCHEDULE, "2026-12-01")

    expected = "https://www.nhl.com/gamecenter/cgy-vs-det/2026/12/01/2026020436"
    assert urls == {"Detroit": expected, "Calgary": expected}


def test_build_gamecenter_url_map_skips_other_days():
    schedule = {"gameWeek": [{"date": "2026-12-02", "games": SCHEDULE["gameWeek"][0]["games"]}]}

    assert build_gamecenter_url_map(schedule, "2026-12-01") == {}


def test_build_gamecenter_url_map_skips_incomplete_games():
    schedule = {"gameWeek": [{"date": "2026-12-01", "games": [{"id": 2026020436}]}]}

    assert build_gamecenter_url_map(schedule, "2026-12-01") == {}


def test_attach_game_links_sets_url_by_team_name():
    picks = [{"name": "Player 1", "team_name": "Calgary"}, {"name": "Player 2", "team_name": "Detroit"}]

    with patch("service.get_nhl_client") as mock_client:
        mock_client.return_value.get_schedule.return_value = SCHEDULE
        attach_game_links(picks, "2026-12-01")

    assert all(pick["game_url"].endswith("2026020436") for pick in picks)


def test_attach_game_links_leaves_unknown_team_unchanged():
    picks = [{"name": "Player 1", "team_name": "Unknownville"}]

    with patch("service.get_nhl_client") as mock_client:
        mock_client.return_value.get_schedule.return_value = SCHEDULE
        attach_game_links(picks, "2026-12-01")

    assert "game_url" not in picks[0]


def test_attach_game_links_survives_schedule_failure():
    picks = [{"name": "Player 1", "team_name": "Calgary"}]

    with patch("service.get_nhl_client") as mock_client:
        mock_client.return_value.get_schedule.side_effect = RuntimeError("boom")
        attach_game_links(picks, "2026-12-01")

    assert picks == [{"name": "Player 1", "team_name": "Calgary"}]


def test_email_team_cell_links_to_gamecenter():
    picks = [
        {
            "name": "Player 1",
            "stat": 0.9,
            "tims": 1,
            "team_name": "Calgary",
            "game_url": "https://www.nhl.com/gamecenter/cgy-vs-det/2026/12/01/2026020436",
        }
    ]

    html_body, _ = get_html_and_text(picks)

    assert (
        '<a href="https://www.nhl.com/gamecenter/cgy-vs-det/2026/12/01/2026020436" '
        'style="color:#FFFFFF;text-decoration:underline;">Calgary</a>' in html_body
    )


def test_email_team_cell_plain_without_game_url():
    picks = [{"name": "Player 1", "stat": 0.9, "tims": 1, "team_name": "Calgary"}]

    html_body, _ = get_html_and_text(picks)

    assert '"><a href' not in html_body
    assert ">Calgary</td>" in html_body
