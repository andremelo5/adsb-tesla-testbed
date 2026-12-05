# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/opensky/fetch_opensky.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Downloads real ADS-B messages (DF17) from the OpenSky Network
#          historical database (Trino) for a geographic box and a time
#          window. These messages are the traffic that the simulator replays
#          with TESLA added. The OpenSky data cannot be redistributed, so it
#          is not in this repository: this script is how to obtain it.
#
# Output:  one JSON object per line (.jsonl), read by loader.load_opensky():
#            {"mintime": float, "rawmsg": hex, "icao24": hex,
#             "sensors": [[serial, mintime, maxtime], ...]}
#          mintime = earliest reception of the message by any OpenSky
#          receiver; sensors = every receiver that heard it.
#
# What is selected (QUERY below), for each hour:
#   1. the airborne position messages (position_data4) inside the box;
#   2. the velocity (velocity_data4) and identification (identification_data4)
#      messages of the same aircraft, wherever they were sent from, so each
#      aircraft has its full set of message types.
#
# Requirements:
#   - an OpenSky account with access to the historical database (Trino);
#     access must be requested from OpenSky
#   - pip install trino
#   - a browser: the login uses OAuth2 and opens the OpenSky login page
#     (same as the Trino CLI flag --external-authentication)
#
# OpenSky usage rules followed here: every query filters on the 'hour'
#   partition, and the hours are queried one at a time (at most 2 concurrent
#   queries are allowed).
#
# Usage:
#   cd src && python -m opensky.fetch_opensky --user <username> \
#       --start "YYYY-MM-DD HH:00" --hours 1 \
#       --bbox LAT_MIN LAT_MAX LON_MIN LON_MAX --out <file>.jsonl
#
#   WARNING: --out is opened in append mode. Running the same command twice
#   duplicates every message; delete the file before downloading again.
#
# Datasets of the paper (2026-10-06, 10:00-11:00 UTC):
#
#   PT, central Portugal (204 621 messages, 41 aircraft):
#     --start "2026-10-06 10:00" --hours 1 --bbox 39.5 41.0 -9.5 -7.5
#
#   LHR, around London Heathrow (408 788 messages, 121 aircraft):
#     --start "2026-10-06 10:00" --hours 1 --bbox 51.35 51.60 -0.70 -0.20
#
#   Each test replays only the first 120 s, so the full hour gives the same
#   frames as any shorter cut. OpenSky may correct its archive over time, so
#   a new download can differ slightly from the one used in the paper.
#
#   When using these data, cite the OpenSky Network as its terms of use ask
#   (Schäfer et al., "Bringing up OpenSky", IPSN 2014).
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


import argparse
import json
from datetime import datetime, timedelta, timezone

import trino
from trino.auth import OAuth2Authentication

TRINO_HOST = "trino.opensky-network.org"

# One query per hour. `aircraft` = airborne aircraft with a position inside
# the box in that hour; for them, the position (inside the box), velocity and
# identification messages are returned together.
# The values are inserted with str.format; they are numbers parsed by argparse
# (type=int / float), so no user text reaches the SQL.

QUERY = """
WITH aircraft AS (
    SELECT DISTINCT icao24
    FROM position_data4
    WHERE hour = {hour}
      AND surface = false
      AND lat BETWEEN {lat_min} AND {lat_max}
      AND lon BETWEEN {lon_min} AND {lon_max}
)
SELECT mintime, rawmsg, icao24, sensors FROM position_data4
WHERE hour = {hour}
  AND surface = false
  AND lat BETWEEN {lat_min} AND {lat_max}
  AND lon BETWEEN {lon_min} AND {lon_max}
UNION ALL
SELECT mintime, rawmsg, icao24, sensors FROM velocity_data4
WHERE hour = {hour} AND icao24 IN (SELECT icao24 FROM aircraft)
UNION ALL
SELECT mintime, rawmsg, icao24, sensors FROM identification_data4
WHERE hour = {hour} AND icao24 IN (SELECT icao24 FROM aircraft)
"""


def connect(user):
    """
    Opens a connection to the OpenSky Trino server
    The first query triggers the OAuth2 login in the browser
    """
    return trino.dbapi.connect(
        host=TRINO_HOST,
        port=443,
        user=user.lower(),          # OpenSky usernames are stored in lowercase
        http_scheme="https",
        auth=OAuth2Authentication(),
        catalog="minio",
        schema="osky",
    )


def fetch_hour(conn, hour_ts, bbox):
    """Runs QUERY for one hour

    hour_ts  start of the hour, as Unix seconds (value of the 'hour' partition)
    bbox     (lat_min, lat_max, lon_min, lon_max) in degrees

    Returns the rows as (mintime, rawmsg, icao24, sensors), in the order
    returned by the server (not sorted by time; loader.py sorts them)
    """
    lat_min, lat_max, lon_min, lon_max = bbox
    sql = QUERY.format(hour=hour_ts, lat_min=lat_min, lat_max=lat_max,
                       lon_min=lon_min, lon_max=lon_max)
    cur = conn.cursor()
    cur.execute(sql)
    return cur.fetchall()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--user", required=True, help="OpenSky username")
    p.add_argument("--start", required=True, help='UTC start hour, e.g. "2026-10-06 10:00"')
    p.add_argument("--hours", type=int, default=1)
    p.add_argument("--bbox", type=float, nargs=4, required=True,
                   metavar=("LAT_MIN", "LAT_MAX", "LON_MIN", "LON_MAX"))
    p.add_argument("--out", required=True)
    args = p.parse_args()

    # Round down to the hour: the 'hour' partition only has whole hours
    start = datetime.strptime(args.start, "%Y-%m-%d %H:%M").replace(
        minute=0, tzinfo=timezone.utc)
    conn = connect(args.user)

    with open(args.out, "a") as f:
        # One hour per query, sequentially (OpenSky limit: 2 concurrent queries)
        for i in range(args.hours):
            hour_dt = start + timedelta(hours=i)
            hour_ts = int(hour_dt.timestamp())
            print(f"[{hour_dt:%Y-%m-%d %H:%M} UTC] querying hour={hour_ts} ...", flush=True)

            rows = fetch_hour(conn, hour_ts, args.bbox)
            for mintime, rawmsg, icao24, sensors in rows:
                f.write(json.dumps({
                    "mintime": mintime,
                    "rawmsg": rawmsg,
                    "icao24": icao24,
                    "sensors": [list(s) for s in (sensors or [])],
                }) + "\n")
            print(f"    {len(rows)} messages", flush=True)


if __name__ == "__main__":
    main()