import json
import os
from pathlib import Path
import time
import discord
from discord.ext import commands


class RenameChannelModal(discord.ui.Modal, title="음성 채널 이름 변경"):
    new_name = discord.ui.TextInput(
        label="새 채널 이름",
        placeholder="변경할 채널 이름을 입력하세요 (1~100자)",
        min_length=1,
        max_length=100,
    )

    def __init__(self, voice_cog: "Voice", channel: discord.VoiceChannel):
        super().__init__()
        self.voice_cog = voice_cog
        self.channel = channel
        self.new_name.default = channel.name

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.voice_cog._verify_owner(interaction, self.channel):
            return

        cleaned_name = self.new_name.value.strip()
        if not cleaned_name:
            return await interaction.response.send_message("❌ 올바른 채널 이름을 입력해 주세요.", ephemeral=True)

        old_name = self.channel.name
        try:
            await self.channel.edit(name=cleaned_name)
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 채널 이름을 변경할 권한이 없습니다.", ephemeral=True)

        await interaction.response.send_message(f"✅ 채널 이름이 `{cleaned_name}`(으)로 변경되었습니다.", ephemeral=True)
        await self.voice_cog._refresh_panel_message(self.channel)

        embed = self.voice_cog._build_voice_log_embed(
            title="✏️ 채널 이름 변경",
            description=f"**변경자:** {interaction.user.mention}\n**채널:** {self.channel.mention}",
            fields=[
                {"name": "변경 전", "value": f"`{old_name}`", "inline": True},
                {"name": "변경 후", "value": f"`{cleaned_name}`", "inline": True},
            ],
        )
        await self.voice_cog.log_event(interaction.guild, embed)


class LimitChannelModal(discord.ui.Modal, title="음성 채널 인원 제한 변경"):
    limit_input = discord.ui.TextInput(
        label="인원 제한 수 (0 ~ 99)",
        placeholder="0을 입력하면 무제한으로 설정됩니다.",
        min_length=1,
        max_length=2,
    )

    def __init__(self, voice_cog: "Voice", channel: discord.VoiceChannel):
        super().__init__()
        self.voice_cog = voice_cog
        self.channel = channel
        self.limit_input.default = str(channel.user_limit)

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.voice_cog._verify_owner(interaction, self.channel):
            return

        raw = self.limit_input.value.strip()
        if not raw.isdigit() or not (0 <= int(raw) <= 99):
            return await interaction.response.send_message("❌ 0에서 99 사이의 숫자만 입력해 주세요.", ephemeral=True)

        limit = int(raw)
        old_limit = self.channel.user_limit
        old_limit_text = "무제한" if old_limit == 0 else f"{old_limit}명"
        limit_text = "무제한" if limit == 0 else f"{limit}명"

        try:
            await self.channel.edit(user_limit=limit)
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 인원 제한을 변경할 권한이 없습니다.", ephemeral=True)

        await interaction.response.send_message(f"✅ 인원 제한이 `{limit_text}`(으)로 변경되었습니다.", ephemeral=True)
        await self.voice_cog._refresh_panel_message(self.channel)

        embed = self.voice_cog._build_voice_log_embed(
            title="👥 임시 채널 인원 설정 변경",
            description=f"**변경자:** {interaction.user.mention}\n**채널:** {self.channel.mention}",
            fields=[
                {"name": "변경 전", "value": f"`{old_limit_text}`", "inline": True},
                {"name": "변경 후", "value": f"`{limit_text}`", "inline": True},
            ],
        )
        await self.voice_cog.log_event(interaction.guild, embed)


