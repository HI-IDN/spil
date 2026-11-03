"""Sync a BoardGameGeek user's plays and collection into git-friendly CSVs
plus a local SQLite database.

Usage:
    spil-sync USERNAME [--data-dir data] [--skip-db] [--skip-links]

Authentication (required by BGG since 2025-07):
    Register a non-commercial application at
    https://boardgamegeek.com/applications, create a token, then set the
    BGG_TOKEN environment variable or put the token (one line) in a file named
    .bgg_token in the directory you run from. Never commit it.

Data layout (all stably sorted so git diffs stay minimal):
    <data-dir>/collection.csv    one row per collection item
    <data-dir>/plays.csv         one row per logged play
    <data-dir>/play_players.csv  one row per player per play
    <data-dir>/item_links.csv    BGG expansion/reimplementation links
    <data-dir>/bgg.sqlite        rebuilt from the CSVs on every sync

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

API = "https://boardgamegeek.com/xmlapi2"
USER_AGENT = "spil (https://github.com/HI-IDN/spil; non-commercial)"

REQUEST_PAUSE_S = 2.0   # be polite between paginated requests
MAX_RETRIES = 10
THING_BATCH_SIZE = 20
ITEM_LINK_FIELDS = [
    "source_game_id",
    "source_name",
    "source_type",
    "link_type",
    "linked_game_id",
    "linked_name",
    "inbound",
]


def load_token() -> str:
    """Return the BGG application token from BGG_TOKEN or ./.bgg_token."""
    token = os.environ.get("BGG_TOKEN", "").strip()
    if not token:
        token_file = Path(".bgg_token")
        if token_file.exists():
            token = token_file.read_text(encoding="utf-8").strip()
    if not token:
        sys.exit(
            "No BGG token found. Set the BGG_TOKEN environment variable or put\n"
            "the token in a .bgg_token file in the current directory.\n"
            "Get one at https://boardgamegeek.com/applications"
        )
    return token


class TransientStatus(Exception):
    def __init__(self, code: int):
        self.code = code


def fetch_xml(path: str, params: dict, token: str) -> ET.Element:
    """GET an XML API2 endpoint, handling 202 (queued) and 429/5xx retries."""
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/xml",
        "Authorization": f"Bearer {token}",
    }
    request = urllib.request.Request(url, headers=headers)
    delay = 2.0
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                if response.status == 202:
                    raise TransientStatus(202)
                return ET.fromstring(response.read())
        except TransientStatus:
            status = 202
        except urllib.error.HTTPError as err:
            if err.code == 401:
                sys.exit(
                    "HTTP 401 Unauthorized. Your token was rejected.\n"
                    "Check that the application is approved and the token is "
                    "sent as 'Authorization: Bearer <token>' to boardgamegeek.com "
                    "(no leading www)."
                )
            if err.code in (202, 429, 500, 502, 503, 504):
                status = err.code
            else:
                raise
        if attempt == MAX_RETRIES:
            sys.exit(f"Giving up on {path} after {MAX_RETRIES} attempts (last status {status}).")
        wait = delay if status != 429 else max(delay, 10.0)
        print(f"  {path}: HTTP {status}, retrying in {wait:.0f}s ({attempt}/{MAX_RETRIES})")
        time.sleep(wait)
        delay = min(delay * 1.6, 60.0)
    raise AssertionError("unreachable")


def text(el: ET.Element | None, default: str = "") -> str:
    return (el.text or default).strip() if el is not None else default


def fetch_collection(username: str, token: str) -> list[dict]:
    """Full collection including expansions, with personal + community stats."""
    rows: list[dict] = []
    # BGG quirk: subtype=boardgame *includes* expansions but labels them wrong,
    # so pull base games (excluding expansions) and expansions separately.
    variants = [
        {"subtype": "boardgame", "excludesubtype": "boardgameexpansion"},
        {"subtype": "boardgameexpansion"},
    ]
    for extra in variants:
        params = {"username": username, "stats": 1, **extra}
        root = fetch_xml("collection", params, token)
        for item in root.findall("item"):
            status = item.find("status")
            stats = item.find("stats")
            rating = stats.find("rating") if stats is not None else None
            average = rating.find("average") if rating is not None else None
            rank_value = ""
            if stats is not None:
                for rank in stats.iter("rank"):
                    if rank.get("name") == "boardgame":
                        rank_value = rank.get("value", "")
            rows.append({
                "game_id": int(item.get("objectid", 0)),
                "name": text(item.find("name")),
                "year_published": text(item.find("yearpublished")),
                "subtype": extra["subtype"],
                "own": status.get("own", "0") if status is not None else "0",
                "prev_owned": status.get("prevowned", "0") if status is not None else "0",
                "for_trade": status.get("fortrade", "0") if status is not None else "0",
                "want": status.get("want", "0") if status is not None else "0",
                "want_to_play": status.get("wanttoplay", "0") if status is not None else "0",
                "want_to_buy": status.get("wanttobuy", "0") if status is not None else "0",
                "wishlist": status.get("wishlist", "0") if status is not None else "0",
                "preordered": status.get("preordered", "0") if status is not None else "0",
                "last_modified": status.get("lastmodified", "") if status is not None else "",
                "num_plays": text(item.find("numplays"), "0"),
                "my_rating": rating.get("value", "") if rating is not None else "",
                "avg_rating": average.get("value", "") if average is not None else "",
                "bgg_rank": rank_value if rank_value != "Not Ranked" else "",
            })
        time.sleep(REQUEST_PAUSE_S)
    rows.sort(key=lambda r: (r["game_id"], r["subtype"]))
    return rows


def fetch_plays(username: str, token: str) -> tuple[list[dict], list[dict]]:
    plays: list[dict] = []
    players: list[dict] = []
    page = 1
    total = None
    while True:
        root = fetch_xml("plays", {"username": username, "page": page}, token)
        if total is None:
            total = int(root.get("total", "0"))
            print(f"  {total} plays reported for {username}")
        page_plays = root.findall("play")
        if not page_plays:
            break
        for play in page_plays:
            play_id = int(play.get("id", 0))
            item = play.find("item")
            plays.append({
                "play_id": play_id,
                "date": play.get("date", ""),
                "game_id": int(item.get("objectid", 0)) if item is not None else "",
                "game_name": item.get("name", "") if item is not None else "",
                "quantity": play.get("quantity", "1"),
                "length_min": play.get("length", "0"),
                "location": play.get("location", ""),
                "incomplete": play.get("incomplete", "0"),
                "comments": text(play.find("comments")),
            })
            players_el = play.find("players")
            if players_el is not None:
                for position, player in enumerate(players_el.findall("player"), 1):
                    players.append({
                        "play_id": play_id,
                        "position": position,
                        "username": player.get("username", ""),
                        "name": player.get("name", ""),
                        "color": player.get("color", ""),
                        "start_position": player.get("startposition", ""),
                        "score": player.get("score", ""),
                        "win": player.get("win", "0"),
                        "new_player": player.get("new", "0"),
                        "rating": player.get("rating", "0"),
                    })
        fetched = min(page * 100, total)
        print(f"  page {page}: {fetched}/{total} plays")
        if page * 100 >= total:
            break
        page += 1
        time.sleep(REQUEST_PAUSE_S)
    plays.sort(key=lambda r: (r["date"], r["play_id"]))
    players.sort(key=lambda r: (r["play_id"], r["position"]))
    return plays, players


def primary_name(item: ET.Element) -> str:
    for name in item.findall("name"):
        if name.get("type") == "primary":
            return name.get("value", "")
    first_name = item.find("name")
    return first_name.get("value", "") if first_name is not None else ""


def fetch_item_links(game_ids: set[int], token: str) -> list[dict]:
    """Fetch BGG expansion/reimplementation links for the given games."""
    rows: list[dict] = []
    ids = sorted(game_id for game_id in game_ids if game_id)
    for start in range(0, len(ids), THING_BATCH_SIZE):
        batch = ids[start:start + THING_BATCH_SIZE]
        root = fetch_xml(
            "thing",
            {
                "id": ",".join(str(game_id) for game_id in batch),
                "type": "boardgame,boardgameexpansion",
            },
            token,
        )
        for item in root.findall("item"):
            source_game_id = int(item.get("id", 0))
            source_name = primary_name(item)
            source_type = item.get("type", "")
            for link in item.findall("link"):
                link_type = link.get("type", "")
                if link_type not in {"boardgameexpansion", "boardgameimplementation"}:
                    continue
                rows.append({
                    "source_game_id": source_game_id,
                    "source_name": source_name,
                    "source_type": source_type,
                    "link_type": link_type,
                    "linked_game_id": int(link.get("id", 0)),
                    "linked_name": link.get("value", ""),
                    "inbound": link.get("inbound", ""),
                })
        fetched = min(start + THING_BATCH_SIZE, len(ids))
        print(f"  thing links: {fetched}/{len(ids)} games")
        time.sleep(REQUEST_PAUSE_S)
    rows.sort(key=lambda r: (
        r["source_game_id"],
        r["link_type"],
        r["linked_game_id"],
        r["linked_name"],
    ))
    return rows


def write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    if not rows and fieldnames is None:
        print(f"  {path.name}: no rows, skipping")
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=fieldnames or list(rows[0].keys()),
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"  wrote {path.name} ({len(rows)} rows)")


def build_sqlite(data_dir: Path) -> Path:
    """Rebuild <data_dir>/bgg.sqlite from the CSVs (the CSVs are the source of truth)."""
    db_path = data_dir / "bgg.sqlite"
    db_path.unlink(missing_ok=True)
    con = sqlite3.connect(db_path)
    for csv_path in sorted(data_dir.glob("*.csv")):
        table = csv_path.stem
        with csv_path.open(newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            cols = ", ".join(f'"{c}"' for c in header)
            placeholders = ", ".join("?" for _ in header)
            con.execute(f'CREATE TABLE "{table}" ({cols})')
            con.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', reader)
    con.commit()
    con.close()
    print(f"  rebuilt {db_path.name}")
    return db_path


def sync(
    username: str,
    data_dir: Path,
    token: str,
    *,
    links: bool = True,
    db: bool = True,
) -> None:
    """Fetch everything for one user and write it into data_dir."""
    data_dir.mkdir(parents=True, exist_ok=True)

    print(f"Fetching collection for {username}...")
    collection = fetch_collection(username, token)
    write_csv(data_dir / "collection.csv", collection)

    print(f"Fetching plays for {username}...")
    plays, players = fetch_plays(username, token)
    write_csv(data_dir / "plays.csv", plays)
    write_csv(data_dir / "play_players.csv", players)

    if links:
        print("Fetching BGG item relationship metadata...")
        game_ids = {
            int(row["game_id"])
            for row in [*collection, *plays]
            if row.get("game_id")
        }
        write_csv(
            data_dir / "item_links.csv",
            fetch_item_links(game_ids, token),
            fieldnames=ITEM_LINK_FIELDS,
        )

    if db:
        build_sqlite(data_dir)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="spil-sync",
        description="Sync a BGG user's plays and collection to CSV and SQLite.",
    )
    parser.add_argument("username", help="BoardGameGeek username")
    parser.add_argument("--data-dir", type=Path, default=Path("data"),
                        help="output directory (default: ./data)")
    parser.add_argument("--skip-db", action="store_true", help="skip rebuilding bgg.sqlite")
    parser.add_argument("--skip-links", action="store_true",
                        help="skip BGG thing relationship metadata")
    args = parser.parse_args(argv)

    sync(
        args.username,
        args.data_dir,
        load_token(),
        links=not args.skip_links,
        db=not args.skip_db,
    )
    print(f"Done. Review changes with: git diff --stat {args.data_dir}/")


if __name__ == "__main__":
    main()
