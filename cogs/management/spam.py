from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import discord
from discord.ext import commands, tasks


class Spam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = data_dir / "spam_bans.db"
        self.legacy_json_path = data_dir / "spam_ban.json"

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self._migrate_json_if_needed()

        self.check_temp_bans.start()

    def cog_unload(self):
        self.check_temp_bans.cancel()
        if self.conn:
            self.conn.close()

    def _build_punish_embed(self, title: str, description: str, unban_or_end_timestamp: int, thumbnail_url: str | None = None, color: int = 0x808080) -> discord.Embed:
        """스팸/멘션 처벌 로그용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color)
        if thumbnail_url:
            embed.set_thumbnail(url=thumbnail_url)
        embed.add_field(name="해제 예정 시간", value=f"<t:{unban_or_end_timestamp}:F>", inline=False)
        return embed

    def _init_db(self):
        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS spam_temp_bans (
                    guild_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    unban_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                )
            """)
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_spam_bans_unban_at ON spam_temp_bans(unban_at);")

    def _migrate_json_if_needed(self):
        """기존 data/spam_ban.json이 있으면 DB로 1회 이관합니다."""
        if not self.legacy_json_path.exists():
            return
        try:
            with open(self.legacy_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return

        if not isinstance(data, dict) or not data:
            return

        now = datetime.now(timezone.utc).timestamp()
        with self.conn:
            for guild_id_str, users in data.items():
                if not isinstance(users, dict):
                    continue
                for user_id_str, unban_time in users.items():
                    try:
                        self.conn.execute(
                            """
                            INSERT OR REPLACE INTO spam_temp_bans (guild_id, user_id, unban_at, created_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (str(guild_id_str), int(user_id_str), float(unban_time), now),
                        )
                    except (ValueError, TypeError):
                        continue

        backup_path = self.legacy_json_path.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.legacy_json_path, backup_path)

    def _upsert_temp_ban(self, guild_id: int, user_id: int, unban_timestamp: float):
        now = datetime.now(timezone.utc).timestamp()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO spam_temp_bans (guild_id, user_id, unban_at, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    unban_at = excluded.unban_at
                """,
                (str(guild_id), user_id, unban_timestamp, now),
            )

    def _remove_temp_ban(self, guild_id: int, user_id: int):
        with self.conn:
            self.conn.execute(
                "DELETE FROM spam_temp_bans WHERE guild_id = ? AND user_id = ?",
                (str(guild_id), user_id),
            )

    @tasks.loop(seconds=10.0)
    async def check_temp_bans(self):
        """주기적으로 임시 밴 해제 시간이 된 유저를 확인하고 차단을 해제합니다."""
        await self.bot.wait_until_ready()
        now = datetime.now(timezone.utc).timestamp()

        rows = self.conn.execute(
            "SELECT guild_id, user_id FROM spam_temp_bans WHERE unban_at <= ?",
            (now,),
        ).fetchall()

        for row in rows:
            guild_id = int(row["guild_id"])
            user_id = int(row["user_id"])
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue

            try:
                await guild.unban(discord.Object(id=user_id), reason="스팸 필터 임시 밴 만료")
                self._remove_temp_ban(guild_id, user_id)
            except discord.NotFound:
                self._remove_temp_ban(guild_id, user_id)
            except discord.Forbidden:
                print(f"[SpamFilter] 권한 부족으로 {user_id}의 밴을 해제하지 못했습니다.")
            except Exception as e:
                print(f"[SpamFilter] 밴 해제 중 오류 발생: {e}")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        settings = self.bot.get_cog("Settings")
        logger = self.bot.get_cog("Logger")
        if not settings:
            return

        server_data = settings.get_server_data(message.guild)
        spam_channel_id = server_data.get("spam_filter_channel_id")

        if message.author.guild_permissions.administrator:
            return

        if spam_channel_id and message.channel.id == spam_channel_id:
            guild = message.guild
            member = message.author

            try:
                await message.delete()
            except discord.HTTPException:
                pass

            unban_time = datetime.now(timezone.utc) + timedelta(days=1)
            unban_timestamp = unban_time.timestamp()

            try:
                await guild.ban(member, reason="스팸 메시지 작성 (1일 임시 밴)", delete_message_days=1)
                self._upsert_temp_ban(guild.id, member.id, unban_timestamp)

                if logger:
                    embed = self._build_punish_embed(
                        title="🔨 임시 밴 처벌",
                        description=(
                            f"**대상:** {member.mention} ({member})\n"
                            "**사유:** 스팸 메시지 작성\n"
                            "**기간:** 1일 (24시간)"
                        ),
                        unban_or_end_timestamp=int(unban_timestamp),
                        thumbnail_url=member.display_avatar.url if member.display_avatar else None,
                    )
                    await logger.send_log(guild, embed, type="punish")
            except discord.Forbidden:
                print(f"[SpamFilter] 권한이 부족하여 밴을 수행할 수 없습니다: {member}")
            return

        if message.mention_everyone:
            guild = message.guild
            member = message.author

            try:
                await message.delete()
            except discord.HTTPException:
                pass

            duration = timedelta(hours=1)
            timeout_until = datetime.now(timezone.utc) + duration

            try:
                await member.timeout(duration, reason="전체 멘션 금지 위반")

                if logger:
                    embed = self._build_punish_embed(
                        title="🔇 타임아웃 처벌",
                        description=(
                            f"**대상:** {member.mention} ({member})\n"
                            "**사유:** @everyone / @here 멘션\n"
                            "**기간:** 1시간"
                        ),
                        unban_or_end_timestamp=int(timeout_until.timestamp()),
                        thumbnail_url=member.display_avatar.url if member.display_avatar else None,
                    )
                    await logger.send_log(guild, embed, type="punish")
            except discord.Forbidden:
                print(f"[SpamFilter] 권한이 부족하여 타임아웃을 수행할 수 없습니다: {member}")
            except Exception as e:
                print(f"[SpamFilter] 타임아웃 중 오류 발생: {e}")


# async def setup(bot):
#     await bot.add_cog(Spam(bot))