"""Lambda Function URL用の読み取り専用ダッシュボードAPI。"""

import json
import os
from urllib.parse import parse_qsl

from dashboard_data import DASHBOARD_READ_ERROR
from database import get_collector_interval
from dynamodb_dashboard import PRODUCTION_INTERVAL, get_dynamodb_dashboard
from dynamodb_history import make_player_id


def _history_table():
    """公開版はテスト用テーブルを使ってQuery処理を検証する。"""
    raise RuntimeError("公開版ではAWS接続を無効にしています。")


def _response(status, payload, **headers):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store", **headers},
        "isBase64Encoded": False,
        "body": json.dumps(payload, ensure_ascii=False),
    }


def lambda_handler(event, _context):
    if not isinstance(event, dict) or event.get("version") != "2.0":
        return _response(400, {"detail": "Bad Request"})
    request_context = event.get("requestContext") or {}
    http = request_context.get("http") if isinstance(request_context, dict) else None
    path = event.get("rawPath")
    if not isinstance(http, dict) or not isinstance(path, str) or not isinstance(http.get("method"), str):
        return _response(400, {"detail": "Bad Request"})
    if path != "/api/dashboard":
        return _response(404, {"detail": "Not Found"})
    if http["method"] != "GET":
        return _response(405, {"detail": "Method Not Allowed"}, allow="GET")

    raw_query = event.get("rawQueryString")
    params = event.get("queryStringParameters") or {}
    if isinstance(raw_query, str) and raw_query:
        params = dict(parse_qsl(raw_query.removeprefix("?"), keep_blank_values=True))
    if not isinstance(params, dict):
        return _response(400, {"detail": "Bad Request"})
    days = params.get("days", "1")
    if days not in ("1", "7", "30"):
        return _response(422, {"detail": [{
            "type": "literal_error", "loc": ["query", "days"], "msg": "days must be 1, 7 or 30",
        }]})

    try:
        player_name = os.getenv("APEX_PLAYER_NAME", "")
        platform = os.getenv("APEX_PLATFORM", "").strip().upper()
        make_player_id(platform, player_name)
        interval = (
            get_collector_interval() if "APEX_POLL_INTERVAL_SECONDS" in os.environ else PRODUCTION_INTERVAL
        )
        snapshot = get_dynamodb_dashboard(
            _history_table(), player_name, platform, days=int(days), collector_interval=interval,
        )
        return _response(200, snapshot)
    except Exception:
        # SDKのエラー、設定値やDB内部の情報をHTTP応答に含めない。
        return _response(503, {"detail": DASHBOARD_READ_ERROR})
