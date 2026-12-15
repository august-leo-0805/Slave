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
    def __init__(self, bot):
        self.bot = bot
        self.api_key = os.getenv("STEAM_API_KEY")
        self.web_api_base = "https://api.steampowered.com"
        self.store_base = "https://store.steampowered.com"
        self.session = aiohttp.ClientSession()

        base_path = Path(__file__).resolve().parents[2]
        self.sales_file = base_path / "data" / "steam_events.json"
        self._ensure_sales_file()

    async def cog_unload(self):
        if not self.session.closed:
            await self.session.close()

    @property
    def cache(self):
        return self.bot.get_cog("CacheManager")

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        """안내/오류용 임베드를 생성합니다."""
        return discord.Embed(description=description, color=color)

    def _build_steam_user_embed(self, interaction: discord.Interaction, user_info: dict) -> discord.Embed:
        """스팀 유저 프로필 조회용 임베드를 구성합니다."""
        embed = discord.Embed(title=f"{user_info['persona_name']}'s STEAM", color=0x808080)

        if user_info.get("avatar_full"):
            embed.set_thumbnail(url=user_info["avatar_full"])

        status_line = f"상태: **{user_info['status_text']}** | 레벨: **Lv.{user_info['level']}**"
        if user_info.get("game_count") is not None:
            status_line += f" | 보유 게임: **{user_info['game_count']}개**"
        if user_info.get("playing_game"):
            status_line += f"\n🎮 현재 플레이 중: **{user_info['playing_game']}**"

        recent_games = user_info.get("recent_games") or []
        if recent_games:
            recent_value = "\n".join([
                f"• **{g['name']}** — 최근 2주 {g['playtime_2weeks_h']}시간 / 총 {g['playtime_forever_h']}시간"
                for g in recent_games
            ])
        else:
            recent_value = "최근 2주간 플레이 기록이 없거나 비공개입니다."

        top_games = user_info.get("top_games") or []
        if top_games:
            top_value = "\n".join([f"• **{g['name']}** — 총 {g['playtime_forever_h']}시간" for g in top_games])
        else:
            top_value = "보유 게임 기록이 없거나 비공개입니다."

        fields = [
            {"name": "👤 프로필 정보", "value": status_line, "inline": False},
            {"name": "🕹️ 최근 플레이 게임 (2주)", "value": recent_value, "inline": False},
            {"name": "🏆 최다 플레이 게임 (Top 3)", "value": top_value, "inline": False},
            {"name": "🔗 프로필 링크", "value": f"[Steam 프로필 보기]({user_info['profile_url']})", "inline": False},
        ]

        for field in fields:
            embed.add_field(name=field["name"], value=field["value"], inline=field["inline"])

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _build_seasonal_sale_embed(self, interaction: discord.Interaction, sales: list[dict], filter_label: str = "전체 이벤트") -> discord.Embed:
        """스팀 시즌/테마/Next Fest 일정용 임베드를 구성합니다."""
        active_sales = [item for item in sales if item["is_active"]]

        if active_sales:
            lines = [
                (
                    f"🟢 **[{item['category_label']}] "
                    f"[{item['name']}]({self.store_base})** 진행 중!\n"
                    f"└ [세일 페이지 바로가기]({self.store_base}) "
                    f"(종료: `{item['end_label']}`)"
                )
                for item in active_sales
            ]
            embed = discord.Embed(
                title=f"🎉 STEAM EVENT 진행 중 · {filter_label}",
                description="\n".join(lines),
                color=0x808080,
            )
        else:
            # 종료되지 않은 '예정(order == 1)' 이벤트 중 카테고리별 가장 가까운 1개씩 추출
            upcoming_by_category = []
            seen_categories = set()

            for item in sales:
                if item["sort_key"][0] == 1 and item["category"] not in seen_categories:
                    seen_categories.add(item["category"])
                    upcoming_by_category.append(item)

            if upcoming_by_category:
                lines = [
                    f"**{idx}. [{item['category_label']}] {item['name']}** — {item['status']}\n"
                    f"└ `{item['start_label']}` ~ `{item['end_label']}`"
                    for idx, item in enumerate(upcoming_by_category, start=1)
                ]
                description = "\n".join(lines)
            else:
                description = "예정된 세일/이벤트 일정이 없습니다."

            embed = discord.Embed(
                title=f"📅 UPCOMING STEAM EVENTS (KST) · {filter_label}",
                description=description,
                color=0x808080,
            )

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _build_featured_sales_embed(self, interaction: discord.Interaction, region: str, lines: list[str]) -> discord.Embed:
        """스팀 단품 특가 할인용 임베드를 구성합니다."""
        embed = discord.Embed(
            title=f"🏷️ STEAM SPECIALS ({region.upper()})",
            description="\n".join(lines),
            color=0x808080,
        )
        embed.add_field(
            name="🔗 더 많은 할인 보기",
            value=f"[스팀 전체 할인 페이지 바로가기]({self.store_base}/specials/?cc={region.lower()})",
            inline=False,
        )
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _build_steam_game_embed(self, interaction: discord.Interaction, game_info: dict) -> discord.Embed:
        """스팀 게임 가격 및 동시 접속자 임베드를 구성합니다."""
        embed = discord.Embed(
            title=f"🎮 {game_info['name']}",
            url=game_info["store_url"],
            description=game_info["short_description"][:200] + ("..." if len(game_info["short_description"]) > 200 else ""),
            color=0x808080,
        )

        if game_info.get("header_image"):
            embed.set_image(url=game_info["header_image"])

        ccu_text = f"**{game_info['ccu']:,}명**" if game_info.get("ccu") is not None else "집계 불가"

        embed.add_field(name="💰 현재 가격", value=game_info["price_text"], inline=True)
        embed.add_field(name="👥 현재 동시 접속자", value=ccu_text, inline=True)
        embed.add_field(name="🇰🇷 한국어 지원", value=game_info["kr_support"], inline=True)
        embed.add_field(name="🏢 개발사", value=game_info["developers"], inline=True)
        embed.add_field(name="📅 출시일", value=game_info["release_date"], inline=True)
        embed.add_field(name="🔗 상점 페이지", value=f"[Steam 바로가기]({game_info['store_url']})", inline=True)

        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        return embed

    def _ensure_sales_file(self):
        """세일/이벤트 일정 JSON 파일이 없으면 기본 구조 파일을 생성합니다."""
        self.sales_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.sales_file.exists():
            default_data = {
                "labels": {
                    "categories": {
                        "seasonal": "🍂 계절 할인",
                        "fest": "🎪 테마 할인",
                        "next_fest": "🎮 Next Fest",
                    },
                    "filters": {
                        "all": "전체 이벤트",
                        "seasonal": "계절 할인",
                        "fest": "테마 할인",
                        "next_fest": "Next Fest",
                    },
                },
                "sales": [],
                "theme": [],
                "next fest": [],
            }
            with open(self.sales_file, "w", encoding="utf-8") as f:
                json.dump(default_data, f, ensure_ascii=False, indent=2)

    def _get_labels_from_json(self, raw: dict) -> tuple[dict[str, str], dict[str, str]]:
        """JSON의 labels 항목에서 카테고리/필터 라벨을 읽어옵니다."""
        labels_obj = raw.get("labels") if isinstance(raw.get("labels"), dict) else {}

        raw_categories = labels_obj.get("categories") if isinstance(labels_obj.get("categories"), dict) else {}
        category_labels = {
            "seasonal": str(raw_categories.get("seasonal") or "계절 할인").strip(),
            "fest": str(raw_categories.get("fest") or "테마 할인").strip(),
            "next_fest": str(raw_categories.get("next_fest") or "Next Fest").strip(),
        }

        raw_filters = labels_obj.get("filters") if isinstance(labels_obj.get("filters"), dict) else {}
        filter_titles = {
            "all": str(raw_filters.get("all") or "전체 이벤트").strip(),
            "seasonal": str(raw_filters.get("seasonal") or "계절 할인").strip(),
            "fest": str(raw_filters.get("fest") or "테마 할인").strip(),
            "next_fest": str(raw_filters.get("next_fest") or "Next Fest").strip(),
        }

        return category_labels, filter_titles

    def load_seasonal_sales(self) -> tuple[list[dict], dict[str, str]]:
        """JSON 파일에서 계절 할인(sales), 테마 할인(theme), Next Fest(next fest) 일정을 불러옵니다."""
        fallback_filters = {
            "all": "전체 이벤트",
            "seasonal": "계절 할인",
            "fest": "테마 할인",
            "next_fest": "Next Fest",
        }
        self._ensure_sales_file()
        try:
            with open(self.sales_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ {self.sales_file.name} 로드 오류: {e}")
            return [], fallback_filters

        if not isinstance(raw, dict):
            return [], fallback_filters

        category_labels, filter_titles = self._get_labels_from_json(raw)
        now = datetime.now(KST)
        parsed = []

        section_map = [
            ("seasonal", ("sales", "seasonal")),
            ("fest", ("theme", "fest")),
            ("next_fest", ("next fest", "next_fest")),
        ]

        for category, section_keys in section_map:
            items = []
            for sec_key in section_keys:
                sec_data = raw.get(sec_key)
                if isinstance(sec_data, list):
                    items.extend(sec_data)

            category_label = category_labels[category]

            for entry in items:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name", "")).strip()
                start_str = str(entry.get("start_pt") or entry.get("start_kst") or "").strip()
                end_str = str(entry.get("end_pt") or entry.get("end_kst") or "").strip()

                if not name or not start_str or not end_str:
                    continue
                if start_str.upper() == "TBD" or end_str.upper() == "TBD":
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
                    "category": category,
                    "category_label": category_label,
                    "start_label": start_kst.strftime("%Y-%m-%d %H:%M KST"),
                    "end_label": end_kst.strftime("%Y-%m-%d %H:%M KST"),
                    "status": status,
                    "url": self.store_base,
                    "is_active": is_active,
                    "sort_key": (order, start_kst.timestamp()),
                })

        parsed.sort(key=lambda x: x["sort_key"])
        return parsed, filter_titles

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
        """스팀 유저 요약, 레벨, 최근 플레이 및 보유 게임 정보를 조회합니다."""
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
            params={"key": self.api_key, "steamid": steam_id, "count": 3},
        )
        recent_games = ((recent_json or {}).get("response") or {}).get("games") or []

        owned_json = await self._fetch_json(
            f"{self.web_api_base}/IPlayerService/GetOwnedGames/v1/",
            params={
                "key": self.api_key,
                "steamid": steam_id,
                "include_appinfo": 1,
                "include_played_free_games": 1,
            },
        )
        owned_response = (owned_json or {}).get("response") or {}
        game_count = owned_response.get("game_count")
        owned_games = owned_response.get("games") or []
        top_games_raw = sorted(
            [g for g in owned_games if (g.get("playtime_forever") or 0) > 0],
            key=lambda g: g.get("playtime_forever", 0),
            reverse=True,
        )[:3]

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
            "game_count": game_count,
            "recent_games": [
                {
                    "name": g.get("name", "Unknown"),
                    "playtime_2weeks_h": round((g.get("playtime_2weeks", 0) or 0) / 60, 1),
                    "playtime_forever_h": round((g.get("playtime_forever", 0) or 0) / 60, 1),
                }
                for g in recent_games
            ],
            "top_games": [
                {
                    "name": g.get("name", "Unknown"),
                    "playtime_forever_h": round((g.get("playtime_forever", 0) or 0) / 60, 1),
                }
                for g in top_games_raw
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

    async def fetch_game_info(self, game_name: str) -> dict | None:
        """스팀 상점 검색 + 상세 정보 + 실시간 동시 접속자 수를 조회합니다."""
        async with aiohttp.ClientSession() as session:
            # 1. 게임명으로 AppID 검색
            search_url = f"{self.store_base}/api/storesearch/"
            search_params = {"term": game_name, "l": "korean", "cc": "KR"}
            async with session.get(search_url, params=search_params) as resp:
                if resp.status != 200:
                    return None
                search_data = await resp.json()

            items = search_data.get("items") or []
            if not items:
                return None

            app_id = items[0]["id"]

            # 2. 상점 상세 정보 (가격, 할인율, 개발사 등)
            detail_url = f"{self.store_base}/api/appdetails"
            detail_params = {"appids": str(app_id), "l": "korean", "cc": "KR"}
            async with session.get(detail_url, params=detail_params) as resp:
                if resp.status != 200:
                    return None
                detail_res = await resp.json()

            app_block = detail_res.get(str(app_id)) or {}
            if not app_block.get("success"):
                return None

            info = app_block.get("data") or {}

            # 가격 포맷팅
            if info.get("is_free"):
                price_text = "무료 플레이"
            elif info.get("price_overview"):
                po = info["price_overview"]
                discount = po.get("discount_percent", 0)
                final_fmt = po.get("final_formatted", "")
                initial_fmt = po.get("initial_formatted", "")
                if discount > 0:
                    price_text = f"~~{initial_fmt}~~ → **{final_fmt}** (`-{discount}%`)"
                else:
                    price_text = f"**{final_fmt}**"
            else:
                release_info = info.get("release_date") or {}
                price_text = "출시 예정 (가격 미정)" if release_info.get("coming_soon") else "상점 가격 정보 없음"

            # 3. 실시간 동시 접속자 수 조회
            ccu = None
            ccu_url = f"{self.web_api_base}/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
            async with session.get(ccu_url, params={"appid": str(app_id)}) as resp:
                if resp.status == 200:
                    ccu_data = await resp.json()
                    resp_body = ccu_data.get("response") or {}
                    if resp_body.get("result") == 1:
                        ccu = resp_body.get("player_count")

            developers = ", ".join(info.get("developers") or []) or "알 수 없음"
            release_date = (info.get("release_date") or {}).get("date") or "미정"
            supported_langs = info.get("supported_languages") or ""
            kr_support = "지원함 ✅" if "한국어" in supported_langs else "미지원 ❌"

            return {
                "app_id": app_id,
                "name": info.get("name") or items[0].get("name", game_name),
                "header_image": info.get("header_image"),
                "short_description": info.get("short_description") or "",
                "price_text": price_text,
                "ccu": ccu,
                "developers": developers,
                "release_date": release_date,
                "kr_support": kr_support,
                "store_url": f"{self.store_base}/app/{app_id}/",
            }

    @staticmethod
    def _format_price(amount: int, currency: str) -> str:
        if currency == "KRW":
            return f"₩{amount // 100:,}"
        return f"{amount / 100:,.2f} {currency}"

    steam_group = app_commands.Group(name="steam", description="스팀 프로필 및 할인/이벤트 정보를 조회합니다.")

    @steam_group.command(name="user", description="스팀 유저 프로필 및 최근 플레이 정보를 조회합니다.")
    @app_commands.describe(
        query="Steam ID(64비트), 커스텀 URL, 프로필 링크 (생략 시 연동된 계정으로 조회)",
        user="연동 계정을 조회할 디스코드 유저 (선택사항)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def steam_user(self, interaction: discord.Interaction, query: str | None = None, user: discord.Member | None = None, force_update: bool = False):
        await interaction.response.defer()

        if not self.api_key:
            embed = self._build_notice_embed("❌ `STEAM_API_KEY`가 설정되지 않았습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        if not query:
            account_cog = self.bot.get_cog("AccountManager")
            target_member = user or interaction.user
            linked = account_cog.get_account(target_member.id, "steam") if account_cog else None

            if not linked:
                who = "본인" if target_member == interaction.user else f"**{target_member.display_name}**님"
                embed = self._build_notice_embed(
                    f"❌ {who}의 연동된 Steam 계정이 없습니다.\n"
                    "`/link` 명령어로 계정을 연동하거나 `query`를 직접 입력해 주세요."
                )
                return await interaction.followup.send(embed=embed, ephemeral=True)

            query = linked["account_id"]

        cache_key = f"steam user - {query.strip().lower()}"
        cached_entry = self.cache.get(cache_key) if (self.cache and not force_update) else None
        user_info = cached_entry.get("data") if cached_entry else None

        if not user_info:
            user_info = await self.fetch_user_summary(query)
            if not user_info:
                embed = self._build_notice_embed(
                    f"❌ **{query}** 스팀 유저를 찾을 수 없습니다. (프로필이 비공개일 수도 있습니다.)"
                )
                return await interaction.followup.send(embed=embed, ephemeral=True)

            if self.cache:
                self.cache.set(cache_key, {"data": user_info})

        embed = self._build_steam_user_embed(interaction=interaction, user_info=user_info)
        await interaction.followup.send(embed=embed)

    @steam_group.command(name="sale", description="스팀 할인 게임 또는 세일/이벤트 일정을 조회합니다.")
    @app_commands.describe(
        mode="조회 유형 (기본값: 단품 특가 할인)",
        region="스토어 국가 코드 (단품 특가 조회 시 적용, 기본값: kr)",
        event_type="이벤트 일정 필터 (세일 일정 모드일 때 적용, 기본값: 전체)",
        force_update="캐시를 무시하고 강제 갱신 여부",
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
        event_type=[
            app_commands.Choice(name="전체 이벤트", value="all"),
            app_commands.Choice(name="계절 할인", value="seasonal"),
            app_commands.Choice(name="테마 할인 (게임 축제)", value="fest"),
            app_commands.Choice(name="Steam Next Fest", value="next_fest"),
        ],
    )
    async def steam_sale(self, interaction: discord.Interaction, mode: str = "deals", region: str = "kr", event_type: str = "all", force_update: bool = False):
        await interaction.response.defer()

        if mode == "seasonal":
            sales, filter_titles = self.load_seasonal_sales()
            if event_type != "all":
                sales = [item for item in sales if item["category"] == event_type]

            if not sales:
                embed = self._build_notice_embed("❌ 조건에 맞는 세일/이벤트 일정을 찾을 수 없습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            embed = self._build_seasonal_sale_embed(
                interaction=interaction,
                sales=sales,
                filter_label=filter_titles.get(event_type, "전체 이벤트"),
            )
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
                f"**{idx}. [{item['name']}]({store_url})**\n"
                f"└ ~~{orig_str}~~ → **{final_str}**(-{item['discount_percent']}%)"
            )

        embed = self._build_featured_sales_embed(interaction=interaction, region=region, lines=lines)
        await interaction.followup.send(embed=embed)

    @steam_group.command(name="game", description="스팀 게임의 현재 가격, 할인율 및 실시간 동시 접속자 수를 조회합니다.")
    @app_commands.describe(
        name="검색할 게임 이름 (예: 배틀그라운드, Elden Ring, Palworld)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def steam_game(self, interaction: discord.Interaction, name: str, force_update: bool = False):
        await interaction.response.defer()

        cleaned_name = name.strip()
        cache_key = f"steam game - {cleaned_name.lower()}"
        cached_entry = self.cache.get(cache_key, ttl=1800) if (self.cache and not force_update) else None
        game_info = cached_entry.get("data") if cached_entry else None

        if not game_info:
            game_info = await self.fetch_game_info(cleaned_name)
            if not game_info:
                embed = self._build_notice_embed(f"❌ **{cleaned_name}**에 해당하는 스팀 게임을 찾을 수 없습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            if self.cache:
                self.cache.set(cache_key, {"data": game_info})

        embed = self._build_steam_game_embed(interaction=interaction, game_info=game_info)
        await interaction.followup.send(embed=embed)

async def setup(bot):
    await bot.add_cog(Steam(bot))