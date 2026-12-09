import json
import os
from pathlib import Path
import sqlite3
import time
from discord.ext import commands, tasks


class CacheManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        self.data_dir = base_path / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "tracking.db"
        self.legacy_json_path = self.data_dir / "tracking.json"

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self._migrate_json_if_needed()

        if not self.clean_cache_task.is_running():
            self.clean_cache_task.start()

    def cog_unload(self):
        self.clean_cache_task.stop()
        if self.conn:
            self.conn.close()

    def _init_db(self):
        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS api_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_api_cache_timestamp
                ON api_cache (timestamp)
            """)

    def _migrate_json_if_needed(self):
        """기존 data/tracking.json 데이터를 DB로 1회 이관합니다."""
        if not self.legacy_json_path.exists():
            return

        try:
            with open(self.legacy_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return

        if not isinstance(data, dict) or not data:
            return

        now = time.time()
        with self.conn:
            for key, entry in data.items():
                if not isinstance(entry, dict):
                    continue
                ts = float(entry.get("timestamp", now))
                # 이미 30분(1800초) 지난 항목은 이관 생략
                if now - ts >= 1800:
                    continue
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO api_cache (cache_key, payload_json, timestamp)
                    VALUES (?, ?, ?)
                    """,
                    (str(key), json.dumps(entry, ensure_ascii=False), ts),
                )

        backup_path = self.legacy_json_path.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.legacy_json_path, backup_path)

    def get(self, key: str, ttl: int = 1500) -> dict | None:
        """특정 key의 유효한 캐시 데이터를 반환합니다. (기본 TTL: 25분/1500초)"""
        row = self.conn.execute(
            "SELECT payload_json, timestamp FROM api_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None

        ts = float(row["timestamp"])
        if time.time() - ts < ttl:
            try:
                entry = json.loads(row["payload_json"])
                if isinstance(entry, dict):
                    entry.setdefault("timestamp", ts)
                    return entry
            except json.JSONDecodeError:
                return None
        return None

    def set(self, key: str, payload: dict):
        """캐시 데이터를 DB에 저장(갱신)합니다."""
        now = time.time()
        entry = dict(payload)
        entry["timestamp"] = now
        serialized = json.dumps(entry, ensure_ascii=False)

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO api_cache (cache_key, payload_json, timestamp)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    timestamp = excluded.timestamp
                """,
                (key, serialized, now),
            )

    @tasks.loop(minutes=10)
    async def clean_cache_task(self):
        """10분마다 30분(1800초)이 지난 오래된 캐시 항목을 정리합니다."""
        cutoff = time.time() - 1800
        try:
            with self.conn:
                cur = self.conn.execute("DELETE FROM api_cache WHERE timestamp < ?", (cutoff,))
                deleted = cur.rowcount
            if deleted and deleted > 0:
                print(f"🧹 캐시 정리 완료: 만료된 {deleted}개의 항목 삭제됨.")
        except Exception as e:
            print(f"❌ 캐시 정리 중 오류 발생: {e}")


async def setup(bot):
    await bot.add_cog(CacheManager(bot))