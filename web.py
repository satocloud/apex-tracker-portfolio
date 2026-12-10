"""ローカルのSQLiteを読み取るダッシュボード。戦績の取得は main.py が担当する。"""

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from dashboard_data import DASHBOARD_READ_ERROR, get_dashboard
from database import get_collector_interval


@asynccontextmanager
async def lifespan(_app):
    get_collector_interval()
    yield


STATIC_DIR = Path(__file__).resolve().parent / "static"
app = FastAPI(title="APEX TRACKER", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/dashboard")
def dashboard(days: Literal["1", "7", "30"] = "1"):
    headers = {"Cache-Control": "no-store"}
    try:
        snapshot = get_dashboard(
            player_name=os.getenv("APEX_PLAYER_NAME") or None,
            platform=os.getenv("APEX_PLATFORM") or None,
            days=int(days),
        )
    except (OSError, sqlite3.Error):
        # DBの場所や低レベルのエラーをブラウザーへ渡さない。
        return JSONResponse(
            {"detail": DASHBOARD_READ_ERROR},
            status_code=503,
            headers=headers,
        )
    return JSONResponse(snapshot, headers=headers)
