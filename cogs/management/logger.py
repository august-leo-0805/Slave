import os
import discord
from discord.ext import commands


class Logger(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def get_log_channel(self, guild: discord.Guild, type: str = "general"):
        settings = self.bot.get_cog("Settings")
        if not settings:
            return guild.system_channel

        data = settings.get_server_data(guild)
        if type == "punish":
            chn_id = data.get("punish_log_channel_id") or data.get("server_log_channel_id")
        elif type == "ticket":
            chn_id = data.get("ticket_log_channel_id") or data.get("server_log_channel_id")
        else:
            chn_id = data.get("server_log_channel_id")

        return self.bot.get_channel(chn_id) if chn_id else guild.system_channel

    def escape_code_blocks(self, content: str, limit: int = 1000) -> str:
        if not content:
            return "내용 없음"

        if len(content) > limit:
            content = content[:limit] + "..."

        return content.replace("```", "`\u200b`\u200b` ")

    def _format_attachments(self, attachments: list[discord.Attachment]) -> str:
        """첨부파일 목록을 텍스트 링크 형태로 변환합니다."""
        if not attachments:
            return ""
        lines = []
        for idx, att in enumerate(attachments, start=1):
            url = att.proxy_url or att.url
            lines.append(f"{idx}. [{att.filename}]({url})")
        return "\n".join(lines)

    async def _archive_attachments(self, guild_id: int, channel_id: int, message_id: int, author_id: int, action_type: str, attachments: list[discord.Attachment]) -> int:
        """CacheManager와 연동하여 수정/삭제된 첨부파일을 72시간 동안 로컬에 보존합니다."""
        cache = self.bot.get_cog("CacheManager")
        if not cache or not attachments:
            return 0

        saved_count = 0
        timestamp = int(discord.utils.utcnow().timestamp())

        for idx, att in enumerate(attachments, start=1):
            clean_filename = os.path.basename(att.filename)
            save_name = f"{timestamp}_{message_id}_{idx}_{clean_filename}"
            save_path = cache.temp_files_dir / save_name

            try:
                await att.save(save_path, use_cached=True)
                cache.register_log_file(
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                    author_id=author_id,
                    action_type=action_type,
                    filename=clean_filename,
                    filepath=save_path,
                    ttl_seconds=72 * 3600,
                )
                saved_count += 1
            except Exception:
                pass

        return saved_count

    def _build_log_embed(self, title: str | None = None, description: str | None = None, color: int = 0x808080, fields: list[dict] | None = None, author_name: str | None = None, author_icon: str | None = None, thumbnail_url: str | None = None, footer_text: str | None = None, footer_icon: str | None = None) -> discord.Embed:
        """로그용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())

        if author_name:
            embed.set_author(name=author_name, icon_url=author_icon)
        if thumbnail_url:
            embed.set_thumbnail(url=thumbnail_url)
        for field in fields or []:
            embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
        if footer_text:
            embed.set_footer(text=footer_text, icon_url=footer_icon)
        return embed

    async def send_log(self, guild: discord.Guild, embed: discord.Embed, type: str = "general", file: discord.File | None = None):
        if not guild:
            return
        log_channel = self.get_log_channel(guild, type)

        if log_channel and log_channel.permissions_for(guild.me).send_messages:
            if not embed.timestamp:
                embed.timestamp = discord.utils.utcnow()
            try:
                if file:
                    await log_channel.send(embed=embed, file=file)
                else:
                    await log_channel.send(embed=embed)
            except Exception:
                pass

    async def _find_audit_user(self, guild: discord.Guild, action: discord.AuditLogAction, target_id: int):
        try:
            async for entry in guild.audit_logs(action=action, limit=5):
                if getattr(entry.target, "id", None) == target_id and entry.user:
                    return entry.user
        except discord.Forbidden:
            pass
        return None

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        embed = self._build_log_embed(
            title="📥 멤버 입장",
            description=f"{member.mention} **{member}** 님이 입장했습니다.",
            color=0x808080,
            thumbnail_url=member.display_avatar.url,
            footer_text=f"ID: {member.id} | 총 멤버: {member.guild.member_count}명",
        )
        await self.send_log(member.guild, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        embed = self._build_log_embed(
            title="📤 멤버 퇴장",
            description=f"**{member}** 님이 서버를 떠났습니다.",
            color=0x808080,
            footer_text=f"ID: {member.id} | 남은 멤버: {member.guild.member_count}명",
        )
        await self.send_log(member.guild, embed)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """멤버의 서버 별명(닉네임) 변경 감지"""
        if before.nick == after.nick:
            return

        before_nick = before.nick if before.nick else f"{before.display_name} *(별명 없음)*"
        after_nick = after.nick if after.nick else f"{after.display_name} *(별명 초기화)*"

        fields = [
            {"name": "변경 전", "value": before_nick, "inline": True},
            {"name": "변경 후", "value": after_nick, "inline": True},
        ]

        updater = await self._find_audit_user(after.guild, discord.AuditLogAction.member_update, after.id)
        if updater and updater.id != after.id:
            fields.append({"name": "변경 처리자", "value": f"{updater.mention} ({updater})", "inline": False})

        embed = self._build_log_embed(
            title="🏷️ 닉네임 변경됨",
            description=f"{after.mention} 님의 서버 별명이 변경되었습니다.",
            color=0x808080,
            author_name=str(after),
            author_icon=after.display_avatar.url,
            fields=fields,
            footer_text=f"ID: {after.id}",
        )
        await self.send_log(after.guild, embed)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        if not payload.guild_id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return

        cached = payload.cached_message
        if cached and cached.author.bot:
            return

        raw_after_content = payload.data.get("content")
        raw_after_attachments = payload.data.get("attachments")

        if raw_after_content is None and raw_after_attachments is None:
            return

        content_changed = False
        attachments_changed = False

        if cached:
            if raw_after_content is not None and cached.content != raw_after_content:
                content_changed = True
            if raw_after_attachments is not None:
                before_att_ids = [a.id for a in cached.attachments]
                after_att_ids = [int(a["id"]) for a in raw_after_attachments]
                if before_att_ids != after_att_ids:
                    attachments_changed = True

            if not content_changed and not attachments_changed:
                return
        else:
            content_changed = raw_after_content is not None
            attachments_changed = raw_after_attachments is not None

        author_id = 0
        author_name = "알 수 없음"
        author_icon = None
        before_content = "캐시에 없음 (재시작 전 메시지)"
        after_content = raw_after_content if raw_after_content is not None else (cached.content if cached else "내용 없음")

        if cached:
            author = cached.author
            author_id = author.id
            author_name = str(author)
            author_icon = author.display_avatar.url
            before_content = self.escape_code_blocks(cached.content)
        else:
            try:
                channel = guild.get_channel(payload.channel_id) or await guild.fetch_channel(payload.channel_id)
                msg = await channel.fetch_message(payload.message_id)
                if msg.author.bot:
                    return
                author_id = msg.author.id
                author_name = str(msg.author)
                author_icon = msg.author.display_avatar.url
                if raw_after_content is None:
                    after_content = msg.content
            except Exception:
                pass

        fields = []
        footer_text = None

        if content_changed:
            fields.append({"name": "수정 전", "value": f"```{before_content}```", "inline": False})
            fields.append({"name": "수정 후", "value": f"```{self.escape_code_blocks(after_content)}```", "inline": False})

        if attachments_changed:
            if cached:
                before_att_text = self._format_attachments(cached.attachments) or "없음"
                after_ids = {int(a["id"]) for a in (raw_after_attachments or [])}
                removed_atts = [a for a in cached.attachments if a.id not in after_ids]
                removed_text = self._format_attachments(removed_atts)

                fields.append({"name": "수정 전 첨부파일", "value": before_att_text, "inline": False})
                if removed_text:
                    fields.append({"name": "삭제된 첨부파일", "value": removed_text, "inline": False})
                    saved = await self._archive_attachments(
                        guild_id=payload.guild_id,
                        channel_id=payload.channel_id,
                        message_id=payload.message_id,
                        author_id=author_id,
                        action_type="edit",
                        attachments=removed_atts,
                    )
                    if saved > 0:
                        footer_text = f"메시지 ID: {payload.message_id} | 임시 보관됨 ({saved}개, 72시간 유지)"
            else:
                after_att_names = "\n".join(
                    f"{i}. [{a.get('filename')}]({a.get('proxy_url') or a.get('url')})"
                    for i, a in enumerate(raw_after_attachments or [], start=1)
                ) or "없음"
                fields.append({"name": "수정 전 첨부파일", "value": "캐시에 없음", "inline": False})
                fields.append({"name": "수정 후 첨부파일", "value": after_att_names, "inline": False})

        if not fields:
            return

        # 썸네일 없이 깔끔하게 출력
        embed = self._build_log_embed(
            title="📝 메시지 수정됨",
            description=f"[메시지 바로가기](https://discord.com/channels/{payload.guild_id}/{payload.channel_id}/{payload.message_id})",
            color=0x808080,
            author_name=author_name,
            author_icon=author_icon,
            fields=fields,
            footer_text=footer_text,
        )
        await self.send_log(guild, embed)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        fields = []
        footer_text = None

        if message.attachments:
            att_text = self._format_attachments(message.attachments)
            fields.append({"name": f"첨부파일 ({len(message.attachments)}개)", "value": att_text, "inline": False})

            # 로컬에 72시간 동안 임시 보존
            saved = await self._archive_attachments(
                guild_id=message.guild.id,
                channel_id=message.channel.id,
                message_id=message.id,
                author_id=message.author.id,
                action_type="delete",
                attachments=message.attachments,
            )
            if saved > 0:
                footer_text = f"메시지 ID: {message.id} | 임시 보관됨 ({saved}개, 72시간 유지)"

        embed = self._build_log_embed(
            title="🗑️ 메시지 삭제됨",
            description=(
                f"**작성자:** {message.author.mention}\n"
                f"**채널:** {message.channel.mention}\n"
                f"**내용:** ```{self.escape_code_blocks(message.content)}```"
            ),
            color=0x808080,
            fields=fields,
            footer_text=footer_text,
        )
        await self.send_log(message.guild, embed)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if before.channel == after.channel:
            return

        user_info = f"{member.mention} **({member.id})**"

        if not before.channel and after.channel:
            desc = f"🔊 {user_info} 님이 **{after.channel.name}** 입장"
        elif before.channel and not after.channel:
            desc = f"🔇 {user_info} 님이 **{before.channel.name}** 퇴장"
        elif before.channel and after.channel:
            desc = f"🔄 {user_info}: **{before.channel.name}** ➡ **{after.channel.name}**"
        else:
            return

        embed = self._build_log_embed(description=desc, color=0x808080)
        await self.send_log(member.guild, embed)

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild: discord.Guild, before, after):
        """서버 이모지가 추가, 삭제, 또는 이름이 변경되었을 때 실행되는 리스너"""
        before_by_id = {e.id: e for e in before}
        after_by_id = {e.id: e for e in after}

        for emoji_id, emoji in after_by_id.items():
            if emoji_id not in before_by_id:
                fields = []
                user = await self._find_audit_user(guild, discord.AuditLogAction.emoji_create, emoji.id)
                if user:
                    fields.append({"name": "등록자", "value": f"{user.mention} ({user})", "inline": False})

                embed = self._build_log_embed(
                    title="✨ 이모지 추가됨",
                    description=f"새로운 서버 이모지가 등록되었습니다.\n\n**이름:** `:{emoji.name}:`\n**ID:** {emoji.id}",
                    color=0x808080,
                    thumbnail_url=emoji.url,
                    fields=fields,
                )
                await self.send_log(guild, embed)

        for emoji_id, emoji in before_by_id.items():
            if emoji_id not in after_by_id:
                fields = []
                user = await self._find_audit_user(guild, discord.AuditLogAction.emoji_delete, emoji.id)
                if user:
                    fields.append({"name": "삭제자", "value": f"{user.mention} ({user})", "inline": False})

                embed = self._build_log_embed(
                    title="🗑️ 이모지 삭제됨",
                    description=f"서버 이모지가 삭제되었습니다.\n\n**이름:** `:{emoji.name}:`\n**ID:** {emoji.id}",
                    color=0x808080,
                    thumbnail_url=emoji.url,
                    fields=fields,
                )
                await self.send_log(guild, embed)

        for emoji_id, b_emoji in before_by_id.items():
            a_emoji = after_by_id.get(emoji_id)
            if a_emoji and b_emoji.name != a_emoji.name:
                fields = [
                    {"name": "변경 전", "value": f"`:{b_emoji.name}:`", "inline": True},
                    {"name": "변경 후", "value": f"`:{a_emoji.name}:`", "inline": True},
                ]
                user = await self._find_audit_user(guild, discord.AuditLogAction.emoji_update, a_emoji.id)
                if user:
                    fields.append({"name": "변경자", "value": f"{user.mention} ({user})", "inline": False})

                embed = self._build_log_embed(
                    title="✏️ 이모지 이름 변경됨",
                    description="이모지 이름이 수정되었습니다.",
                    color=0x808080,
                    thumbnail_url=a_emoji.url,
                    fields=fields,
                )
                await self.send_log(guild, embed)


async def setup(bot):
    await bot.add_cog(Logger(bot))