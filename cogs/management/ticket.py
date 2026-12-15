from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import discord
from discord import app_commands
from discord.ext import commands, tasks


class TicketCloseView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        self.auto_close_seconds = 300.0

    @discord.ui.button(label="티켓 닫기 🔒", style=discord.ButtonStyle.danger, custom_id="close_ticket_btn")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket_cog = self.bot.get_cog("Ticket")
        try:
            await interaction.message.delete()
        except Exception:
            pass

        if ticket_cog:
            await ticket_cog.close_ticket_channel(interaction.channel, reason="관리자/사용자 종료")

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        self.stop()


class TicketView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(label="티켓 열기 🎫", style=discord.ButtonStyle.primary, custom_id="open_ticket")
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket_cog = self.bot.get_cog("Ticket")
        if not ticket_cog:
            return await interaction.response.send_message("❌ 티켓 시스템에 오류가 발생했습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        panel_category = interaction.channel.category if interaction.channel else None
        try:
            channel = await ticket_cog.open_ticket_logic(interaction.guild, interaction.user, panel_category)
            await interaction.followup.send(f"✅ 티켓이 생성되었습니다: {channel.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("❌ 티켓 채널을 생성할 권한이 부족합니다.", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ 티켓 생성 중 오류: {e}", ephemeral=True)


class Ticket(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # channel_id -> 마지막 활동 시각 (UTC)
        self.active_tickets: dict[int, datetime] = {}
        self.auto_close_seconds = 300.0
        self.auto_close_loop.start()

    def cog_unload(self):
        self.auto_close_loop.cancel()

    def _build_ticket_embed(self, description: str | None = None, title: str | None = None, color: int = 0x808080, fields: list[dict] | None = None, author_name: str | None = None, author_icon: str | None = None, image_url: str | None = None, footer_text: str | None = None, footer_icon: str | None = None) -> discord.Embed:
        """티켓용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        if author_name:
            embed.set_author(name=author_name, icon_url=author_icon)
        if image_url:
            embed.set_image(url=image_url)
        for field in fields or []:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        if footer_text:
            embed.set_footer(text=footer_text, icon_url=footer_icon)
        return embed

    @commands.Cog.listener()
    async def on_ready(self):
        self.bot.add_view(TicketView(self.bot))
        self.bot.add_view(TicketCloseView(self.bot))

        now = datetime.now(timezone.utc)
        for guild in self.bot.guilds:
            for ch in guild.text_channels:
                if ch.name.startswith("ticket-"):
                    self.active_tickets.setdefault(ch.id, now)

    @tasks.loop(seconds=30)
    async def auto_close_loop(self):
        now = datetime.now(timezone.utc)
        expired_ids = [
            ch_id
            for ch_id, last_active in self.active_tickets.items()
            if (now - last_active).total_seconds() >= self.auto_close_seconds
        ]

        for ch_id in expired_ids:
            self.active_tickets.pop(ch_id, None)
            channel = self.bot.get_channel(ch_id)
            if not isinstance(channel, discord.TextChannel):
                continue
            if not channel.name.startswith("ticket-"):
                continue

            await self.close_ticket_channel(channel, reason="5분간 대화 없음 자동 종료", is_timeout=True)

    @auto_close_loop.before_loop
    async def before_auto_close_loop(self):
        await self.bot.wait_until_ready()

    async def _export_ticket_transcript(self, channel: discord.TextChannel, reason: str) -> str:
        """티켓 채널의 전체 대화 내용을 텍스트 문자열로 추출합니다."""
        kst = ZoneInfo("Asia/Seoul")
        lines = [
            "========================================",
            f"서버: {channel.guild.name} ({channel.guild.id})",
            f"티켓 채널: #{channel.name} ({channel.id})",
            f"종료 사유: {reason}",
            f"추출 시각: {datetime.now(kst).strftime('%Y-%m-%d %H:%M:%S KST')}",
            "========================================\n",
        ]

        async for msg in channel.history(limit=None, oldest_first=True):
            created_kst = msg.created_at.astimezone(kst).strftime("%Y-%m-%d %H:%M:%S")
            author_tag = f"{msg.author.display_name} ({msg.author} | {msg.author.id})"
            content = msg.content.strip() if msg.content else ""

            if not content and msg.embeds:
                embed_titles = [e.title or e.description or "(임베드)" for e in msg.embeds]
                content = f"[임베드] {' / '.join(embed_titles)}"
            elif not content:
                content = "(텍스트 없음)"

            lines.append(f"[{created_kst}] {author_tag}: {content}")

            for att in msg.attachments:
                lines.append(f"    └ 첨부파일: {att.filename} ({att.url})")

        return "\n".join(lines)

    async def close_ticket_channel(self, channel: discord.TextChannel, reason: str, is_timeout: bool = False):
        if not channel or not isinstance(channel, discord.TextChannel):
            return
        self.active_tickets.pop(channel.id, None)

        if not channel.name.startswith("ticket-"):
            return

        guild = channel.guild
        original_name = channel.name

        try:
            transcript_text = await self._export_ticket_transcript(channel, reason)
            cache_cog = self.bot.get_cog("CacheManager")
            logger_cog = self.bot.get_cog("Logger")

            backup_path = None
            if cache_cog:
                backup_path = cache_cog.save_ticket_backup(
                    guild_id=guild.id,
                    channel_id=channel.id,
                    channel_name=original_name,
                    transcript_text=transcript_text,
                    retention_days=7,
                )

            if logger_cog:
                log_embed = self._build_ticket_embed(
                    title="📁 티켓 종료 및 대화 백업",
                    fields=[
                        {"name": "티켓 채널", "value": f"`#{original_name}`", "inline": True},
                        {"name": "종료 사유", "value": reason, "inline": True},
                        {"name": "디스크 보관", "value": "7일간 자동 보관 후 삭제", "inline": False},
                    ],
                )
                discord_file = (
                    discord.File(backup_path, filename=f"{original_name}_transcript.txt")
                    if backup_path and backup_path.exists()
                    else None
                )
                await logger_cog.send_log(guild, log_embed, type="ticket", file=discord_file)
        except Exception as e:
            print(f"⚠️ 티켓 백업 생성 중 오류: {e}")

        closed_category = discord.utils.get(guild.categories, name="closed")
        if not closed_category:
            try:
                closed_category = await guild.create_category(name="closed", reason="종료된 티켓 보관")
            except discord.Forbidden:
                closed_category = None

        try:
            await channel.edit(name=f"closed-{original_name}", category=closed_category, reason=reason)
        except Exception:
            pass

        for member in channel.members:
            if not member.guild_permissions.administrator and not member.bot:
                try:
                    await channel.set_permissions(member, overwrite=None)
                except Exception:
                    pass

        if is_timeout:
            embed = self._build_ticket_embed(title="⚠️ 자동 종료", description="**5분 동안 대화가 없어 티켓이 자동으로 종료되었습니다.**")
        else:
            embed = self._build_ticket_embed(description="이 티켓은 종료되었습니다.")
        try:
            await channel.send(embed=embed)
        except Exception:
            pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        if not isinstance(message.channel, discord.TextChannel):
            return
        if not message.channel.name.startswith("ticket-"):
            return

        self.active_tickets[message.channel.id] = datetime.now(timezone.utc)

        fields = []
        image_url = None
        if message.attachments:
            file_list = []
            has_image = False
            for attachment in message.attachments:
                if attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")) and not has_image:
                    image_url = attachment.url
                    has_image = True
                file_list.append(f"📄 {attachment.filename} ({round(attachment.size / 1024, 1)} KB)")

            fields.append({"name": f"첨부파일 ({len(message.attachments)}개)", "value": "\n".join(file_list), "inline": False})

        embed = self._build_ticket_embed(
            description=message.content or "(내용 없음)",
            color=0x808080,
            fields=fields,
            author_name=f"메시지: {message.author.display_name}",
            author_icon=message.author.display_avatar.url,
            image_url=image_url,
            footer_text=f"채널: #{message.channel.name}",
        )

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(message.guild, embed, type="ticket")

    async def open_ticket_logic(self, guild: discord.Guild, user: discord.abc.User, category=None):
        settings_cog = self.bot.get_cog("Settings")
        if settings_cog:
            current_count = settings_cog.increment_ticket_count(guild)
        else:
            current_count = 1

        ticket_name = f"ticket-{current_count:04d}"
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True),
        }

        channel = await guild.create_text_channel(
            name=ticket_name,
            category=category,
            overwrites=overwrites,
            reason=f"티켓 생성 (사용자: {user})",
        )

        self.active_tickets[channel.id] = datetime.now(timezone.utc)

        embed = self._build_ticket_embed(
            title=f"**Ticket No. {current_count:04d}**",
            description=(
                f"안녕하세요 {user.mention}님!\n"
                "내용을 남겨 주시기 바랍니다.\n"
                "5분 동안 내용을 작성하지 않을 경우, 티켓이 자동 종료 됩니다."
            ),
        )
        await channel.send(embed=embed)

        log_embed = self._build_ticket_embed(
            title="🎫 새 티켓 알림",
            fields=[
                {"name": "티켓 번호", "value": f"#{current_count:04d}", "inline": True},
                {"name": "생성자", "value": f"{user.mention} ({user.id})", "inline": True},
                {"name": "채널", "value": channel.mention, "inline": False},
            ],
        )

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(guild, log_embed, type="ticket")

        return channel

    async def send_ticket_panel(self, channel: discord.TextChannel):
        embed = self._build_ticket_embed(title="🎫 문의 및 신고", description="문의 사항이나, 신고할 유저가 있으면 버튼을 눌러 티켓을 열어주세요")
        return await channel.send(embed=embed, view=TicketView(self.bot))

    @app_commands.command(name="open", description="수동으로 새로운 티켓을 생성합니다.")
    async def open_ticket_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        category = interaction.channel.category if interaction.channel else None
        try:
            channel = await self.open_ticket_logic(interaction.guild, interaction.user, category)
            embed = self._build_ticket_embed(description=f"✅ 티켓이 생성되었습니다: {channel.mention}")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("❌ 티켓 채널을 생성할 권한이 부족합니다.", ephemeral=True)

    @app_commands.command(name="close", description="현재 티켓 채널을 닫기 위한 버튼을 전송합니다.")
    async def close_ticket_cmd(self, interaction: discord.Interaction):
        if not interaction.channel or not interaction.channel.name.startswith("ticket-"):
            embed = self._build_ticket_embed(description="❌ 이 명령어는 티켓 채널에서만 사용할 수 있습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        embed = self._build_ticket_embed(description="아래 버튼을 누르면 티켓이 종료되고 관리자 전용 채널로 변경됩니다.")
        await interaction.response.send_message(embed=embed, view=TicketCloseView(self.bot))

    @app_commands.command(name="answer", description="특정 티켓 채널로 관리자 답변을 전송합니다.")
    @app_commands.describe(target_channel="답변을 보낼 티켓 채널", content="전송할 내용")
    @app_commands.default_permissions(administrator=True)
    async def reply_ticket(self, interaction: discord.Interaction, target_channel: discord.TextChannel, content: str):
        if not (target_channel.name.startswith("ticket-") or target_channel.name.startswith("closed-")):
            embed = self._build_ticket_embed(description=f"❌ {target_channel.mention}은(는) 올바른 티켓 채널이 아닙니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        embed = self._build_ticket_embed(
            title="👤 관리자 답변",
            description=content,
            footer_text=f"답변 작성자: {interaction.user.display_name}",
            footer_icon=interaction.user.display_avatar.url,
        )

        try:
            await target_channel.send(embed=embed)
            confirm_embed = self._build_ticket_embed(
                title=f"✅ {target_channel.mention} 채널에 답변을 전송했습니다.",
                description=content,
            )
            await interaction.response.send_message(embed=confirm_embed, ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ 해당 채널에 메시지를 보낼 권한이 없습니다.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Ticket(bot))