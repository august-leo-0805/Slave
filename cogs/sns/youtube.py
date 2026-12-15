import os
import re
from urllib.parse import unquote
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()


class YouTube(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("YOUTUBE_API_KEY")
        self.webhook_secret = os.getenv("YOUTUBE_WEBHOOK_SECRET", "")

        dashcloud_url = os.getenv("DASHCLOUD_BASE_URL", "https://2358006-fastapi-api.dashcloud.app").rstrip("/")
        self.callback_url = f"{dashcloud_url}/youtube/callback"
        self.hub_url = "https://pubsubhubbub.appspot.com/subscribe"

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
                CREATE TABLE IF NOT EXISTS youtube_subscriptions (
                    guild_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    channel_title TEXT NOT NULL,
                    notify_upcoming INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (guild_id, channel_id)
                )
            """)
            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_youtube_subs_channel
                ON youtube_subscriptions (channel_id)
            """)

    async def cog_load(self):
        self.session = aiohttp.ClientSession()
        self.renew_subscriptions.start()

    async def cog_unload(self):
        self.renew_subscriptions.cancel()
        if self.session and not self.session.closed:
            await self.session.close()

    def _build_notice_embed(self, description: str, color: int = 0x808080) -> discord.Embed:
        return discord.Embed(description=description, color=color)

    # =========================================================================
    # PubSubHubbub 웹훅 구독 및 72시간 주기 자동 갱신
    # =========================================================================

    async def _request_pubsub(self, channel_id: str, mode: str = "subscribe") -> tuple[bool, str]:
        if not self.session or self.session.closed:
            return False, "HTTP 세션이 초기화되지 않았습니다."

        topic_url = f"https://www.youtube.com/xml/feeds/videos.xml?channel_id={channel_id}"
        data = {
            "hub.callback": self.callback_url,
            "hub.topic": topic_url,
            "hub.verify": "async",
            "hub.mode": mode,
        }
        if self.webhook_secret:
            data["hub.secret"] = self.webhook_secret

        try:
            async with self.session.post(self.hub_url, data=data, timeout=10) as resp:
                if resp.status in (202, 204):
                    return True, "성공"
                text = await resp.text()
                return False, f"HTTP {resp.status}: {text[:100]}"
        except Exception as e:
            return False, str(e)

    @tasks.loop(hours=72)
    async def renew_subscriptions(self):
        """구독 만료 전 3일마다 DB에 등록된 모든 유튜브 채널의 웹훅 구독을 갱신합니다."""
        if not self.conn:
            return
        rows = self.conn.execute("SELECT DISTINCT channel_id FROM youtube_subscriptions").fetchall()
        for row in rows:
            ch_id = row["channel_id"]
            ok, msg = await self._request_pubsub(ch_id, mode="subscribe")
            if not ok:
                print(f"[YouTube] 채널({ch_id}) 구독 갱신 실패: {msg}")

    @renew_subscriptions.before_loop
    async def before_renew_subscriptions(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # YouTube Data API v3 조회 헬퍼
    # =========================================================================

    async def resolve_youtube_channel(self, query: str) -> dict | None:
        """채널 ID(UC...), @핸들, 또는 유튜브 채널 URL로부터 채널 ID와 이름을 조회합니다."""
        if not self.api_key or not self.session:
            return None

        cleaned = unquote(query.strip()).rstrip("/")
        channel_id = None
        handle = None

        if "youtube.com/channel/" in cleaned:
            channel_id = cleaned.split("youtube.com/channel/")[-1].split("/")[0].split("?")[0]
        elif "youtube.com/@" in cleaned:
            handle = "@" + cleaned.split("youtube.com/@")[-1].split("/")[0].split("?")[0]
        elif cleaned.startswith("@"):
            handle = cleaned
        elif re.fullmatch(r"UC[\w-]{22}", cleaned):
            channel_id = cleaned
        else:
            handle = f"@{cleaned}"

        url = "https://www.googleapis.com/youtube/v3/channels"
        params = {"part": "snippet", "key": self.api_key}
        if channel_id:
            params["id"] = channel_id
        else:
            params["forHandle"] = handle

        async with self.session.get(url, params=params) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            items = data.get("items", [])
            if not items:
                return None

            item = items[0]
            snippet = item.get("snippet", {})
            thumbs = snippet.get("thumbnails", {})
            avatar = (thumbs.get("high") or thumbs.get("default") or {}).get("url")
            return {
                "id": item["id"],
                "title": snippet.get("title", cleaned),
                "avatar": avatar,
            }

    async def get_video_details(self, video_id: str) -> dict | None:
        """YouTube Data API v3로 영상/라이브 상세 정보를 조회합니다."""
        if not self.api_key or not self.session:
            return None

        url = "https://www.googleapis.com/youtube/v3/videos"
        params = {
            "part": "snippet,liveStreamingDetails",
            "id": video_id,
            "key": self.api_key,
        }
        async with self.session.get(url, params=params) as resp:
            if resp.status == 200:
                data = await resp.json()
                items = data.get("items", [])
                return items[0] if items else None
        return None

    # =========================================================================
    # 이벤트 수신 및 디스코드 알림 발송 (RelayPoller에서 호출)
    # =========================================================================

    async def process_youtube_event(self, event: dict):
        video_id = event.get("video_id")
        if not video_id or not self.conn:
            return

        # CacheManager를 이용해 재시작 후에도 중복 알림 방지 (24시간 유지)
        cache_key = f"yt_notified - {video_id}"
        if self.cache and self.cache.get(cache_key, ttl=86400):
            return

        video_info = await self.get_video_details(video_id)
        if not video_info:
            return

        snippet = video_info.get("snippet", {})
        yt_channel_id = snippet.get("channelId")
        broadcast_type = snippet.get("liveBroadcastContent", "none")  # 'live', 'upcoming', 'none'

        if not yt_channel_id:
            return

        rows = self.conn.execute(
            "SELECT guild_id, notify_upcoming FROM youtube_subscriptions WHERE channel_id = ?",
            (yt_channel_id,),
        ).fetchall()
        if not rows:
            return

        if self.cache:
            self.cache.set(cache_key, {"notified": True})

        await self._dispatch_discord_alert(video_info, broadcast_type, rows)

    async def _dispatch_discord_alert(self, video_info: dict, broadcast_type: str, rows: list):
        settings_cog = self.bot.get_cog("Settings")
        if not settings_cog:
            return

        video_id = video_info["id"]
        snippet = video_info["snippet"]
        title = snippet.get("title", "제목 없음")
        channel_title = snippet.get("channelTitle", "YouTube")
        thumbs = snippet.get("thumbnails", {})
        thumbnail_url = (thumbs.get("maxres") or thumbs.get("high") or thumbs.get("default") or {}).get("url")
        video_url = f"https://www.youtube.com/watch?v={video_id}"

        if broadcast_type == "live":
            header_text = f"🔴 **{channel_title}** 님이 생방송을 시작했습니다! {video_url}"
            badge = "🔴 실시간 스트리밍"
        elif broadcast_type == "upcoming":
            header_text = f"⏰ **{channel_title}** 님의 방송 대기방이 열렸습니다! {video_url}"
            badge = "⏰ 방송 예정 (대기방)"
        else:
            header_text = f"🎬 **{channel_title}** 님이 새 영상을 업로드했습니다! {video_url}"
            badge = "🎬 새 동영상 업로드"

        embed = discord.Embed(
            title=title,
            url=video_url,
            color=0x808080,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(name=channel_title, url=f"https://www.youtube.com/channel/{snippet.get('channelId')}")
        embed.add_field(name="구분", value=badge, inline=True)
        if thumbnail_url:
            embed.set_image(url=thumbnail_url)

        for row in rows:
            if broadcast_type == "upcoming" and not row["notify_upcoming"]:
                continue

            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                continue

            server_data = settings_cog.get_server_data(guild)
            alert_channel_id = server_data.get("youtube_alert_channel_id")
            if not alert_channel_id:
                continue

            channel = guild.get_channel(alert_channel_id)
            if channel and channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(content=header_text, embed=embed)
                except discord.HTTPException:
                    pass

    # =========================================================================
    # 슬래시 명령어 영역 (/youtube)
    # =========================================================================

    youtube_group = app_commands.Group(
        name="youtube",
        description="서버별 유튜브 방송 및 새 영상 업로드 알림을 관리합니다.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @youtube_group.command(name="add", description="알림을 받을 유튜브 채널을 등록합니다.")
    @app_commands.describe(
        channel="유튜브 채널 핸들(@아이디), 채널 URL, 또는 채널 ID(UC...)",
        notify_upcoming="방송 대기방(예약) 생성 시에도 알림을 보낼지 여부 (기본: False)",
    )
    async def add_channel(self, interaction: discord.Interaction, channel: str, notify_upcoming: bool = False):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        if not self.api_key:
            return await interaction.followup.send(
                embed=self._build_notice_embed("❌ `YOUTUBE_API_KEY`가 설정되지 않았습니다."),
                ephemeral=True,
            )

        settings_cog = self.bot.get_cog("Settings")
        server_data = settings_cog.get_server_data(interaction.guild) if settings_cog else {}
        if not server_data.get("youtube_alert_channel_id"):
            return await interaction.followup.send(
                embed=self._build_notice_embed("⚠️ 먼저 `/set youtube` 명령어로 알림을 받을 채널을 설정해 주세요."),
                ephemeral=True,
            )

        ch_info = await self.resolve_youtube_channel(channel)
        if not ch_info:
            return await interaction.followup.send(
                embed=self._build_notice_embed(f"❌ `{channel}` 유튜브 채널을 찾을 수 없습니다."),
                ephemeral=True,
            )

        yt_id = ch_info["id"]
        yt_title = ch_info["title"]
        gid = str(interaction.guild.id)

        exists = self.conn.execute(
            "SELECT 1 FROM youtube_subscriptions WHERE guild_id = ? AND channel_id = ?",
            (gid, yt_id),
        ).fetchone()
        if exists:
            return await interaction.followup.send(
                embed=self._build_notice_embed(f"⚠️ **{yt_title}** (`{yt_id}`) 채널은 이미 등록되어 있습니다."),
                ephemeral=True,
            )

        ok, msg = await self._request_pubsub(yt_id, mode="subscribe")
        if not ok:
            return await interaction.followup.send(
                embed=self._build_notice_embed(f"❌ 유튜브 웹훅 구독 요청 실패: `{msg}`"),
                ephemeral=True,
            )

        now = discord.utils.utcnow().timestamp()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO youtube_subscriptions (guild_id, channel_id, channel_title, notify_upcoming, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (gid, yt_id, yt_title, 1 if notify_upcoming else 0, now),
            )

        upcoming_text = "포함" if notify_upcoming else "제외 (실제 생방송/영상만)"
        embed = self._build_notice_embed(
            f"✅ **{yt_title}** (`{yt_id}`) 유튜브 알림이 등록되었습니다!\n"
            f"└ 방송 대기방 알림: **{upcoming_text}**"
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @youtube_group.command(name="list", description="이 서버에 등록된 유튜브 알림 채널 목록을 조회합니다.")
    async def list_channels(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        rows = self.conn.execute(
            "SELECT * FROM youtube_subscriptions WHERE guild_id = ? ORDER BY created_at ASC",
            (str(interaction.guild.id),),
        ).fetchall()

        if not rows:
            return await interaction.response.send_message(
                embed=self._build_notice_embed("📭 현재 이 서버에 등록된 유튜브 알림 채널이 없습니다."),
                ephemeral=True,
            )

        lines = []
        for idx, row in enumerate(rows, start=1):
            up_tag = " · 대기방 알림 ON" if row["notify_upcoming"] else ""
            lines.append(
                f"{idx}. [**{row['channel_title']}**](https://www.youtube.com/channel/{row['channel_id']}) (`{row['channel_id']}`){up_tag}"
            )

        embed = discord.Embed(
            title=f"📺 {interaction.guild.name} 유튜브 알림 목록 (총 {len(rows)}개)",
            description="\n".join(lines),
            color=0x808080,
        )
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @youtube_group.command(name="remove", description="등록된 유튜브 채널 알림을 해제합니다.")
    @app_commands.describe(channel="해제할 유튜브 채널 핸들(@아이디), URL, 또는 채널 ID(UC...)")
    async def remove_channel(self, interaction: discord.Interaction, channel: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        gid = str(interaction.guild.id)
        cleaned = channel.strip()

        # DB에서 채널 ID 또는 채널명으로 우선 검색
        row = self.conn.execute(
            "SELECT * FROM youtube_subscriptions WHERE guild_id = ? AND (channel_id = ? OR LOWER(channel_title) = ?)",
            (gid, cleaned, cleaned.lower()),
        ).fetchone()

        if not row:
            ch_info = await self.resolve_youtube_channel(cleaned)
            if ch_info:
                row = self.conn.execute(
                    "SELECT * FROM youtube_subscriptions WHERE guild_id = ? AND channel_id = ?",
                    (gid, ch_info["id"]),
                ).fetchone()

        if not row:
            return await interaction.followup.send(
                embed=self._build_notice_embed(f"⚠️ `{channel}` 채널은 이 서버의 알림 목록에 등록되어 있지 않습니다."),
                ephemeral=True,
            )

        yt_id = row["channel_id"]
        yt_title = row["channel_title"]

        with self.conn:
            self.conn.execute(
                "DELETE FROM youtube_subscriptions WHERE guild_id = ? AND channel_id = ?",
                (gid, yt_id),
            )

        remaining = self.conn.execute(
            "SELECT 1 FROM youtube_subscriptions WHERE channel_id = ?",
            (yt_id,),
        ).fetchone()
        if not remaining:
            await self._request_pubsub(yt_id, mode="unsubscribe")

        embed = self._build_notice_embed(f"🗑️ **{yt_title}** (`{yt_id}`) 유튜브 알림을 해제했습니다.")
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(YouTube(bot))