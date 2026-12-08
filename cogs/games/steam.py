from datetime import datetime
import json
import os
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

PT = ZoneInfo("America/Los_Angeles")
KST = ZoneInfo("Asia/Seoul")


class Steam(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("STEAM_API_KEY")
        self.web_api_base = "https://api.steampowered.com"
        self.store_base = "https://store.steampowered.com"
        self.session = aiohttp.ClientSession()

        base_path = Path(__file__).resolve().parents[2]
        self.sales_file = base_path / "data" / "steam_seasonal_sale.json"
        self._ensure_sales_file()

    async def cog_unload(self):
        if not self.session.closed:
            await self.session.close()

    @property
    def cache(self):
        return self.bot.get_cog("CacheManager")

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """안내/오류용 신형 임베드를 생성합니다."""
        return discord.Embed(description=description, color=color)

    def _build_steam_user_embed(self, interaction: discord.Interaction, user_info: dict) -> discord.Embed:
        """스팀 유저 프로필 조회용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=f"{user_info['persona_name']}'s STEAM", url=user_info["profile_url"], color=0x808080)

        if user_info.get("avatar_full"):
            embed.set_thumbnail(url=user_info["avatar_full"])

        status_line = f"상태: **{user_info['status_text']}** | 레벨: **Lv.{user_info['level']}**"
        if user_info.get("playing_game"):
            status_line += f"\n🎮 현재 플레이 중: **{user_info['playing_game']}**"

        recent_games = user_info.get("recent_games") or []
        if recent_games:
            recent_value = "\n".join([f"• **{g['name']}** — 최근 2주 {g['playtime_2weeks_h']}시간 / 총 {g['playtime_forever_h']}시간" for g in recent_games])
        else:
            recent_value = "최근 플레이 기록이 없거나 비공개입니다."

        fields = [
            {"name": "👤 프로필 정보", "value": status_line, "inline": False},
            {"name": "🕹️ 최근 플레이 게임", "value": recent_value, "inline": False},
            {"name": "🔗 프로필 링크", "value": f"[Steam 프로필 보기]({user_info['profile_url']})", "inline": False,},
        ]

        for field in fields:
            embed.add_field(name=field["name"], value=field["value"], inline=field["inline"])

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _build_seasonal_sale_embed(self, interaction: discord.Interaction, sales: list[dict]) -> discord.Embed:
        """스팀 시즌/테마 세일 일정용 신형 임베드를 구성합니다."""
        active_sales = [item for item in sales if item["is_active"] and item["url"]]
        if active_sales:
            lines = [
                f"🟢 **[{item['name']}]({item['url']})** 진행 중!\n"
                f"└ [세일 페이지 바로가기]({item['url']}) (종료: `{item['end_label']}`)"
                for item in active_sales
            ]
            embed = discord.Embed(title="🎉 STEAM SALE 진행 중", description="\n".join(lines), color=0x808080)
        else:
            lines = [
                f"**{idx}. {item['name']}** — {item['status']}\n"
                f"└ `{item['start_label']}` ~ `{item['end_label']}`"
                for idx, item in enumerate(sales, start=1)
            ]
            embed = discord.Embed(title="📅 STEAM SALES SCHEDULE (KST)", description="\n".join(lines), color=0x808080)

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _build_featured_sales_embed(self, interaction: discord.Interaction, region: str, lines: list[str]) -> discord.Embed:
        """스팀 단품 특가 할인용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=f"🏷️ STEAM SPECIALS ({region.upper()})", description="\n".join(lines), color=0x808080)
        embed.add_field(name="🔗 더 많은 할인 보기", value=f"[스팀 전체 할인 페이지 바로가기]({self.store_base}/specials/?cc={region.lower()})", inline=False)
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _ensure_sales_file(self):
        """세일 일정 JSON 파일이 없으면 빈 목록 파일을 생성합니다."""
        self.sales_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.sales_file.exists():
            with open(self.sales_file, "w", encoding="utf-8") as f:
                json.dump({"sales": []}, f, ensure_ascii=False, indent=2)

    def load_seasonal_sales(self) -> list[dict]:
        """별도 JSON 파일에서 시즌/테마 세일 일정을 구분 없이 불러와 상태 정보를 계산합니다."""
        self._ensure_sales_file()
        try:
            with open(self.sales_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ {self.sales_file.name} 로드 오류: {e}")
            return []

        items = raw.get("sales") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []

        now = datetime.now(KST)
        parsed = []

        for entry in items:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", "")).strip()
            start_str = str(entry.get("start_pt") or entry.get("start_kst") or "").strip()
            end_str = str(entry.get("end_pt") or entry.get("end_kst") or "").strip()
            url = str(entry.get("url", "")).strip() or None
            if not name or not start_str or not end_str:
                continue

            try:
                start_pt = datetime.strptime(start_str, "%Y-%m-%d %H:%M").replace(tzinfo=PT)
                end_pt = datetime.strptime(end_str, "%Y-%m-%d %H:%M").replace(tzinfo=PT)
            except ValueError:
                continue

            start_kst = start_pt.astimezone(KST)
            end_kst = end_pt.astimezone(KST)

            if start_kst <= now <= end_kst:
                status = "🟢 진행 중"
                order = 0
                is_active = True
            elif now < start_kst:
                days_left = max(1, (start_kst.date() - now.date()).days)
                status = f"⏳ 예정 (D-{days_left})"
                order = 1
                is_active = False
            else:
                status = "⚪ 종료"
                order = 2
                is_active = False

            parsed.append({
                "name": name,
                "start_label": start_kst.strftime("%Y-%m-%d %H:%M KST"),
                "end_label": end_kst.strftime("%Y-%m-%d %H:%M KST"),
                "status": status,
                "url": url,
                "is_active": is_active,
                "sort_key": (order, start_kst.timestamp()),
            })
        parsed.sort(key=lambda x: x["sort_key"])
        return parsed

    async def _fetch_json(self, url: str, params: Optional[dict] = None) -> Optional[dict]:
        try:
            async with self.session.get(url, params=params) as resp:
                if resp.status == 200:
                    return await resp.json()
        except Exception:
            pass
        return None

    async def resolve_steam_id(self, query: str) -> Optional[str]:
        """64비트 Steam ID 또는 커스텀 URL(vanity name)을 Steam ID로 변환합니다."""
        cleaned = query.strip().rstrip("/")
        if "/id/" in cleaned:
            cleaned = cleaned.split("/id/")[-1].split("/")[0]
        elif "/profiles/" in cleaned:
            cleaned = cleaned.split("/profiles/")[-1].split("/")[0]

        if cleaned.isdigit() and len(cleaned) >= 17:
            return cleaned

        if not self.api_key:
            return None

        data = await self._fetch_json(
            f"{self.web_api_base}/ISteamUser/ResolveVanityURL/v1/",
            params={"key": self.api_key, "vanityurl": cleaned},
        )
        res = (data or {}).get("response", {})
        if res.get("success") == 1:
            return res.get("steamid")
        return None

    async def fetch_user_summary(self, query: str) -> Optional[dict]:
        """스팀 유저 요약, 레벨, 최근 플레이 게임 정보를 조회합니다."""
        if not self.api_key:
            return None

        steam_id = await self.resolve_steam_id(query)
        if not steam_id:
            return None

        summary_json = await self._fetch_json(
            f"{self.web_api_base}/ISteamUser/GetPlayerSummaries/v2/",
            params={"key": self.api_key, "steamids": steam_id},
        )
        players = ((summary_json or {}).get("response") or {}).get("players") or []
        if not players:
            return None

        player = players[0]
        level_json = await self._fetch_json(
            f"{self.web_api_base}/IPlayerService/GetSteamLevel/v1/",
            params={"key": self.api_key, "steamid": steam_id},
        )
        level = ((level_json or {}).get("response") or {}).get("player_level", 0)

        recent_json = await self._fetch_json(
            f"{self.web_api_base}/IPlayerService/GetRecentlyPlayedGames/v1/",
            params={"key": steam_id, "count": 3},
        )
        recent_games = ((recent_json or {}).get("response") or {}).get("games") or []

        state_map = {
            0: "오프라인",
            1: "온라인",
            2: "바쁨",
            3: "자리 비움",
            4: "낮잠 중",
            5: "거래 희망",
            6: "플레이 희망",
        }

        return {
            "steam_id": steam_id,
            "persona_name": player.get("personaname", query),
            "profile_url": player.get("profileurl", f"https://steamcommunity.com/profiles/{steam_id}"),
            "avatar_full": player.get("avatarfull"),
            "status_text": state_map.get(player.get("personastate", 0), "알 수 없음"),
            "playing_game": player.get("gameextrainfo"),
            "level": level,
            "recent_games": [
                {
                    "name": g.get("name", "Unknown"),
                    "playtime_2weeks_h": round((g.get("playtime_2weeks", 0) or 0) / 60, 1),
                    "playtime_forever_h": round((g.get("playtime_forever", 0) or 0) / 60, 1),
                }
                for g in recent_games
            ],
        }

    async def fetch_featured_sales(self, cc: str = "kr", limit: int = 5) -> list[dict]:
        """스팀 스토어 단품 특가/할인 목록을 가져옵니다."""
        data = await self._fetch_json(
            f"{self.store_base}/api/featuredcategories/",
            params={"cc": cc, "l": "koreana"},
        )
        if not isinstance(data, dict):
            return []

        specials = ((data.get("specials") or {}).get("items")) or []
        discounted = []
        seen_ids = set()

        for item in specials:
            app_id = item.get("id")
            if not app_id or app_id in seen_ids:
                continue
            discount_percent = item.get("discount_percent", 0) or 0
            if discount_percent <= 0:
                continue
            seen_ids.add(app_id)
            discounted.append({
                "id": app_id,
                "name": item.get("name", "Unknown"),
                "discount_percent": discount_percent,
                "final_price": item.get("final_price", 0),
                "original_price": item.get("original_price", 0),
                "currency": item.get("currency", "KRW"),
            })

        discounted.sort(key=lambda x: x["discount_percent"], reverse=True)
        return discounted[:limit]

    @staticmethod
    def _format_price(amount: int, currency: str) -> str:
        if currency == "KRW":
            return f"₩{amount // 100:,}"
        return f"{amount / 100:,.2f} {currency}"

    steam_group = app_commands.Group(name="steam", description="스팀 프로필 및 할인 정보를 조회합니다.")

    @steam_group.command(name="user", description="스팀 유저 프로필 및 최근 플레이 정보를 조회합니다.")
    @app_commands.describe(query="Steam ID(64비트), 커스텀 URL 이름, 또는 프로필 링크", force_update="캐시를 무시하고 강제 갱신 여부")
    async def steam_user(self, interaction: discord.Interaction, query: str, force_update: bool = False):
        await interaction.response.defer()

        if not self.api_key:
            embed = self._build_notice_embed("❌ `STEAM_API_KEY`가 설정되지 않았습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        cache_key = f"steam user - {query.strip().lower()}"
        cached_entry = self.cache.get(cache_key) if (self.cache and not force_update) else None
        user_info = cached_entry.get("data") if cached_entry else None

        if not user_info:
            user_info = await self.fetch_user_summary(query)
            if not user_info:
                embed = self._build_notice_embed(f"❌ **{query}** 스팀 유저를 찾을 수 없습니다. (프로필이 비공개일 수도 있습니다.)")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            if self.cache:
                self.cache.set(cache_key, {"data": user_info})

        embed = self._build_steam_user_embed(interaction=interaction, user_info=user_info)
        await interaction.followup.send(embed=embed)

    @steam_group.command(name="sale", description="스팀 할인 게임 또는 세일 일정을 조회합니다.")
    @app_commands.describe(
        mode="조회 유형 (기본값: 단품 특가 할인)",
        region="스토어 국가 코드 (단품 특가 조회 시 적용, 기본값: kr)",
        force_update="캐시를 무시하고 강제 갱신 여부"
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="단품 특가 할인", value="deals"),
            app_commands.Choice(name="세일 일정", value="seasonal"),
        ],
        region=[
            app_commands.Choice(name="한국 (KRW)", value="kr"),
            app_commands.Choice(name="미국 (USD)", value="us"),
            app_commands.Choice(name="일본 (JPY)", value="jp"),
        ],
    )
    async def steam_sale(self, interaction: discord.Interaction, mode: str = "deals", region: str = "kr", force_update: bool = False):
        await interaction.response.defer()

        if mode == "seasonal":
            sales = self.load_seasonal_sales()
            if not sales:
                embed = self._build_notice_embed("❌ 세일 일정을 알 수 없습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            embed = self._build_seasonal_sale_embed(interaction=interaction, sales=sales)
            return await interaction.followup.send(embed=embed)

        cache_key = f"steam sale - {region.lower()}"
        cached_entry = self.cache.get(cache_key) if (self.cache and not force_update) else None
        deals = cached_entry.get("data") if cached_entry else None

        if not deals:
            deals = await self.fetch_featured_sales(cc=region.lower(), limit=5)
            if not deals:
                embed = self._build_notice_embed("❌ 현재 할인 정보를 불러오지 못했습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            if self.cache:
                self.cache.set(cache_key, {"data": deals})

        deals = deals[:5]
        lines = []
        for idx, item in enumerate(deals, start=1):
            curr = item["currency"]
            orig_str = self._format_price(item["original_price"], curr)
            final_str = self._format_price(item["final_price"], curr)
            store_url = f"{self.store_base}/app/{item['id']}/"
            lines.append(
                f"**{idx}. [{item['name']}]({store_url})**"
                f"└ ~~{orig_str}~~ → **{final_str}**(-{item['discount_percent']}%)"
                )

        embed = self._build_featured_sales_embed(interaction=interaction, region=region, lines=lines)
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Steam(bot))