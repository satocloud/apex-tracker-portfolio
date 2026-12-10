"""SQLiteの単体バックアップからDynamoDBへ戦績を移行・照合する。"""

import argparse
import math
import random
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from database import safe_rank_image
from dynamodb_history import make_player_id, make_record_key, utc_timestamp
from scripts.import_snapshot import HISTORY_COLUMNS, has_sidecar


WRITE_INTERVAL = 1.1
READ_INTERVAL = 0.3
MAX_ATTEMPTS = 6
RETRYABLE_ERRORS = {
    "ProvisionedThroughputExceededException", "ThrottlingException", "Throttling",
    "RequestLimitExceeded", "InternalServerError", "ServiceUnavailable",
    "EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError",
}
FATAL_ERRORS = {
    "AccessDenied", "AccessDeniedException", "ResourceNotFoundException",
    "UnrecognizedClientException", "InvalidSignatureException", "ExpiredToken",
    "ExpiredTokenException", "NoCredentialsError", "PartialCredentialsError",
}


def _make_item(row_id, recorded_at, player_name, platform, rank_label, rp, rank_img):
    if type(row_id) is not int or row_id <= 0:
        raise ValueError("行IDは正の整数が必要です。")
    if type(rp) is not int or rp < 0:
        raise ValueError("RPは0以上の整数が必要です。")
    if not all(isinstance(value, str) and value.strip() for value in (player_name, platform, rank_label)):
        raise ValueError("プレイヤー名、機種、ランクは空にできません。")
    if not isinstance(recorded_at, str):
        raise ValueError("取得日時はタイムゾーン付きのISO 8601文字列が必要です。")
    try:
        timestamp = datetime.fromisoformat(recorded_at)
        utc = utc_timestamp(timestamp)
    except (ValueError, OverflowError):
        raise ValueError("取得日時はタイムゾーン付きのISO 8601文字列が必要です。") from None

    platform = platform.strip().upper()
    player_id = make_player_id(platform, player_name)
    if len(player_id.encode("utf-8")) > 2048:
        raise ValueError("プレイヤーIDがDynamoDBのキーの長さ制限を超えています。")
    item = {
        "player_id": player_id,
        "record_key": make_record_key(timestamp, f"sqlite-{row_id:019d}"),
        "recorded_at": utc,
        "player_name": player_name,
        "platform": platform,
        "rank_label": rank_label,
        "rp": rp,
    }
    image = safe_rank_image(rank_img)
    if image is not None:
        item["rank_img"] = image
    return item


def read_snapshot(source):
    """単体バックアップを読み取り専用で検証し、変換済み行と不正行を返す。"""
    path = Path(source).expanduser().resolve(strict=True)
    if not path.is_file() or has_sidecar(path):
        raise ValueError("SQLiteの .backup で作成した単体ファイルを指定してください。")

    rows, invalid, seen = [], [], set()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLiteの整合性チェックに失敗しました。")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        columns = {row[1] for row in connection.execute("PRAGMA table_info(rank_history)")}
        if "rank_history" not in tables or not HISTORY_COLUMNS.issubset(columns):
            raise ValueError("rank_history の形式がこのアプリの戦績DBと一致しません。")
        state_columns = {row[1] for row in connection.execute("PRAGMA table_info(collector_state)")}
        if "collector_state" in tables and {"record_id", "player_name", "platform", "rank_img"} <= state_columns:
            # 取得失敗後も状態テーブルに残る画像は、参照先の成功履歴にだけ付与する。
            image_sql = """(SELECT CASE WHEN COUNT(*) = 1 THEN MAX(s.rank_img) END
                            FROM collector_state AS s
                            WHERE s.record_id = h.id
                              AND s.player_name = h.player_name AND s.platform = h.platform)"""
        else:
            image_sql = "NULL"

        for row in connection.execute(f"""
            SELECT h.id, h.recorded_at, h.player_name, h.platform, h.rank_label, h.rp, {image_sql}
            FROM rank_history AS h ORDER BY h.id
        """):
            row_id = row[0] if type(row[0]) is int else None
            try:
                item = _make_item(*row)
                key = (item["player_id"], item["record_key"])
                if key in seen:
                    raise ValueError("移行元に同じ履歴キーが複数あります。")
            except ValueError as exc:
                invalid.append((row_id, str(exc)))
                continue
            seen.add(key)
            rows.append((row_id, item))
    return rows, invalid


class DestinationError(RuntimeError):
    def __init__(self, message, *, fatal=False):
        super().__init__(message)
        self.fatal = fatal


class KeyExists(Exception):
    pass


def _error_code(exc):
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return response.get("Error", {}).get("Code", "")
    return type(exc).__name__


