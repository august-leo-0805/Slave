import json
from pathlib import Path
import random
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands


class Kill(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_path = Path(__file__).resolve().parents[2]
        self.dying_file = base_path / "data" / "dying_data.json"
        self.monsters = []
        self.death_messages = []

        if self.dying_file.exists():
            try:
                with open(self.dying_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    cmd_data = data.get("kill_command", {})
                    if cmd_data.get("monsters"):
                        self.monsters = cmd_data["monsters"]
                    if cmd_data.get("death_messages"):
                        self.death_messages = cmd_data["death_messages"]
            except Exception as e:
                print(f"⚠️ dying_data.json 로드 오류: {e}")

    def _build_kill_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """사망 사유 출력용 신형 임베드를 구성합니다."""
        return discord.Embed(description=description, color=color)

    @app_commands.command(name="kill", description="대상 또는 본인의 사망 사유를 보여줍니다.")
    @app_commands.describe(target="사망 대상 (유저를 지목하거나 자유로운 텍스트 입력 가능)")
    async def kill_reason(self, interaction: discord.Interaction, target: Optional[str] = None):
        if target is None:
            target_name = interaction.user.display_name
            target_is_author = True
        else:
            if target.startswith("<@") and target.endswith(">"):
                clean_id = target.strip("<@!>")
                member = interaction.guild.get_member(int(clean_id)) if (interaction.guild and clean_id.isdigit()) else None
                target_name = member.display_name if member else target
                target_is_author = member == interaction.user
            else:
                target_name = target
                target_is_author = target in (interaction.user.name, interaction.user.display_name)

        chosen_msg = random.choice(self.death_messages)

        if "{attacker}" in chosen_msg:
            if target is None or target_is_author:
                attacker_name = f"[**{random.choice(self.monsters)}**]"
            else:
                possible_attackers = [
                    f"[**{random.choice(self.monsters)}**]",
                    f"[**{interaction.user.display_name}**]",
                ]
                attacker_name = random.choice(possible_attackers)
            full_message = chosen_msg.format(attacker=attacker_name)
        else:
            full_message = chosen_msg

        embed = self._build_kill_embed(description=f"[**{target_name}**]이(가) {full_message}")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Kill(bot))