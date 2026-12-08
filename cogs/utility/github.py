import os
from urllib.parse import quote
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
        }
        if self.api_key:
            self.headers["Authorization"] = f"Bearer {self.api_key}"

    @property
    def cache(self):
        return self.bot.get_cog("CacheManager")

    def _build_github_profile_embed(self, user_data: dict, top_repos: list) -> discord.Embed:
        """GitHub 프로필 및 대표 레포지토리용 신형 임베드를 구성합니다."""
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
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=user_data["avatar_url"])

        repo_lines = []
        for idx, repo in enumerate(top_repos or [], start=1):
            lang = repo.get("language") or "언어 미지정"
            stars = repo.get("stargazers_count", 0)
            desc = repo.get("description") or "설명 없음"
            if len(desc) > 50:
                desc = desc[:47] + "..."

            repo_lines.append(f"**{idx}. [{repo['name']}]({repo['html_url']})** (`{lang}`) · ⭐ {stars:,}\n└ {desc}")

        fields = [
            {"name": "팔로워", "value": f"{user_data['followers']:,}명", "inline": True},
            {"name": "팔로잉", "value": f"{user_data['following']:,}명", "inline": True},
            {"name": "공개 레포", "value": f"{user_data['public_repos']:,}개", "inline": True},
            {"name": "🏆 대표 레포지토리", "value": "\n".join(repo_lines) if repo_lines else "공개된 레포지토리가 없습니다.", "inline": False,},
        ]

        for field in fields:
            embed.add_field(name=field["name"], value=field["value"], inline=field["inline"])

        return embed

    async def fetch_github_data(self, username: str):
        encoded_user = quote(username.strip())
        async with aiohttp.ClientSession(headers=self.headers) as session:
            user_url = f"{self.base_url}/users/{encoded_user}"
            async with session.get(user_url) as user_res:
                if user_res.status != 200:
                    return None
                user_data = await user_res.json()

            repos_url = f"{self.base_url}/users/{encoded_user}/repos?per_page=100"
            async with session.get(repos_url) as repos_res:
                if repos_res.status != 200:
                    return user_data, []
                repos_data = await repos_res.json()

            top_repos = sorted(
                repos_data,
                key=lambda repo: repo.get("stargazers_count", 0),
                reverse=True,
            )[:3]

            return user_data, top_repos

    @app_commands.command(name="github", description="대충 깃허브 조회함.")
    @app_commands.describe(username="조회할 GitHub 아이디", force_update="캐시를 무시하고 강제 갱신 여부")
    async def github_stats(self, interaction: discord.Interaction, username: str, force_update: bool = False):
        await interaction.response.defer()

        clean_name = username.strip()
        cache_key = f"github - {clean_name.lower()}"

        user_data = None
        top_repos = None

        cached_entry = self.cache.get(cache_key) if (self.cache and not force_update) else None
        if cached_entry and isinstance(cached_entry.get("data"), dict):
            user_data = cached_entry["data"].get("user")
            top_repos = cached_entry["data"].get("top_repos")

        if user_data is None or top_repos is None:
            result = await self.fetch_github_data(clean_name)
            if result is None:
                return await interaction.followup.send(f"❌ `{clean_name}` 유저를 찾을 수 없거나 API 요청에 실패했습니다.")

            user_data, top_repos = result
            if self.cache:
                self.cache.set(
                    cache_key,
                    {
                        "username": clean_name,
                        "data": {
                            "user": user_data,
                            "top_repos": top_repos,
                        },
                    },
                )

        embed = self._build_github_profile_embed(user_data=user_data, top_repos=top_repos)
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(GitHub(bot))