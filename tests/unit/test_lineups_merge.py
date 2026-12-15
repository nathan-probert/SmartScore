"""Unit tests for merging projected lineups into the player list."""

from unittest.mock import patch

import pytest

from event_handler import handle_get_lineups
from service import mark_lineups_unknown, merge_lineup_data


def _nhl_games():
    """Trimmed NHL.com payload: Flyers with 4 forward lines, 3 pairs, 2 goalies."""
    return [
        {
            "away": "FLYERS",
            "home": "DEVILS",
            "teams": [
                {
                    "name": "Flyers",
                    "units": [
                        {"label": "F1", "players": ["Owen Tippett", "Trevor Zegras", "Porter Martone"]},
                        {"label": "F2", "players": ["Tyson Foerster", "Christian Dvorak", "Travis Konecny"]},
                        {"label": "F3", "players": ["Alex Bump", "Noah Cates", "Matvei Michkov"]},
                        {"label": "F4", "players": ["Carl Grundstrom", "Sean Couturier", "Noel Acciari"]},
                        {"label": "D1", "players": ["Travis Sanheim", "Rasmus Ristolainen"]},
                        {"label": "D2", "players": ["Cam York", "Jamie Drysdale"]},
                        {"label": "D3", "players": ["Nick Seeler", "Simon Benoit"]},
                        {"label": "G1", "players": ["Joseph Woll"]},
                        {"label": "G2", "players": ["Dan Vladar"]},
                    ],
                    "scratched": ["Garrett Wilson"],
                    "injured": [],
                }
            ],
        }
    ]


def _rotowire_games():
    """Trimmed RotoWire payload: Flyers PP units plus a goalie designation."""
    return [
        {
            "away": "Sabres",
            "home": "Blue Jackets",
            "teams": [
                {
                    "name": "Blue Jackets",
                    "is_visit": False,
                    "starting_goalie": {"name": "Jet Greaves", "rotowire_id": "6602", "status": "Confirmed"},
                    "pp_units": [
                        {
                            "label": "POWER PLAY #1",
                            "players": [
                                {"name": "Adam Fantilli", "position": "C", "rotowire_id": "1"},
                                {"name": "Charlie Coyle", "position": "RD", "rotowire_id": "2"},
                            ],
                        }
                    ],
                    "injuries": [],
                }
            ],
        }
    ]


