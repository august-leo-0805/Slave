from datetime import datetime
import heapq
import json
import os
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo
import aiohttp
import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import re
import time

load_dotenv()

PT = ZoneInfo("America/Los_Angeles")
KST = ZoneInfo("Asia/Seoul")


class Steam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.api_key = os.getenv("STEAM_API_KEY")
        self.twitch_client_id = os.getenv("TWITCH_CLIENT_ID")
        self.twitch_client_secret = os.getenv("TWITCH_CLIENT_SECRET")
        self._igdb_token: Optional[str] = None
        self._igdb_token_expires_at: float = 0.0
        self._igdb_token_lock = asyncio.Lock()
        self._game_alias_index: dict[str, tuple[str, str, str]] = {}

        self._sales_cache_sig: Optional[tuple[int, int]] = None
        self._sales_cache_entries: list[tuple] = []
        self._sales_cache_filters: dict[str, str] = {
            "all": "전체 이벤트",
            "seasonal": "계절 할인",
            "fest": "테마 할인",
            "next_fest": "Next Fest",
        }

        self.web_api_base = "https://api.steampowered.com"
        self.store_base = "https://store.steampowered.com"
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))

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
        recent_value = (
            "\n".join(
                f"• **{g['name']}** — 최근 2주 {g['playtime_2weeks_h']}시간 / 총 {g['playtime_forever_h']}시간"
                for g in recent_games
            )
            if recent_games
            else "최근 2주간 플레이 기록이 없거나 비공개입니다."
        )

        top_games = user_info.get("top_games") or []
        top_value = (
            "\n".join(f"• **{g['name']}** — 총 {g['playtime_forever_h']}시간" for g in top_games)
            if top_games
            else "보유 게임 기록이 없거나 비공개입니다."
        )

        embed.add_field(name="👤 프로필 정보", value=status_line, inline=False)
        embed.add_field(name="🕹️ 최근 플레이 게임 (2주)", value=recent_value, inline=False)
        embed.add_field(name="🏆 최다 플레이 게임 (Top 3)", value=top_value, inline=False)
        embed.add_field(name="🔗 프로필 링크", value=f"[Steam 프로필 보기]({user_info['profile_url']})", inline=False)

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
        short_desc = game_info["short_description"]
        embed = discord.Embed(
            title=f"🎮 {game_info['name']}",
            url=game_info["store_url"],
            description=short_desc[:200] + ("..." if len(short_desc) > 200 else ""),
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
            with open(self.sales_file, "w", encoding="utf-8") as f:
                json.dump(
                    {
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
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )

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

    def _reload_sales_cache_if_needed(self) -> None:
        """파일 변경 시간·크기가 바뀐 경우에만 JSON을 다시 파싱해 메모리에 보관합니다."""
        try:
            st = self.sales_file.stat()
        except FileNotFoundError:
            self._ensure_sales_file()
            try:
                st = self.sales_file.stat()
            except OSError as e:
                print(f"⚠️ {self.sales_file.name} 접근 오류: {e}")
                self._sales_cache_sig = None
                self._sales_cache_entries = []
                self._sales_cache_filters = {
                    "all": "전체 이벤트",
                    "seasonal": "계절 할인",
                    "fest": "테마 할인",
                    "next_fest": "Next Fest",
                }
                return

        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._sales_cache_sig:
            return

        try:
            with open(self.sales_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ {self.sales_file.name} 로드 오류: {e}")
            self._sales_cache_sig = sig
            self._sales_cache_entries = []
            self._sales_cache_filters = {
                "all": "전체 이벤트",
                "seasonal": "계절 할인",
                "fest": "테마 할인",
                "next_fest": "Next Fest",
            }
            return

        if not isinstance(raw, dict):
            self._sales_cache_sig = sig
            self._sales_cache_entries = []
            self._sales_cache_filters = {
                "all": "전체 이벤트",
                "seasonal": "계절 할인",
                "fest": "테마 할인",
                "next_fest": "Next Fest",
            }
            return

        category_labels, filter_titles = self._get_labels_from_json(raw)
        entries: list[tuple] = []

        for category, section_keys in (
            ("seasonal", ("sales", "seasonal")),
            ("fest", ("theme", "fest")),
            ("next_fest", ("next fest", "next_fest")),
        ):
            category_label = category_labels[category]
            for sec_key in section_keys:
                sec_data = raw.get(sec_key)
                if not isinstance(sec_data, list):
                    continue
                for entry in sec_data:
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
                    entries.append((
                        name,
                        category,
                        category_label,
                        start_kst,
                        end_kst,
                        start_kst.strftime("%Y-%m-%d %H:%M KST"),
                        end_kst.strftime("%Y-%m-%d %H:%M KST"),
                        start_kst.timestamp(),
                    ))

        self._sales_cache_sig = sig
        self._sales_cache_entries = entries
        self._sales_cache_filters = filter_titles

    def load_seasonal_sales(self) -> tuple[list[dict], dict[str, str]]:
        """JSON 파일에서 계절 할인(sales), 테마 할인(theme), Next Fest(next fest) 일정을 불러옵니다."""
        self._reload_sales_cache_if_needed()
        now = datetime.now(KST)
        now_date = now.date()
        parsed = []

        for (
            name,
            category,
            category_label,
            start_kst,
            end_kst,
            start_label,
            end_label,
            start_ts,
        ) in self._sales_cache_entries:
            if start_kst <= now <= end_kst:
                status = "🟢 진행 중"
                order = 0
                is_active = True
            elif now < start_kst:
                days_left = max(1, (start_kst.date() - now_date).days)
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
                "start_label": start_label,
                "end_label": end_label,
                "status": status,
                "url": self.store_base,
                "is_active": is_active,
                "sort_key": (order, start_ts),
            })

        parsed.sort(key=lambda x: x["sort_key"])
        return parsed, self._sales_cache_filters

    async def _fetch_json(
        self,
        url: str,
        params: Optional[dict] = None,
        timeout: Optional[aiohttp.ClientTimeout] = None,
    ) -> Optional[dict]:
        try:
            kwargs = {"params": params}
            if timeout is not None:
                kwargs["timeout"] = timeout
            async with self.session.get(url, **kwargs) as resp:
                if resp.status == 200:
                    return await resp.json()
        except Exception:
            pass
        return None

    async def resolve_steam_id(self, query: str, force_update: bool = False) -> Optional[str]:
        """64비트 Steam ID, 친구 코드, 초대 링크, 커스텀 URL을 64비트 Steam ID로 변환합니다."""
        cleaned = query.strip().rstrip("/")

        # 1. 빠른 초대 링크 (https://s.team/p/xxxx-yyyy)
        if "s.team/p/" in cleaned:
            code = cleaned.split("s.team/p/")[-1].split("/")[0].split("?")[0].replace("-", "").lower()
            if not code or not all(c in "bcdfghjkmnpqrtvw" for c in code):
                return None
            account_id = int(code.translate(str.maketrans("bcdfghjkmnpqrtvw", "0123456789abcdef")), 16)
            if not (1 <= account_id <= 0xFFFFFFFF):
                return None
            return str(76561197960265728 + account_id)

        # 2. 프로필 링크 정리
        if "/id/" in cleaned:
            cleaned = cleaned.split("/id/")[-1].split("/")[0].split("?")[0]
        elif "/profiles/" in cleaned:
            cleaned = cleaned.split("/profiles/")[-1].split("/")[0].split("?")[0]

        # 3. 64비트 Steam ID 또는 친구 코드(32비트 Account ID)
        if cleaned.isdigit():
            num = int(cleaned)
            if len(cleaned) >= 17:
                return cleaned
            if 1 <= num <= 0xFFFFFFFF:
                return str(76561197960265728 + num)

        # 4. 커스텀 URL(Vanity) 캐시 확인 후 API 조회
        vanity_key = f"steam vanity - {cleaned.lower()}"
        if self.cache and not force_update:
            cached = self.cache.get(vanity_key, ttl=86400)
            if cached and cached.get("steam_id"):
                return cached["steam_id"]

        if not self.api_key:
            return None

        data = await self._fetch_json(
            f"{self.web_api_base}/ISteamUser/ResolveVanityURL/v1/",
            params={"key": self.api_key, "vanityurl": cleaned},
        )
        res = (data or {}).get("response", {})
        if res.get("success") == 1:
            steam_id = res.get("steamid")
            if self.cache and steam_id:
                self.cache.set(vanity_key, {"steam_id": steam_id})
            return steam_id
        return None

    async def fetch_user_summary(self, steam_id: str) -> Optional[dict]:
        """64비트 Steam ID로 유저 요약, 레벨, 최근 플레이 및 보유 게임 정보를 병렬 조회합니다."""
        if not self.api_key:
            return None

        summary_json, level_json, recent_json, owned_json = await asyncio.gather(
            self._fetch_json(
                f"{self.web_api_base}/ISteamUser/GetPlayerSummaries/v2/",
                params={"key": self.api_key, "steamids": steam_id},
            ),
            self._fetch_json(
                f"{self.web_api_base}/IPlayerService/GetSteamLevel/v1/",
                params={"key": self.api_key, "steamid": steam_id},
            ),
            self._fetch_json(
                f"{self.web_api_base}/IPlayerService/GetRecentlyPlayedGames/v1/",
                params={"key": self.api_key, "steamid": steam_id, "count": 3},
            ),
            self._fetch_json(
                f"{self.web_api_base}/IPlayerService/GetOwnedGames/v1/",
                params={
                    "key": self.api_key,
                    "steamid": steam_id,
                    "include_appinfo": 1,
                    "include_played_free_games": 1,
                },
            ),
        )

        players = ((summary_json or {}).get("response") or {}).get("players") or []
        if not players:
            return None

        player = players[0]
        level = ((level_json or {}).get("response") or {}).get("player_level", 0)
        recent_games = ((recent_json or {}).get("response") or {}).get("games") or []

        owned_response = (owned_json or {}).get("response") or {}
        game_count = owned_response.get("game_count")
        owned_games = owned_response.get("games") or []
        top_games_raw = heapq.nlargest(
            3,
            (g for g in owned_games if (g.get("playtime_forever") or 0) > 0),
            key=lambda g: g.get("playtime_forever", 0),
        )

        return {
            "steam_id": steam_id,
            "persona_name": player.get("personaname", steam_id),
            "profile_url": player.get("profileurl", f"https://steamcommunity.com/profiles/{steam_id}"),
            "avatar_full": player.get("avatarfull"),
            "status_text": {
                0: "오프라인",
                1: "온라인",
                2: "바쁨",
                3: "자리 비움",
                4: "낮잠 중",
                5: "거래 희망",
                6: "플레이 희망",
            }.get(player.get("personastate", 0), "알 수 없음"),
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
        if not isinstance(specials, list):
            return []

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

        return heapq.nlargest(limit, discounted, key=lambda x: x["discount_percent"])

    @staticmethod
    def _normalize_game_query(text: str) -> str:
        return re.sub(r"\s+", "", text).lower()

    @staticmethod
    def _has_hangul(text: str) -> bool:
        return bool(re.search(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text))

    @staticmethod
    def _extract_app_id(query: str) -> Optional[str]:
        cleaned = query.strip()
        if cleaned.startswith("id:") and cleaned[3:].isdigit():
            return cleaned[3:]
        match = re.search(r"store\.steampowered\.com/app/(\d+)", cleaned, re.IGNORECASE)
        if match:
            return match.group(1)
        if cleaned.isdigit():
            return cleaned
        return None

    def _remember_game_alias(self, raw_query: str, app_id: str, game_name: str) -> None:
        norm = self._normalize_game_query(raw_query)
        if not norm:
            return
        if norm in self._game_alias_index:
            del self._game_alias_index[norm]
        elif len(self._game_alias_index) >= 500:
            self._game_alias_index.pop(next(iter(self._game_alias_index)))
        self._game_alias_index[norm] = (app_id, game_name, raw_query.strip())

    async def _get_igdb_token(self, force_refresh: bool = False) -> Optional[str]:
        """Twitch OAuth 토큰을 메모리에 캐싱해 재사용합니다."""
        if not self.twitch_client_id or not self.twitch_client_secret:
            return None

        now = time.time()
        if not force_refresh and self._igdb_token and now < self._igdb_token_expires_at:
            return self._igdb_token

        async with self._igdb_token_lock:
            now = time.time()
            if not force_refresh and self._igdb_token and now < self._igdb_token_expires_at:
                return self._igdb_token

            try:
                async with self.session.post(
                    "https://id.twitch.tv/oauth2/token",
                    data={
                        "client_id": self.twitch_client_id,
                        "client_secret": self.twitch_client_secret,
                        "grant_type": "client_credentials",
                    },
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status != 200:
                        err_text = await resp.text()
                        print(f"[IGDB] 토큰 발급 HTTP {resp.status}: {err_text[:200]}")
                        return None
                    data = await resp.json()
            except Exception as e:
                print(f"[IGDB] 토큰 발급 예외 발생: {e!r}")
                return None

            token = data.get("access_token")
            expires_in = int(data.get("expires_in", 0) or 0)
            if not token:
                return None

            self._igdb_token = token
            self._igdb_token_expires_at = time.time() + max(0, expires_in - 60)
            return token

    async def _search_steam_store(self, query: str, timeout: Optional[aiohttp.ClientTimeout] = None) -> list[dict]:
        data = await self._fetch_json(
            f"{self.store_base}/api/storesearch/",
            params={"term": query, "l": "koreana", "cc": "KR"},
            timeout=timeout,
        )
        items = (data or {}).get("items") or []
        return items if isinstance(items, list) else []

    async def _fetch_app_details(
        self,
        app_id: str,
        lang: str = "koreana",
        log_failure: bool = True,
    ) -> Optional[dict]:
        """Steam appdetails에서 단일 게임의 data 객체를 반환합니다."""
        detail_res = await self._fetch_json(
            f"{self.store_base}/api/appdetails",
            params={"appids": str(app_id), "l": lang, "cc": "KR"},
        )
        app_block = (detail_res or {}).get(str(app_id)) or {}
        if not app_block.get("success"):
            if log_failure:
                print(f"[STEAM] appdetails 조회 실패: app_id={app_id}, res={app_block}")
            return None
        info = app_block.get("data")
        return info if isinstance(info, dict) else None

    async def _prefer_base_game_if_dlc(
        self,
        app_id: str,
        norm_query: str,
        has_hangul: bool,
    ) -> tuple[str, Optional[dict]]:
        """storesearch 결과가 DLC일 때 검색어가 본편 제목에 포함되면 본편 AppID로 보정합니다."""
        lang = "koreana" if has_hangul else "english"
        info = await self._fetch_app_details(app_id, lang=lang, log_failure=False)
        if not info:
            return app_id, None

        if info.get("type") == "dlc":
            fullgame = info.get("fullgame") or {}
            base_id = str(fullgame.get("appid") or "").strip()
            base_name_norm = self._normalize_game_query(fullgame.get("name") or "")

            if base_id and base_name_norm and norm_query in base_name_norm:
                return base_id, None

        return app_id, (info if lang == "koreana" else None)

    async def _igdb_post(self, endpoint: str, body: str) -> Optional[list]:
        """IGDB v4 엔드포인트에 POST 요청을 보내고 오류 로그를 남깁니다."""
        token = await self._get_igdb_token()
        if not token:
            print("[IGDB] Twitch OAuth 토큰 발급 실패 (CLIENT_ID/SECRET 확인 필요)")
            return None

        encoded_body = body.encode("utf-8")
        for attempt in range(2):
            headers = {
                "Client-ID": self.twitch_client_id,
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "text/plain; charset=utf-8",
            }
            try:
                async with self.session.post(
                    f"https://api.igdb.com/v4/{endpoint}",
                    headers=headers,
                    data=encoded_body,
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status == 401 and attempt == 0:
                        token = await self._get_igdb_token(force_refresh=True)
                        if not token:
                            return None
                        continue
                    if resp.status != 200:
                        err_text = await resp.text()
                        print(f"[IGDB] {endpoint} HTTP {resp.status}: {err_text[:300]}")
                        return None
                    data = await resp.json()
                    return data if isinstance(data, list) else None
            except Exception as e:
                print(f"[IGDB] {endpoint} 예외 발생: {e!r}")
                return None
        return None

    @staticmethod
    def _escape_igdb_term(term: str) -> str:
        return term.replace("\\", "\\\\").replace('"', '\\"').replace("*", "").strip()

    def _build_igdb_name_where(self, query: str) -> str:
        """띄어쓰기 및 숫자 경계 차이를 흡수하는 IGDB Apicalypse where 조건을 생성합니다."""
        safe = self._escape_igdb_term(query)
        if not safe:
            return ""

        # 1. 공백이 있는 입력: 모든 단어가 포함된 항목 검색 (예: "할로우 나이트")
        tokens = safe.split()
        if len(tokens) >= 2:
            cond = " & ".join(f'name ~ *"{t}"*' for t in tokens[:5])
            return f"where {cond};"

        # 2. 공백 없는 입력: 원문 + 숫자 경계 분리 + 한글 2분할 OR 조건
        clauses = [f'name ~ *"{safe}"*']

        digit_match = re.match(r"^([^\d]+)(\d+)$", safe)
        if digit_match:
            prefix, digits = digit_match.group(1), digit_match.group(2)
            if len(prefix) >= 2:
                clauses.append(f'(name ~ *"{prefix}"* & name ~ *"{digits}"*)')

        if self._has_hangul(safe) and 3 <= len(safe) <= 12:
            min_len = 1 if len(safe) <= 4 else 2
            for i in range(min_len, len(safe) - min_len + 1):
                clauses.append(f'(name ~ *"{safe[:i]}"* & name ~ *"{safe[i:]}"*)')

        return f"where {' | '.join(dict.fromkeys(clauses))};"

    @staticmethod
    def _extract_igdb_steam_app_id(game: dict) -> Optional[str]:
        """IGDB game 객체의 external_games(url/uid) 및 websites에서 Steam AppID를 추출합니다."""
        ext_games = game.get("external_games")
        if isinstance(ext_games, list):
            for entry in ext_games:
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "")
                match = re.search(r"store\.steampowered\.com/app/(\d+)", url, re.IGNORECASE)
                if match:
                    return match.group(1)

                # url이 비어 있을 때 Steam 항목의 uid 직접 사용
                if entry.get("external_game_source") == 1 or entry.get("category") == 1:
                    uid = str(entry.get("uid") or "").strip()
                    if uid.isdigit():
                        return uid

        websites = game.get("websites")
        if isinstance(websites, list):
            for entry in websites:
                if not isinstance(entry, dict):
                    continue
                match = re.search(r"store\.steampowered\.com/app/(\d+)", str(entry.get("url") or ""), re.IGNORECASE)
                if match:
                    return match.group(1)

        return None

    def _pick_best_igdb_match(self, games: list, query: str) -> Optional[tuple[str, bool]]:
        """후보 전체를 점수화해 본편·정확 일치·인기도 순으로 최적의 Steam AppID를 고릅니다."""
        norm_query = self._normalize_game_query(query)
        if not norm_query:
            return None

        best_score: Optional[tuple[int, int, int, int, int]] = None
        best_result: Optional[tuple[str, bool]] = None
        seen_game_ids: set = set()

        for game in games:
            if not isinstance(game, dict):
                continue

            gid = game.get("id")
            if gid is not None:
                if gid in seen_game_ids:
                    continue
                seen_game_ids.add(gid)

            app_id = self._extract_igdb_steam_app_id(game)
            if not app_id:
                continue

            candidate_names = [str(game.get("name") or "")]
            for field_key in ("alternative_names", "game_localizations"):
                entries = game.get(field_key)
                if isinstance(entries, list):
                    candidate_names.extend(
                        str(entry["name"])
                        for entry in entries
                        if isinstance(entry, dict) and entry.get("name")
                    )

            is_exact = False
            is_prefix = False
            min_matched_len: Optional[int] = None
            for raw_name in candidate_names:
                norm_name = self._normalize_game_query(raw_name)
                if not norm_name:
                    continue
                if norm_name == norm_query:
                    is_exact = True
                    is_prefix = True
                    min_matched_len = len(norm_name)
                    break
                if norm_query in norm_name:
                    name_len = len(norm_name)
                    if min_matched_len is None or name_len < min_matched_len:
                        min_matched_len = name_len
                    if not is_prefix and norm_name.startswith(norm_query):
                        is_prefix = True

            match_tier = 2 if is_exact else (1 if min_matched_len is not None else 0)
            is_base_game = 1 if (not game.get("parent_game") and not game.get("version_parent")) else 0
            popularity = int(game.get("total_rating_count") or 0) + int(game.get("follows") or 0)
            len_diff = -(min_matched_len - len(norm_query)) if min_matched_len is not None else -9999

            score = (match_tier, is_base_game, 1 if is_prefix else 0, popularity, len_diff)
            if best_score is None or score > best_score:
                best_score = score
                best_result = (app_id, match_tier > 0)

        return best_result

    async def _search_igdb_steam_app_id(self, query: str) -> Optional[tuple[str, bool]]:
        """IGDB /games search + /alternative_names + /game_localizations로 Steam AppID를 찾습니다."""
        if not self.twitch_client_id or not self.twitch_client_secret:
            return None

        safe_query = self._escape_igdb_term(query)
        if not safe_query:
            return None

        extra_game_fields = (
            "parent_game, version_parent, total_rating_count, follows, "
            "websites.url, external_games.*"
        )

        # 1. /v4/games 기본 검색
        games_body = (
            f'search "{safe_query}"; '
            f"fields name, alternative_names.name, game_localizations.name, {extra_game_fields}; "
            "limit 25;"
        )
        games = await self._igdb_post("games", games_body)

        primary_match = self._pick_best_igdb_match(games, query) if games else None
        if primary_match and primary_match[1]:
            return primary_match

        # 2. alternative_names + game_localizations 동시 검색 (띄어쓰기 분리 조건)
        where_clause = self._build_igdb_name_where(safe_query)
        if not where_clause:
            return primary_match

        nested_fields = (
            "fields name, game.name, game.alternative_names.name, game.game_localizations.name, "
            "game.parent_game, game.version_parent, game.total_rating_count, game.follows, "
            "game.websites.url, game.external_games.*; "
        )
        body = f"{nested_fields}{where_clause} limit 25;"

        alt_rows, loc_rows = await asyncio.gather(
            self._igdb_post("alternative_names", body),
            self._igdb_post("game_localizations", body),
        )

        extra_games = [
            row["game"]
            for row in (*(alt_rows or []), *(loc_rows or []))
            if isinstance(row, dict) and isinstance(row.get("game"), dict)
        ]
        extra_match = self._pick_best_igdb_match(extra_games, query) if extra_games else None

        if extra_match and extra_match[1]:
            return extra_match
        return primary_match or extra_match

    async def _resolve_game_app_id_with_info(self, query: str) -> tuple[Optional[str], Optional[dict]]:
        """Steam storesearch와 IGDB 결과를 비교해 (AppID, 재사용 가능한 한글 appdetails)를 반환합니다."""
        norm_query = self._normalize_game_query(query)
        has_hangul = self._has_hangul(query)

        if has_hangul:
            store_items, igdb_result = await asyncio.gather(
                self._search_steam_store(query),
                self._search_igdb_steam_app_id(query),
            )
        else:
            store_items = await self._search_steam_store(query)
            igdb_result = None

        store_app_id: Optional[str] = None
        store_exact = False
        if store_items:
            for item in store_items:
                item_id = item.get("id")
                if item_id and self._normalize_game_query(item.get("name") or "") == norm_query:
                    store_app_id = str(item_id)
                    store_exact = True
                    break
            if not store_app_id and store_items[0].get("id"):
                store_app_id = str(store_items[0]["id"])

        # 1. Steam 제목이 검색어와 정확히 일치하면 최우선 채택 (DLC 정식 명칭 검색 포함)
        if store_exact:
            return store_app_id, None

        # 2. 부분 일치일 때는 본편/인기도 점수화가 끝난 IGDB 매칭 결과를 우선 채택
        if igdb_result and igdb_result[1]:
            return igdb_result[0], None

        # 3. IGDB 매칭이 없을 때 Steam 결과 사용 (검색어가 본편에 속하면 본편 AppID로 보정)
        if store_app_id:
            return await self._prefer_base_game_if_dlc(store_app_id, norm_query, has_hangul)

        if igdb_result:
            return igdb_result[0], None

        # 4. 영문 검색에서 Steam 결과가 아예 없을 때 IGDB 폴백
        if not has_hangul:
            igdb_fallback = await self._search_igdb_steam_app_id(query)
            if igdb_fallback:
                return igdb_fallback[0], None
        return None, None

    async def resolve_game_app_id(self, query: str) -> Optional[str]:
        """Steam storesearch와 IGDB 결과를 비교해 가장 적합한 AppID를 반환합니다."""
        app_id, _ = await self._resolve_game_app_id_with_info(query)
        return app_id

    async def fetch_game_info(self, app_id: str, prefetched_info: Optional[dict] = None) -> Optional[dict]:
        """AppID로 스팀 상점 상세 정보 및 실시간 동시 접속자 수를 병렬 조회합니다."""
        ccu_coro = self._fetch_json(
            f"{self.web_api_base}/ISteamUserStats/GetNumberOfCurrentPlayers/v1/",
            params={"appid": str(app_id)},
        )

        if prefetched_info is not None:
            info = prefetched_info
            ccu_data = await ccu_coro
        else:
            info, ccu_data = await asyncio.gather(
                self._fetch_app_details(app_id, lang="koreana"),
                ccu_coro,
            )

        if not info:
            return None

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

        resp_body = (ccu_data or {}).get("response") or {}
        ccu = resp_body.get("player_count") if resp_body.get("result") == 1 else None

        developers = ", ".join(info.get("developers") or []) or "알 수 없음"
        release_date = (info.get("release_date") or {}).get("date") or "미정"
        supported_langs = info.get("supported_languages") or ""
        kr_support = "지원함 ✅" if "한국어" in supported_langs else "미지원 ❌"

        return {
            "app_id": str(app_id),
            "name": info.get("name") or f"AppID {app_id}",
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
        query="Steam ID(64비트), 친구 코드, 초대 링크, 커스텀 URL (생략 시 연동된 계정으로 조회)",
        user="연동 계정을 조회할 디스코드 유저 (query와 동시 입력 불가)",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def steam_user(self, interaction: discord.Interaction, query: str | None = None, user: discord.Member | None = None, force_update: bool = False):
        if not self.api_key:
            embed = self._build_notice_embed("❌ `STEAM_API_KEY`가 설정되지 않았습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        query = (query or "").strip() or None
        if query and user:
            embed = self._build_notice_embed("❌ `query`와 `user` 옵션은 동시에 사용할 수 없습니다.\n둘 중 하나만 입력해 주세요.")
            return await interaction.response.send_message(embed=embed, ephemeral=True)

        await interaction.response.defer()

        if not query:
            account_cog = self.bot.get_cog("AccountManager")
            target_member = user or interaction.user
            linked = account_cog.get_account(target_member.id, "steam") if account_cog else None

            if not linked:
                who = "본인" if target_member == interaction.user else f"**{target_member.display_name}**님"
                embed = self._build_notice_embed(f"❌ {who}의 연동된 Steam 계정이 없습니다.\n`/link` 명령어로 계정을 연동하거나 `query`를 직접 입력해 주세요.")
                return await interaction.followup.send(embed=embed, ephemeral=True)

            query = linked["account_id"]

        steam_id = await self.resolve_steam_id(query, force_update=force_update)
        if not steam_id:
            embed = self._build_notice_embed(f"❌ **{query}** 스팀 유저를 찾을 수 없습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        cache_key = f"steam user - {steam_id}"
        cached_entry = self.cache.get(cache_key) if (self.cache and not force_update) else None
        user_info = cached_entry.get("data") if cached_entry else None

        if not user_info:
            user_info = await self.fetch_user_summary(steam_id)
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
        name="게임 이름, AppID 또는 Steam 상점 링크",
        force_update="캐시를 무시하고 강제 갱신 여부",
    )
    async def steam_game(self, interaction: discord.Interaction, name: str, force_update: bool = False):
        await interaction.response.defer()

        cleaned = name.strip()
        display_query = f"AppID {cleaned[3:]}" if cleaned.startswith("id:") else cleaned
        direct_id = self._extract_app_id(cleaned)

        alias_key = f"steam game alias - {self._normalize_game_query(cleaned)}"
        alias_fetched = False
        prefetched_info: Optional[dict] = None

        if direct_id:
            app_id = direct_id
        else:
            cached_alias = self.cache.get(alias_key, ttl=86400 * 7) if (self.cache and not force_update) else None
            app_id = str(cached_alias["app_id"]) if (cached_alias and cached_alias.get("app_id")) else None

            if not app_id:
                app_id, prefetched_info = await self._resolve_game_app_id_with_info(cleaned)
                alias_fetched = True

        if not app_id:
            embed = self._build_notice_embed(f"❌ **{display_query}**에 해당하는 스팀 게임을 찾을 수 없습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        cache_key = f"steam game - {app_id}"
        cached_entry = self.cache.get(cache_key, ttl=1800) if (self.cache and not force_update) else None
        game_info = cached_entry.get("data") if cached_entry else None
        game_fetched = False

        if not game_info:
            game_info = await self.fetch_game_info(app_id, prefetched_info=prefetched_info)
            if not game_info:
                embed = self._build_notice_embed(f"❌ **{display_query}**에 해당하는 스팀 게임을 찾을 수 없습니다.")
                return await interaction.followup.send(embed=embed, ephemeral=True)
            game_fetched = True

        if self.cache:
            if game_fetched:
                self.cache.set(cache_key, {"data": game_info})
            if alias_fetched:
                self.cache.set(alias_key, {"app_id": app_id})

        if not direct_id:
            self._remember_game_alias(cleaned, app_id, game_info["name"])

        embed = self._build_steam_game_embed(interaction=interaction, game_info=game_info)
        await interaction.followup.send(embed=embed)

    @steam_game.autocomplete("name")
    async def steam_game_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        cleaned = current.strip()
        if not cleaned:
            return []

        direct_id = self._extract_app_id(cleaned)
        if direct_id:
            return [app_commands.Choice(name=f"AppID {direct_id} 바로 조회"[:100], value=f"id:{direct_id}")]

        norm = self._normalize_game_query(cleaned)
        choices: list[app_commands.Choice[str]] = []
        seen_ids: set[str] = set()

        # 1. 최근 학습된 별칭부터 우선 표시
        for alias_norm, (app_id, game_name, raw_alias) in reversed(self._game_alias_index.items()):
            game_norm = self._normalize_game_query(game_name)
            if norm in alias_norm or norm in game_norm:
                if app_id not in seen_ids:
                    seen_ids.add(app_id)
                    label = game_name if alias_norm == game_norm else f"{game_name} ({raw_alias})"
                    choices.append(app_commands.Choice(name=label[:100], value=f"id:{app_id}"))
                    if len(choices) >= 25:
                        return choices

        # 2. Steam storesearch 결과 보완 (3초 제한 대응)
        items = await self._search_steam_store(cleaned, timeout=aiohttp.ClientTimeout(total=1.5))
        for item in items:
            app_id = str(item.get("id") or "")
            title = str(item.get("name") or "")
            if app_id and title and app_id not in seen_ids:
                seen_ids.add(app_id)
                choices.append(app_commands.Choice(name=title[:100], value=f"id:{app_id}"))
                if len(choices) >= 25:
                    break

        return choices


async def setup(bot):
    await bot.add_cog(Steam(bot))