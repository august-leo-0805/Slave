import os
from urllib.parse import quote
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()


class GitHub(commands.Cog):
    def __init__(self, bot):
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

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """안내/오류용 임베드를 생성합니다."""
        return discord.Embed(description=description, color=color)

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

    # github_group = app_commands.Group(name="github", description="깃허브 유저, 레포 정보를 조회합니다.")

    @app_commands.command(name="github", description="대충 깃허브 조회함.")
    @app_commands.describe(
        username="조회할 GitHub 아이디 (생략 시 연동된 계정으로 조회)",
        user="연동 계정을 조회할 디스코드 유저 (username과 동시 입력 불가)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def github_stats(self, interaction: discord.Interaction, username: str | None = None, user: discord.Member | None = None, force_update: bool = False):
        clean_name = (username or "").strip() or None
        if clean_name and user:
            embed = self._build_notice_embed("❌ `username`과 `user` 옵션은 동시에 사용할 수 없습니다.\n둘 중 하나만 입력해 주세요.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer()

        if not clean_name:
            account_cog = self.bot.get_cog("AccountManager")
            target_member = user or interaction.user
            linked = account_cog.get_account(target_member.id, "github") if account_cog else None
            linked_id = (linked.get("account_id") or "").strip() if linked else ""

            if not linked_id:
                who = "본인" if target_member == interaction.user else f"**{target_member.display_name}**님"
                embed = self._build_notice_embed(f"❌ {who}의 연동된 GitHub 계정이 없습니다.\n`/link` 명령어로 계정을 연동하거나 `username`을 직접 입력해 주세요.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            clean_name = linked_id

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
                embed = self._build_notice_embed(f"❌ `{clean_name}` 유저를 찾을 수 없거나 API 요청에 실패했습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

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

async def setup(bot):
    await bot.add_cog(GitHub(bot))