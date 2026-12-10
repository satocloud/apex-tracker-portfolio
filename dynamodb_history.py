"""DynamoDBの履歴キーと、Collectorが使う読み書き。"""

from datetime import datetime, timezone

from database import safe_rank_image


HISTORY_PREFIX = "HISTORY#"
FAILURE_PREFIX = "FAILURE#"


class HistoryStoreError(RuntimeError):
    """AWSの応答や認証情報を含まない保存先エラー。"""


def make_player_id(platform, player_name):
    platform = platform.upper()
    if not platform.isascii() or not platform.isalnum() or not player_name.strip():
        raise ValueError("機種またはプレイヤー名が不正です。")
    return f"{platform}#{player_name}"


def utc_timestamp(timestamp):
    if timestamp.utcoffset() is None:
        raise ValueError("タイムゾーン付きの日時を指定してください。")
    utc = timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return utc.removesuffix("+00:00") + "Z"


def make_record_key(timestamp, identifier):
    """LambdaとSQLite移行で共用する、UTC順に整列できる履歴キー。"""
    if not identifier or "#" in identifier:
        raise ValueError("履歴の識別子が不正です。")
    return f"{HISTORY_PREFIX}{utc_timestamp(timestamp)}#{identifier}"


def history_exists(table, player_id, record_key):
    try:
        result = table.get_item(
            Key={"player_id": player_id, "record_key": record_key},
            ConsistentRead=True,
            ProjectionExpression="player_id",
        )
    except Exception:
        raise HistoryStoreError("DynamoDBの履歴を確認できませんでした。") from None
    return "Item" in result


def _conditional_put(table, item, condition, **parameters):
    try:
        table.put_item(Item=item, ConditionExpression=condition, **parameters)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False
    except Exception:
        raise HistoryStoreError("DynamoDBに収集結果を保存できませんでした。") from None
    return True


def save_history(table, player_id, record_key, *, player_name, platform, rank_label, rp, rank_img):
    item = {
        "player_id": player_id,
        "record_key": record_key,
        "recorded_at": utc_timestamp(datetime.now(timezone.utc)),
        "player_name": player_name,
        "platform": platform,
        "rank_label": rank_label,
        "rp": rp,
    }
    image = safe_rank_image(rank_img)
    if image is not None:
        item["rank_img"] = image
    return _conditional_put(table, item, "attribute_not_exists(player_id)")


def save_failure(table, player_id, history_key, error_type):
    attempted_at = utc_timestamp(datetime.now(timezone.utc))
    item = {
        "player_id": player_id,
        "record_key": FAILURE_PREFIX + history_key.removeprefix(HISTORY_PREFIX),
        "history_key": history_key,
        "attempted_at": attempted_at,
        "error_type": error_type,
    }
    _conditional_put(
        table, item,
        "attribute_not_exists(player_id) OR attempted_at < :attempted_at",
        ExpressionAttributeValues={":attempted_at": attempted_at},
    )
