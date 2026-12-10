"""DynamoDBの1プレイヤー分の履歴を、共有のダッシュボード集計に渡す。"""

import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal

from dashboard_data import dashboard_now, empty_dashboard, read_dashboard
from database import JST
from dynamodb_history import FAILURE_PREFIX, HISTORY_PREFIX, make_player_id


PRODUCTION_INTERVAL = 10800
FIELDS = (
    "record_key", "recorded_at", "rank_label", "rp", "rank_img", "attempted_at", "history_key",
)


def _query_profile(table, player_id):
    fields = {f"#{name}": name for name in FIELDS}
    request = {
        "KeyConditionExpression": "player_id = :player_id",
        "ExpressionAttributeValues": {":player_id": player_id},
        "ExpressionAttributeNames": fields,
        "ProjectionExpression": ", ".join(fields),
        "ConsistentRead": True,
    }
    # 遅延や再試行で予定時刻と取得時刻がずれるため、予定時刻では打ち切らない。
    while True:
        page = table.query(**request)
        yield from page.get("Items", ())
        cursor = page.get("LastEvaluatedKey")
        if not cursor:
            return
        request["ExclusiveStartKey"] = cursor


def _jst_timestamp(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("履歴の日時にタイムゾーンが必要です。")
    return timestamp.astimezone(JST).isoformat()


def _rank_points(value):
    is_number = type(value) is int or (isinstance(value, Decimal) and value.is_finite())
    if not is_number or not 0 <= value <= 2**63 - 1 or value != int(value):
        raise ValueError("履歴のRPが不正です。")
    return int(value)


def _decode_history(items):
    successes = {}
    failures = []
    for item in items:
        key = item["record_key"]
        if key.startswith(HISTORY_PREFIX):
            successes[key] = (
                _jst_timestamp(item["recorded_at"]), key,
                item["rank_label"], _rank_points(item["rp"]), item.get("rank_img"),
            )
        elif key.startswith(FAILURE_PREFIX):
            failures.append((_jst_timestamp(item["attempted_at"]), item["history_key"]))

    # 同じ実取得時刻の移行行は、record_key に含まれるゼロ埋め行IDの順になる。
    history = sorted(successes.values(), key=lambda row: (row[0], row[1]))
    unresolved = max(
        (attempted_at for attempted_at, history_key in failures if history_key not in successes),
        default=None,
    )
    return history, unresolved


def get_dynamodb_dashboard(table, player_name, platform, *, now=None, days=1, collector_interval=PRODUCTION_INTERVAL):
    platform = platform.strip().upper()
    player_id = make_player_id(platform, player_name)
    now = dashboard_now(now)
    history, failure_at = _decode_history(_query_profile(table, player_id))
    snapshot = empty_dashboard(player_name, platform, now, collector_interval)
    if not history and failure_at is None:
        return snapshot

    state = {
        "attempted_at": failure_at,
        "outcome": "error" if failure_at is not None else "success",
        "record_id": len(history) or None,
        "rank_img": history[-1][4] if history else None,
    }
    # 元のDBとDynamoDBを更新せず、メモリで既存の集計SQLを再利用する。
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("""
            CREATE TABLE rank_history (
                id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, player_name TEXT NOT NULL,
                platform TEXT NOT NULL, rank_label TEXT NOT NULL, rp INTEGER NOT NULL
            )
        """)
        connection.executemany(
            "INSERT INTO rank_history VALUES (?, ?, ?, ?, ?, ?)",
            (
                (row_id, recorded_at, player_name, platform, rank_label, rp)
                for row_id, (recorded_at, _key, rank_label, rp, _image) in enumerate(history, 1)
            ),
        )
        return read_dashboard(connection, snapshot, now=now, days=days, state=state)
