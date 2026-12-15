import os
import aiohttp
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()


class RelayPoller(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        base_url = os.getenv("DASHCLOUD_BASE_URL").rstrip("/")
        self.events_poll_url = f"{base_url}/internal/events"
        self.internal_secret = os.getenv("INTERNAL_SECRET")
        self.session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        self.session = aiohttp.ClientSession()
        self.poll_events.start()

    async def cog_unload(self):
        self.poll_events.cancel()
        if self.session and not self.session.closed:
            await self.session.close()

    @tasks.loop(seconds=5.0)
    async def poll_events(self):
        if not self.session:
            return

        headers = {"X-Internal-Secret": self.internal_secret}
        try:
            async with self.session.get(self.events_poll_url, headers=headers, timeout=5) as resp:
                if resp.status == 403:
                    print("[RelayPoller] INTERNAL_SECRET이 일치하지 않습니다.")
                    return
                if resp.status != 200:
                    return
                data = await resp.json()
        except Exception as e:
            print(f"[RelayPoller] 릴레이 서버 연결 오류: {e}")
            return

        for item in data.get("events", []):
            platform = item.get("platform")
            event_payload = item.get("event", item)

            if platform == "youtube":
                yt_cog = self.bot.get_cog("YouTube")
                if yt_cog:
                    await yt_cog.process_youtube_event(event_payload)
            elif platform == "twitch" or "broadcaster_user_id" in event_payload:
                twitch_cog = self.bot.get_cog("Twitch")
                if twitch_cog:
                    await twitch_cog.dispatch_live_alert(event_payload)

    @poll_events.before_loop
    async def before_poll_events(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(RelayPoller(bot))