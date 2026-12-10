"""AWS Lambdaの収集ハンドラー。1イベントで最大1回の戦績取得を行う。"""

import os
from datetime import datetime
from hashlib import sha256

from dynamodb_history import (
    HistoryStoreError,
    history_exists,
    make_player_id,
    make_record_key,
    save_failure,
    save_history,
    utc_timestamp,
)
from main import CollectionError, fetch_rank


REGION = "ap-northeast-1"
TABLE_NAME = "portfolio-demo-history"
PARAMETER_NAME = "/portfolio-demo/example/api-key"


def _aws_sdk():
    """公開版のサービス境界。テストでは疑似SDKを注入する。"""
    raise RuntimeError("公開版ではAWS接続を無効にしています。")


def event_record_key(event):
    """再試行でも同じ発火に同じキーを割り当てる。"""
    if not isinstance(event, dict):
        raise ValueError("収集イベントの形式が不正です。")

    if "schedule_arn" in event or "scheduled_time" in event:
        source = "schedule"
        identity = event.get("schedule_arn")
        timestamp = event.get("scheduled_time")
    else:
        source = "event"
        identity = event.get("id")
        timestamp = event.get("time")

    if not isinstance(identity, str) or not identity.strip() or not isinstance(timestamp, str):
        raise ValueError("収集イベントに識別子と予定時刻を指定してください。")

    try:
        event_time = datetime.fromisoformat(timestamp)
        identifier = sha256(f"{source}:{identity}:{utc_timestamp(event_time)}".encode()).hexdigest()
        return make_record_key(event_time, f"{source}-{identifier}")
    except (ValueError, OverflowError):
        raise ValueError("収集イベントの予定時刻はタイムゾーン付きの日時にしてください。") from None


def _get_api_key(sdk):
    message = "Parameter Storeから収集用のAPIキーを取得できませんでした。"
    try:
        ssm = sdk.client("ssm", region_name=REGION)
        result = ssm.get_parameter(Name=PARAMETER_NAME, WithDecryption=True)
        key = result["Parameter"]["Value"]
    except Exception:
        raise CollectionError(message) from None
    if not isinstance(key, str) or not key.strip():
        raise CollectionError(message)
    return key


def lambda_handler(event, _context):
    player_name = os.getenv("APEX_PLAYER_NAME", "")
    platform = os.getenv("APEX_PLATFORM", "").strip().upper()
    player_id = make_player_id(platform, player_name)
    record_key = event_record_key(event)

    sdk = _aws_sdk()

    try:
        table = sdk.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
    except Exception:
        raise HistoryStoreError("DynamoDBの保存先を準備できませんでした。") from None
    if history_exists(table, player_id, record_key):
        return {"status": "duplicate"}

    try:
        api_key = _get_api_key(sdk)
    except CollectionError:
        save_failure(table, player_id, record_key, "parameter_store")
        raise

    try:
        rank_label, rp, rank_img = fetch_rank(api_key, player_name, platform)
    except CollectionError:
        save_failure(table, player_id, record_key, "apex_api")
        raise

    saved = save_history(
        table, player_id, record_key,
        player_name=player_name,
        platform=platform,
        rank_label=rank_label,
        rp=rp,
        rank_img=rank_img,
    )
    return {"status": "saved" if saved else "duplicate"}
