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
                print(f"⚠️ bot_data.json 로드 오류: {e}")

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

    def _format_command_line(self, cmd: app_commands.Command) -> str:
        """슬래시 명령어의 이름, 파라미터([필수], (선택)), 설명을 한 줄 문자열로 포맷팅합니다."""
        params = []
        for param in cmd.parameters:
            if param.required:
                params.append(f"[{param.display_name}]")
            else:
                params.append(f"({param.display_name})")

        param_str = f" {' '.join(params)}" if params else ""
        desc = cmd.description or "설명 없음"
        return f"`/{cmd.qualified_name}{param_str}` : {desc}"

    def _is_admin_command(self, cmd: app_commands.Command) -> bool:
        """명령어 또는 상위 그룹에 관리자 권한 제한이 있는지 판별합니다."""
        if cmd.default_permissions and cmd.default_permissions.administrator:
            return True
        if cmd.parent and cmd.parent.default_permissions and cmd.parent.default_permissions.administrator:
            return True
        return False

    def _collect_commands(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """등록된 앱 명령어 트리를 순회하여 일반/관리자 카테고리별로 자동 분류합니다."""
        user_categories: dict[str, list[str]] = {
            "✨ 유틸리티": [],
            "🎮 게임 전적 및 정보": [],
            "🎫 기타 및 문의": [],
        }
        admin_categories: dict[str, list[str]] = {
            "🔨 서버 및 음성 제재": [],
            "⚙️ 시스템 및 채널 설정": [],
            "🎫 티켓 관리": [],
            "🛠️ 기타 관리자 명령어": [],
        }

        mod_commands = {"mute", "unmute", "deafen", "undeafen", "vckick", "timeout", "untimeout", "kick", "ban", "unban"}

        for item in self.bot.tree.get_commands():
            if isinstance(item, app_commands.Group):
                subcommands = [sub for sub in item.walk_commands() if isinstance(sub, app_commands.Command)]
            elif isinstance(item, app_commands.Command):
                subcommands = [item]
            else:
                continue

            for cmd in subcommands:
                cog = cmd.binding
                module_name = cog.__module__ if cog else ""
                line = self._format_command_line(cmd)
                is_admin = self._is_admin_command(cmd)

                if is_admin:
                    if cmd.name in mod_commands:
                        admin_categories["🔨 서버 및 음성 제재"].append(line)
                    elif module_name.endswith(".settings") or cmd.root_parent and cmd.root_parent.name in {"set", "reset"}:
                        admin_categories["⚙️ 시스템 및 채널 설정"].append(line)
                    elif module_name.endswith(".ticket"):
                        admin_categories["🎫 티켓 관리"].append(line)
                    else:
                        admin_categories["🛠️ 기타 관리자 명령어"].append(line)
                else:
                    if ".games." in module_name:
                        user_categories["🎮 게임 전적 및 정보"].append(line)
                    elif ".utility." in module_name:
                        user_categories["✨ 유틸리티"].append(line)
                    else:
                        user_categories["🎫 기타 및 문의"].append(line)

        user_categories = {k: sorted(v) for k, v in user_categories.items() if v}
        admin_categories = {k: sorted(v) for k, v in admin_categories.items() if v}
        return user_categories, admin_categories

    def _add_chunked_fields(self, fields: list[dict], category_name: str, lines: list[str], limit: int = 1000):
        """디스코드 Embed Field 글자 수 제한(1024자)을 넘지 않도록 안전하게 분할하여 추가합니다."""
        chunk = []
        current_len = 0
        part = 1

        for line in lines:
            if current_len + len(line) + 1 > limit and chunk:
                field_title = category_name if part == 1 else f"{category_name} ({part})"
                fields.append({"name": field_title, "value": "\n".join(chunk), "inline": False})
                chunk = [line]
                current_len = len(line)
                part += 1
            else:
                chunk.append(line)
                current_len += len(line) + 1

        if chunk:
            field_title = category_name if part == 1 else f"{category_name} ({part})"
            fields.append({"name": field_title, "value": "\n".join(chunk), "inline": False})

    def help_embed(self) -> discord.Embed:
        data = self.help_data
        avatar_url = self.bot.user.display_avatar.url if self.bot.user else None
        user_categories, _ = self._collect_commands()

        fields = []
        for cat_name, lines in user_categories.items():
            self._add_chunked_fields(fields, cat_name, lines)

        fields.append({
            "name": "⚙️ 서버 관리",
            "value": "관리자 전용 명령어는 `/help is_admin:True`를 참고하세요.",
            "inline": False,
        })

        return self._build_info_embed(
            title=f"👋 {data.get('name', 'Bot')} 입니다.",
            description=f"{data.get('greeting', '')}\n{data.get('summary', '')}".strip(),
            fields=fields,
            thumbnail_url=avatar_url,
            footer_text="[필수] / (선택) 파라미터 | 상세 도움말: /help",
            footer_icon=avatar_url,
        )

    def admin_help_embed(self) -> discord.Embed:
        avatar_url = self.bot.user.display_avatar.url if self.bot.user else None
        _, admin_categories = self._collect_commands()

        fields = []
        for cat_name, lines in admin_categories.items():
            self._add_chunked_fields(fields, cat_name, lines)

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
            title=f"Thanks for using {data.get('bot_name')}",
            description=f"{data.get('bot_name')}를 함께 만들어주신 분들입니다.",
            fields=[
                {"name": "👤 Developer", "value": f"[@{data.get('developer')}](mailto:{data.get('contact')})", "inline": False},
                {"name": "🎨 Illustrator", "value": f"@{data.get('illustrator')}", "inline": False},
                {"name": "🤝 Supporter", "value": data.get('supporter'), "inline": False},
            ],
            thumbnail_url=avatar_url,
            footer_text=f"© 2026 {data.get('developer')} All rights reserved.",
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
            return await interaction.response.send_message("❌ 관리자 명령어 가이드는 관리자만 확인할 수 있습니다.", ephemeral=True)

        await self.send_help(interaction, is_admin=is_admin)

    @app_commands.command(name="credit", description="봇 개발에 도움을 주신 분들입니다.")
    async def credit(self, interaction: discord.Interaction):
        await self.send_credit(interaction)


async def setup(bot):
    await bot.add_cog(Information(bot))