class Destination:
    """1つずつペースを制御し、条件付き書き込みと強整合読み取りを行う。"""

    def __init__(self, table, *, clock=time.monotonic, sleep=time.sleep, jitter=random.random):
        self.table = table
        self.clock = clock
        self.sleep = sleep
        self.jitter = jitter
        self.ready_at = {}

    def _request(self, operation, interval, **kwargs):
        request = getattr(self.table, operation)
        for attempt in range(MAX_ATTEMPTS):
            now = self.clock()
            delay = self.ready_at.get(operation, now) - now
            if delay > 0:
                self.sleep(delay)
            self.ready_at[operation] = self.clock() + interval
            try:
                return request(**kwargs)
            except Exception as exc:
                code = _error_code(exc)
                if operation == "put_item" and code == "ConditionalCheckFailedException":
                    raise KeyExists from None
                if code in FATAL_ERRORS:
                    raise DestinationError("AWSの認証または対象テーブル・権限を確認してください。", fatal=True) from None
                if code not in RETRYABLE_ERRORS:
                    raise DestinationError("DynamoDBへのリクエストに失敗しました。") from None
                if attempt + 1 < MAX_ATTEMPTS:
                    self.sleep(2 ** attempt + self.jitter() / 4)
        raise DestinationError("DynamoDBの一時エラーが再試行後も解消しませんでした。")

    def read(self, item):
        key = {name: item[name] for name in ("player_id", "record_key")}
        return self._request("get_item", READ_INTERVAL, Key=key, ConsistentRead=True).get("Item")

    def put(self, item):
        # 属性名と値のUTF-8長から余裕を持って見積もり、大きなアイテムほど間隔を延ばす。
        estimated_bytes = 64 + sum(len(key.encode()) + len(str(value).encode()) for key, value in item.items())
        gap = WRITE_INTERVAL * math.ceil(estimated_bytes / 1024)
        self._request("put_item", gap, Item=item, ConditionExpression="attribute_not_exists(player_id)")


def _matches(existing, expected):
    # DynamoDBのNumberはboto3でDecimalになる。Boolが0/1と等価になる比較は拒否する。
    return type(existing.get("rp")) in (int, Decimal) and existing == expected


@dataclass
class Summary:
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    conflicts: int = 0
    missing: int = 0


def process_rows(rows, destination, *, verify=False, report=print):
    summary = Summary()
    for row_id, item in rows:
        try:
            existing = destination.read(item)
            if not verify and existing is None:
                try:
                    destination.put(item)
                except KeyExists:
                    existing = destination.read(item)
                    if existing is None:
                        raise DestinationError("条件付き書き込みで競合したキーを再取得できませんでした。")
                else:
                    summary.succeeded += 1
                    continue

            if existing is None:
                summary.missing += 1
                summary.failed += 1
                report(f"行ID {row_id}: 照合対象が見つかりません。")
            elif not _matches(existing, item):
                summary.conflicts += 1
                summary.failed += 1
                report(f"行ID {row_id}: 同じキーに内容の異なる履歴があります。")
            elif verify:
                summary.succeeded += 1
            else:
                summary.skipped += 1
        except DestinationError as exc:
            summary.failed += 1
            report(f"行ID {row_id}: {exc}")
            if exc.fatal:
                break
        except KeyboardInterrupt:
            report("操作を中断しました。書き込み結果は照合または同じバックアップでの再実行で確認できます。")
            break
    return summary


def _print_summary(total, summary):
    remaining = total - summary.succeeded - summary.skipped - summary.failed
    print(f"対象 {total} 件 / 成功 {summary.succeeded} 件 / スキップ {summary.skipped} 件 / "
          f"失敗 {summary.failed} 件 / 未処理 {remaining} 件")
    if summary.conflicts or summary.missing:
        print(f"失敗の内訳: 内容の競合 {summary.conflicts} 件 / 照合先なし {summary.missing} 件")
    return remaining


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="読み取り専用のSQLiteバックアップ")
    parser.add_argument("--dry-run", action="store_true", help="変換を検証する（既定・唯一のモード）")
    args = parser.parse_args(argv)
    try:
        rows, invalid = read_snapshot(args.source)
    except ValueError as exc:
        parser.exit(1, f"移行元の検証に失敗しました: {exc}\n")
    except (sqlite3.Error, OSError):
        parser.exit(1, "移行元のSQLiteバックアップを読み取れませんでした。\n")
    total = len(rows) + len(invalid)
    print(f"ドライラン: 変換できた行 {len(rows)} 件。")
    for row_id, reason in invalid:
        print(f"行ID {row_id if row_id is not None else '不明'}: {reason}")
    _print_summary(total, Summary(failed=len(invalid)))
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
