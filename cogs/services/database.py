import os
import sqlite3
import threading
from pathlib import Path
from discord.ext import commands


LEGACY_DBS = [
    "config.db",
    "roles.db",
    "spam_bans.db",
    "user_accounts.db",
    "tracking.db",
    "temp_channels.db",
]


class DatabaseManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        self.data_dir = base_path / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "bot.db"
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA synchronous=NORMAL;")
            self.conn.execute("PRAGMA foreign_keys=ON;")

        self._migrate_legacy_dbs()

    def _migrate_legacy_dbs(self):
        """기존 개별 DB 파일이 존재할 경우 slave.db로 1회 자동 통합 후 .bak으로 백업합니다."""
        for db_name in LEGACY_DBS:
            src_path = self.data_dir / db_name
            if not src_path.exists():
                continue

            try:
                with self.conn:
                    self.conn.execute("ATTACH DATABASE ? AS src", (str(src_path),))
                    tables = self.conn.execute(
                        "SELECT name, sql FROM src.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()

                    for table_name, create_sql in tables:
                        if not create_sql:
                            continue
                        create_if_not_exists = create_sql.replace(
                            "CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1
                        )
                        self.conn.execute(create_if_not_exists)
                        self.conn.execute(
                            f"INSERT OR IGNORE INTO main.{table_name} SELECT * FROM src.{table_name}"
                        )

                    self.conn.execute("DETACH DATABASE src")

                backup_path = src_path.with_suffix(".db.bak")
                if not backup_path.exists():
                    os.replace(src_path, backup_path)
                print(f"✅ 기존 DB 통합 완료: {db_name} -> {self.db_path.name}")
            except Exception as e:
                print(f"⚠️ {db_name} 통합 중 오류 발생: {e}")

    def cog_unload(self):
        if self.conn:
            self.conn.close()


async def setup(bot):
    await bot.add_cog(DatabaseManager(bot))