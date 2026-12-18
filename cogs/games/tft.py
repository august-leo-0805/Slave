import json
import os
import re
from pathlib import Path
from urllib.parse import quote

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()


class TFT(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.api_key = os.getenv("RIOT_API_KEY")

        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.regions_file = data_dir / "riot_regions.json"

        with self.regions_file.open("r", encoding="utf-8") as f:
            regions_data = json.load(f)

        self.platform_alias = regions_data["platform_alias"]
        self.region_map = {
            platform: region
            for region, platforms in regions_data["region_map"].items()
            for platform in platforms
        }

    @property
    def cache(self):
        return self.bot.get_cog("CacheManager")

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """안내/오류용 신형 임베드를 생성합니다."""
        return discord.Embed(description=description, color=color)

    def _build_tft_profile_embed(self, interaction: discord.Interaction, riot_id: str, platform_code: str, ddragon_version: str, icon: int, data: dict) -> discord.Embed:
        """TFT 전적 조회용 신형 임베드를 구성합니다."""
        opgg_region = re.sub(r'\d+', '', platform_code)
        encoded_id = quote(riot_id.replace('#', '-'))

        embed = discord.Embed(title=f"{riot_id}'s TFT", color=0x808080)
        embed.set_thumbnail(url=f"https://ddragon.leagueoflegends.com/cdn/{ddragon_version}/img/profileicon/{icon}.png")

        tft_ranked = data['ranked_tft']
        t_total = tft_ranked['w'] + tft_ranked['l']
        t_wr = round(tft_ranked['w'] / t_total * 100, 1) if t_total > 0 else 0

        double_up = data['double_up']
        d_total = double_up['w'] + double_up['l']
        d_wr = round(double_up['w'] / d_total * 100, 1) if d_total > 0 else 0

        fields = [
            {"name": "랭크 게임", "value": f"**{tft_ranked['tier']}** | {tft_ranked['lp']} LP\n{tft_ranked['w']}승 {tft_ranked['l']}패 ({t_wr}%)", "inline": False},
            {"name": "더블 업", "value": f"**{double_up['tier']}** | {double_up['lp']} LP\n{double_up['w']}승 {double_up['l']}패 ({d_wr}%)", "inline": False},
            {"name": "🔗 상세 전적", "value": f"[전적 보러가기](https://www.op.gg/tft/summoners/{opgg_region}/{encoded_id})", "inline": False},
        ]

        for field in fields:
            embed.add_field(name=field["name"], value=field["value"], inline=field["inline"])

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    async def _request(self, session, base_url, endpoint):
        """기본 URL과 엔드포인트를 조합하여 요청을 보내고 JSON을 반환하는 공통 헬퍼 메서드"""
        url = f"{base_url}{endpoint}"
        headers = {"X-Riot-Token": self.api_key}

        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    return await resp.json()
        except Exception:
            pass
        return None

    async def get_latest_ddragon_version(self, session):
        try:
            async with session.get("https://ddragon.leagueoflegends.com/api/versions.json") as resp:
                if resp.status == 200:
                    versions = await resp.json()
                    return versions[0]
        except Exception:
            pass
        return "14.12.1"

    async def fetch_tft_data(self, platform, name, tag):
        routing = self.region_map.get(platform, 'asia')

        routing_base = f"https://{routing}.api.riotgames.com"
        platform_base = f"https://{platform}.api.riotgames.com"

        async with aiohttp.ClientSession() as session:
            acc_data = await self._request(session, routing_base, f"/riot/account/v1/accounts/by-riot-id/{quote(name)}/{quote(tag)}")
            if not acc_data:
                return None
            puuid = acc_data['puuid']

            sum_data = await self._request(session, platform_base, f"/tft/summoner/v1/summoners/by-puuid/{puuid}")
            if not sum_data:
                return None
            profile_icon = sum_data.get('profileIconId', 1)
            level = sum_data.get('summonerLevel', 0)

            league_data = await self._request(session, platform_base, f"/tft/league/v1/by-puuid/{puuid}") or []

            res = {
                "level": level,
                "icon": profile_icon,
                "ranked_tft": {"tier": "Unranked", "lp": 0, "w": 0, "l": 0},
                "double_up": {"tier": "Unranked", "lp": 0, "w": 0, "l": 0},
                "total_w": 0,
                "total_l": 0,
            }

            for entry in league_data:
                q_type = entry.get("queueType")
                info = {
                    "tier": f"{entry.get('tier', 'Unranked')} {entry.get('rank', '')}".strip(),
                    "lp": entry.get("leaguePoints", 0),
                    "w": entry.get("wins", 0),
                    "l": entry.get("losses", 0),
                }

                if q_type == "RANKED_TFT":
                    res["ranked_tft"] = info
                elif q_type == "RANKED_TFT_DOUBLE_UP":
                    res["double_up"] = info

                res["total_w"] += entry.get("wins", 0)
                res["total_l"] += entry.get("losses", 0)
            return res

    @app_commands.command(name="tft", description="전략적 팀 전투(TFT) 전적을 조회합니다.")
    @app_commands.describe(
        riot_id="라이엇 ID (생략 시 연동된 계정으로 조회)",
        user="연동 계정을 조회할 디스코드 유저 (선택사항)",
        platform="서버 지역 (예: kr, jp, na, euw / 생략 시 연동 계정 또는 KR)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    @app_commands.describe(
        riot_id="라이엇 ID (생략 시 연동된 계정으로 조회)",
        user="연동 계정을 조회할 디스코드 유저 (riot_id와 동시 입력 불가)",
        platform="서버 지역 (예: kr, jp, na, euw / 생략 시 연동 계정 또는 KR)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def tft_stats(self, interaction: discord.Interaction, riot_id: str | None = None, user: discord.Member | None = None, platform: str | None = None, force_update: bool = False):
        riot_id = (riot_id or "").strip() or None
        if riot_id and user:
            embed = self._build_notice_embed("❌ `riot_id`와 `user` 옵션은 동시에 사용할 수 없습니다.\n둘 중 하나만 입력해 주세요.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer()
        platform = (platform or "").strip() or None

        if not riot_id:
            account_cog = self.bot.get_cog("AccountManager")
            target_member = user or interaction.user
            linked = account_cog.get_account(target_member.id, "riot") if account_cog else None

            if not linked:
                who = "본인" if target_member == interaction.user else f"**{target_member.display_name}**님"
                embed = self._build_notice_embed(
                    f"❌ {who}의 연동된 Riot 계정이 없습니다.\n"
                    "`/link` 명령어로 계정을 연동하거나 `riot_id`를 직접 입력해 주세요."
                )
                return await interaction.followup.send(embed=embed, ephemeral=True)

            riot_id = linked["account_id"]
            if not platform:
                platform = linked.get("sub_info") or "kr"

        platform = (platform or "kr").strip().lower() or "kr"

        if "#" not in riot_id:
            embed = self._build_notice_embed("💡 예시: `Hide on bush#KR1`처럼 태그(#)를 포함하여 입력해주세요.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        name, tag = riot_id.rsplit("#", 1)
        name, tag = name.strip(), tag.strip()

        platform_code = self.platform_alias.get(platform, platform)
        if platform_code not in self.region_map:
            valid_list = ", ".join(self.platform_alias.keys())
            embed = self._build_notice_embed(f"❌ 알 수 없는 지역입니다.\n지원: `{valid_list}`")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        cache_key = f"tft {platform_code} - {riot_id}"
        data, level, icon = None, None, None

        if not force_update:
            cached_entry = self.cache.get(cache_key)
            if cached_entry:
                data = cached_entry.get('data')
                level = cached_entry.get('level')
                icon = cached_entry.get('icon')

        if data is None:
            try:
                raw_res = await self.fetch_tft_data(platform_code, name, tag)
                if not raw_res:
                    raise Exception("No Data")

                level = raw_res.pop("level")
                icon = raw_res.pop("icon")
                data = raw_res
            except Exception:
                embed = self._build_notice_embed(f"❌ **{riot_id}** 소환사를 찾을 수 없습니다. (이름 및 태그 확인)")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            self.cache.set(cache_key, {
                "region": platform_code,
                "riotid": riot_id,
                "level": level,
                "icon": icon,
                "data": data
            })

        async with aiohttp.ClientSession() as session:
            ddragon_version = await self.get_latest_ddragon_version(session)

        embed = self._build_tft_profile_embed(interaction=interaction, riot_id=riot_id, platform_code=platform_code, ddragon_version=ddragon_version, icon=icon, data=data)

        await interaction.followup.send(embed=embed)

    @tft_stats.autocomplete("platform")
    async def tft_platform_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        current_lower = current.strip().lower()
        choices = []

        for alias, platform_code in self.platform_alias.items():
            region = self.region_map.get(platform_code, "")
            label = f"{alias.upper()} ({platform_code} / {region})" if region else f"{alias.upper()} ({platform_code})"
            if (
                current_lower
                and current_lower not in alias.lower()
                and current_lower not in platform_code.lower()
                and current_lower not in region.lower()
            ):
                continue
            choices.append(app_commands.Choice(name=label[:100], value=alias))

        return choices[:25]


async def setup(bot):
    await bot.add_cog(TFT(bot))