import random
import discord
from discord import app_commands
from discord.ext import commands


class Choose(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def _build_choose_embed(self, title: str, description: str, color: int = 0x808080, fields: list[dict] | None = None, footer_text: str | None = None, footer_icon: str | None = None) -> discord.Embed:
        """선택 결과 및 안내용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color)
        for field in fields or []:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        if footer_text:
            embed.set_footer(text=footer_text, icon_url=footer_icon)
        return embed

    @app_commands.command(name="choose", description="여러 선택지 중 하나를 무작위로 골라줍니다.")
    @app_commands.describe(options="선택지들을 띄어쓰기로 구분하여 입력해주세요 (예: 짜장면 짬뽕 탕수육)")
    async def choose(self, interaction: discord.Interaction, options: str):
        option_list = [opt.strip() for opt in options.split() if opt.strip()]

        if len(option_list) < 2:
            embed = self._build_choose_embed(
                title="❓ 선택지가 부족함",
                description="최소 2개 이상의 선택지를 띄어쓰기로 구분하여 입력해주세요.\n예: `/choose 짜장면 짬뽕 탕수육`",
            )
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        select = random.choice(option_list)

        embed = self._build_choose_embed(
            title="🤔 제 선택은요...",
            description=f"작성하신 **{len(option_list)}개**의 선택지 중에서 골라봤어요!",
            fields=[
                {"name": "📋 후보 목록", "value": f"`{'`, `'.join(option_list)}`", "inline": False},
                {"name": "✨ 최종 결정", "value": f"🎉 **{select}**", "inline": False},
            ],
            footer_text=f"요청자: {interaction.user.display_name}",
            footer_icon=interaction.user.display_avatar.url,
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Choose(bot))