import os
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()


class GitHub(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("GITHUB_API_KEY")
        self.base_url = "https://api.github.com"
        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.api_key}"
        }

    async def fetch_github_data(self, username: str):
        async with aiohttp.ClientSession(headers=self.headers) as session:
            user_url = f"{self.base_url}/users/{username}"
            async with session.get(user_url) as user_res:
                if user_res.status != 200:
                    return None
                user_data = await user_res.json()

            repos_url = f"{self.base_url}/users/{username}/repos?per_page=100"
            async with session.get(repos_url) as repos_res:
                if repos_res.status != 200:
                    return user_data, []
                repos_data = await repos_res.json()

            top_repos = sorted(repos_data, key=lambda repo: repo.get("stargazers_count", 0), reverse=True,)[:3]

            return user_data, top_repos

    @app_commands.command(name="github", description="대충 깃허브 조회함.")
    async def github_stats(self, interaction: discord.Interaction, username: str):
        await interaction.response.defer()

        result = await self.fetch_github_data(username)
        if result is None:
            return await interaction.followup.send(f"❌ `{username}` 유저를 찾을 수 없거나 API 요청에 실패했습니다.")

        user_data, top_repos = result

        login = user_data["login"]
        display_name = user_data.get("name")

        
        if display_name and display_name.strip().lower() != login.lower():
            name = f"@{login}({display_name})"
        else:
            name = f"@{login}"

        embed = discord.Embed(
            title=f"{name}'s GitHub",
            url=user_data["html_url"],
            description=user_data.get("bio") or "소개글 없음",
            color=0x808080,
        )

        embed.set_thumbnail(url=user_data["avatar_url"])

        embed.add_field(name="팔로워", value=f"{user_data['followers']:,}명", inline=True)
        embed.add_field(name="팔로잉", value=f"{user_data['following']:,}명", inline=True)
        embed.add_field(name="공개 레포", value=f"{user_data['public_repos']:,}개", inline=True)

        if top_repos:
            repo_lines = []
            for idx, repo in enumerate(top_repos, start=1):
                lang = repo.get("language") or "언어 미지정"
                stars = repo.get("stargazers_count", 0)
                desc = repo.get("description") or "설명 없음"
                if len(desc) > 50:
                    desc = desc[:47] + "..."

                repo_lines.append(f"**{idx}. [{repo['name']}]({repo['html_url']})** (`{lang}`) · ⭐ {stars:,}\n└ {desc}")

        embed.add_field(name="🏆 대표 레포지토리", value="\n".join(repo_lines) if top_repos else "공개된 레포지토리가 없습니다.", inline=False)
        
        await interaction.followup.send(embed=embed)

async def setup(bot: commands.Bot):
    await bot.add_cog(GitHub(bot))