def test_merge_assigns_forward_line():
    players = [{"name": "Owen Tippett", "team_name": "Flyers"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_unit"] == "F1"
    assert result[0]["lineup_position_group"] == "F"
    assert result[0]["lineup_status"] == "PROJECTED"
    assert result[0]["pp_unit"] is None


def test_merge_matches_source_nickname_to_schedule_place_name():
    """Production players carry the schedule ``placeName`` ("Philadelphia").

    Both lineup sources report the ``commonName`` ("Flyers"). Keying the lookup
    on the source name matched zero production players; both sides must fold
    onto the same team key.
    """
    players = [{"name": "Owen Tippett", "team_name": "Philadelphia"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_unit"] == "F1"
    assert result[0]["lineup_status"] == "PROJECTED"


def test_merge_matches_rotowire_pp_unit_for_schedule_place_name():
    players = [{"name": "Adam Fantilli", "team_name": "Columbus"}]

    result = merge_lineup_data(players, [], _rotowire_games())

    assert result[0]["pp_unit"] == "POWER PLAY #1"


def test_merge_keeps_same_named_players_on_nyr_and_nyi_apart():
    """NYR and NYI must be keyed by club abbreviation, not the "New York" placeName."""
    players = [
        {"name": "Same Name", "team_name": "New York", "team_id": 1},
        {"name": "Same Name", "team_name": "New York", "team_id": 2},
    ]
    teams = [
        {"team_id": 1, "team_abbr": "NYR"},
        {"team_id": 2, "team_abbr": "NYI"},
    ]
    nhl = [
        {
            "teams": [
                {"name": "Rangers", "units": [{"label": "F1", "players": ["Same Name"]}]},
            ]
        }
    ]
    rotowire = [
        {
            "teams": [
                {
                    "name": "Islanders",
                    "pp_units": [{"label": "POWER PLAY #2", "players": [{"name": "Same Name"}]}],
                },
            ]
        }
    ]

    result = merge_lineup_data(players, nhl, rotowire, teams=teams)

    assert result[0]["lineup_unit"] == "F1"
    assert result[0]["pp_unit"] is None
    assert result[1]["lineup_unit"] is None
    assert result[1]["pp_unit"] == "POWER PLAY #2"


def test_single_new_york_placename_resolves_to_the_right_club_via_schedule():
    """A player with only the "New York" placeName is disambiguated by team_id."""
    players = [{"name": "J.T. Miller", "team_name": "New York", "team_id": 1}]
    teams = [
        {"team_id": 1, "team_abbr": "NYR"},
        {"team_id": 2, "team_abbr": "NYI"},
    ]
    rotowire = [
        {
            "teams": [
                {"name": "Rangers", "pp_units": [{"label": "POWER PLAY #1", "players": [{"name": "J.T. Miller"}]}]},
                {"name": "Islanders", "pp_units": [{"label": "POWER PLAY #2", "players": [{"name": "Bo Horvat"}]}]},
            ]
        }
    ]

    result = merge_lineup_data(players, [], rotowire, teams=teams)

    assert result[0]["pp_unit"] == "POWER PLAY #1"


def test_merge_warns_when_source_covers_no_player_team(caplog):
    """A zero-match run must say so; this is what made the dev outage silent."""
    players = [{"name": "Owen Tippett", "team_name": "Philadelphia"}]
    stale = [
        {
            "teams": [
                {
                    "name": "Rangers",
                    "units": [{"label": "F1", "players": ["J.T. Miller", "Mika Zibanejad", "Will Cuylle"]}],
                }
            ]
        }
    ]

    with caplog.at_level("WARNING"):
        result = merge_lineup_data(players, stale, [])

    assert result[0]["lineup_status"] == "UNKNOWN"
    assert "No lineup data matched" in caplog.text
    assert "not on this slate" in caplog.text


def test_merge_stores_projected_defence_pair():
    """D-pairs are stored like forward lines: D1-D3, status PROJECTED."""
    players = [
        {"name": "Travis Sanheim", "team_name": "Flyers"},
        {"name": "Jamie Drysdale", "team_name": "Flyers"},
    ]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_unit"] == "D1"
    assert result[1]["lineup_unit"] == "D2"
    assert result[0]["lineup_position_group"] == "D"
    assert {r["lineup_status"] for r in result} == {"PROJECTED"}


def test_merge_assigns_pp_unit_without_forward_line():
    players = [{"name": "Adam Fantilli", "team_name": "Blue Jackets"}]

    result = merge_lineup_data(players, [], _rotowire_games())

    assert result[0]["pp_unit"] == "POWER PLAY #1"
    assert result[0]["lineup_unit"] is None
    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_carries_both_forward_line_and_pp_unit():
    players = [
        {"name": "Adam Fantilli", "team_name": "Blue Jackets"},
    ]
    nhl = [
        {
            "away": "SABRES",
            "home": "BLUE JACKETS",
            "teams": [
                {
                    "name": "Blue Jackets",
                    "units": [{"label": "F1", "players": ["Adam Fantilli", "Kent Johnson", "Johnny Gaudreau"]}],
                    "scratched": [],
                    "injured": [],
                }
            ],
        }
    ]

    result = merge_lineup_data(players, nhl, _rotowire_games())

    assert result[0]["lineup_unit"] == "F1"
    assert result[0]["pp_unit"] == "POWER PLAY #1"


def test_merge_matches_names_despite_hyphen_and_apostrophe():
    """Sources and the player list disagree on punctuation; it must not break a match."""
    players = [
        {"name": "J.T. Miller", "team_name": "Rangers"},
        {"name": "Ryan O'Reilly", "team_name": "Predators"},
    ]
    nhl = [
        {
            "away": "A",
            "home": "B",
            "teams": [
                {
                    "name": "Rangers",
                    "units": [{"label": "F2", "players": ["J. T. Miller", "Pavel Dorofeyev", "Will Cuylle"]}],
                    "scratched": [],
                    "injured": [],
                },
                {
                    "name": "Predators",
                    "units": [{"label": "F1", "players": ["Steven Stamkos", "Ryan O’Reilly", "Alexander Kerfoot"]}],
                    "scratched": [],
                    "injured": [],
                },
            ],
        }
    ]

    result = merge_lineup_data(players, nhl, [])

    assert result[0]["lineup_unit"] == "F2"
    assert result[1]["lineup_unit"] == "F1"


def test_merge_unknown_for_unlisted_player():
    players = [{"name": "Some Scratch", "team_name": "Flyers"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_unit"] is None
    assert result[0]["pp_unit"] is None
    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_unknown_for_unlisted_team():
    players = [{"name": "Owen Tippett", "team_name": "Bruins"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_handles_both_sources_empty():
    players = [{"name": "Owen Tippett", "team_name": "Flyers"}]

    result = merge_lineup_data(players, [], [])

    assert result[0]["lineup_status"] == "UNKNOWN"
    assert result[0]["lineup_unit"] is None


def test_merge_empty_players():
    assert merge_lineup_data([], _nhl_games(), _rotowire_games()) == []


def test_merge_tolerates_missing_team_key():
    players = [{"name": "Owen Tippett"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_tolerates_malformed_source_rows():
    players = [{"name": "Owen Tippett", "team_name": "Flyers"}]
    nhl = [{"away": "A", "home": "B", "teams": [{"name": "", "units": [{"label": "F1", "players": ["X"]}]}]}]
    rotowire = [{"teams": [{"name": "Flyers", "pp_units": [{"label": "PP1", "players": [{}]}]}]}]

    result = merge_lineup_data(players, nhl, rotowire)

    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_assigns_goalies_group():
    players = [{"name": "Joseph Woll", "team_name": "Flyers"}]

    result = merge_lineup_data(players, _nhl_games(), [])

    assert result[0]["lineup_position_group"] == "G"
    assert result[0]["lineup_unit"] is None


def test_merge_warns_when_article_lists_player_on_two_lines(caplog):
    """Live case: the NHL.com article listed Elias Pettersson on F1 and F2.

    The lookup is name-keyed so only one assignment survives; the warning is what
    stops that from looking like a clean parse.
    """
    players = [{"name": "Elias Pettersson", "team_name": "Canucks"}]
    nhl = [
        {
            "away": "OILERS",
            "home": "CANUCKS",
            "teams": [
                {
                    "name": "Canucks",
                    "units": [
                        {"label": "F1", "players": ["Elias Pettersson", "Liam Ohgren", "Linus Karlsson"]},
                        {"label": "F2", "players": ["Elias Pettersson", "Marco Rossi", "Brock Boeser"]},
                    ],
                    "scratched": [],
                    "injured": [],
                }
            ],
        }
    ]

    with caplog.at_level("WARNING"):
        result = merge_lineup_data(players, nhl, [])

    assert result[0]["lineup_unit"] == "F1"
    assert "Elias Pettersson" in caplog.text
    assert "F1" in caplog.text and "F2" in caplog.text


def _teams():
    """Pipeline ``teams`` payload for the Flyers/Devils game in ``_nhl_games``."""
    return [
        {"team_name": "Philadelphia", "team_abbr": "PHI", "team_id": 4, "opponent_id": 1, "home": False},
        {"team_name": "New Jersey", "team_abbr": "NJD", "team_id": 1, "opponent_id": 4, "home": True},
    ]


def _staged_players(mock_save):
    """The players slice a lean handler staged for the next step to re-read."""
    return mock_save.call_args[0][0]


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups")
@patch("event_handler.get_rotowire_lineups")
def test_handle_get_lineups_merges(mock_rotowire, mock_nhl, mock_save):
    mock_nhl.return_value = _nhl_games()
    mock_rotowire.return_value = []

    result = handle_get_lineups({"players": [{"name": "Owen Tippett", "team_name": "Flyers"}], "teams": _teams()}, None)

    assert result == {"statusCode": 200}
    assert _staged_players(mock_save)[0]["lineup_unit"] == "F1"


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups")
@patch("event_handler.get_rotowire_lineups")
def test_handle_get_lineups_passes_slate_and_target_date(mock_rotowire, mock_nhl, mock_save):
    mock_nhl.return_value = _nhl_games()
    mock_rotowire.return_value = []

    handle_get_lineups(
        {
            "players": [{"name": "Owen Tippett", "team_name": "Flyers"}],
            "date": "2026-10-20",
            "teams": _teams(),
        },
        None,
    )

    kwargs = mock_nhl.call_args.kwargs
    assert kwargs["target_date"] == "2026-10-20"
    assert frozenset(("PHI", "NJD")) in kwargs["slate_pairs"]


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups")
@patch("event_handler.get_rotowire_lineups")
@patch("event_handler.get_schedule_slate_pairs", return_value={frozenset(("PHI", "NJD"))})
def test_handle_get_lineups_falls_back_to_schedule_without_teams(mock_schedule, mock_rotowire, mock_nhl, mock_save):
    mock_nhl.return_value = _nhl_games()
    mock_rotowire.return_value = []

    result = handle_get_lineups({"players": [{"name": "Owen Tippett", "team_name": "Flyers"}]}, None)

    mock_schedule.assert_called_once()
    assert result == {"statusCode": 200}
    assert _staged_players(mock_save)[0]["lineup_unit"] == "F1"


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups", return_value=[])
@patch("event_handler.get_rotowire_lineups")
def test_handle_get_lineups_keeps_pp_when_forward_lines_are_skipped(mock_rotowire, mock_nhl, mock_save):
    """A stale-slate article yields no forward lines; RotoWire PP still applies."""
    mock_rotowire.return_value = _rotowire_games()

    handle_get_lineups({"players": [{"name": "Adam Fantilli", "team_name": "Columbus"}], "teams": _teams()}, None)

    staged = _staged_players(mock_save)
    assert staged[0]["lineup_unit"] is None
    assert staged[0]["pp_unit"] == "POWER PLAY #1"


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups", return_value=[])
@patch("event_handler.get_rotowire_lineups", return_value=[])
def test_handle_get_lineups_survives_both_sources_failing(mock_rotowire, mock_nhl, mock_save):
    """A lineup outage must not fail the pipeline; status UNKNOWN carries the signal."""
    result = handle_get_lineups({"players": [{"name": "Owen Tippett", "team_name": "Flyers"}], "teams": _teams()}, None)

    assert result == {"statusCode": 200}
    assert _staged_players(mock_save)[0]["lineup_status"] == "UNKNOWN"


@patch("event_handler.save_working_set")
@patch("event_handler.get_nhl_com_lineups")
@patch("event_handler.get_rotowire_lineups")
def test_handle_get_lineups_skips_fetch_when_no_players(mock_rotowire, mock_nhl, mock_save):
    """An empty roster stages nothing (a wipe would erase the working set)."""
    result = handle_get_lineups({"players": []}, None)

    assert result == {"statusCode": 200}
    mock_nhl.assert_not_called()
    mock_rotowire.assert_not_called()
    mock_save.assert_not_called()


@pytest.mark.parametrize(
    "nhl,rotowire",
    [
        (Exception("nhl down"), Exception("rotowire down")),
        (Exception("nhl down"), []),
        ([], Exception("rotowire down")),
        ([], []),
    ],
)
def test_handle_get_lineups_survives_source_failures(nhl, rotowire):
    """A lineup outage must never fail the pipeline step.

    lambda_handler_error_responder re-raises, so an escaping exception would fail
    the state machine and block the day's picks.
    """
    with (
        patch("event_handler.get_nhl_com_lineups", side_effect=nhl),
        patch("event_handler.get_rotowire_lineups", side_effect=rotowire),
        patch("event_handler.save_working_set") as mock_save,
    ):
        result = handle_get_lineups(
            {"players": [{"name": "Owen Tippett", "team_name": "Flyers"}], "teams": _teams()}, None
        )

    assert result == {"statusCode": 200}
    assert _staged_players(mock_save)[0]["lineup_status"] == "UNKNOWN"


@patch("event_handler.merge_lineup_data", side_effect=Exception("bad payload"))
@patch("event_handler.save_working_set")
@patch("event_handler.get_rotowire_lineups", return_value=[])
@patch("event_handler.get_nhl_com_lineups", return_value=[])
def test_handle_get_lineups_survives_merge_failure(mock_nhl, mock_rotowire, mock_save, mock_merge):
    """A malformed source payload degrades to UNKNOWN rows, not a failed step."""
    handle_get_lineups({"players": [{"name": "Owen Tippett", "team_name": "Flyers"}], "teams": _teams()}, None)

    assert _staged_players(mock_save)[0] == {
        "name": "Owen Tippett",
        "team_name": "Flyers",
        "lineup_unit": None,
        "lineup_position_group": None,
        "pp_unit": None,
        "lineup_status": "UNKNOWN",
    }


@pytest.mark.parametrize(
    "nhl,rotowire",
    [
        ([{"teams": "not-a-list"}], []),
        ([], [{"teams": "not-a-list"}]),
        ([{"teams": [{"name": "", "units": "bad"}]}], []),
        ([None], [None]),
        ("garbage", 42),
        ([{"teams": [{"name": "Flyers", "units": [None, {"players": [None]}]}]}], []),
    ],
)
def test_merge_survives_malformed_source_payloads(nhl, rotowire):
    """Source payloads are external data; a shape change must not raise."""
    result = merge_lineup_data([{"name": "Owen Tippett", "team_name": "Flyers"}], nhl, rotowire)

    assert result[0]["lineup_status"] == "UNKNOWN"


def test_merge_ignores_non_string_team_and_unit_names():
    players = [{"name": "Owen Tippett", "team_name": "Flyers"}]
    nhl = [
        {
            "teams": [
                {
                    "name": "Flyers",
                    "units": [{"label": "F1", "players": ["Owen Tippett", "Trevor Zegras", "Porter Martone"]}],
                }
            ]
        }
    ]

    result = merge_lineup_data(players, nhl, [])

    assert result[0]["lineup_unit"] == "F1"


def test_mark_lineups_unknown_preserves_other_fields():
    players = [{"name": "Owen Tippett", "injury_status": "HEALTHY", "tims": 1}]

    result = mark_lineups_unknown(players)

    assert result[0]["injury_status"] == "HEALTHY"
    assert result[0]["tims"] == 1
    assert result[0]["lineup_status"] == "UNKNOWN"


def test_mark_lineups_unknown_empty():
    assert mark_lineups_unknown([]) == []


def test_partial_payload_keeps_prior_projection_for_unmatched_player():
    """NIT: an empty/partial source must not reset a player already projected."""
    players = [
        {
            "name": "Owen Tippett",
            "team_name": "Flyers",
            "lineup_unit": "F1",
            "lineup_position_group": "F",
            "pp_unit": "POWER PLAY #2",
            "lineup_status": "PROJECTED",
        }
    ]

    result = merge_lineup_data(players, [], [])

    assert result[0]["lineup_unit"] == "F1"
    assert result[0]["lineup_position_group"] == "F"
    assert result[0]["pp_unit"] == "POWER PLAY #2"
    assert result[0]["lineup_status"] == "PROJECTED"


def test_no_zero_match_warning_when_pp_units_matched(caplog):
    """S3: a stale forward-line slate with valid PP units is not a total zero-match."""
    players = [{"name": "Adam Fantilli", "team_name": "Blue Jackets"}]

    with caplog.at_level("WARNING"):
        result = merge_lineup_data(players, [], _rotowire_games())

    assert result[0]["pp_unit"] == "POWER PLAY #1"
    assert "No lineup data matched" not in caplog.text


def test_coverage_counts_nyr_and_nyi_as_two_clubs(caplog):
    """NIT: the two New York clubs must not collapse in the coverage log."""
    players = [
        {"name": "J.T. Miller", "team_name": "New York", "team_id": 1},
        {"name": "Bo Horvat", "team_name": "New York", "team_id": 2},
    ]
    teams = [{"team_id": 1, "team_abbr": "NYR"}, {"team_id": 2, "team_abbr": "NYI"}]

    with caplog.at_level("INFO"):
        merge_lineup_data(players, [], [], teams=teams)

    assert "2 player clubs" in caplog.text
