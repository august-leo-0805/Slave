from itertools import combinations
import random
import discord
from discord import app_commands
from discord.ext import commands


GAME_CONFIG = {
    "lol": {"name": "리그 오브 레전드 내전", "default_max": 10, "emoji": "⚔️"},
    "val": {"name": "발로란트 내전", "default_max": 10, "emoji": "🔫"},
    "er": {"name": "이터널 리턴 스쿼드", "default_max": 3, "emoji": "🧪"},
    "pubg": {"name": "배틀그라운드 스쿼드", "default_max": 4, "emoji": "🍳"},
    "custom": {"name": "자유 파티 모집", "default_max": 5, "emoji": "🎮"},
}

TIER_BASE_SCORE = {
    "IRON": 100,
    "BRONZE": 200,
    "SILVER": 300,
    "GOLD": 400,
    "PLATINUM": 500,
    "EMERALD": 600,
    "DIAMOND": 700,
    "ASCENDANT": 750,
    "IMMORTAL": 850,
    "MASTER": 850,
    "GRANDMASTER": 950,
    "CHALLENGER": 1050,
    "RADIANT": 1050,
    "UNRANKED": 350,  # 언랭은 실버~골드 중간값 부여
}

DIVISION_BONUS = {"IV": 0, "4": 0, "III": 25, "3": 25, "II": 50, "2": 50, "I": 75, "1": 75}


