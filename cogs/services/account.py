import json
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


LABELS = {
    "riot": "Riot (LoL / TFT / 발로란트)",
    "er": "Eternal Return (이터널 리턴)",
    "pubg": "PUBG (배틀그라운드)",
    "steam": "Steam (스팀)",
    "minecraft": "Minecraft (마인크래프트)",
    "github": "GitHub (깃허브)"
}

class AccountManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self._init_db()

        self.regions_file = db_cog.data_dir / "riot_regions.json"

        with self.regions_file.open("r", encoding="utf-8") as f:
            regions_data = json.load(f)

        self.platform_alias = regions_data["platform_alias"]
        self.region_map = {
            platform: region
            for region, platforms in regions_data["region_map"].items()
            for platform in platforms
        }

    def _init_db(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS user_accounts (
                    user_id INTEGER NOT NULL,
                    target TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    sub_info TEXT,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, target)
                )
            """)

    def set_account(self, user_id: int, target: str, account_id: str, sub_info: str | None = None):
        now = discord.utils.utcnow().timestamp()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO user_accounts (user_id, target, account_id, sub_info, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, target) DO UPDATE SET
                    account_id = excluded.account_id,
                    sub_info = excluded.sub_info,
                    updated_at = excluded.updated_at
                """,
                (user_id, target, account_id, sub_info, now),
            )

    def get_account(self, user_id: int, target: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM user_accounts WHERE user_id = ? AND target = ?",
            (user_id, target),
        ).fetchone()
        return dict(row) if row else None

    def get_all_accounts(self, user_id: int) -> dict[str, dict]:
        rows = self.conn.execute(
            "SELECT * FROM user_accounts WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return {row["target"]: dict(row) for row in rows}

    def delete_account(self, user_id: int, target: str) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM user_accounts WHERE user_id = ? AND target = ?",
                (user_id, target),
            )
        return cur.rowcount > 0

    async def _send_linked_embed(self, interaction: discord.Interaction, target: str, account_id: str, sub_info: str | None = None):
        sub_tag = f" ({sub_info.upper()})" if sub_info and target != "steam" else ""
        embed = discord.Embed(title="✅ 계정 연동 완료", description=f"**{LABELS[target]}**\n연동 정보: `{account_id}`{sub_tag}", color=0x808080,)
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    link_group = app_commands.Group(name="link", description="내 디스코드 계정에 외부 계정을 연동합니다.")

    @link_group.command(name="riot", description="Riot 계정(LoL / TFT / 발로란트 공통)을 연동합니다.")
    @app_commands.describe(
        riot_id="라이엇 ID (예: Hide on bush#KR1)",
        server="서버 지역 (예: kr, jp, na, euw / 생략 시 KR)",
    )
    async def link_riot(self, interaction: discord.Interaction, riot_id: str, server: str = "kr"):
        await interaction.response.defer()
        cleaned_id = riot_id.strip()

        if "#" not in cleaned_id:
            return await interaction.followup.send("❌ Riot ID는 `Hide on bush#KR1`처럼 태그(`#`)를 포함해 입력해 주세요.", ephemeral=True)

        name, tag = (part.strip() for part in cleaned_id.rsplit("#", 1))
        if not name or not tag:
            return await interaction.followup.send("❌ Riot ID 형식이 올바르지 않습니다. `Hide on bush#KR1`처럼 입력해 주세요.", ephemeral=True)

        server_key = server.strip().lower() or "kr"
        platform_code = self.platform_alias.get(server_key, server_key)
        if platform_code not in self.region_map:
            valid_list = ", ".join(self.platform_alias.keys())
            return await interaction.followup.send(f"❌ 알 수 없는 지역입니다.\n지원: `{valid_list}`", ephemeral=True)

        lol_cog = self.bot.get_cog("LOL")
        if lol_cog:
            res = await lol_cog.fetch_lol_data(platform_code, name, tag)
            if not res:
                return await interaction.followup.send(f"❌ **{cleaned_id}** 라이엇 계정을 찾을 수 없습니다. 닉네임과 태그를 확인해 주세요.", ephemeral=True)

        self.set_account(interaction.user.id, "riot", cleaned_id, sub_info=server_key)
        await self._send_linked_embed(interaction, "riot", cleaned_id, server_key)

    @link_riot.autocomplete("server")
    async def link_riot_server_autocomplete(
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

    @link_group.command(name="er", description="이터널 리턴 계정을 연동합니다.")
    @app_commands.choices(
        server=[
            app_commands.Choice(name="ASIA (기본값)", value="asia"),
            app_commands.Choice(name="ASIA2", value="asia2"),
            app_commands.Choice(name="ASIA3", value="asia3"),
            app_commands.Choice(name="NA", value="na"),
            app_commands.Choice(name="EU", value="eu"),
            app_commands.Choice(name="SA", value="sa"),
        ]
    )
    @app_commands.describe(nickname="이터널 리턴 닉네임", server="서버 선택 (생략 시 ASIA)")
    async def link_er(self, interaction: discord.Interaction, nickname: str, server: str = "asia"):
        await interaction.response.defer()
        cleaned_id = nickname.strip()

        er_cog = self.bot.get_cog("EternalReturn")
        if er_cog:
            res = await er_cog.fetch_er_data(cleaned_id, server)
            if res == "AMBIGUOUS":
                return await interaction.followup.send(f"⚠️ **{cleaned_id}** 닉네임이 여러 서버에 존재합니다. `server` 옵션에서 서버(ASIA 등)를 지정해 주세요.", ephemeral=True)
            if not res:
                return await interaction.followup.send(
                    f"❌ 이터널 리턴에서 **{cleaned_id}** 유저를 찾을 수 없습니다.", ephemeral=True)
            cleaned_id = res.get("nickname", cleaned_id)

        self.set_account(interaction.user.id, "er", cleaned_id, sub_info=server)
        await self._send_linked_embed(interaction, "er", cleaned_id, server)

    @link_group.command(name="pubg", description="배틀그라운드 계정을 연동합니다.")
    @app_commands.choices(
        platform=[
            app_commands.Choice(name="Steam (기본값)", value="steam"),
            app_commands.Choice(name="Kakao", value="kakao"),
            app_commands.Choice(name="PSN", value="psn"),
            app_commands.Choice(name="Xbox", value="xbox"),
        ]
    )
    @app_commands.describe(nickname="PUBG 인게임 닉네임", platform="플랫폼 선택 (생략 시 Steam)")
    async def link_pubg(self, interaction: discord.Interaction, nickname: str, platform: str = "steam"):
        await interaction.response.defer()
        cleaned_id = nickname.strip()

        pubg_cog = self.bot.get_cog("PUBG")
        if pubg_cog:
            res = await pubg_cog.fetch_pubg_data(target_nick=cleaned_id, platform=platform)
            if not res:
                return await interaction.followup.send(f"❌ **{platform.upper()}** 플랫폼에서 **{cleaned_id}** 유저를 찾을 수 없습니다.", ephemeral=True)
            cleaned_id = res.get("nickname", cleaned_id)

        self.set_account(interaction.user.id, "pubg", cleaned_id, sub_info=platform)
        await self._send_linked_embed(interaction, "pubg", cleaned_id, platform)

    @link_group.command(name="steam", description="Steam 계정을 연동합니다.")
    @app_commands.describe(profile="Steam ID 또는 프로필 URL")
    async def link_steam(self, interaction: discord.Interaction, profile: str):
        await interaction.response.defer()
        cleaned_id = profile.strip()

        steam_cog = self.bot.get_cog("Steam")
        resolved_id = cleaned_id
        if steam_cog:
            sid = await steam_cog.resolve_steam_id(cleaned_id)
            if not sid:
                return await interaction.followup.send(f"❌ **{cleaned_id}** 스팀 프로필을 찾을 수 없습니다.", ephemeral=True)
            resolved_id = sid
        self.set_account(interaction.user.id, "steam", resolved_id, sub_info=cleaned_id)
        await self._send_linked_embed(interaction, "steam", resolved_id)

    @link_group.command(name="minecraft", description="마인크래프트 계정을 연동합니다.")
    @app_commands.choices(
        edition=[
            app_commands.Choice(name="Java (기본값)", value="JAVA"),
            app_commands.Choice(name="Bedrock", value="BEDROCK"),
        ]
    )
    @app_commands.describe(username="마인크래프트 닉네임", edition="에디션 선택 (생략 시 Java)")
    async def link_minecraft(self, interaction: discord.Interaction, username: str, edition: str = "JAVA"):
        await interaction.response.defer()
        cleaned_id = username.strip()

        mc_cog = self.bot.get_cog("Minecraft")
        if mc_cog:
            stats, err = await mc_cog.fetch_user_data(cleaned_id, edition)
            if err:
                return await interaction.followup.send(f"❌ {edition} 에디션에서 **{cleaned_id}** 유저를 찾을 수 없습니다.", ephemeral=True)

            cleaned_id = stats["name"]

        self.set_account(interaction.user.id, "minecraft", cleaned_id, sub_info=edition)
        await self._send_linked_embed(interaction, "minecraft", cleaned_id, edition)

    @link_group.command(name="github", description="깃허브 계정을 연동합니다.")
    @app_commands.describe(username="깃허브 ID")
    async def link_github(self, interaction: discord.Interaction, username: str):
        await interaction.response.defer()
        cleaned_id = username.strip().lstrip("@")

        github_cog = self.bot.get_cog("GitHub")
        if github_cog:
            res = await github_cog.fetch_user_data(cleaned_id)
            if not res:
                return await interaction.followup.send(f"❌ **{cleaned_id}** 깃허브 계정을 찾을 수 없습니다.", ephemeral=True)
            cleaned_id = res.get("login", cleaned_id)

        self.set_account(interaction.user.id, "github", cleaned_id)
        await self._send_linked_embed(interaction, "github", cleaned_id)

    @app_commands.command(name="unlink", description="연동된 계정을 해제합니다.")
    @app_commands.describe(target="연동 해제할 계정 선택")
    async def unlink_account(self, interaction: discord.Interaction, target: str):
        accounts = self.get_all_accounts(interaction.user.id)
        if not accounts:
            return await interaction.response.send_message("연동된 계정이 없습니다.", ephemeral=True)
        if target not in LABELS:
            return await interaction.response.send_message("❌ 올바른 계정을 자동완성 목록에서 선택해 주세요.", ephemeral=True)

        deleted = self.delete_account(interaction.user.id, target)
        if not deleted:
            return await interaction.response.send_message(f"❌ **{LABELS[target]}** 계정이 연동되어 있지 않습니다.", ephemeral=True)
        await interaction.response.send_message(f"🗑️ **{LABELS[target]}** 계정 연동이 해제되었습니다.", ephemeral=True)

    @unlink_account.autocomplete("target")
    async def unlink_target_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        accounts = self.get_all_accounts(interaction.user.id)
        current_lower = current.lower()
        choices = []

        for target_key, label in LABELS.items():
            acc = accounts.get(target_key)
            if not acc:
                continue
            display = f"{label} — {acc['account_id']}"
            if current_lower and current_lower not in target_key.lower() and current_lower not in display.lower():
                continue
            choices.append(app_commands.Choice(name=display[:100], value=target_key))

        return choices[:25]

    @app_commands.command(name="profile", description="본인 또는 다른 유저의 연동된 계정 프로필을 확인합니다.")
    @app_commands.describe(user="조회할 유저 (생략 시 본인 프로필 조회)")
    async def view_profile(self, interaction: discord.Interaction, user: discord.Member | None = None):
        target = user or interaction.user
        accounts = self.get_all_accounts(target.id)

        embed = discord.Embed(title=f"🎮 {target.display_name}'s profile", color=0x808080)
        embed.set_thumbnail(url=target.display_avatar.url)

        if not accounts:
            embed.description = ("연동된 계정이 없습니다.\n`/link <target>` 명령어로 계정을 등록하면 닉네임 없이 바로 전적을 조회할 수 있습니다.")
            return await interaction.response.send_message(embed=embed, ephemeral=(user is None))

        cache = self.bot.get_cog("CacheManager")

        for target_key, label in LABELS.items():
            acc = accounts.get(target_key)
            if not acc:
                continue

            acc_id = acc["account_id"]
            sub = acc.get("sub_info") or ""
            extra_info = ""

            if target_key == "riot" and cache:
                raw_plat = (sub or "kr").lower()
                plat = self.platform_alias.get(raw_plat, raw_plat)
                lol_cache = cache.get(f"lol {plat} - {acc_id}", ttl=86400)
                val_cache = cache.get(f"valorant - {acc_id}", ttl=86400)
                tiers = []
                if lol_cache:
                    solo_tier = lol_cache.get("data", {}).get("solo", {}).get("tier")
                    if solo_tier:
                        tiers.append(f"LoL: **{solo_tier}**")
                if val_cache:
                    val_tier = val_cache.get("data", {}).get("tier")
                    if val_tier:
                        tiers.append(f"VAL: **{val_tier}**")
                if tiers:
                    extra_info = f"\n└ 캐시 티어: {' / '.join(tiers)}"

            elif target_key == "er" and cache:
                srv = sub or "asia"
                er_cache = cache.get(f"er {srv} - {acc_id.lower()}", ttl=86400)
                if er_cache:
                    rank_data = er_cache.get("data", {}).get("rank", {})
                    tier = rank_data.get("tier")
                    mmr = rank_data.get("mmr", 0)
                    if tier and tier != "Unranked":
                        extra_info = f"\n└ 캐시 티어: **{tier}** ({mmr} MMR)"

            sub_tag = f" ({sub.upper()})" if sub and target_key != "steam" else ""
            embed.add_field(name=label, value=f"`{acc_id}`{sub_tag}{extra_info}", inline=False)

        embed.set_footer(text="전적 조회 시 닉네임을 비워두면 연동된 계정으로 자동 조회됩니다.")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(AccountManager(bot))