class MemberActionSelect(discord.ui.Select):
    def __init__(self, voice_cog: "Voice", channel: discord.VoiceChannel, action: str, members: list[discord.Member]):
        self.voice_cog = voice_cog
        self.channel = channel
        self.action = action  # "kick" 또는 "transfer"

        placeholder = "추방할 유저를 선택하세요..." if action == "kick" else "방장을 위임할 유저를 선택하세요..."
        options = [
            discord.SelectOption(
                label=m.display_name[:100],
                description=f"@{m.name}"[:100],
                value=str(m.id),
            )
            for m in members[:25]
        ]
        super().__init__(placeholder=placeholder, min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if not await self.voice_cog._verify_owner(interaction, self.channel):
            return

        target_id = int(self.values[0])
        target = interaction.guild.get_member(target_id)

        if not target or not target.voice or target.voice.channel != self.channel:
            return await interaction.response.edit_message(content="❌ 대상 유저가 이미 채널을 나갔습니다.", view=None)

        if self.action == "kick":
            try:
                await target.move_to(None, reason=f"임시 음성 채널 방장({interaction.user})에 의한 추방")
                await self.channel.set_permissions(target, connect=False)
            except discord.Forbidden:
                return await interaction.response.edit_message(content="❌ 유저를 추방할 권한이 없습니다.", view=None)

            await interaction.response.edit_message(content=f"👢 {target.mention} 님을 채널에서 추방했습니다.", view=None)

            try:
                await self.channel.send(f"👢 방장에 의해 {target.mention} 님이 채널에서 추방되었습니다.")
            except discord.Forbidden:
                pass

            embed = self.voice_cog._build_voice_log_embed(
                title="👢 임시 채널 유저 추방",
                description=f"**방장:** {interaction.user.mention}\n**대상:** {target.mention}\n**채널:** {self.channel.mention}",
            )
            await self.voice_cog.log_event(interaction.guild, embed)

        elif self.action == "transfer":
            self.voice_cog._update_creator_id(self.channel.id, target.id)
            try:
                await self.channel.set_permissions(interaction.user, overwrite=None)
                await self.channel.set_permissions(target, connect=True, manage_channels=True, move_members=True, mute_members=True)
            except discord.Forbidden:
                pass

            await interaction.response.edit_message(content=f"👑 {target.mention} 님에게 방장 권한을 위임했습니다.", view=None)
            await self.voice_cog._refresh_panel_message(self.channel, owner=target)

            try:
                await self.channel.send(f"👑 {interaction.user.mention} 님이 {target.mention} 님에게 방장을 위임했습니다.")
            except discord.Forbidden:
                pass

            embed = self.voice_cog._build_voice_log_embed(
                title="👑 임시 채널 방장 위임",
                description=f"**이전 방장:** {interaction.user.mention}\n**새 방장:** {target.mention}\n**채널:** {self.channel.mention}",
            )
            await self.voice_cog.log_event(interaction.guild, embed)


class MemberSelectView(discord.ui.View):
    def __init__(self, voice_cog: "Voice", channel: discord.VoiceChannel, action: str, members: list[discord.Member]):
        super().__init__(timeout=60)
        self.add_item(MemberActionSelect(voice_cog, channel, action, members))


class VoiceControlView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    def _get_voice_cog(self) -> "Voice | None":
        return self.bot.get_cog("Voice")

    @discord.ui.button(label="이름 변경", emoji="✏️", style=discord.ButtonStyle.secondary, custom_id="vc_panel_rename", row=0)
    async def rename_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_cog = self._get_voice_cog()
        if not voice_cog or not isinstance(interaction.channel, discord.VoiceChannel):
            return
        if not await voice_cog._verify_owner(interaction, interaction.channel):
            return

        await interaction.response.send_modal(RenameChannelModal(voice_cog, interaction.channel))

    @discord.ui.button(label="인원 제한", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="vc_panel_limit", row=0)
    async def limit_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_cog = self._get_voice_cog()
        if not voice_cog or not isinstance(interaction.channel, discord.VoiceChannel):
            return
        if not await voice_cog._verify_owner(interaction, interaction.channel):
            return

        await interaction.response.send_modal(LimitChannelModal(voice_cog, interaction.channel))

    @discord.ui.button(label="잠금 / 해제", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="vc_panel_lock", row=0)
    async def lock_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_cog = self._get_voice_cog()
        if not voice_cog or not isinstance(interaction.channel, discord.VoiceChannel):
            return
        channel = interaction.channel
        if not await voice_cog._verify_owner(interaction, channel):
            return

        guild = interaction.guild
        default_overwrite = channel.overwrites_for(guild.default_role)
        currently_locked = default_overwrite.connect is False

        try:
            if currently_locked:
                default_overwrite.connect = True
                await channel.set_permissions(guild.default_role, overwrite=default_overwrite)
                status_text = "🔓 채널 잠금이 **해제**되었습니다. (누구나 입장 가능)"
                notice_text = "🔓 방장이 채널 잠금을 해제했습니다."
                log_title = "🔓 임시 채널 잠금 해제"
            else:
                await channel.set_permissions(
                    interaction.user,
                    connect=True,
                    manage_channels=True,
                    move_members=True,
                    mute_members=True,
                )
                default_overwrite.connect = False
                await channel.set_permissions(guild.default_role, overwrite=default_overwrite)
                status_text = "🔒 채널이 **잠금** 처리되었습니다. (신규 입장 제한)"
                notice_text = "🔒 방장이 채널을 잠금 처리했습니다."
                log_title = "🔒 임시 채널 잠금"
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 채널 권한을 변경할 권한이 없습니다.", ephemeral=True)

        await interaction.response.send_message(status_text, ephemeral=True)
        await voice_cog._refresh_panel_message(channel)

        try:
            await channel.send(notice_text)
        except discord.Forbidden:
            pass

        embed = voice_cog._build_voice_log_embed(
            title=log_title,
            description=f"**실행자:** {interaction.user.mention}\n**채널:** {channel.mention}",
        )
        await voice_cog.log_event(guild, embed)

    @discord.ui.button(label="유저 추방", emoji="👢", style=discord.ButtonStyle.danger, custom_id="vc_panel_kick", row=1)
    async def kick_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_cog = self._get_voice_cog()
        if not voice_cog or not isinstance(interaction.channel, discord.VoiceChannel):
            return
        channel = interaction.channel
        if not await voice_cog._verify_owner(interaction, channel):
            return

        targets = [m for m in channel.members if m.id != interaction.user.id and not m.bot]
        if not targets:
            return await interaction.response.send_message("❌ 추방할 수 있는 다른 유저가 채널에 없습니다.", ephemeral=True)

        view = MemberSelectView(voice_cog, channel, action="kick", members=targets)
        await interaction.response.send_message("추방할 유저를 아래 메뉴에서 선택해 주세요.", view=view, ephemeral=True)

    @discord.ui.button(label="방장 위임", emoji="👑", style=discord.ButtonStyle.primary, custom_id="vc_panel_transfer", row=1)
    async def transfer_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_cog = self._get_voice_cog()
        if not voice_cog or not isinstance(interaction.channel, discord.VoiceChannel):
            return
        channel = interaction.channel
        if not await voice_cog._verify_owner(interaction, channel):
            return

        targets = [m for m in channel.members if m.id != interaction.user.id and not m.bot]
        if not targets:
            return await interaction.response.send_message("❌ 방장을 위임할 다른 유저가 채널에 없습니다.", ephemeral=True)

        view = MemberSelectView(voice_cog, channel, action="transfer", members=targets)
        await interaction.response.send_message("방장 권한을 넘길 유저를 아래 메뉴에서 선택해 주세요.", view=view, ephemeral=True)


class Voice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        self.panel_repost_threshold = 15
        self.message_counts: dict[int, int] = {}

        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self.legacy_json_path = data_dir / "temp_channels.json"

        self._init_db()
        self._migrate_json_if_needed()

    async def cog_load(self):
        self.bot.loop.create_task(self._cleanup_stale_channels())

    @commands.Cog.listener()
    async def on_ready(self):
        self.bot.add_view(VoiceControlView(self.bot))

    def _build_panel_embed(self, channel: discord.VoiceChannel, owner: discord.Member | None) -> discord.Embed:
        """현재 채널 상태(방장, 인원 제한, 잠금 여부)가 반영된 제어 패널 임베드를 구성합니다."""
        owner_mention = owner.mention if owner else "알 수 없음"
        limit_text = "무제한" if channel.user_limit == 0 else f"{channel.user_limit}명"
        is_locked = channel.overwrites_for(channel.guild.default_role).connect is False
        lock_text = "🔒 잠금 (입장 제한)" if is_locked else "🔓 열림 (누구나 입장 가능)"

        embed = discord.Embed(
            title="🎛️ 임시 음성 채널 제어 패널",
            description=(
                "아래 버튼을 눌러 음성 채널을 관리할 수 있습니다.\n"
                "• **✏️ 이름 변경** · **👥 인원 제한** · **🔒 잠금 / 해제**\n"
                "• **👢 유저 추방** · **👑 방장 위임**"
            ),
            color=0x808080,
        )
        embed.add_field(name="👑 현재 방장", value=owner_mention, inline=True)
        embed.add_field(name="👥 인원 제한", value=limit_text, inline=True)
        embed.add_field(name="🔐 채널 상태", value=lock_text, inline=True)
        embed.set_footer(text="방장만 버튼을 조작할 수 있습니다. | 모든 인원이 퇴장하면 채널은 자동 삭제됩니다.")
        return embed

    async def _send_or_repost_panel(self, channel: discord.VoiceChannel, owner: discord.Member | None = None, mention_owner: bool = False):
        """기존 제어 패널을 삭제하고 채널 최하단에 새 제어 패널을 전송합니다."""
        row = self.conn.execute(
            "SELECT creator_id, panel_message_id FROM temp_channels WHERE channel_id = ?",
            (channel.id,),
        ).fetchone()
        if not row:
            return

        if owner is None and row["creator_id"]:
            owner = channel.guild.get_member(int(row["creator_id"]))

        old_msg_id = row["panel_message_id"]
        if old_msg_id:
            try:
                old_msg = await channel.fetch_message(int(old_msg_id))
                await old_msg.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

        try:
            content = owner.mention if (mention_owner and owner) else None
            new_msg = await channel.send(
                content=content,
                embed=self._build_panel_embed(channel, owner),
                view=VoiceControlView(self.bot),
            )
            self._update_panel_message_id(channel.id, new_msg.id)
            self.message_counts[channel.id] = 0
        except discord.Forbidden:
            pass

    async def _refresh_panel_message(self, channel: discord.VoiceChannel, owner: discord.Member | None = None):
        """저장된 제어 패널 메시지를 최신 채널 상태 임베드로 수정(Edit)합니다."""
        row = self.conn.execute(
            "SELECT creator_id, panel_message_id FROM temp_channels WHERE channel_id = ?",
            (channel.id,),
        ).fetchone()
        if not row:
            return

        if owner is None and row["creator_id"]:
            owner = channel.guild.get_member(int(row["creator_id"]))

        if not row["panel_message_id"]:
            await self._send_or_repost_panel(channel, owner=owner)
            return

        try:
            msg = await channel.fetch_message(int(row["panel_message_id"]))
            await msg.edit(embed=self._build_panel_embed(channel, owner), view=VoiceControlView(self.bot))
        except discord.NotFound:
            await self._send_or_repost_panel(channel, owner=owner)
        except (discord.Forbidden, discord.HTTPException):
            pass

    def _build_voice_log_embed(self, title: str, description: str, fields: list[dict] | None = None, color: int = 0x808080) -> discord.Embed:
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
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS temp_channels (
                    channel_id INTEGER PRIMARY KEY,
                    guild_id TEXT NOT NULL,
                    creator_id INTEGER NOT NULL,
                    category_id INTEGER,
                    panel_message_id INTEGER,
                    created_at REAL NOT NULL
                )
            """)
            existing_cols = {
                row["name"]
                for row in self.conn.execute("PRAGMA table_info(temp_channels)").fetchall()
            }
            if "panel_message_id" not in existing_cols:
                self.conn.execute("ALTER TABLE temp_channels ADD COLUMN panel_message_id INTEGER")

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
                            INSERT OR IGNORE INTO temp_channels (channel_id, guild_id, creator_id, category_id, panel_message_id, created_at)
                            VALUES (?, ?, ?, NULL, NULL, ?)
                            """,
                            (int(ch_id), str(g_id), int(u_id), now),
                        )
                    except (ValueError, TypeError):
                        continue

        backup_path = self.legacy_json_path.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.legacy_json_path, backup_path)

    def _register_temp_channel(self, guild_id: int, channel_id: int, creator_id: int, category_id: int | None, panel_message_id: int | None = None):
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO temp_channels (channel_id, guild_id, creator_id, category_id, panel_message_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (channel_id, str(guild_id), creator_id, category_id, panel_message_id, time.time()),
            )

    def _update_panel_message_id(self, channel_id: int, panel_message_id: int):
        with self.conn:
            self.conn.execute(
                "UPDATE temp_channels SET panel_message_id = ? WHERE channel_id = ?",
                (panel_message_id, channel_id),
            )

    def _update_creator_id(self, channel_id: int, new_creator_id: int):
        with self.conn:
            self.conn.execute(
                "UPDATE temp_channels SET creator_id = ? WHERE channel_id = ?",
                (new_creator_id, channel_id),
            )

    def _remove_temp_channel(self, channel_id: int):
        self.message_counts.pop(channel_id, None)
        with self.conn:
            self.conn.execute("DELETE FROM temp_channels WHERE channel_id = ?", (channel_id,))

    def _get_creator_id(self, guild_id: int, channel_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT creator_id FROM temp_channels WHERE guild_id = ? AND channel_id = ?",
            (str(guild_id), channel_id),
        ).fetchone()
        return int(row["creator_id"]) if row else None

    async def _verify_owner(self, interaction: discord.Interaction, channel: discord.VoiceChannel) -> bool:
        """UI 패널 조작자가 해당 임시 채널의 방장인지 검증합니다."""
        if not interaction.guild:
            await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)
            return False

        creator_id = self._get_creator_id(interaction.guild.id, channel.id)
        if not creator_id:
            await interaction.response.send_message("❌ 유효한 임시 음성 채널이 아닙니다.", ephemeral=True)
            return False

        if creator_id != interaction.user.id:
            await interaction.response.send_message("❌ 방장만 이 제어 패널을 사용할 수 있습니다.", ephemeral=True)
            return False

        return True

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
    async def on_message(self, message: discord.Message):
        """임시 음성 채널 채팅에 메시지가 일정 개수 올라올 때마다 제어 패널을 하단에 새로 띄웁니다."""
        if not message.guild or not isinstance(message.channel, discord.VoiceChannel):
            return

        if self.bot.user and message.author.id == self.bot.user.id and message.embeds:
            return

        creator_id = self._get_creator_id(message.guild.id, message.channel.id)
        if not creator_id:
            return

        ch_id = message.channel.id
        self.message_counts[ch_id] = self.message_counts.get(ch_id, 0) + 1

        if self.message_counts[ch_id] >= self.panel_repost_threshold:
            self.message_counts[ch_id] = 0
            await self._send_or_repost_panel(message.channel)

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
                    connect=True,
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

            await self._send_or_repost_panel(new_channel, owner=member, mention_owner=True)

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


async def setup(bot):
    await bot.add_cog(Voice(bot))