def tier_to_score(tier_str: str, lp: int = 0) -> int:
    if not tier_str or tier_str.upper() == "UNRANKED":
        return TIER_BASE_SCORE["UNRANKED"]
    parts = tier_str.upper().split()
    base = TIER_BASE_SCORE.get(parts[0], 350)
    div = DIVISION_BONUS.get(parts[1], 0) if len(parts) > 1 else 0
    return base + div + min(lp // 4, 50)


def er_mmr_to_score(mmr: int) -> int:
    """이터널 리턴 MMR(0 ~ 8000+)을 LoL/발로란트와 비슷한 100~1100 스케일로 변환합니다."""
    if mmr <= 0:
        return TIER_BASE_SCORE["UNRANKED"]
    return min(1100, max(100, int(100 + (mmr / 8))))


class PartyRecruitView(discord.ui.View):
    def __init__(self, party_cog: "PartyManager", party_id: str):
        super().__init__(timeout=None)
        self.party_cog = party_cog
        self.party_id = party_id

        join_btn = discord.ui.Button(
            label="참가 / 취소",
            emoji="✋",
            style=discord.ButtonStyle.success,
            custom_id=f"party_join:{party_id}",
        )
        join_btn.callback = self.on_join_toggle
        self.add_item(join_btn)

        balance_btn = discord.ui.Button(
            label="팀 밸런싱",
            emoji="⚖️",
            style=discord.ButtonStyle.primary,
            custom_id=f"party_balance:{party_id}",
        )
        balance_btn.callback = self.on_balance
        self.add_item(balance_btn)

        close_btn = discord.ui.Button(
            label="모집 마감",
            emoji="🔒",
            style=discord.ButtonStyle.secondary,
            custom_id=f"party_close:{party_id}",
        )
        close_btn.callback = self.on_close
        self.add_item(close_btn)

    async def on_join_toggle(self, interaction: discord.Interaction):
        party = self.party_cog.parties.get(self.party_id)
        if not party:
            return await interaction.response.send_message("❌ 이미 종료된 파티 모집입니다.", ephemeral=True)

        if party["closed"]:
            return await interaction.response.send_message("❌ 이미 마감된 모집입니다.", ephemeral=True)

        uid = interaction.user.id
        members: list[int] = party["members"]
        waitlist: list[int] = party["waitlist"]

        if uid in members:
            members.remove(uid)
            if waitlist:
                promoted_id = waitlist.pop(0)
                members.append(promoted_id)
            status = "➖ 파티 참가를 **취소**했습니다."
        elif uid in waitlist:
            waitlist.remove(uid)
            status = "➖ 대기열에서 **빠졌습니다**."
        else:
            if len(members) < party["max_players"]:
                members.append(uid)
                status = f"➕ 파티에 **참가**했습니다! ({len(members)}/{party['max_players']})"
            else:
                waitlist.append(uid)
                status = f"⏳ 정원이 가득 차 **대기열 {len(waitlist)}번**으로 등록되었습니다."

        await interaction.response.edit_message(embed=self.party_cog.build_party_embed(interaction.guild, party), view=self)
        await interaction.followup.send(status, ephemeral=True)

    async def on_balance(self, interaction: discord.Interaction):
        party = self.party_cog.parties.get(self.party_id)
        if not party:
            return await interaction.response.send_message("❌ 이미 종료된 파티 모집입니다.", ephemeral=True)

        if interaction.user.id != party["host_id"] and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 파티장 또는 관리자만 팀 밸런싱을 실행할 수 있습니다.", ephemeral=True)

        if len(party["members"]) < 2:
            return await interaction.response.send_message("❌ 팀을 나누려면 최소 2명 이상의 참가자가 필요합니다.", ephemeral=True)

        await interaction.response.defer()
        embed = await self.party_cog.create_balanced_teams_embed(
            guild=interaction.guild,
            member_ids=party["members"],
            game_type=party["game"],
            title=f"⚖️ [{party['title']}] 자동 팀 밸런싱 결과",
        )
        await interaction.followup.send(embed=embed)

    async def on_close(self, interaction: discord.Interaction):
        party = self.party_cog.parties.get(self.party_id)
        if not party:
            return await interaction.response.send_message("❌ 이미 종료된 파티 모집입니다.", ephemeral=True)

        if interaction.user.id != party["host_id"] and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 파티장 또는 관리자만 모집을 마감할 수 있습니다.", ephemeral=True)

        party["closed"] = True
        for child in self.children:
            child.disabled = True

        await interaction.response.edit_message(embed=self.party_cog.build_party_embed(interaction.guild, party), view=self)
        self.party_cog.parties.pop(self.party_id, None)


class PartyManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # party_id -> dict
        self.parties: dict[str, dict] = {}

    def build_party_embed(self, guild: discord.Guild, party: dict) -> discord.Embed:
        cfg = GAME_CONFIG.get(party["game"], GAME_CONFIG["custom"])
        status_tag = "🔒 모집 마감" if party["closed"] else "🟢 모집 중"

        member_lines = []
        for idx, uid in enumerate(party["members"], 1):
            m = guild.get_member(uid)
            mention = m.mention if m else f"<@{uid}>"
            host_badge = " 👑" if uid == party["host_id"] else ""
            member_lines.append(f"`{idx:02d}.` {mention}{host_badge}")

        embed = discord.Embed(
            title=f"{cfg['emoji']} {party['title']} ({status_tag})",
            description=party.get("description") or f"**{cfg['name']}** 파티원을 모집합니다!",
            color=0x808080,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name=f"👥 참가자 ({len(party['members'])} / {party['max_players']}명)",
            value="\n".join(member_lines) if member_lines else "아직 참가자가 없습니다.",
            inline=False,
        )

        if party["waitlist"]:
            wait_mentions = ", ".join(f"<@{uid}>" for uid in party["waitlist"])
            embed.add_field(
                name=f"⏳ 대기열 ({len(party['waitlist'])}명)",
                value=wait_mentions,
                inline=False,
            )

        embed.set_footer(text="✋ 참가/취소 | ⚖️ 팀 밸런싱 (연동 티어 기반) | 🔒 모집 마감")
        return embed

    async def _get_player_rating(self, member: discord.Member, game_type: str) -> tuple[int, str]:
        """AccountManager + CacheManager를 조회해 플레이어의 점수와 표시용 티어 문자열을 반환합니다."""
        account_cog = self.bot.get_cog("AccountManager")
        cache_cog = self.bot.get_cog("CacheManager")

        # 이터널 리턴 밸런싱
        if game_type == "er":
            linked_er = account_cog.get_account(member.id, "er") if account_cog else None
            if not linked_er:
                return TIER_BASE_SCORE["UNRANKED"], "미연동 (기본점수)"

            nickname = linked_er["account_id"]
            server = linked_er.get("sub_info") or "asia"
            cache_key = f"er {server} - {nickname.lower()}"
            cached = cache_cog.get(cache_key, ttl=86400) if cache_cog else None

            if not cached or not isinstance(cached.get("data"), dict) or "rank" not in cached["data"]:
                er_cog = self.bot.get_cog("EternalReturn")
                if er_cog:
                    fetched = await er_cog.fetch_er_data(nickname, server)
                    if isinstance(fetched, dict):
                        if cache_cog:
                            cache_cog.set(cache_key, fetched)
                        cached = fetched

            if cached and isinstance(cached.get("data"), dict):
                rank_data = cached["data"].get("rank", {})
                tier = rank_data.get("tier", "Unranked")
                mmr = rank_data.get("mmr", 0)
                if tier != "Unranked" and mmr > 0:
                    return er_mmr_to_score(mmr), f"{tier} ({mmr} MMR)"
            return TIER_BASE_SCORE["UNRANKED"], f"{nickname} (Unranked)"

        # Riot (LoL / 발로란트) 밸런싱
        linked = account_cog.get_account(member.id, "riot") if account_cog else None
        if not linked:
            return TIER_BASE_SCORE["UNRANKED"], "미연동 (기본점수)"

        riot_id = linked["account_id"]
        platform = linked.get("sub_info") or "kr"

        if game_type == "val":
            cached = cache_cog.get(f"valorant - {riot_id}", ttl=86400) if cache_cog else None
            if not cached:
                val_cog = self.bot.get_cog("Valorant")
                if val_cog and "#" in riot_id:
                    name, tag = riot_id.rsplit("#", 1)
                    fetched = await val_cog.fetch_valorant_data(name.strip(), tag.strip())
                    if fetched and cache_cog:
                        cache_cog.set(f"valorant - {riot_id}", {"data": fetched})
                        cached = {"data": fetched}
            if cached:
                tier = cached.get("data", {}).get("tier", "Unranked")
                rr = cached.get("data", {}).get("rr", 0)
                return tier_to_score(tier, rr), f"{tier} ({rr}RR)"
            return TIER_BASE_SCORE["UNRANKED"], f"{riot_id} (Unranked)"

        # 기본값: LoL 기준 티어 조회
        cached = cache_cog.get(f"lol {platform} - {riot_id}", ttl=86400) if cache_cog else None
        if not cached:
            lol_cog = self.bot.get_cog("LOL")
            if lol_cog and "#" in riot_id:
                name, tag = riot_id.rsplit("#", 1)
                plat_code = lol_cog.platform_alias.get(platform, "kr")
                fetched = await lol_cog.fetch_lol_data(plat_code, name.strip(), tag.strip())
                if fetched and cache_cog:
                    level = fetched.pop("level", 0)
                    icon = fetched.pop("icon", 1)
                    cache_cog.set(
                        f"lol {plat_code} - {riot_id}",
                        {"region": plat_code, "riotid": riot_id, "level": level, "icon": icon, "data": fetched},
                    )
                    cached = {"data": fetched}

        if cached:
            solo = cached.get("data", {}).get("solo", {})
            tier = solo.get("tier", "Unranked")
            lp = solo.get("lp", 0)
            return tier_to_score(tier, lp), f"{tier} ({lp}LP)"

        return TIER_BASE_SCORE["UNRANKED"], f"{riot_id} (Unranked)"

    async def create_balanced_teams_embed(self, guild: discord.Guild, member_ids: list[int], game_type: str, title: str) -> discord.Embed:
        players = []
        for uid in member_ids:
            member = guild.get_member(uid)
            if not member:
                continue
            score, tier_label = await self._get_player_rating(member, game_type)
            players.append({"member": member, "score": score, "tier_label": tier_label})

        random.shuffle(players)  # 동점 조합 시 매번 새로운 팀 구성 유도
        n = len(players)
        half = n // 2
        total_score = sum(p["score"] for p in players)

        best_team_a = None
        min_diff = float("inf")

        for comb in combinations(range(n), half):
            score_a = sum(players[i]["score"] for i in comb)
            score_b = total_score - score_a
            diff = abs(score_a - score_b)
            if diff < min_diff:
                min_diff = diff
                best_team_a = set(comb)

        team_a = [players[i] for i in range(n) if i in best_team_a]
        team_b = [players[i] for i in range(n) if i not in best_team_a]

        avg_a = round(sum(p["score"] for p in team_a) / len(team_a)) if team_a else 0
        avg_b = round(sum(p["score"] for p in team_b) / len(team_b)) if team_b else 0

        team_a_text = "\n".join(f"• {p['member'].mention} — `{p['tier_label']}`" for p in team_a) or "없음"
        team_b_text = "\n".join(f"• {p['member'].mention} — `{p['tier_label']}`" for p in team_b) or "없음"

        embed = discord.Embed(
            title=title,
            description="연동된 게임 티어(캐시/실시간 API)를 기준으로 전력 차이를 최소화했습니다.",
            color=0x808080,
        )
        embed.add_field(name=f"🔵 1팀 (평균 레이팅: {avg_a}pt)", value=team_a_text, inline=False)
        embed.add_field(name=f"🔴 2팀 (평균 레이팅: {avg_b}pt)", value=team_b_text, inline=False)
        embed.set_footer(text="미연동 유저는 기본 점수로 계산됩니다. 정확한 밸런싱을 위해 /link로 계정을 연동하세요!")
        return embed

    @app_commands.command(name="recruit", description="게임 파티 또는 내전 인원 모집 패널을 생성합니다.")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="리그 오브 레전드 내전 (기본 10명)", value="lol"),
            app_commands.Choice(name="발로란트 내전 (기본 10명)", value="val"),
            app_commands.Choice(name="이터널 리턴 스쿼드 (기본 3명)", value="er"),
            app_commands.Choice(name="배틀그라운드 스쿼드 (기본 4명)", value="pubg"),
            app_commands.Choice(name="자유 파티 모집 (기본 5명)", value="custom"),
        ]
    )
    @app_commands.describe(
        game="모집할 게임 종류",
        title="모집 제목 (예: 오늘 밤 10시 롤 내전 5:5)",
        max_players="최대 모집 인원 (생략 시 게임별 기본 인원 적용)",
        description="추가 안내 사항 (선택사항)",
    )
    async def recruit_party(self, interaction: discord.Interaction, game: str, title: str, max_players: app_commands.Range[int, 2, 20] | None = None, description: str | None = None):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        cfg = GAME_CONFIG.get(game, GAME_CONFIG["custom"])
        final_max = max_players or cfg["default_max"]
        party_id = f"{interaction.guild.id}_{interaction.id}"

        party_data = {
            "party_id": party_id,
            "guild_id": interaction.guild.id,
            "host_id": interaction.user.id,
            "game": game,
            "title": title.strip(),
            "description": description.strip() if description else None,
            "max_players": final_max,
            "members": [interaction.user.id],  # 방장은 자동 참가
            "waitlist": [],
            "closed": False,
        }
        self.parties[party_id] = party_data

        view = PartyRecruitView(self, party_id)
        embed = self.build_party_embed(interaction.guild, party_data)
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="balance", description="현재 내가 들어간 음성 채널의 멤버들을 티어 기반으로 자동 팀 분배합니다.")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="리그 오브 레전드 (LoL 솔로랭크 기준)", value="lol"),
            app_commands.Choice(name="발로란트 (경쟁전 티어 기준)", value="val"),
            app_commands.Choice(name="이터널 리턴 (스쿼드 MMR 기준)", value="er"),
        ]
    )
    async def balance_voice_channel(self, interaction: discord.Interaction, game: str = "lol"):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 먼저 인원들이 모여 있는 **음성 채널에 입장**한 상태에서 실행해 주세요.", ephemeral=True)

        vc = interaction.user.voice.channel
        human_members = [m for m in vc.members if not m.bot]

        if len(human_members) < 2:
            return await interaction.response.send_message("❌ 음성 채널에 최소 2명 이상의 유저가 있어야 팀을 나눌 수 있습니다.", ephemeral=True)

        await interaction.response.defer()
        embed = await self.create_balanced_teams_embed(
            guild=interaction.guild,
            member_ids=[m.id for m in human_members],
            game_type=game,
            title=f"⚖️ [{vc.name}] 음성 채널 자동 팀 밸런싱",
        )
        await interaction.followup.send(embed=embed)


async def setup(bot):
    await bot.add_cog(PartyManager(bot))