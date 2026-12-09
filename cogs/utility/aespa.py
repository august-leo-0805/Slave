import json
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


class Aespa(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        base_path = Path(__file__).resolve().parents[2]
        self.data_file = base_path / "data" / "aespa_data.json"

        with open(self.data_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.aespa_data = data["aespa_data"]

    def _build_sns_embed(self, title: str, fields: list[dict], color: int = 0xC88DDD) -> discord.Embed:
        """SNS 링크 안내용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, color=color)
        for field in fields:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        return embed

    def _build_not_found_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """정보 없음 안내용 신형 임베드를 구성합니다."""
        return discord.Embed(description=description, color=color)

    async def send_sns(self, interaction: discord.Interaction, name: str):
        data = self.aespa_data.get(name)
        if not data:
            embed = self._build_not_found_embed(f"❌ {name}의 대한 정보를 찾을수 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        if name == "aespa":
            fields = [
                {"name": "Facebook", "value": f"[바로가기](https://www.facebook.com/{data['facebook']})", "inline": False},
                {"name": "Instagram", "value": f"[바로가기](https://www.instagram.com/{data['instagram']})", "inline": False},
                {"name": "Tiktok", "value": f"[바로가기](https://www.tiktok.com/{data['tiktok']})", "inline": False},
                {"name": "Twitter", "value": f"[바로가기](https://www.x.com/{data['twitter']})", "inline": False},
                {"name": "Weibo", "value": f"[바로가기](https://weibo.com/u/{data['weibo']})", "inline": False},
                {"name": "Youtube", "value": f"[바로가기](https://www.youtube.com/{data['youtube']})", "inline": False},
            ]
        elif name in ["karina", "giselle"]:
            fields = [{"name": "Instagram", "value": f"[바로가기](https://www.instagram.com/{data['instagram']})", "inline": False}]
        elif name == "winter":
            fields = [
                {"name": "Instagram", "value": f"[바로가기](https://www.instagram.com/{data['instagram']})", "inline": False},
                {"name": "Pponyo's Instagram", "value": f"[바로가기](https://www.instagram.com/{data['pponyo']})", "inline": False},
            ]
        elif name == "ningning":
            fields = [
                {"name": "Instagram", "value": f"[바로가기](https://www.instagram.com/{data['instagram']})", "inline": False},
                {"name": "Weibo", "value": f"[바로가기](https://weibo.com/u/{data['weibo']})", "inline": False},
            ]
        else:
            embed = self._build_not_found_embed(f"❌ {name}의 대한 정보를 찾을수 없습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        embed = self._build_sns_embed(title=f"{data['emoji']} Be my æ, {name}'s SNS", fields=fields, color=0xC88DDD)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="aespa", description="aespa's SNS")
    @app_commands.choices(member=[
        app_commands.Choice(name="KARINA", value="karina"),
        app_commands.Choice(name="GISELLE", value="giselle"),
        app_commands.Choice(name="WINTER", value="winter"),
        app_commands.Choice(name="NINGNING", value="ningning"),
    ])
    async def aespa(self, interaction: discord.Interaction, member: str = None):
        if member is None:
            return await self.send_sns(interaction, "aespa")

        await self.send_sns(interaction, member)


# async def setup(bot):
#     await bot.add_cog(Aespa(bot))