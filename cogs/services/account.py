import discord
from discord import app_commands
from discord.ext import commands


GAME_LABELS = {
    "riot": "Riot (LoL / TFT / 발로란트)",
    "er": "Eternal Return (이터널 리턴)",
    "pubg": "PUBG (배틀그라운드)",
    "steam": "Steam (스팀)",
    "minecraft": "Minecraft (마인크래프트)",
}


class AccountManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self._init_db()

    def _init_db(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS user_game_accounts (
                    user_id INTEGER NOT NULL,
                    game_type TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    sub_info TEXT,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, game_type)
                )
            """)

    def set_account(self, user_id: int, game_type: str, account_id: str, sub_info: str | None = None):
        now = discord.utils.utcnow().timestamp()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO user_game_accounts (user_id, game_type, account_id, sub_info, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, game_type) DO UPDATE SET
                    account_id = excluded.account_id,
                    sub_info = excluded.sub_info,
                    updated_at = excluded.updated_at
                """,
                (user_id, game_type, account_id, sub_info, now),
            )

    def get_account(self, user_id: int, game_type: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM user_game_accounts WHERE user_id = ? AND game_type = ?",
            (user_id, game_type),
        ).fetchone()
        return dict(row) if row else None

    def get_all_accounts(self, user_id: int) -> dict[str, dict]:
        rows = self.conn.execute(
            "SELECT * FROM user_game_accounts WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return {row["game_type"]: dict(row) for row in rows}

    def delete_account(self, user_id: int, game_type: str) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM user_game_accounts WHERE user_id = ? AND game_type = ?",
                (user_id, game_type),
            )
        return cur.rowcount > 0

    @app_commands.command(name="link", description="내 디스코드 계정에 게임 계정을 연동합니다.")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="Riot ID (LoL / TFT / 발로란트 공통)", value="riot"),
            app_commands.Choice(name="Eternal Return (이터널 리턴)", value="er"),
            app_commands.Choice(name="PUBG (배틀그라운드)", value="pubg"),
            app_commands.Choice(name="Steam (스팀)", value="steam"),
            app_commands.Choice(name="Minecraft (마인크래프트)", value="minecraft"),
        ],
        region_or_platform=[
            app_commands.Choice(name="KR / ASIA / Steam / Java (기본값)", value="default"),
            app_commands.Choice(name="JP (Riot)", value="jp"),
            app_commands.Choice(name="NA (Riot / ER)", value="na"),
            app_commands.Choice(name="ASIA2 (ER)", value="asia2"),
            app_commands.Choice(name="ASIA3 (ER)", value="asia3"),
            app_commands.Choice(name="Kakao (PUBG)", value="kakao"),
            app_commands.Choice(name="Bedrock (Minecraft)", value="BEDROCK"),
        ],
    )
    @app_commands.describe(
        game="연동할 게임 선택",
        account_id="게임 닉네임 (Riot은 이름#태그, Steam은 ID 또는 프로필 URL)",
        region_or_platform="서버/플랫폼 선택 (생략 시 KR / ASIA / Steam / Java 기본 적용)",
    )
    async def link_account(
        self,
        interaction: discord.Interaction,
        game: str,
        account_id: str,
        region_or_platform: str = "default",
    ):
        await interaction.response.defer(ephemeral=True)
        cleaned_id = account_id.strip()

        if game == "riot":
            if "#" not in cleaned_id:
                return await interaction.followup.send(
                    "❌ Riot ID는 `Hide on bush#KR1`처럼 태그(`#`)를 포함해 입력해 주세요.",
                    ephemeral=True,
                )
            platform = "kr" if region_or_platform == "default" else region_or_platform.lower()
            lol_cog = self.bot.get_cog("LOL")
            if lol_cog:
                name, tag = cleaned_id.rsplit("#", 1)
                platform_code = lol_cog.platform_alias.get(platform, "kr")
                res = await lol_cog.fetch_lol_data(platform_code, name.strip(), tag.strip())
                if not res:
                    return await interaction.followup.send(
                        f"❌ **{cleaned_id}** 라이엇 계정을 찾을 수 없습니다. 닉네임과 태그를 확인해 주세요.",
                        ephemeral=True,
                    )
            self.set_account(interaction.user.id, "riot", cleaned_id, sub_info=platform)

        elif game == "er":
            server = "asia" if region_or_platform == "default" else region_or_platform.lower()
            if server not in ("asia", "asia2", "asia3", "na", "eu", "sa"):
                server = "asia"
            er_cog = self.bot.get_cog("EternalReturn")
            if er_cog:
                res = await er_cog.fetch_er_data(cleaned_id, server)
                if res == "AMBIGUOUS":
                    return await interaction.followup.send(
                        f"⚠️ **{cleaned_id}** 닉네임이 여러 서버에 존재합니다. `region_or_platform`에서 서버(ASIA 등)를 지정해 주세요.",
                        ephemeral=True,
                    )
                if not res:
                    return await interaction.followup.send(
                        f"❌ 이터널 리턴에서 **{cleaned_id}** 유저를 찾을 수 없습니다.",
                        ephemeral=True,
                    )
                cleaned_id = res.get("nickname", cleaned_id)
            self.set_account(interaction.user.id, "er", cleaned_id, sub_info=server)

        elif game == "pubg":
            platform = "steam" if region_or_platform == "default" else region_or_platform.lower()
            if platform not in ("steam", "kakao", "psn", "xbox"):
                platform = "steam"
            self.set_account(interaction.user.id, "pubg", cleaned_id, sub_info=platform)

        elif game == "steam":
            steam_cog = self.bot.get_cog("Steam")
            resolved_id = cleaned_id
            if steam_cog:
                sid = await steam_cog.resolve_steam_id(cleaned_id)
                if not sid:
                    return await interaction.followup.send(
                        f"❌ **{cleaned_id}** 스팀 프로필을 찾을 수 없습니다.",
                        ephemeral=True,
                    )
                resolved_id = sid
            self.set_account(interaction.user.id, "steam", resolved_id, sub_info=cleaned_id)

        elif game == "minecraft":
            edition = "JAVA" if region_or_platform == "default" else region_or_platform.upper()
            if edition not in ("JAVA", "BEDROCK"):
                edition = "JAVA"
            mc_cog = self.bot.get_cog("Minecraft")
            if mc_cog:
                stats, err = await mc_cog.fetch_user_data(cleaned_id, edition)
                if err:
                    return await interaction.followup.send(
                        f"❌ {edition} 에디션에서 **{cleaned_id}** 유저를 찾을 수 없습니다.",
                        ephemeral=True,
                    )
                cleaned_id = stats["name"]
            self.set_account(interaction.user.id, "minecraft", cleaned_id, sub_info=edition)

        embed = discord.Embed(
            title="✅ 게임 계정 연동 완료",
            description=f"**{GAME_LABELS[game]}**\n연동 정보: `{cleaned_id}`",
            color=0x808080,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="unlink", description="연동된 게임 계정을 해제합니다.")
    @app_commands.choices(
        game=[
            app_commands.Choice(name="Riot ID (LoL / TFT / 발로란트)", value="riot"),
            app_commands.Choice(name="Eternal Return (이터널 리턴)", value="er"),
            app_commands.Choice(name="PUBG (배틀그라운드)", value="pubg"),
            app_commands.Choice(name="Steam (스팀)", value="steam"),
            app_commands.Choice(name="Minecraft (마인크래프트)", value="minecraft"),
        ]
    )
    async def unlink_account(self, interaction: discord.Interaction, game: str):
        deleted = self.delete_account(interaction.user.id, game)
        if not deleted:
            return await interaction.response.send_message(
                f"❌ **{GAME_LABELS[game]}** 계정이 연동되어 있지 않습니다.",
                ephemeral=True,
            )
        await interaction.response.send_message(
            f"🗑️ **{GAME_LABELS[game]}** 계정 연동이 해제되었습니다.",
            ephemeral=True,
        )

    @app_commands.command(name="profile", description="본인 또는 다른 유저의 연동된 게임 계정 프로필을 확인합니다.")
    @app_commands.describe(user="조회할 유저 (생략 시 본인 프로필 조회)")
    async def view_profile(self, interaction: discord.Interaction, user: discord.Member | None = None):
        target = user or interaction.user
        accounts = self.get_all_accounts(target.id)

        embed = discord.Embed(title=f"🎮 {target.display_name}님의 게임 프로필", color=0x808080)
        embed.set_thumbnail(url=target.display_avatar.url)

        if not accounts:
            embed.description = (
                "연동된 게임 계정이 없습니다.\n"
                "`/link` 명령어로 계정을 등록하면 닉네임 없이 바로 전적을 조회할 수 있습니다."
            )
            return await interaction.response.send_message(embed=embed, ephemeral=(user is None))

        cache = self.bot.get_cog("CacheManager")

        for game_key, label in GAME_LABELS.items():
            acc = accounts.get(game_key)
            if not acc:
                continue

            acc_id = acc["account_id"]
            sub = acc.get("sub_info") or ""
            extra_info = ""

            if game_key == "riot" and cache:
                plat = sub or "kr"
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

            elif game_key == "er" and cache:
                srv = sub or "asia"
                er_cache = cache.get(f"er {srv} - {acc_id.lower()}", ttl=86400)
                if er_cache:
                    rank_data = er_cache.get("data", {}).get("rank", {})
                    tier = rank_data.get("tier")
                    mmr = rank_data.get("mmr", 0)
                    if tier and tier != "Unranked":
                        extra_info = f"\n└ 캐시 티어: **{tier}** ({mmr} MMR)"

            sub_tag = f" ({sub.upper()})" if sub and game_key != "steam" else ""
            embed.add_field(name=label, value=f"`{acc_id}`{sub_tag}{extra_info}", inline=False)

        embed.set_footer(text="전적 조회 시 닉네임을 비워두면 연동된 계정으로 자동 조회됩니다.")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(AccountManager(bot))