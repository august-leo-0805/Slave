import json
import os
from pathlib import Path
import time
from discord.ext import commands, tasks


class CacheManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        self.data_dir = base_path / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # 임시 파일 저장 폴더 (data/temp_log_files - 로그 첨부파일 및 티켓 백업 공용)
        self.temp_files_dir = self.data_dir / "temp_log_files"
        self.temp_files_dir.mkdir(parents=True, exist_ok=True)

        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self.legacy_json_path = self.data_dir / "tracking.json"

        self._init_db()
        self._migrate_json_if_needed()

        if not self.clean_cache_task.is_running():
            self.clean_cache_task.start()

    def cog_unload(self):
        self.clean_cache_task.stop()

    def _init_db(self):
        with self.conn:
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

            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS log_attachments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    author_id INTEGER NOT NULL,
                    action_type TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
            """)
            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_log_attachments_expires
                ON log_attachments (expires_at)
            """)
            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_log_attachments_message
                ON log_attachments (message_id)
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

    def register_log_file(self, guild_id: int, channel_id: int, message_id: int, author_id: int, action_type: str, filename: str, filepath: Path | str, ttl_seconds: int = 72 * 3600):
        """저장된 임시 파일의 메타데이터를 DB에 등록합니다."""
        now = time.time()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO log_attachments
                (guild_id, channel_id, message_id, author_id, action_type, filename, file_path, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (guild_id, channel_id, message_id, author_id, action_type, filename, str(filepath), now, now + ttl_seconds),
            )

    def save_ticket_backup(self, guild_id: int, channel_id: int, channel_name: str, transcript_text: str, retention_days: int = 7) -> Path:
        """티켓 대화 내역을 디스크(.txt)에 저장하고 만료 시간(기본 7일)을 DB에 등록합니다."""
        now = int(time.time())
        safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in channel_name)
        filename = f"{now}_{guild_id}_{safe_name}_transcript.txt"
        save_path = self.temp_files_dir / filename

        with open(save_path, "w", encoding="utf-8") as f:
            f.write(transcript_text)

        self.register_log_file(
            guild_id=guild_id,
            channel_id=channel_id,
            message_id=0,
            author_id=0,
            action_type="ticket_transcript",
            filename=f"{safe_name}_transcript.txt",
            filepath=save_path,
            ttl_seconds=retention_days * 86400,
        )
        return save_path

    def get_log_files_by_message(self, message_id: int) -> list[dict]:
        """메시지 ID로 아직 만료되지 않은 첨부파일 목록을 조회합니다."""
        now = time.time()
        rows = self.conn.execute(
            """
            SELECT * FROM log_attachments
            WHERE message_id = ? AND expires_at > ?
            ORDER BY id ASC
            """,
            (message_id, now),
        ).fetchall()
        return [dict(r) for r in rows]

    @tasks.loop(minutes=10)
    async def clean_cache_task(self):
        """10분마다 만료된 API 캐시(30분)와 임시 파일(로그 72시간 / 티켓 백업 7일)을 정리합니다."""
        now = time.time()
        api_cutoff = now - 1800

        try:
            with self.conn:
                cur = self.conn.execute("DELETE FROM api_cache WHERE timestamp < ?", (api_cutoff,))
                deleted_cache = cur.rowcount

            expired_files = self.conn.execute(
                "SELECT id, file_path FROM log_attachments WHERE expires_at < ?",
                (now,),
            ).fetchall()

            deleted_files = 0
            if expired_files:
                expired_ids = []
                for row in expired_files:
                    fpath = Path(row["file_path"])
                    try:
                        if fpath.exists():
                            fpath.unlink()
                        expired_ids.append((row["id"],))
                        deleted_files += 1
                    except OSError:
                        pass

                if expired_ids:
                    with self.conn:
                        self.conn.executemany("DELETE FROM log_attachments WHERE id = ?", expired_ids)

            if (deleted_cache and deleted_cache > 0) or deleted_files > 0:
                print(f"🧹 정리 완료: 만료된 캐시 {deleted_cache}개, 임시 파일 {deleted_files}개 삭제됨.")
        except Exception as e:
            print(f"❌ 캐시/파일 정리 중 오류 발생: {e}")


async def setup(bot):
    await bot.add_cog(CacheManager(bot))