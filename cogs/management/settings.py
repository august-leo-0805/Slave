import json
import os
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands


class Settings(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self.legacy_json_path = data_dir / "config.json"

        self._init_db()
        self._migrate_json_if_needed()

    def _build_setting_embed(self, description: str | None = None, title: str | None = None, color: int = 0x808080, fields: list[dict] | None = None, footer_text: str | None = None) -> discord.Embed:
        """설정/초기화/현황 확인용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        for field in fields or []:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        if footer_text:
            embed.set_footer(text=footer_text)
        return embed

    def _init_db(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild_id TEXT PRIMARY KEY,
                    server_name TEXT,
                    owner_id INTEGER,
                    owner_name TEXT,
                    spam_filter_channel_id INTEGER,
                    create_voice_channel_id INTEGER,
                    server_log_channel_id INTEGER,
                    punish_log_channel_id INTEGER,
                    ticket_log_channel_id INTEGER,
                    command_channel_id INTEGER,
                    emoji_command_channel_id INTEGER,
                    ticket_panel_channel_id INTEGER,
                    ticket_panel_msg_id INTEGER,
                    ticket_count INTEGER NOT NULL DEFAULT 0
                )
            """)
            existing_cols = {
                row["name"]
                for row in self.conn.execute("PRAGMA table_info(guild_settings)").fetchall()
            }
            new_columns = [
                "spam_filter_channel_id",
                "create_voice_channel_id",
                "emoji_command_channel_id",
                "twitch_alert_channel_id",
                "youtube_alert_channel_id",
            ]
            for col in new_columns:
                if col not in existing_cols:
                    self.conn.execute(f"ALTER TABLE guild_settings ADD COLUMN {col} INTEGER")

    def _migrate_json_if_needed(self):
        """기존 data/config.json이 있으면 DB로 1회 이관합니다."""
        if not self.legacy_json_path.exists():
            return
        try:
            with open(self.legacy_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return

        if not isinstance(data, dict) or not data:
            return

        with self.conn:
            for gid, cfg in data.items():
                if not isinstance(cfg, dict):
                    continue
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO guild_settings (
                        guild_id, server_name, owner_id, owner_name,
                        spam_filter_channel_id, create_voice_channel_id,
                        server_log_channel_id, punish_log_channel_id, ticket_log_channel_id,
                        command_channel_id, emoji_command_channel_id,
                        ticket_panel_channel_id, ticket_panel_msg_id, ticket_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(gid),
                        cfg.get("server_name"),
                        cfg.get("owner_id"),
                        cfg.get("owner_name"),
                        cfg.get("spam_filter_channel_id"),
                        cfg.get("create_voice_channel_id"),
                        cfg.get("server_log_channel_id"),
                        cfg.get("punish_log_channel_id"),
                        cfg.get("ticket_log_channel_id"),
                        cfg.get("command_channel_id"),
                        cfg.get("emoji_command_channel_id"),
                        cfg.get("ticket_panel_channel_id"),
                        cfg.get("ticket_panel_msg_id"),
                        int(cfg.get("ticket_count") or 0),
                    ),
                )

        backup_path = self.legacy_json_path.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.legacy_json_path, backup_path)

    def get_server_data(self, guild: discord.Guild) -> dict:
        """서버별 데이터 딕셔너리를 반환하며, 없을 경우 DB에 초기화합니다."""
        gid = str(guild.id)
        cur = self.conn.cursor()
        row = cur.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (gid,)).fetchone()

        if row is None:
            default_data = {
                "server_name": guild.name,
                "owner_id": guild.owner_id,
                "owner_name": str(guild.owner),
                "spam_filter_channel_id": None,
                "create_voice_channel_id": None,
                "server_log_channel_id": None,
                "punish_log_channel_id": None,
                "ticket_log_channel_id": None,
                "command_channel_id": None,
                "emoji_command_channel_id": None,
                "twitch_alert_channel_id": None,
                "youtube_alert_channel_id": None,
                "ticket_panel_channel_id": None,
                "ticket_panel_msg_id": None,
                "ticket_count": 0,
            }
            with self.conn:
                self.conn.execute(
                    """
                    INSERT INTO guild_settings (
                        guild_id, server_name, owner_id, owner_name,
                        spam_filter_channel_id, create_voice_channel_id,
                        server_log_channel_id, punish_log_channel_id, ticket_log_channel_id,
                        command_channel_id, emoji_command_channel_id,
                        ticket_panel_channel_id, ticket_panel_msg_id, ticket_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gid,
                        default_data["server_name"],
                        default_data["owner_id"],
                        default_data["owner_name"],
                        default_data["spam_filter_channel_id"],
                        default_data["create_voice_channel_id"],
                        default_data["server_log_channel_id"],
                        default_data["punish_log_channel_id"],
                        default_data["ticket_log_channel_id"],
                        default_data["command_channel_id"],
                        default_data["emoji_command_channel_id"],
                        default_data["ticket_panel_channel_id"],
                        default_data["ticket_panel_msg_id"],
                        default_data["ticket_count"],
                    ),
                )
            return default_data

        data = {k: row[k] for k in row.keys() if k != "guild_id"}
        if data["server_name"] != guild.name:
            data["server_name"] = guild.name
            self.update_server_data(guild, {"server_name": guild.name})
        return data

    def update_server_data(self, guild: discord.Guild, updates: dict):
        """특정 컬럼들만 DB에 업데이트합니다."""
        if not updates:
            return

        gid = str(guild.id)
        if self.conn.execute("SELECT 1 FROM guild_settings WHERE guild_id = ?", (gid,)).fetchone() is None:
            self.get_server_data(guild)

        set_clause = ", ".join(f"{col} = ?" for col in updates.keys())
        params = list(updates.values()) + [gid]
        with self.conn:
            self.conn.execute(f"UPDATE guild_settings SET {set_clause} WHERE guild_id = ?", params)

    def increment_ticket_count(self, guild: discord.Guild) -> int:
        """티켓 번호를 원자적으로 1 증가시키고 새 번호를 반환합니다."""
        gid = str(guild.id)
        if self.conn.execute("SELECT 1 FROM guild_settings WHERE guild_id = ?", (gid,)).fetchone() is None:
            self.get_server_data(guild)

        with self.conn:
            row = self.conn.execute(
                """
                UPDATE guild_settings
                SET ticket_count = COALESCE(ticket_count, 0) + 1
                WHERE guild_id = ?
                RETURNING ticket_count
                """,
                (gid,),
            ).fetchone()
        return int(row["ticket_count"])

    def delete_server_data(self, guild: discord.Guild):
        """서버 설정을 DB에서 삭제합니다."""
        with self.conn:
            self.conn.execute("DELETE FROM guild_settings WHERE guild_id = ?", (str(guild.id),))

    async def delete_ticket_panel(self, guild: discord.Guild):
        """저장된 티켓 패널 메시지를 물리적으로 삭제합니다."""
        config = self.get_server_data(guild)
        msg_id = config.get("ticket_panel_msg_id")
        chn_id = config.get("ticket_panel_channel_id")

        if msg_id and chn_id:
            channel = self.bot.get_channel(chn_id)
            if not channel:
                try:
                    channel = await self.bot.fetch_channel(chn_id)
                except Exception:
                    return

            try:
                msg = await channel.fetch_message(msg_id)
                await msg.delete()
            except discord.NotFound:
                pass
            except Exception as e:
                print(f"패널 삭제 오류: {e}")

    async def role_panel_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        """RolePanel Cog에서 현재 서버의 역할 패널 목록을 가져와 자동완성으로 제공합니다."""
        role_cog = self.bot.get_cog("RolePanel")
        if not role_cog or not interaction.guild:
            return []
        return await role_cog.panel_name_autocomplete(interaction, current)

    set_group = app_commands.Group(name="set", description="서버 설정을 구성합니다.", default_permissions=discord.Permissions(administrator=True))

    @set_group.command(name="log", description="로그 채널을 설정합니다.")
    @app_commands.choices(target=[
        app_commands.Choice(name="server (서버 로그)", value="server"),
        app_commands.Choice(name="punish (처벌 로그)", value="punish"),
        app_commands.Choice(name="ticket (티켓 로그)", value="ticket"),
    ])
    @app_commands.describe(target="설정할 로그 종류", channel="기록할 텍스트 채널 (생략 시 현재 채널)")
    async def set_log(self, interaction: discord.Interaction, target: str, channel: discord.TextChannel = None):
        log_map = {
            "server": "server_log_channel_id",
            "punish": "punish_log_channel_id",
            "ticket": "ticket_log_channel_id",
        }
        self.get_server_data(interaction.guild)
        target_channel = channel or interaction.channel
        self.update_server_data(interaction.guild, {log_map[target]: target_channel.id})

        embed = self._build_setting_embed(title=f"✅ Log - {target.upper()} 채널 설정", description=f"{target.upper()} 채널이 {target_channel.mention}로 설정되었습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @set_group.command(name="command", description="봇 명령어 전용 채널 또는 티켓 패널을 설정합니다.")
    @app_commands.choices(target=[
        app_commands.Choice(name="bot (일반 봇 명령어)", value="bot"),
        app_commands.Choice(name="emoji (이모지 명령어)", value="emoji"),
        app_commands.Choice(name="ticket (티켓 패널 생성)", value="ticket"),
    ])
    @app_commands.describe(target="설정할 명령어/패널 카테고리", channel="사용할 텍스트 채널 (생략 시 현재 채널)")
    async def set_command(self, interaction: discord.Interaction, target: str, channel: discord.TextChannel = None):
        self.get_server_data(interaction.guild)
        target_channel = channel or interaction.channel

        if target == "ticket":
            ticket_cog = self.bot.get_cog("Ticket")
            if ticket_cog:
                await interaction.response.defer(ephemeral=True)
                await self.delete_ticket_panel(interaction.guild)
                panel_msg = await ticket_cog.send_ticket_panel(target_channel)
                if panel_msg:
                    self.update_server_data(
                        interaction.guild,
                        {
                            "ticket_panel_channel_id": target_channel.id,
                            "ticket_panel_msg_id": panel_msg.id,
                        },
                    )
                    embed = self._build_setting_embed(title="✅ TICKET 채널 생성", description=f"**TICKET** 채널이 {target_channel.mention}로 설정되었으며, 티켓 패널이 생성되었습니다.")
                    return await interaction.followup.send(embed=embed)
                else:
                    embed = self._build_setting_embed(description="❌ 티켓 패널 메시지 생성에 실패했습니다.")
                    return await interaction.followup.send(embed=embed)
            else:
                embed = self._build_setting_embed(description="❌ Ticket Cog가 로드되지 않아 패널을 생성할 수 없습니다.")
                return await interaction.response.send_message(embed=embed, ephemeral=True)

        cmd_map = {
            "bot": "command_channel_id",
            "emoji": "emoji_command_channel_id",
        }
        if target in cmd_map:
            self.update_server_data(interaction.guild, {cmd_map[target]: target_channel.id})
            embed = self._build_setting_embed(title=f"✅ COMMAND - {target.upper()} 채널 설정", description=f"{target.upper()} 채널이 {target_channel.mention}로 설정되었습니다.")
            await interaction.response.send_message(embed=embed, ephemeral=True)

    @set_group.command(name="role", description="자동 역할 선택 패널을 생성(또는 위치/제목 수정)합니다.")
    @app_commands.describe(
        name="패널 식별 이름 (예: 게임, 알림, 성별)",
        title="패널 임베드 제목 (예: 🎮 게임 역할 선택)",
        description="패널 상단 안내 문구 (선택사항)",
        channel="패널을 생성할 텍스트 채널 (생략 시 현재 채널)",
    )
    async def set_role_panel(
        self,
        interaction: discord.Interaction,
        name: str,
        title: str,
        description: str | None = None,
        channel: discord.TextChannel | None = None,
    ):
        role_cog = self.bot.get_cog("RolePanel")
        if not role_cog:
            embed = self._build_setting_embed(description="❌ RolePanel Cog가 로드되지 않아 패널을 생성할 수 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            embed = self._build_setting_embed(description="❌ 텍스트 채널만 지정할 수 있습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        success, result_msg = await role_cog.create_or_update_panel(
            guild=interaction.guild,
            panel_name=name,
            title=title,
            description=description,
            target_channel=target_channel,
        )
        embed = self._build_setting_embed(
            title="✅ ROLE 패널 설정" if success else None,
            description=result_msg,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @set_group.command(name="spam", description="스팸 필터 채널을 설정합니다.")
    @app_commands.describe(channel="스팸을 감지할 텍스트 채널 (생략 시 현재 채널)")
    async def set_spam(self, interaction: discord.Interaction, channel: discord.TextChannel = None):
        self.get_server_data(interaction.guild)
        target_channel = channel or interaction.channel
        self.update_server_data(interaction.guild, {"spam_filter_channel_id": target_channel.id})

        embed = self._build_setting_embed(title="✅ SPAM FILTER 채널 설정", description=f"SPAM FILTER 채널이 {target_channel.mention}로 설정되었습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @set_group.command(name="voice", description="음성 채널 생성(방 만들기)용 음성 채널을 설정합니다.")
    @app_commands.describe(voice_channel="유저가 들어가면 방이 생성되는 대상 음성 채널")
    async def set_voice(self, interaction: discord.Interaction, voice_channel: discord.VoiceChannel):
        self.get_server_data(interaction.guild)
        self.update_server_data(interaction.guild, {"create_voice_channel_id": voice_channel.id})

        embed = self._build_setting_embed(title="✅ VOICE CREATOR 채널 설정", description=f"방 만들기 전용 음성 채널이 {voice_channel.mention} (`{voice_channel.id}`)로 지정되었습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @set_group.command(name="twitch", description="트위치 방송 시작 알림 채널을 설정합니다.")
    @app_commands.describe(channel="트위치 방송 알림을 받을 텍스트 채널 (생략 시 현재 채널)")
    async def set_twitch(self, interaction: discord.Interaction, channel: discord.TextChannel = None):
        self.get_server_data(interaction.guild)
        target_channel = channel or interaction.channel
        self.update_server_data(interaction.guild, {"twitch_alert_channel_id": target_channel.id})

        embed = self._build_setting_embed(
            title="✅ TWITCH ALERT 채널 설정",
            description=f"트위치 방송 알림 채널이 {target_channel.mention}로 설정되었습니다.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @set_group.command(name="youtube", description="유튜브 방송/업로드 알림 채널을 설정합니다.")
    @app_commands.describe(channel="유튜브 알림을 받을 텍스트 채널 (생략 시 현재 채널)")
    async def set_youtube(self, interaction: discord.Interaction, channel: discord.TextChannel = None):
        self.get_server_data(interaction.guild)
        target_channel = channel or interaction.channel
        self.update_server_data(interaction.guild, {"youtube_alert_channel_id": target_channel.id})

        embed = self._build_setting_embed(
            title="✅ YOUTUBE ALERT 채널 설정",
            description=f"유튜브 알림 채널이 {target_channel.mention}로 설정되었습니다.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    reset_group = app_commands.Group(name="reset", description="서버 설정을 초기화합니다.", default_permissions=discord.Permissions(administrator=True))

    @reset_group.command(name="all", description="서버의 모든 설정 및 패널을 초기화합니다.")
    async def reset_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.delete_ticket_panel(interaction.guild)

        role_cog = self.bot.get_cog("RolePanel")
        if role_cog:
            await role_cog.delete_all_panels(interaction.guild)

        self.delete_server_data(interaction.guild)

        embed = self._build_setting_embed(description="✅ 모든 설정 및 패널이 초기화되었습니다.")
        await interaction.followup.send(embed=embed)

    @reset_group.command(name="log", description="특정 로그 설정을 제거합니다.")
    @app_commands.choices(target=[
        app_commands.Choice(name="server", value="server"),
        app_commands.Choice(name="punish", value="punish"),
        app_commands.Choice(name="ticket", value="ticket"),
    ])
    async def reset_log(self, interaction: discord.Interaction, target: str):
        log_map = {
            "server": "server_log_channel_id",
            "punish": "punish_log_channel_id",
            "ticket": "ticket_log_channel_id",
        }
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur and target in log_map:
            self.update_server_data(interaction.guild, {log_map[target]: None})
            embed = self._build_setting_embed(description=f"✅ **LOG -> {target.upper()}** 설정이 제거되었습니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없거나 올바르지 않습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @reset_group.command(name="command", description="특정 명령어 채널 또는 티켓 패널 설정을 제거합니다.")
    @app_commands.choices(target=[
        app_commands.Choice(name="bot", value="bot"),
        app_commands.Choice(name="emoji", value="emoji"),
        app_commands.Choice(name="ticket", value="ticket"),
    ])
    async def reset_command(self, interaction: discord.Interaction, target: str):
        cmd_map = {
            "bot": "command_channel_id",
            "emoji": "emoji_command_channel_id",
        }
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur:
            if target == "ticket":
                await interaction.response.defer(ephemeral=True)
                await self.delete_ticket_panel(interaction.guild)
                self.update_server_data(
                    interaction.guild,
                    {
                        "ticket_panel_channel_id": None,
                        "ticket_panel_msg_id": None,
                    },
                )
                embed = self._build_setting_embed(description="✅ **COMMAND - TICKET** 설정 및 티켓 패널이 제거되었습니다.")
                return await interaction.followup.send(embed=embed)
            elif target in cmd_map:
                self.update_server_data(interaction.guild, {cmd_map[target]: None})
                embed = self._build_setting_embed(description=f"✅ **COMMAND - {target.upper()}** 설정이 제거되었습니다.")
            else:
                embed = self._build_setting_embed(description="❌ 올바르지 않은 대상입니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @reset_group.command(name="role", description="특정 자동 역할 패널을 삭제합니다.")
    @app_commands.describe(
        name="삭제할 역할 패널 이름",
        delete_roles="이 패널에 연결된 서버 역할들도 함께 삭제할지 여부 (기본: False)",
    )
    @app_commands.autocomplete(name=role_panel_autocomplete)
    async def reset_role_panel(self, interaction: discord.Interaction, name: str, delete_roles: bool = False):
        role_cog = self.bot.get_cog("RolePanel")
        if not role_cog:
            embed = self._build_setting_embed(description="❌ RolePanel Cog가 로드되지 않았습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        success, result_msg = await role_cog.delete_panel(
            guild=interaction.guild,
            panel_name=name,
            delete_roles=delete_roles,
        )
        embed = self._build_setting_embed(description=result_msg)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @reset_group.command(name="spam", description="스팸 필터 채널 설정을 제거합니다.")
    async def reset_spam(self, interaction: discord.Interaction):
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur:
            self.update_server_data(interaction.guild, {"spam_filter_channel_id": None})
            embed = self._build_setting_embed(description="✅ **SPAM FILTER** 설정이 제거되었습니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @reset_group.command(name="voice", description="음성 채널 생성 설정을 제거합니다.")
    async def reset_voice(self, interaction: discord.Interaction):
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur:
            self.update_server_data(interaction.guild, {"create_voice_channel_id": None})
            embed = self._build_setting_embed(description="✅ **VOICE CREATOR** 설정이 제거되었습니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @reset_group.command(name="twitch", description="트위치 방송 알림 채널 설정을 제거합니다.")
    async def reset_twitch(self, interaction: discord.Interaction):
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur:
            self.update_server_data(interaction.guild, {"twitch_alert_channel_id": None})
            embed = self._build_setting_embed(description="✅ **TWITCH ALERT** 설정이 제거되었습니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @reset_group.command(name="youtube", description="유튜브 알림 채널 설정을 제거합니다.")
    async def reset_youtube(self, interaction: discord.Interaction):
        cur = self.conn.execute(
            "SELECT 1 FROM guild_settings WHERE guild_id = ?",
            (str(interaction.guild.id),),
        ).fetchone()
        if cur:
            self.update_server_data(interaction.guild, {"youtube_alert_channel_id": None})
            embed = self._build_setting_embed(description="✅ **YOUTUBE ALERT** 설정이 제거되었습니다.")
        else:
            embed = self._build_setting_embed(description="❌ 설정된 데이터가 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    def _format_channel(self, guild: discord.Guild, channel_id: int | None) -> str:
        """저장된 채널 ID를 보기 좋은 문자열로 변환합니다."""
        if not channel_id:
            return "미설정"
        channel = guild.get_channel(channel_id)
        if channel:
            return f"{channel.mention} (`{channel_id}`)"
        return f"알 수 없는 채널 (`{channel_id}`)"

    @app_commands.command(name="check", description="현재 서버에 DB로 저장된 채널 및 패널 설정을 확인합니다.")
    @app_commands.default_permissions(administrator=True)
    async def check_settings(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있는 명령어입니다.", ephemeral=True)
            return

        data = self.get_server_data(interaction.guild)

        log_text = "\n".join([
            f"• **서버 로그:** {self._format_channel(interaction.guild, data.get('server_log_channel_id'))}",
            f"• **처벌 로그:** {self._format_channel(interaction.guild, data.get('punish_log_channel_id'))}",
            f"• **티켓 로그:** {self._format_channel(interaction.guild, data.get('ticket_log_channel_id'))}",
        ])

        feature_text = "\n".join([
            f"• **스팸 필터 채널:** {self._format_channel(interaction.guild, data.get('spam_filter_channel_id'))}",
            f"• **음성 생성 채널:** {self._format_channel(interaction.guild, data.get('create_voice_channel_id'))}",
            f"• **트위치 알림 채널:** {self._format_channel(interaction.guild, data.get('twitch_alert_channel_id'))}",
            f"• **유튜브 알림 채널:** {self._format_channel(interaction.guild, data.get('youtube_alert_channel_id'))}",
        ])

        cmd_text = "\n".join([
            f"• **일반 명령어 채널:** {self._format_channel(interaction.guild, data.get('command_channel_id'))}",
            f"• **이모지 명령어 채널:** {self._format_channel(interaction.guild, data.get('emoji_command_channel_id'))}",
            f"• **티켓 패널 채널:** {self._format_channel(interaction.guild, data.get('ticket_panel_channel_id'))}",
            f"• **티켓 패널 메시지 ID:** `{data.get('ticket_panel_msg_id') or '미설정'}`",
        ])

        # RolePanel Cog에서 다중 역할 패널 현황 조회
        role_cog = self.bot.get_cog("RolePanel")
        role_lines = []
        if role_cog:
            for p in role_cog._get_guild_panels(interaction.guild.id):
                roles = role_cog._get_panel_roles(interaction.guild.id, p["panel_name"])
                role_lines.append(
                    f"• **{p['panel_name']}** ({p['title']}): {self._format_channel(interaction.guild, int(p['channel_id']))} · 역할 {len(roles)}개"
                )
        role_panel_text = "\n".join(role_lines) if role_lines else "미설정"

        embed = self._build_setting_embed(
            title=f"📋 {interaction.guild.name} 채널 설정 현황",
            description=f"DB 경로: `{self.db_path.resolve()}`",
            fields=[
                {"name": "로그 채널", "value": log_text, "inline": False},
                {"name": "기능 채널", "value": feature_text, "inline": False},
                {"name": "명령어 및 티켓 패널", "value": cmd_text, "inline": False},
                {"name": "자동 역할 패널 목록", "value": role_panel_text, "inline": False},
            ],
            footer_text=f"Guild ID: {interaction.guild.id} | 누적 티켓: {data.get('ticket_count', 0)}",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Settings(bot))