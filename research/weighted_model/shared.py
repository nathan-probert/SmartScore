import csv
import os

import pandas as pd
from dotenv import load_dotenv
from supabase import create_client

# Self-contained on purpose: this folder does not import the smartscore app.
# Reads the Player-Snapshots archive straight from Supabase with the service
# role key (the table has no public RLS policy).
ENV = os.environ.get("ENV", "prod")
SNAPSHOT_TABLE = f"Player-Snapshots-{ENV}"
PAGE_SIZE = 1000

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data")
DATA_PATH = os.path.join(PATH, "data.csv")

# FEATURES = ["gpg", "hgpg", "five_gpg", "tgpg", "otga"]
FEATURES = ["gpg", "hgpg", "five_gpg", "tgpg", "otga", "hppg", "otshga", "home"]


def get_all_player_snapshots():
    """Every archived snapshot, paged and ordered by the primary key."""
    load_dotenv()
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    rows, start = [], 0
    while True:
        page = (
            client.table(SNAPSHOT_TABLE)
            .select("*")
            .order("date")
            .order("player_id")
            .range(start, start + PAGE_SIZE - 1)
            .execute()
            .data
        )
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows
        start += PAGE_SIZE


def create_csv():
    # Archive rows key on player_id, not the positional id the Picks tables
    # assign. The columns below are unchanged, so FEATURES and the `scored`
    # label still land where they always did.
    data = get_all_player_snapshots()
    if not data:
        raise SystemExit("No player snapshots found; refusing to overwrite the training CSV with an empty one")

    # Union of every row's columns, in first-seen order. The archive pages by
    # date, and later dates carry columns earlier ones predate (the lineup and
    # opp_goalie_* fields), so a single row is no longer a safe source for the
    # header. Missing values are written as empty cells, which get_data turns
    # into NaN and drops, exactly as a missing field used to.
    all_fields = list(dict.fromkeys(field for entry in data for field in entry))

    os.makedirs(PATH, exist_ok=True)
    with open(DATA_PATH, "w+", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=all_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data)


def get_data():
    # Comment this to skip ask about downloading data each time
    print("Do you want to download the data from the database? (y/n)")
    choice = input().split()[0].lower()
    if choice == "y":
        create_csv()

    data = pd.read_csv(DATA_PATH, encoding="utf-8", low_memory=False)

    # Clean the data
    for col in [col for col in data.columns if col not in ["date", "name"]]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=FEATURES + ["scored"])
    labels = data["scored"].astype(int)

    # Display info about the data
    print()
    print(labels.value_counts())
    print(f"Ratio of goal scorers: {labels.mean():.2f}\n")

    return data, labels
