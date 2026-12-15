import os
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()


class Twitch(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.base_url = "https://api.twitch.tv"

        self.client_id = os.getenv("TWITCH_CLIENT_ID")
        self.client_secret = os.getenv("TWITCH_CLIENT_SECRET")
        self.webhook_secret = os.getenv("TWITCH_WEBHOOK_SECRET")

        dashcloud_url = os.getenv("DASHCLOUD_BASE_URL").rstrip("/")
        self.callback_url = f"{dashcloud_url}/twitch/callback"
        self.events_poll_url = f"{dashcloud_url}/internal/events"
        self.internal_secret = os.getenv("INTERNAL_SECRET")

        self.access_token: str | None = None
        self.session: aiohttp.ClientSession | None = None

        db_cog = bot.get_cog("DatabaseManager")
        self.conn = db_cog.conn if db_cog else None
        if self.conn:
            self._init_db()

    @property
    def cache(self):
        return self.bot.get_cog("CacheManager")

    def _init_db(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS twitch_subscriptions (
                    guild_id TEXT NOT NULL,
                    broadcaster_id TEXT NOT NULL,
                    broadcaster_login TEXT NOT NULL,
                    broadcaster_name TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, broadcaster_id)
                )
            """)
            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_twitch_subs_broadcaster
                ON twitch_subscriptions (broadcaster_id)
            """)

    async def cog_load(self):
        """Cog 로드 시 HTTP 세션 생성, 토큰 발급, 이벤트 폴링 루프를 시작합니다."""
        self.session = aiohttp.ClientSession()
        if self.client_id and self.client_secret:
            await self.refresh_app_access_token()
        self.poll_twitch_events.start()

    async def cog_unload(self):
        """Cog 언로드 시 폴링 루프와 HTTP 세션을 정리합니다."""
        self.poll_twitch_events.cancel()
        if self.session and not self.session.closed:
            await self.session.close()

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        return discord.Embed(description=description, color=color)

    # =========================================================================
    # 백그라운드 폴링 루프 (Dashcloud 큐에서 이벤트 가져오기)
    # =========================================================================

    @tasks.loop(seconds=5.0)
    async def poll_twitch_events(self):
        """5초마다 Dashcloud 서버에 쌓인 트위치 방송 시작 이벤트를 가져옵니다."""
        if not self.session or not self.conn:
            return

        headers = {"X-Internal-Secret": self.internal_secret}
        try:
            async with self.session.get(self.events_poll_url, headers=headers, timeout=5) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    events = data.get("events", [])
                    for event in events:
                        await self.dispatch_live_alert(event)
                elif resp.status == 403:
                    print("[Error] Dashcloud INTERNAL_SECRET이 일치하지 않습니다.")
        except Exception as e:
            print(f"[Warning] Dashcloud 이벤트 조회 실패: {e}")

    @poll_twitch_events.before_loop
    async def before_poll_twitch_events(self):
        await self.bot.wait_until_ready()

    async def dispatch_live_alert(self, event_data: dict):
        """해당 스트리머를 구독 중인 모든 서버의 지정 채널에 방송 시작 알림을 전송합니다."""
        broadcaster_id = str(event_data.get("broadcaster_user_id", ""))
        broadcaster_login = event_data.get("broadcaster_user_login", "")
        broadcaster_name = event_data.get("broadcaster_user_name", broadcaster_login)

        if not broadcaster_id:
            return

        rows = self.conn.execute(
            "SELECT guild_id FROM twitch_subscriptions WHERE broadcaster_id = ?",
            (broadcaster_id,),
        ).fetchall()
        if not rows:
            return

        settings_cog = self.bot.get_cog("Settings")
        if not settings_cog:
            return

        stream_info = await self.get_stream_info(broadcaster_id)
        user_info = await self.get_broadcaster_info(broadcaster_login)

        title = stream_info["title"] if stream_info else "방송이 시작되었습니다!"
        game_name = stream_info["game_name"] if stream_info else "카테고리 없음"
        stream_url = f"https://www.twitch.tv/{broadcaster_login}"

        embed = discord.Embed(
            title=title,
            url=stream_url,
            color=0x808080,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(
            name=f"{broadcaster_name} 님이 방송을 시작했습니다!",
            url=stream_url,
            icon_url=user_info["profile_image_url"] if user_info else None,
        )
        embed.add_field(name="🎮 카테고리", value=game_name, inline=True)

        if stream_info and stream_info.get("thumbnail_url"):
            thumb = stream_info["thumbnail_url"].replace("{width}", "1280").replace("{height}", "720")
            embed.set_image(url=thumb)

        for row in rows:
            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                continue
            server_data = settings_cog.get_server_data(guild)
            channel_id = server_data.get("twitch_alert_channel_id")
            if not channel_id:
                continue

            channel = guild.get_channel(channel_id)
            if channel and channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(content=f"🔴 **{broadcaster_name}** 뱅온! {stream_url}", embed=embed)
                except discord.HTTPException:
                    pass

    async def refresh_app_access_token(self) -> bool:
        if not self.session or not self.client_id or not self.client_secret:
            return False
        url = "https://id.twitch.tv/oauth2/token"
        params = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "grant_type": "client_credentials",
        }
        try:
            async with self.session.post(url, params=params) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    self.access_token = data.get("access_token")
                    return bool(self.access_token)
        except Exception:
            pass
        return False

    def _get_headers(self) -> dict:
        return {
            "Client-ID": self.client_id or "",
            "Authorization": f"Bearer {self.access_token or ''}",
            "Content-Type": "application/json",
        }

    async def get_broadcaster_info(self, login_id: str, retry: bool = True) -> dict | None:
        cleaned = login_id.strip().lower()
        cache_key = f"twitch user - {cleaned}"
        if self.cache:
            cached = self.cache.get(cache_key, ttl=3600)
            if cached and cached.get("data"):
                return cached["data"]

        url = f"{self.base_url}/helix/users?login={cleaned}"
        async with self.session.get(url, headers=self._get_headers()) as resp:
            if resp.status == 401 and retry:
                if await self.refresh_app_access_token():
                    return await self.get_broadcaster_info(cleaned, retry=False)
                return None
            if resp.status != 200:
                return None
            data = await resp.json()
            users = data.get("data", [])
            user_info = users[0] if users else None

        if user_info and self.cache:
            self.cache.set(cache_key, {"data": user_info})
        return user_info

    async def get_all_subscriptions(self, sub_type: str = "stream.online", retry: bool = True) -> list[dict]:
        subscriptions = []
        cursor = None

        while True:
            url = f"{self.base_url}/helix/eventsub/subscriptions?type={sub_type}"
            if cursor:
                url += f"&after={cursor}"

            async with self.session.get(url, headers=self._get_headers()) as resp:
                if resp.status == 401 and retry:
                    if await self.refresh_app_access_token():
                        return await self.get_all_subscriptions(sub_type, retry=False)
                    return []
                if resp.status != 200:
                    break
                data = await resp.json()
                subscriptions.extend(data.get("data", []))

                cursor = data.get("pagination", {}).get("cursor")
                if not cursor:
                    break

        return subscriptions

    async def get_stream_info(self, user_id: str, retry: bool = True) -> dict | None:
        url = f"{self.base_url}/helix/streams?user_id={user_id}"
        async with self.session.get(url, headers=self._get_headers()) as resp:
            if resp.status == 401 and retry:
                if await self.refresh_app_access_token():
                    return await self.get_stream_info(user_id, retry=False)
                return None
            if resp.status != 200:
                return None
            data = await resp.json()
            streams = data.get("data", [])
            return streams[0] if streams else None

    twitch_group = app_commands.Group(
        name="twitch",
        description="서버별 트위치 방송 시작 알림을 관리합니다.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @twitch_group.command(name="add", description="방송 시작 알림을 받을 트위치 스트리머를 등록합니다.")
    @app_commands.describe(streamer_id="트위치 스트리머 영문 아이디 (예: shroud)")
    async def subscribe_streamer(self, interaction: discord.Interaction, streamer_id: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        settings_cog = self.bot.get_cog("Settings")
        server_data = settings_cog.get_server_data(interaction.guild) if settings_cog else {}
        if not server_data.get("twitch_alert_channel_id"):
            embed = self._build_notice_embed(
                "⚠️ 먼저 `/set twitch` 명령어로 방송 알림을 받을 채널을 설정해 주세요."
            )
            return await interaction.followup.send(embed=embed, ephemeral=True)

        user_info = await self.get_broadcaster_info(streamer_id.lower())
        if not user_info:
            embed = self._build_notice_embed(f"❌ `{streamer_id}` 스트리머를 찾을 수 없습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        broadcaster_id = str(user_info["id"])
        broadcaster_login = user_info["login"]
        display_name = user_info["display_name"]
        gid = str(interaction.guild.id)

        exists = self.conn.execute(
            "SELECT 1 FROM twitch_subscriptions WHERE guild_id = ? AND broadcaster_id = ?",
            (gid, broadcaster_id),
        ).fetchone()
        if exists:
            embed = self._build_notice_embed(f"⚠️ **{display_name}** (`{broadcaster_login}`) 님은 이미 이 서버에 등록되어 있습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        url = f"{self.base_url}/helix/eventsub/subscriptions"
        payload = {
            "type": "stream.online",
            "version": "1",
            "condition": {"broadcaster_user_id": broadcaster_id},
            "transport": {
                "method": "webhook",
                "callback": self.callback_url,
                "secret": self.webhook_secret,
            },
        }

        async with self.session.post(url, headers=self._get_headers(), json=payload) as resp:
            result = await resp.json()
            if resp.status in (202, 409):
                now = discord.utils.utcnow().timestamp()
                with self.conn:
                    self.conn.execute(
                        """
                        INSERT OR REPLACE INTO twitch_subscriptions
                        (guild_id, broadcaster_id, broadcaster_login, broadcaster_name, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (gid, broadcaster_id, broadcaster_login, display_name, now),
                    )
                embed = self._build_notice_embed(
                    f"✅ **{display_name}** (`{broadcaster_login}`) 님의 방송 알림이 등록되었습니다!"
                )
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                embed = self._build_notice_embed(
                    f"❌ 등록 실패 (코드 {resp.status}): `{result.get('message')}`"
                )
                await interaction.followup.send(embed=embed, ephemeral=True)

    @twitch_group.command(name="list", description="이 서버에 방송 알림이 등록된 트위치 스트리머 목록을 조회합니다.")
    async def list_subscriptions(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        rows = self.conn.execute(
            "SELECT * FROM twitch_subscriptions WHERE guild_id = ? ORDER BY created_at ASC",
            (str(interaction.guild.id),),
        ).fetchall()

        if not rows:
            embed = self._build_notice_embed("📭 현재 이 서버에 등록된 트위치 스트리머 알림이 없습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        subs = await self.get_all_subscriptions("stream.online")
        sub_status_map = {
            sub["condition"]["broadcaster_user_id"]: sub["status"]
            for sub in subs
        }

        status_labels = {
            "enabled": "🟢 활성",
            "webhook_callback_verification_pending": "🟡 검증 대기중",
            "webhook_callback_verification_failed": "🔴 검증 실패",
            "notification_failures_exceeded": "🔴 전송 실패 초과",
        }

        lines = []
        for idx, row in enumerate(rows, start=1):
            b_id = row["broadcaster_id"]
            raw_status = sub_status_map.get(b_id, "unknown")
            status = status_labels.get(raw_status, f"⚪ {raw_status}")
            lines.append(f"{idx}. **{row['broadcaster_name']}** (`{row['broadcaster_login']}`) — {status}")

        embed = discord.Embed(
            title=f"📺 {interaction.guild.name} 트위치 알림 목록 (총 {len(rows)}명)",
            description="\n".join(lines),
            color=0x808080,
        )
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @twitch_group.command(name="remove", description="등록된 트위치 스트리머의 방송 알림을 해제합니다.")
    @app_commands.describe(streamer_id="해제할 트위치 스트리머 영문 아이디 (예: shroud)")
    async def unsubscribe_streamer(self, interaction: discord.Interaction, streamer_id: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        cleaned = streamer_id.strip().lower()
        gid = str(interaction.guild.id)

        row = self.conn.execute(
            "SELECT * FROM twitch_subscriptions WHERE guild_id = ? AND broadcaster_login = ?",
            (gid, cleaned),
        ).fetchone()

        if not row:
            embed = self._build_notice_embed(f"⚠️ `{streamer_id}` 님은 이 서버의 알림 목록에 등록되어 있지 않습니다.")
            return await interaction.followup.send(embed=embed, ephemeral=True)

        broadcaster_id = row["broadcaster_id"]
        display_name = row["broadcaster_name"]

        with self.conn:
            self.conn.execute(
                "DELETE FROM twitch_subscriptions WHERE guild_id = ? AND broadcaster_id = ?",
                (gid, broadcaster_id),
            )

        # 다른 서버에서도 이 스트리머를 구독 중인지 확인 후, 아무도 안 쓰면 EventSub 구독 삭제
        remaining = self.conn.execute(
            "SELECT 1 FROM twitch_subscriptions WHERE broadcaster_id = ?",
            (broadcaster_id,),
        ).fetchone()

        if not remaining:
            subs = await self.get_all_subscriptions("stream.online")
            target_sub_id = next(
                (s["id"] for s in subs if s["condition"].get("broadcaster_user_id") == broadcaster_id),
                None,
            )
            if target_sub_id:
                url = f"{self.base_url}/helix/eventsub/subscriptions?id={target_sub_id}"
                async with self.session.delete(url, headers=self._get_headers()):
                    pass

        embed = self._build_notice_embed(f"🗑️ **{display_name}** (`{cleaned}`) 님의 방송 알림 구독을 해제했습니다.")
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Twitch(bot))