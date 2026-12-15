from datetime import datetime, timedelta, timezone
import re
import discord
from discord import app_commands
from discord.ext import commands, tasks


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # (guild_id, user_id, action_type) -> expires_at(datetime UTC)
        self.voice_expirations: dict[tuple[int, int, str], datetime] = {}
        self.voice_expiration_loop.start()

    def cog_unload(self):
        self.voice_expiration_loop.cancel()

    def _build_mod_embed(self, description: str, title: str | None = None, color: int = 0x808080) -> discord.Embed:
        """처벌/모더레이션용 신형 임베드를 구성합니다."""
        return discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())

    def parse_time(self, time_str: str):
        """시간 문자열(s, m, h, d)을 초 단위 정수로 변환합니다."""
        if not time_str:
            return None
        s = time_str.strip()
        if s.isdigit():
            val = int(s)
            return val if val > 0 else None

        match = re.fullmatch(r"(\d+)([smhd])", s.lower())
        if not match:
            return None

        amount, unit = int(match.group(1)), match.group(2)
        if amount <= 0:
            return None
        unit_map = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        return amount * unit_map[unit]

    async def check_channel(self, interaction: discord.Interaction) -> bool:
        """설정된 명령어 채널인지 확인합니다. (관리자는 예외)"""
        if interaction.user.guild_permissions.administrator:
            return True

        settings = self.bot.get_cog("Settings")
        if settings and interaction.guild:
            data = settings.get_server_data(interaction.guild)
            cmd_id = data.get("command_channel_id")
            if cmd_id and interaction.channel and interaction.channel.id != cmd_id:
                await interaction.response.send_message(f"❌ 이 명령어는 지정된 명령어 채널(<#{cmd_id}>)에서만 사용할 수 있습니다.", ephemeral=True)
                return False
        return True

    @tasks.loop(seconds=5)
    async def voice_expiration_loop(self):
        now = datetime.now(timezone.utc)
        due_keys = [k for k, exp in self.voice_expirations.items() if now >= exp]

        for key in due_keys:
            self.voice_expirations.pop(key, None)
            guild_id, user_id, action = key
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue
            member = guild.get_member(user_id)
            if not member or not member.voice:
                continue

            logger = self.bot.get_cog("Logger")
            try:
                if action == "mute":
                    await member.edit(mute=False, reason="음성 뮤트 시간 종료")
                    if logger:
                        embed = self._build_mod_embed(description=f"🔊 {member.mention} 뮤트 해제 (시간 종료)")
                        await logger.send_log(guild, embed, type="punish")
                elif action == "deafen":
                    await member.edit(deafen=False, reason="음성 헤드셋 차단 시간 종료")
                    if logger:
                        embed = self._build_mod_embed(description=f"🔊 {member.mention} 헤드셋 차단 해제 (시간 종료)")
                        await logger.send_log(guild, embed, type="punish")
            except Exception:
                pass

    @voice_expiration_loop.before_loop
    async def before_voice_expiration_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="mute", description="유저의 음성 마이크를 차단합니다.")
    @app_commands.describe(member="대상 유저", time="지속 시간 (예: 10s, 5m, 1h, 1d)")
    @app_commands.default_permissions(administrator=True)
    async def server_mute(self, interaction: discord.Interaction, member: discord.Member, time: str = None):
        if not await self.check_channel(interaction):
            return

        if not member.voice:
            embed = self._build_mod_embed(description="❌ 대상이 음성 채널에 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        seconds = self.parse_time(time) if time else None
        if time and not seconds:
            embed = self._build_mod_embed(description="❌ 올바른 시간 형식을 입력해주세요. (예: `10s`, `5m`, `1h`, `1d`)")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.edit(mute=True, reason=f"실행자: {interaction.user} ({time or '무기한'})")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버의 음성을 수정할 권한이 없습니다.", ephemeral=True)

        key = (interaction.guild.id, member.id, "mute")
        if seconds:
            self.voice_expirations[key] = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        else:
            self.voice_expirations.pop(key, None)

        embed = self._build_mod_embed(description=f"🔇 {member.mention} 마이크 차단 ({time or '무기한'})")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="unmute", description="유저의 음성 마이크 차단을 해제합니다.")
    @app_commands.describe(member="대상 유저")
    @app_commands.default_permissions(administrator=True)
    async def server_unmute(self, interaction: discord.Interaction, member: discord.Member):
        if not await self.check_channel(interaction):
            return

        if not member.voice:
            embed = self._build_mod_embed(description="❌ 대상이 음성 채널에 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.edit(mute=False, reason=f"실행자: {interaction.user}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버의 음성을 수정할 권한이 없습니다.", ephemeral=True)

        self.voice_expirations.pop((interaction.guild.id, member.id, "mute"), None)

        embed = self._build_mod_embed(description=f"🔊 {member.mention} 마이크 차단 해제")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="deafen", description="유저의 헤드셋을 차단합니다.")
    @app_commands.describe(member="대상 유저", time="지속 시간 (예: 10s, 5m, 1h, 1d)")
    @app_commands.default_permissions(administrator=True)
    async def server_deafen(self, interaction: discord.Interaction, member: discord.Member, time: str = None):
        if not await self.check_channel(interaction):
            return

        if not member.voice:
            embed = self._build_mod_embed(description="❌ 대상이 음성 채널에 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        seconds = self.parse_time(time) if time else None
        if time and not seconds:
            embed = self._build_mod_embed(description="❌ 올바른 시간 형식을 입력해주세요. (예: `10s`, `5m`, `1h`, `1d`)")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.edit(deafen=True, reason=f"실행자: {interaction.user} ({time or '무기한'})")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버의 헤드셋을 수정할 권한이 없습니다.", ephemeral=True)

        key = (interaction.guild.id, member.id, "deafen")
        if seconds:
            self.voice_expirations[key] = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        else:
            self.voice_expirations.pop(key, None)

        embed = self._build_mod_embed(description=f"🔇 {member.mention} 헤드셋 차단 ({time or '무기한'})")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="undeafen", description="유저의 헤드셋 차단을 해제합니다.")
    @app_commands.describe(member="대상 유저")
    @app_commands.default_permissions(administrator=True)
    async def server_undeafen(self, interaction: discord.Interaction, member: discord.Member):
        if not await self.check_channel(interaction):
            return

        if not member.voice:
            embed = self._build_mod_embed(description="❌ 대상이 음성 채널에 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.edit(deafen=False, reason=f"실행자: {interaction.user}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버의 헤드셋을 수정할 권한이 없습니다.", ephemeral=True)

        self.voice_expirations.pop((interaction.guild.id, member.id, "deafen"), None)

        embed = self._build_mod_embed(description=f"🔊 {member.mention} 헤드셋 차단 해제")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="vckick", description="유저를 음성 채널에서 강제로 내보냅니다.")
    @app_commands.describe(member="대상 유저", reason="퇴장 사유")
    @app_commands.default_permissions(administrator=True)
    async def server_vckick(self, interaction: discord.Interaction, member: discord.Member, reason: str = "사유 없음"):
        if not await self.check_channel(interaction):
            return

        if not member.voice:
            embed = self._build_mod_embed(description="❌ 대상이 음성 채널에 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.move_to(None, reason=f"실행자: {interaction.user} | {reason}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버를 음성 채널에서 내보낼 권한이 없습니다.", ephemeral=True)

        embed = self._build_mod_embed(title="👟 음성 강제 퇴장", description=f"{member.mention} 퇴장됨\n사유: {reason}")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="timeout", description="유저에게 타임아웃을 적용합니다.")
    @app_commands.describe(member="대상 유저", time="타임아웃 시간 (예: 10m, 1h)", reason="사유")
    @app_commands.default_permissions(administrator=True)
    async def server_timeout(self, interaction: discord.Interaction, member: discord.Member, time: str, reason: str = "사유 없음"):
        if not await self.check_channel(interaction):
            return

        seconds = self.parse_time(time)
        if not seconds:
            embed = self._build_mod_embed(description="❌ 올바른 시간 형식을 입력해주세요. (예: `10m`, `1h`, `1d`)")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            duration = timedelta(seconds=seconds)
            await member.timeout(duration, reason=f"실행자: {interaction.user} | {reason}")

            embed = self._build_mod_embed(title="⏳ 타임아웃", description=f"{member.mention} ({time})\n사유: {reason}")
            await interaction.response.send_message(embed=embed)

            logger = self.bot.get_cog("Logger")
            if logger:
                await logger.send_log(interaction.guild, embed, type="punish")
        except Exception as e:
            embed = self._build_mod_embed(description=f"❌ 오류: {e}")
            await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="untimeout", description="유저의 타임아웃을 해제합니다.")
    @app_commands.describe(member="대상 유저", reason="해제 사유")
    @app_commands.default_permissions(administrator=True)
    async def server_untimeout(self, interaction: discord.Interaction, member: discord.Member, reason: str = "관리자에 의한 해제"):
        if not await self.check_channel(interaction):
            return

        if not member.timed_out_until:
            embed = self._build_mod_embed(description=f"❌ {member.mention} 님은 현재 타임아웃 상태가 아닙니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await member.timeout(None, reason=f"실행자: {interaction.user} | {reason}")
            embed = self._build_mod_embed(title="✅ 타임아웃 해제", description=f"{member.mention} 님의 타임아웃이 해제되었습니다.")
            await interaction.response.send_message(embed=embed)

            logger = self.bot.get_cog("Logger")
            if logger:
                await logger.send_log(interaction.guild, embed, type="punish")
        except Exception as e:
            embed = self._build_mod_embed(description=f"❌ 오류 발생: {e}")
            await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="kick", description="서버에서 유저를 추방합니다.")
    @app_commands.describe(member="대상 유저", reason="추방 사유")
    @app_commands.default_permissions(administrator=True)
    async def server_kick(self, interaction: discord.Interaction, member: discord.Member, reason: str = "사유 없음"):
        if not await self.check_channel(interaction):
            return

        try:
            await member.kick(reason=f"실행자: {interaction.user} | {reason}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버를 추방할 권한이 없습니다.", ephemeral=True)

        embed = self._build_mod_embed(title="👞 추방 완료", description=f"{member.mention} 추방됨\n사유: {reason}")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="ban", description="서버에서 유저를 차단합니다.")
    @app_commands.describe(member="대상 유저", reason="차단 사유")
    @app_commands.default_permissions(administrator=True)
    async def server_ban(self, interaction: discord.Interaction, member: discord.Member, reason: str = "사유 없음"):
        if not await self.check_channel(interaction):
            return

        try:
            await member.ban(reason=f"실행자: {interaction.user} | {reason}", delete_message_seconds=86400)
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 멤버를 차단할 권한이 없습니다.", ephemeral=True)

        embed = self._build_mod_embed(title="🚫 차단 완료", description=f"{member.mention} 차단됨\n사유: {reason}")
        await interaction.response.send_message(embed=embed)

        logger = self.bot.get_cog("Logger")
        if logger:
            await logger.send_log(interaction.guild, embed, type="punish")

    @app_commands.command(name="unban", description="차단된 유저의 차단을 해제합니다.")
    @app_commands.describe(user_spec="유저 ID 또는 이름#태그")
    @app_commands.default_permissions(administrator=True)
    async def server_unban(self, interaction: discord.Interaction, user_spec: str):
        if not await self.check_channel(interaction):
            return

        target_user = None
        spec = user_spec.strip()

        if spec.isdigit():
            try:
                ban_entry = await interaction.guild.fetch_ban(discord.Object(id=int(spec)))
                target_user = ban_entry.user
            except discord.NotFound:
                target_user = None
            except discord.Forbidden:
                return await interaction.response.send_message("❌ 차단 목록을 조회할 권한이 없습니다.", ephemeral=True)
        else:
            try:
                async for entry in interaction.guild.bans():
                    if str(entry.user) == spec or entry.user.name == spec:
                        target_user = entry.user
                        break
            except discord.Forbidden:
                return await interaction.response.send_message("❌ 차단 목록을 조회할 권한이 없습니다.", ephemeral=True)

        if target_user:
            await interaction.guild.unban(target_user, reason=f"실행자: {interaction.user}")
            embed = self._build_mod_embed(title="✅ 차단 해제", description=f"{target_user} 차단이 해제되었습니다.")
            await interaction.response.send_message(embed=embed)

            logger = self.bot.get_cog("Logger")
            if logger:
                await logger.send_log(interaction.guild, embed, type="punish")
            return

        embed = self._build_mod_embed(description="❌ 차단 목록에서 찾을 수 없습니다.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="clear", description="채팅 메시지를 일괄 삭제합니다.")
    @app_commands.describe(amount="삭제할 메시지 개수 (1 ~ 100)", member="특정 유저의 메시지만 삭제할 경우 선택")
    @app_commands.default_permissions(administrator=True)
    async def clear_messages(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: discord.Member | None = None):
        if not await self.check_channel(interaction):
            return

        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
            embed = self._build_mod_embed(description="❌ 메시지를 삭제할 수 없는 채널입니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        def check_msg(msg: discord.Message) -> bool:
            if member and msg.author.id != member.id:
                return False
            return True

        try:
            if member:
                target_msgs = []
                async for msg in interaction.channel.history(limit=100):
                    if check_msg(msg):
                        target_msgs.append(msg)
                        if len(target_msgs) >= amount:
                            break
                await interaction.channel.delete_messages(target_msgs)
                deleted_count = len(target_msgs)
            else:
                deleted = await interaction.channel.purge(limit=amount)
                deleted_count = len(deleted)
        except discord.Forbidden:
            return await interaction.followup.send("❌ 메시지를 삭제할 권한이 없습니다.", ephemeral=True)
        except discord.HTTPException as e:
            return await interaction.followup.send(f"❌ 메시지 삭제 중 오류 발생 (14일 이상 지난 메시지는 일괄 삭제 불가): {e}", ephemeral=True)

        target_desc = f"\n대상 유저: {member.mention}" if member else ""
        embed = self._build_mod_embed(
            title="🧹 메시지 일괄 삭제",
            description=f"채널: {interaction.channel.mention}\n삭제된 메시지: **{deleted_count}개**{target_desc}",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

        logger = self.bot.get_cog("Logger")
        if logger:
            log_embed = self._build_mod_embed(
                title="🧹 메시지 일괄 삭제",
                description=(
                    f"실행자: {interaction.user.mention}\n"
                    f"채널: {interaction.channel.mention}\n"
                    f"삭제된 메시지: **{deleted_count}개**{target_desc}"
                ),
            )
            await logger.send_log(interaction.guild, log_embed, type="punish")


async def setup(bot):
    await bot.add_cog(Moderation(bot))