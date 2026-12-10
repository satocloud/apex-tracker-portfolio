"""戦績取得専用のCLI。Webサーバーはこの処理を起動しない。"""

import argparse
import os
import sqlite3
import time
import requests
from dotenv import load_dotenv
from database import (
    COLLECTOR_INTERVAL,
    get_collector_interval,
    get_daily_stats,
    get_history,
    initialize_database,
    record_collection_failure,
    save_rank,
)

class CollectionError(Exception):
    """ログに表示できる定型メッセージのみを保持する。"""


def parse_rank(data):
    try:
        rank = data["global"]["rank"]
        rank_name = rank["rankName"]
        rp = rank["rankScore"]
        if not isinstance(rank_name, str) or not rank_name.strip():
            raise ValueError
        if isinstance(rp, str) and rp.isascii() and rp.isdecimal():
            rp = int(rp)
        if type(rp) is not int or not 0 <= rp <= 2**63 - 1:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise CollectionError("応答からランクとRPを読み取れませんでした。") from None

    rank_name = rank_name.strip()
    division = str(rank.get("rankDiv"))
    if division in ("1", "2", "3", "4") and rank_name.casefold() not in {
        "master", "masters", "apex predator", "predator", "マスター", "プレデター",
    }:
        rank_name = f"{rank_name} {division}"
    return rank_name, rp, rank.get("rankImg")


def fetch_rank(api_key, player_name, platform):
    """APIから戦績を取得する。DBへの保存は行わない。"""

    if not api_key:
        raise CollectionError(
            "APIキーの設定を確認してください。"
        )

    try:
        response = requests.get(
            "https://api.apexlegendsstatus.com/bridge",
            params={
                "player": player_name,
                "platform": platform,
            },
            headers={"Authorization": api_key},
            timeout=10,
            allow_redirects=False,
        )
    except requests.RequestException:
        raise CollectionError(
            "APIとの通信に失敗しました。"
        ) from None

    if response.status_code != 200:
        raise CollectionError(
            f"戦績を取得できませんでした（HTTP {response.status_code}）。"
        )

    try:
        data = response.json()
    except ValueError:
        raise CollectionError(
            "戦績APIが不正な形式の応答を返しました。"
        ) from None

    return parse_rank(data)


def collect_once(
    api_key,
    player_name,
    platform,
    *,
    save=None,
    record_failure=None,
):
    """戦績を1回取得し、指定された保存処理を実行する。"""

    if save is None:
        save = save_rank

    if record_failure is None:
        record_failure = record_collection_failure

    try:
        rank_label, rp, rank_img = fetch_rank(
            api_key, player_name, platform
        )
    except CollectionError:
        record_failure(player_name, platform)
        raise

    save(
        player_name,
        platform,
        rank_label,
        rp,
        rank_img,
    )

    return rank_label, rp

def print_report(player_name, platform, rank_label, rp):
    print(f"現在のランク：{rank_label}")
    print(f"現在のRP：{rp}")
    for recorded_at, label, saved_rp in get_history(player_name, platform, limit=5):
        print(f"{recorded_at}  {label}  {saved_rp} RP")

    stats = get_daily_stats(player_name, platform)
    print(f"本日の記録件数：{stats['record_count']}件")
    if stats["record_count"]:
        print(f"最初のRP：{stats['first_rp']} / 最後のRP：{stats['last_rp']}")
        print(f"最高RP：{stats['max_rp']} / 最低RP：{stats['min_rp']}")
    if stats["rp_change"] is not None:
        print(f"本日のRP増減：{stats['rp_change']:+d} RP")
    elif stats["record_count"] == 1:
        print("本日のRP増減：前日の記録がなく、本日は1件のため、まだ判断できません。")


def main():
    parser = argparse.ArgumentParser(description="Apex Legendsの戦績をSQLiteに記録します。")
    parser.add_argument(
        "--watch",
        action="store_true",
        help=f"繰り返し取得する（既定は{COLLECTOR_INTERVAL // 60}分。APEX_POLL_INTERVAL_SECONDS で秒単位に変更可能）",
    )
    options = parser.parse_args()
    load_dotenv()
    try:
        collector_interval = get_collector_interval()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None

    player_name = os.getenv("APEX_PLAYER_NAME")
    platform = os.getenv("APEX_PLATFORM")
    if not player_name or not platform:
        raise SystemExit("プレイヤー名とプラットフォームの設定を確認してください。")
    api_key = os.getenv("APEX_API_KEY")

    try:
        initialize_database()
        while True:
            started = time.monotonic()
            try:
                rank_label, rp = collect_once(api_key, player_name, platform)
                print_report(player_name, platform, rank_label, rp)
            except (CollectionError, sqlite3.Error) as exc:
                message = str(exc) if isinstance(exc, CollectionError) else "SQLiteへの記録・読み取りに失敗しました。"
                if not options.watch:
                    raise SystemExit(message) from None
                print(message, flush=True)
            if not options.watch:
                break
            time.sleep(max(
                0,
                collector_interval - (time.monotonic() - started),
            ))
    except KeyboardInterrupt:
        pass
    except sqlite3.Error:
        raise SystemExit("データベースを準備できませんでした。") from None


if __name__ == "__main__":
    main()
