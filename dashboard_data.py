"""ローカル版とLambda版で共有するWeb向けの集計。"""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import database
from database import get_collector_interval, JST, jst_day_bounds, read_daily_stats, safe_rank_image
HISTORY_LIMIT = 20
DASHBOARD_READ_ERROR = "戦績データベースを読み取れませんでした。次回の更新で再試行します。"


def _choose_profile(connection, tables, player_name, platform):
    if player_name and platform:
        return player_name, platform

    # 最初の取得が失敗しただけのプレイヤーも候補。戦績はアカウントごとに分離する。
    sources = []
    if "rank_history" in tables:
        sources.append("SELECT player_name, platform, recorded_at AS seen, id AS seq FROM rank_history")
    if "collector_state" in tables:
        sources.append("SELECT player_name, platform, attempted_at AS seen, 0 AS seq FROM collector_state")
    if not sources:
        return None
    source_sql = " UNION ALL ".join(sources)
    row = connection.execute(f"""
        SELECT player_name, platform FROM ({source_sql})
        WHERE (? IS NULL OR player_name = ?) AND (? IS NULL OR platform = ?)
        ORDER BY (upper(platform) IN ('PS4', 'PS5')) DESC, seen DESC, seq DESC, player_name, platform
        LIMIT 1
    """, (player_name, player_name, platform, platform)).fetchone()
    return tuple(row) if row else None


def dashboard_now(now):
    now = now or datetime.now(JST)
    return now.astimezone(JST) if now.tzinfo else now.replace(tzinfo=JST)


def empty_dashboard(player_name, platform, now, collector_interval):
    return {
        "player_name": player_name,
        "platform": platform or "PS4",
        "generated_at": now.isoformat(timespec="seconds"),
        "status": {"state": "empty", "message": "初回の記録を待っています", "attempted_at": None},
        "current": None,
        "daily": dict(record_count=0, first_rp=None, last_rp=None, min_rp=None, max_rp=None, rp_change=None),
        "points": [],
        "history": [],
        "change_history": [],
        "intervals": {"collector": collector_interval},
    }

def read_dashboard(connection, snapshot, *, now, days, state=None, has_history=True):
    """SQLite形式の履歴から日次・期間別・変動履歴を同じSQLで組み立てる。"""
    profile = snapshot["player_name"], snapshot["platform"]
    collector_interval = snapshot["intervals"]["collector"]
    recent = []
    if has_history:
        bounds = jst_day_bounds(now)
        today_start, tomorrow_start = bounds
        chart_start = datetime.fromisoformat(today_start) - timedelta(days=days - 1)
        recent = connection.execute("""
            SELECT id, recorded_at, rank_label, rp FROM rank_history
            WHERE player_name = ? AND platform = ?
            ORDER BY recorded_at DESC, id DESC LIMIT ?
        """, (*profile, HISTORY_LIMIT + 1)).fetchall()
        snapshot["daily"] = read_daily_stats(connection, *profile, bounds)
        snapshot["change_history"] = database.read_change_history(connection, *profile, limit=HISTORY_LIMIT)
        snapshot["points"] = [dict(row) for row in connection.execute("""
            SELECT recorded_at, rp FROM rank_history
            WHERE player_name = ? AND platform = ? AND recorded_at >= ? AND recorded_at < ?
            ORDER BY recorded_at, id
        """, (*profile, chart_start.isoformat(timespec="seconds"), tomorrow_start))]

    if recent:
        latest = recent[0]
        rank_img = safe_rank_image(state["rank_img"]) if state and state["record_id"] == latest["id"] else None
        snapshot["current"] = {
            "recorded_at": latest["recorded_at"], "rank_label": latest["rank_label"],
            "rp": latest["rp"], "rank_img": rank_img,
        }
        for index, row in enumerate(recent[:HISTORY_LIMIT]):
            # 表示範囲の直前の1件も取得しているため、ページ末尾・日またぎでも差を計算できる。
            previous = recent[index + 1] if index + 1 < len(recent) else None
            snapshot["history"].append({
                "recorded_at": row["recorded_at"], "rank_label": row["rank_label"], "rp": row["rp"],
                "delta": row["rp"] - previous["rp"] if previous is not None else None,
            })
        age = now - datetime.fromisoformat(latest["recorded_at"])
        stale = age > timedelta(seconds=2 * collector_interval)
        delay_minutes = collector_interval * 2 / 60

        snapshot["status"] = {
            "state": "stale" if stale else "fresh",
            "message": f"{delay_minutes:g}分以上、取得の更新がありません" if stale else "データ取得正常",
            "attempted_at": latest["recorded_at"],
        }

    # 旧版収集プロセスで新しい戦績が入った場合も、古いエラーを表示し続けない。
    if state and state["outcome"] == "error" and (not recent or state["attempted_at"] >= recent[0]["recorded_at"]):
        snapshot["status"] = {
            "state": "error", "message": "直近のAPI取得に失敗しました", "attempted_at": state["attempted_at"]
        }
    return snapshot


def get_dashboard(player_name=None, platform=None, *, now=None, db_path=None, days=1):
    """ローカルSQLiteを読み取り専用で開き、同一時点の画面データを返す。"""
    now = dashboard_now(now)
    snapshot = empty_dashboard(player_name, platform, now, get_collector_interval())
    path = Path(db_path or database.DB_PATH).resolve()
    try:
        path.stat()
    except FileNotFoundError:
        return snapshot

    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('rank_history', 'collector_state')"
        )}
        profile = _choose_profile(connection, tables, player_name, platform)
        if profile is None:
            return snapshot
        snapshot["player_name"], snapshot["platform"] = profile
        state = None
        if "collector_state" in tables:
            state = connection.execute("""
                SELECT attempted_at, outcome, record_id, rank_img FROM collector_state
                WHERE player_name = ? AND platform = ?
            """, profile).fetchone()
        return read_dashboard(
            connection, snapshot, now=now, days=days, state=state, has_history="rank_history" in tables
        )
