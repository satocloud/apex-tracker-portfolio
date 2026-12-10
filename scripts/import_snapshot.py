"""停止中のCollector用ボリュームへ、SQLiteの単体バックアップを初回だけ取り込む。"""

import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


HISTORY_COLUMNS = {"id", "recorded_at", "player_name", "platform", "rank_label", "rp"}
SIDECARS = ("-journal", "-wal", "-shm")


def has_sidecar(path):
    return any(os.path.lexists(str(path) + suffix) for suffix in SIDECARS)


def require_unused_destination(path):
    if os.path.lexists(path) or has_sidecar(path):
        raise FileExistsError("移行先にDBまたはSQLiteの関連ファイルがあります。上書きは行いません。")


def import_snapshot(source, destination):
    """バックアップ全体を検証して新規配置し、戦績件数を返す。"""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    require_unused_destination(destination)
    if not source.is_file() or has_sidecar(source):
        raise ValueError("移行元にはSQLiteの .backup で作成した単体ファイルを指定してください。")

    # 失敗した場合は作業用ディレクトリのみが片付く。既存DBには触れない。
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".apex-import-") as staging:
        staged = Path(staging) / "snapshot.db"
        uri = source.as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as original, closing(sqlite3.connect(staged)) as copy:
            original.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
            if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLiteの整合性チェックに失敗しました。")
            table = copy.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'rank_history'"
            ).fetchone()
            columns = {row[1] for row in copy.execute("PRAGMA table_info(rank_history)")}
            if not table or not HISTORY_COLUMNS.issubset(columns):
                raise ValueError("rank_history の形式がこのアプリの戦績DBと一致しません。")
            count = copy.execute("SELECT COUNT(*) FROM rank_history").fetchone()[0]

        require_unused_destination(destination)
        # 同じボリューム上の完成済みファイルに名前を付ける。
        # 作業中に他のプロセスが移行先を作っても、link は上書きせず失敗する。
        os.link(staged, destination)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="読み取り専用の単体SQLiteバックアップ")
    parser.add_argument("destination", nargs="?", default=os.getenv("APEX_DB_PATH") or "/data/apex_stats.db")
    args = parser.parse_args()
    try:
        count = import_snapshot(args.source, args.destination)
    except (sqlite3.Error, OSError, ValueError) as exc:
        parser.exit(1, f"移行を中止しました：{exc}\n")
    print(f"戦績 {count} 件をインポートしました。")


if __name__ == "__main__":
    main()
