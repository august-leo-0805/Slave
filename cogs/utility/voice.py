
import json
import os
from pathlib import Path
import sqlite3
import time
import discord
from discord import app_commands
from discord.ext import commands


class Voice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = data_dir / "temp_channels.db"
        self.legacy_json_path = data_dir / "temp_channels.json"

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self._migrate_json_if_needed()

    def cog_unload(self):
        if self.conn:
            self.conn.close()

    async def cog_load(self):
        self.bot.loop.create_task(self._cleanup_stale_channels())

    def _build_voice_log_embed(
        self,
        title: str,
        description: str,
        fields: list[dict] | None = None,
        color: int = 0x808080,
    ) -> discord.Embed:
        """임시 음성 채널 로그용 신형 임베드를 구성합니다."""
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        for field in fields or []:
            embed.add_field(
                name=field["name"],
                value=field["value"],
                inline=field.get("inline", False),
            )
        return embed

    def _init_db(self):
        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS temp_channels (
                    channel_id INTEGER PRIMARY KEY,
                    guild_id TEXT NOT NULL,
                    creator_id INTEGER NOT NULL,
                    category_id INTEGER,
                    created_at REAL NOT NULL
                )
            """)
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_temp_channels_guild ON temp_channels(guild_id);")

    def _migrate_json_if_needed(self):
        """기존 data/temp_channels.json이 있으면 DB로 1회 이관합니다."""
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
            for g_id, channels in data.items():
                if not isinstance(channels, dict):
                    continue
                for ch_id, u_id in channels.items():
                    try:
                        self.conn.execute(
                            """
                            INSERT OR IGNORE INTO temp_channels (channel_id, guild_id, creator_id, category_id, created_at)
                            VALUES (?, ?, ?, NULL, ?)
                            """,
                            (int(ch_id), str(g_id), int(u_id), now),
                        )
                    except (ValueError, TypeError):
                        continue

        backup_path = self.legacy_json_path.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.legacy_json_path, backup_path)

    def _register_temp_channel(self, guild_id: int, channel_id: int, creator_id: int, category_id: int | None):
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO temp_channels (channel_id, guild_id, creator_id, category_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (channel_id, str(guild_id), creator_id, category_id, time.time()),
            )

    def _remove_temp_channel(self, channel_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM temp_channels WHERE channel_id = ?", (channel_id,))

    def _get_creator_id(self, guild_id: int, channel_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT creator_id FROM temp_channels WHERE guild_id = ? AND channel_id = ?",
            (str(guild_id), channel_id),
        ).fetchone()
        return int(row["creator_id"]) if row else None

    async def _cleanup_stale_channels(self):
        """봇 준비 후 DB에 기록된 임시 채널 중 이미 삭제되었거나 비어 있는 채널을 정리합니다."""
        await self.bot.wait_until_ready()
        rows = self.conn.execute("SELECT channel_id, guild_id FROM temp_channels").fetchall()

        for row in rows:
            channel_id = int(row["channel_id"])
            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                continue

            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                self._remove_temp_channel(channel_id)
                continue

            if len(channel.members) == 0:
                try:
                    await channel.delete(reason="봇 재시작 후 빈 임시 음성 채널 정리")
                except discord.HTTPException:
                    pass
                self._remove_temp_channel(channel_id)

    async def log_event(self, guild: discord.Guild, embed: discord.Embed):
        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(guild, embed, type="server")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot or not member.guild:
            return

        settings = self.bot.get_cog("Settings")
        if not settings:
            return

        guild = member.guild
        server_data = settings.get_server_data(guild)
        create_channel_id = server_data.get("create_voice_channel_id")

        if after.channel and after.channel.id == create_channel_id:
            category = after.channel.category
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(connect=True),
                member: discord.PermissionOverwrite(
                    manage_channels=True,
                    move_members=True,
                    mute_members=True,
                ),
            }

            try:
                new_channel = await guild.create_voice_channel(
                    name=f"🎙️ {member.display_name}의 음성채널",
                    category=category,
                    overwrites=overwrites,
                )
            except discord.Forbidden:
                return

            self._register_temp_channel(
                guild_id=guild.id,
                channel_id=new_channel.id,
                creator_id=member.id,
                category_id=category.id if category else None,
            )

            try:
                await member.move_to(new_channel)
            except discord.HTTPException:
                pass

            embed = self._build_voice_log_embed(
                title="🔨 음성 채널 생성",
                description=f"**방장:** {member.mention} ({member})\n**채널:** {new_channel.mention}",
            )
            await self.log_event(guild, embed)

        if before.channel and before.channel.id != create_channel_id:
            creator_id = self._get_creator_id(guild.id, before.channel.id)
            if creator_id and len(before.channel.members) == 0:
                chn_name = before.channel.name
                creator = guild.get_member(creator_id)
                creator_text = f"<@{creator_id}>" if not creator else f"{creator.mention} ({creator})"

                try:
                    await before.channel.delete(reason="임시 음성 채널에 남은 인원이 없음")
                    self._remove_temp_channel(before.channel.id)

                    embed = self._build_voice_log_embed(
                        title="🧹 빈 채널이 되어 자동으로 삭제되었습니다.",
                        description=f"**방장:** {creator_text}\n**채널명:** `{chn_name}`",
                    )
                    await self.log_event(guild, embed)
                except discord.NotFound:
                    self._remove_temp_channel(before.channel.id)
                except discord.Forbidden:
                    pass

    @app_commands.command(name="named", description="자신이 방장인 임시 음성 채널의 이름을 변경합니다.")
    @app_commands.describe(new_name="변경할 채널 이름")
    async def change_name(self, interaction: discord.Interaction, new_name: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 먼저 변경할 음성 채널에 입장해 주세요.", ephemeral=True)

        voice_channel = interaction.user.voice.channel
        creator_id = self._get_creator_id(interaction.guild.id, voice_channel.id)

        if not creator_id:
            return await interaction.response.send_message("❌ 이 채널은 이름을 변경할 수 있는 임시 채널이 아닙니다.", ephemeral=True)
        if creator_id != interaction.user.id:
            return await interaction.response.send_message("❌ 방장만 채널 이름을 변경할 수 있습니다.", ephemeral=True)

        cleaned_name = new_name.strip()
        if not cleaned_name or len(cleaned_name) > 100:
            return await interaction.response.send_message("❌ 채널 이름은 1자 이상 100자 이하로 입력해 주세요.", ephemeral=True)

        old_name = voice_channel.name
        await voice_channel.edit(name=cleaned_name)
        await interaction.response.send_message(f"✅ 음성 채널 이름이 `{cleaned_name}`(으)로 변경되었습니다.", ephemeral=True)

        embed = self._build_voice_log_embed(
            title="✏️ 채널 이름 변경",
            description=f"**변경자:** {interaction.user.mention}\n**채널:** {voice_channel.mention}",
            fields=[
                {"name": "변경 전", "value": f"`{old_name}`", "inline": True},
                {"name": "변경 후", "value": f"`{cleaned_name}`", "inline": True},
            ],
        )
        await self.log_event(interaction.guild, embed)

    @app_commands.command(name="limit", description="자신이 방장인 임시 음성 채널의 인원 제한을 변경합니다. (0은 무제한)")
    @app_commands.describe(limit="설정할 인원 수 (0 ~ 99)")
    async def change_limit(self, interaction: discord.Interaction, limit: int):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 먼저 변경할 음성 채널에 입장해 주세요.", ephemeral=True)

        voice_channel = interaction.user.voice.channel
        creator_id = self._get_creator_id(interaction.guild.id, voice_channel.id)

        if not creator_id:
            return await interaction.response.send_message("❌ 이 채널은 인원을 변경할 수 있는 임시 채널이 아닙니다.", ephemeral=True)
        if creator_id != interaction.user.id:
            return await interaction.response.send_message("❌ 방장만 인원 제한을 변경할 수 있습니다.", ephemeral=True)
        if limit < 0 or limit > 99:
            return await interaction.response.send_message("❌ 인원 제한은 0(무제한)에서 99명 사이로 설정해 주세요.", ephemeral=True)

        old_limit = voice_channel.user_limit
        old_limit_text = "무제한" if old_limit == 0 else f"{old_limit}명"

        await voice_channel.edit(user_limit=limit)
        limit_text = "무제한" if limit == 0 else f"{limit}명"
        await interaction.response.send_message(f"✅ 음성 채널 인원 제한이 `{limit_text}`(으)로 변경되었습니다.", ephemeral=True)

        embed = self._build_voice_log_embed(
            title="👥 임시 채널 인원 설정 변경",
            description=f"**변경자:** {interaction.user.mention}\n**채널:** {voice_channel.mention}",
            fields=[
                {"name": "변경 전", "value": f"`{old_limit_text}`", "inline": True},
                {"name": "변경 후", "value": f"`{limit_text}`", "inline": True},
            ],
        )
        await self.log_event(interaction.guild, embed)


async def setup(bot):
    await bot.add_cog(Voice(bot))