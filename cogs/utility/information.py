import json
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands

class Information(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        self.bot_file = base_path / "data" / "bot_data.json"

        self.help_data = {}
        self.credit_data = {}

        if self.bot_file.exists():
            try:
                with open(self.bot_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data.get("help"), dict):
                    self.help_data.update(data["help"])
                if isinstance(data.get("credit"), dict):
                    self.credit_data.update(data["credit"])
            except Exception as e:
                print(f"⚠️ slave_data.json 로드 오류: {e}")

    def _build_info_embed(self, title: str, description: str, color: int = 0x808080, fields: list[dict] | None = None, thumbnail_url: str | None = None, footer_text: str | None = None, footer_icon: str | None = None) -> discord.Embed:
        """도움말/크레딧용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color)
        if thumbnail_url:
            embed.set_thumbnail(url=thumbnail_url)
        for field in fields or []:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        if footer_text:
            embed.set_footer(text=footer_text, icon_url=footer_icon)
        return embed

    def help_embed(self) -> discord.Embed:
        data = self.help_data
        avatar_url = self.bot.user.display_avatar.url if self.bot.user else None

        fields = [
            {"name": "🆔 명령어 방식", "value": "`슬래시(/) 명령어 기반`", "inline": False},
            {"name": "📖 도움말 명령어", "value": "`/help`", "inline": False},
            {
                "name": "✨ 유틸리티",
                "value": (
                    "`/choose` : 제시된 후보군 중 하나를 선택합니다.\n"
                    "`/menu` : 메뉴를 추천해줍니다.\n"
                    "`/kill` : 랜덤으로 마인크래프트 다잉 메시지를 출력합니다.\n"
                    "`/github` : 깃허브 유저 정보를 조회합니다."
                ),
                "inline": False,
            },
            {
                "name": "🎮 게임 전적 조회",
                "value": (
                    "`/er` : 이터널리턴 전적을 조회합니다.\n"
                    "`/lol` : 리그오브레전드 전적을 조회합니다.\n"
                    "`/mcuser` : 마인크래프트 유저 정보를 조회합니다.\n"
                    "`/mcserver` : 마인크래프트 서버 정보를 조회합니다.\n"
                    "`/pubg` : 배틀그라운드 전적을 조회합니다.\n"
                    "`/tft` : 전략적팀전투(롤체) 유저 정보를 조회합니다.\n"
                    "`/val` : 발로란트 유저 정보를 조회합니다."
                ),
                "inline": False,
            },
            {
                "name": "⚙️ 서버 관리",
                "value": "상세 명령어는 `/help is_admin:True`를 참고하세요.",
                "inline": False,
            },
        ]

        return self._build_info_embed(
            title=f"👋 {data.get('name', 'Bot')} 입니다.",
            description=f"{data.get('greeting', '')}{data.get('summary', '')}",
            fields=fields,
            thumbnail_url=avatar_url,
            footer_text="상세 도움말은 /help를 입력하세요." if avatar_url else None,
            footer_icon=avatar_url,
        )

    def admin_help_embed(self) -> discord.Embed:
        avatar_url = self.bot.user.display_avatar.url if self.bot.user else None

        fields = [
            {
                "name": "🔇 음성 제재",
                "value": (
                    "`/mute [유저] (시간)` : 마이크 차단\n"
                    "`/unmute [유저]` : 마이크 해제\n"
                    "`/vckick [유저] (사유)` : 음성 채널 강제 퇴장"
                ),
                "inline": False,
            },
            {
                "name": "🔨 서버 제재",
                "value": (
                    "`/timeout [유저] [시간] (사유)` : 타임아웃\n"
                    "`/kick [유저] (사유)` : 서버 추방\n"
                    "`/ban [유저] (사유)` : 서버 차단\n"
                    "`/unban [ID/닉네임]` : 차단 해제"
                ),
                "inline": False,
            },
            {
                "name": "⚙️ 시스템 설정",
                "value": (
                    "`/set log [server/punish/ticket] [#채널]` : 로그 채널 설정\n"
                    "`/set command [bot/ticket] [#채널]` : 명령어 채널 설정\n"
                    "`/reset log [server/punish/ticket]` : 로그 채널 초기화\n"
                    "`/reset command [bot/ticket]` : 명령어 채널 초기화\n"
                    "`/reset all` : 모든 설정 초기화"
                ),
                "inline": False,
            },
            {
                "name": "🎫 티켓 시스템",
                "value": (
                    "`/open` : 티켓 열기\n"
                    "`/close` : 티켓 닫기 버튼 전송\n"
                    "`/answer` : 답변을 임베드로 전송"
                ),
                "inline": False,
            },
        ]

        return self._build_info_embed(
            title="🛠️ 서버 관리자 명령어 가이드",
            description="서버 관리 권한이 있는 멤버만 사용 가능한 명령어입니다.",
            fields=fields,
            footer_text="시간 단위: s(초), m(분), h(시간), d(일) | 예: 10m, 1d",
            footer_icon=avatar_url,
        )

    async def send_help(self, target: discord.abc.Messageable | discord.Interaction, is_admin: bool = False, ephemeral: bool | None = None):
        embed = self.admin_help_embed() if is_admin else self.help_embed()
        use_ephemeral = is_admin if ephemeral is None else ephemeral

        if isinstance(target, discord.Interaction):
            if target.response.is_done():
                await target.followup.send(embed=embed, ephemeral=use_ephemeral)
            else:
                await target.response.send_message(embed=embed, ephemeral=use_ephemeral)
        else:
            await target.send(embed=embed)

    async def send_credit(self, interaction: discord.Interaction):
        data = self.credit_data
        avatar_url = self.bot.user.display_avatar.url if self.bot.user else None

        embed = self._build_info_embed(
            title=f"Thanks for using {data['bot_name']}",
            description=f"{data['bot_name']}를 함께 만들어주신 분들입니다.",
            fields=[
                {"name": "👤 Developer", "value": f"[@{data['developer']}](mailto:{data['contact']})", "inline": False},
                {"name": "🎨 Illustrator", "value": f"@{data['illustrator']}", "inline": False},
                {"name": "🤝 Supporter", "value": data["supporter"], "inline": False},
            ],
            thumbnail_url=avatar_url,
            footer_text=f"© 2026 {data['developer']} All rights reserved.",
        )
        await interaction.response.send_message(embed=embed)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        logger_cog = self.bot.get_cog("Logger")
        channel = logger_cog.get_log_channel(guild, "general") if logger_cog else None
        if not channel:
            channel = guild.system_channel
        if channel and guild.me and channel.permissions_for(guild.me).send_messages:
            await self.send_help(channel)

    @app_commands.command(name="help", description="명령어가 궁금할때")
    @app_commands.describe(is_admin="관리자 명령어 가이드 보기 여부")
    async def help(self, interaction: discord.Interaction, is_admin: bool = False):
        if is_admin and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 관리자 명령어 가이드는 관리자만 확인할 수 있습니다.",ephemeral=True)
        
        await self.send_help(interaction, is_admin=is_admin)

    @app_commands.command(name="credit", description="봇 개발에 도움을 주신 분들입니다.")
    async def credit(self, interaction: discord.Interaction):
        await self.send_credit(interaction)


async def setup(bot: commands.Bot):
    await bot.add_cog(Information(bot))