import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


# database.py と同じフォルダに履歴を保存する
DEFAULT_DB_PATH = Path(__file__).resolve().with_name("apex_stats.db")
DB_PATH = Path(os.getenv("APEX_DB_PATH") or DEFAULT_DB_PATH).expanduser().resolve()
JST = timezone(timedelta(hours=9))
COLLECTOR_INTERVAL = 300


def get_collector_interval():
    """環境変数から戦績の取得間隔（秒）を読み込む。"""
    value = os.getenv("APEX_POLL_INTERVAL_SECONDS", str(COLLECTOR_INTERVAL))
    message = "APEX_POLL_INTERVAL_SECONDS に秒単位の正の整数を指定してください。"
    try:
        interval = int(value)
    except ValueError:
        raise ValueError(message) from None

    if interval <= 0:
        raise ValueError(message)

    return interval

# APIキーなどを含むURLを保存しない。公開ランク画像のパスだけを受け付ける。
RANK_IMAGE_URL = re.compile(
    r"https://api\.(?:apexlegendsstatus\.com|mozambiquehe\.re)/assets/ranks/"
    r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:png|webp)"
)


def safe_rank_image(value):
    if isinstance(value, str) and RANK_IMAGE_URL.fullmatch(value):
        return value
    return None


STATE_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS collector_state (
        player_name TEXT NOT NULL,
        platform TEXT NOT NULL,
        attempted_at TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('success', 'error')),
        record_id INTEGER,
        rank_img TEXT,
        PRIMARY KEY (player_name, platform)
    )
"""


def initialize_database():
    """戦績を保存するテーブルを準備する。"""
    with closing(sqlite3.connect(DB_PATH)) as connection:
        cursor = connection.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS rank_history (
                id          INTEGER PRIMARY KEY,
                recorded_at TEXT NOT NULL,
                player_name TEXT NOT NULL,
                platform    TEXT NOT NULL,
                rank_label  TEXT NOT NULL,
                rp          INTEGER NOT NULL
            )
        """)
        cursor.execute(STATE_TABLE_SQL)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_rank_history_profile_time
            ON rank_history(player_name, platform, recorded_at DESC, id DESC)
        """)
        connection.commit()


def save_rank(player_name, platform, rank_label, rp, rank_img=None):
    """今回取得した戦績を、日本時間の日時と一緒に1件保存する。"""
    recorded_at = datetime.now(JST).isoformat(timespec="seconds")

    with closing(sqlite3.connect(DB_PATH)) as connection:
        cursor = connection.cursor()
        cursor.execute(STATE_TABLE_SQL)
        cursor.execute("""
            INSERT INTO rank_history
                (recorded_at, player_name, platform, rank_label, rp)
            VALUES (?, ?, ?, ?, ?)
        """, (recorded_at, player_name, platform, rank_label, rp))
        record_id = cursor.lastrowid
        cursor.execute("""
            INSERT INTO collector_state
                (player_name, platform, attempted_at, outcome, record_id, rank_img)
            VALUES (?, ?, ?, 'success', ?, ?)
            ON CONFLICT (player_name, platform) DO UPDATE SET
                attempted_at = excluded.attempted_at, outcome = 'success',
                record_id = excluded.record_id, rank_img = excluded.rank_img
        """, (player_name, platform, recorded_at, record_id, safe_rank_image(rank_img)))
        # 戦績と取得状態を一緒に確定する。
        connection.commit()


def record_collection_failure(player_name, platform):
    """今回の失敗だけを記録し、直近の成功データと画像を残す。"""
    attempted_at = datetime.now(JST).isoformat(timespec="seconds")
    with closing(sqlite3.connect(DB_PATH)) as connection:
        connection.execute(STATE_TABLE_SQL)
        connection.execute("""
            INSERT INTO collector_state (player_name, platform, attempted_at, outcome)
            VALUES (?, ?, ?, 'error')
            ON CONFLICT (player_name, platform) DO UPDATE SET
                attempted_at = excluded.attempted_at, outcome = 'error'
        """, (player_name, platform, attempted_at))
        connection.commit()


def get_history(player_name, platform, limit=10):
    """指定したプレイヤーと機種の履歴を、新しい順に最大limit件返す。"""
    if not isinstance(limit, int) or limit < 1:
        raise ValueError("limit は1以上の整数で指定してください。")

    with closing(sqlite3.connect(DB_PATH)) as connection:
        cursor = connection.cursor()
        cursor.execute("""
            SELECT recorded_at, rank_label, rp
            FROM rank_history
            WHERE player_name = ? AND platform = ?
            ORDER BY recorded_at DESC, id DESC
            LIMIT ?
        """, (player_name, platform, limit))
        return cursor.fetchall()


def read_change_history(connection, player_name, platform, limit=20):
    """RPまたはランクが変化した履歴を、新しい順に取得する。"""

    sql = """
        WITH compared AS (
            SELECT
                id,
                recorded_at,
                rank_label,
                rp,
                LAG(rp) OVER (
                    ORDER BY recorded_at, id
                ) AS previous_rp,
                LAG(rank_label) OVER (
                    ORDER BY recorded_at, id
                ) AS previous_rank
            FROM rank_history
            WHERE player_name = ? AND platform = ?
        )
        SELECT
            recorded_at,
            rank_label,
            rp,
            rp - previous_rp AS delta
        FROM compared
        WHERE previous_rp IS NOT NULL
          AND (rp != previous_rp
               OR rank_label != previous_rank)
        ORDER BY recorded_at DESC, id DESC
        LIMIT ?
    """

    rows = connection.execute(
        sql, (player_name, platform, limit)
    ).fetchall()

    return [
        {
            "recorded_at": recorded_at,
            "rank_label": rank_label,
            "rp": rp,
            "delta": delta,
        }
        for recorded_at, rank_label, rp, delta in rows
    ]


def jst_day_bounds(now):
    today_start = now.astimezone(JST).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    tomorrow_start = today_start + timedelta(days=1)
    return today_start.isoformat(timespec="seconds"), tomorrow_start.isoformat(timespec="seconds")


def read_daily_stats(connection, player_name, platform, bounds):
    """当日の記録を集計し、前日の最終RPがあれば増減の基準にする。"""

    today_start, tomorrow_start = bounds
    yesterday_start = datetime.fromisoformat(today_start) - timedelta(days=1)
    sql = """
        WITH today_records AS (
            SELECT id, recorded_at, rp
            FROM rank_history
            WHERE player_name = :player_name AND platform = :platform
              AND recorded_at >= :today_start AND recorded_at < :tomorrow_start
        )
        SELECT
            COUNT(*) AS record_count,
            MAX(rp) AS max_rp,
            MIN(rp) AS min_rp,
            (SELECT rp FROM today_records
             ORDER BY recorded_at ASC, id ASC LIMIT 1) AS first_rp,
            (SELECT rp FROM today_records
             ORDER BY recorded_at DESC, id DESC LIMIT 1) AS last_rp,
            (SELECT rp FROM rank_history
             WHERE player_name = :player_name AND platform = :platform
               AND recorded_at >= :yesterday_start AND recorded_at < :today_start
             ORDER BY recorded_at DESC, id DESC LIMIT 1) AS previous_day_rp
        FROM today_records
    """

    params = {
        "player_name": player_name,
        "platform": platform,
        "yesterday_start": yesterday_start.isoformat(timespec="seconds"),
        "today_start": today_start,
        "tomorrow_start": tomorrow_start,
    }

    cursor = connection.execute(sql, params)
    stats = dict(cursor.fetchone())

    baseline_rp = stats.pop("previous_day_rp")
    if baseline_rp is None and stats["record_count"] >= 2:
        baseline_rp = stats["first_rp"]

    stats["rp_change"] = None
    if stats["last_rp"] is not None and baseline_rp is not None:
        stats["rp_change"] = stats["last_rp"] - baseline_rp

    return stats


def get_daily_stats(player_name, platform):
    """指定したプレイヤーと機種について、日本時間の本日の戦績を返す。"""
    with closing(sqlite3.connect(DB_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        return read_daily_stats(connection, player_name, platform, jst_day_bounds(datetime.now(JST)))
