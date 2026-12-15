import sqlite3
import discord
from discord import app_commands
from discord.ext import commands


class RoleToggleButton(discord.ui.Button):
    def __init__(self, panel_name: str, role_id: int, label: str, emoji: str | None = None):
        super().__init__(
            label=label[:80],
            emoji=emoji or None,
            style=discord.ButtonStyle.secondary,
            custom_id=f"auto_role_btn:{panel_name[:30]}:{role_id}",
        )
        self.panel_name = panel_name
        self.role_id = role_id

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        role_cog: RolePanel | None = interaction.client.get_cog("RolePanel")
        if not role_cog:
            return await interaction.response.send_message("❌ 역할 시스템이 로드되지 않았습니다.", ephemeral=True)

        role = interaction.guild.get_role(self.role_id)
        if not role:
            return await interaction.response.send_message("❌ 해당 역할이 서버에서 삭제되었습니다.", ephemeral=True)

        registered_ids = {
            int(r["role_id"])
            for r in role_cog._get_panel_roles(interaction.guild.id, self.panel_name)
        }
        if self.role_id not in registered_ids:
            return await interaction.response.send_message("❌ 이 패널에 등록되지 않은 역할입니다.", ephemeral=True)

        member = interaction.user
        try:
            if role in member.roles:
                await member.remove_roles(role, reason=f"자동 역할 패널({self.panel_name}) 해제")
                await interaction.response.send_message(f"➖ {role.mention} 역할이 **해제**되었습니다.", ephemeral=True)
            else:
                await member.add_roles(role, reason=f"자동 역할 패널({self.panel_name}) 지급")
                await interaction.response.send_message(f"➕ {role.mention} 역할이 **지급**되었습니다.", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ 봇의 역할 순위가 해당 역할보다 낮거나 '역할 관리' 권한이 없어 변경할 수 없습니다.",
                ephemeral=True,
            )


class RolePanelView(discord.ui.View):
    def __init__(self, role_cog: "RolePanel", guild: discord.Guild, panel_name: str):
        super().__init__(timeout=None)
        items = role_cog._get_panel_roles(guild.id, panel_name)

        for item in items[:25]:
            role_id = int(item["role_id"])
            role = guild.get_role(role_id)
            if not role:
                continue
            self.add_item(
                RoleToggleButton(
                    panel_name=panel_name,
                    role_id=role_id,
                    label=item["label"],
                    emoji=item["emoji"],
                )
            )


class RolePanel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db_cog = bot.get_cog("DatabaseManager")
        self.db_path = db_cog.db_path
        self.conn = db_cog.conn
        self._init_db()

    def _init_db(self):
        with self.conn:
            # 1. 다중 패널 메타데이터 테이블
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS role_panels (
                    guild_id TEXT NOT NULL,
                    panel_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, panel_name)
                )
            """)

            # 2. 기존 단일 패널용 auto_roles 테이블이 있다면 panel_name 컬럼 추가 마이그레이션
            existing_table = self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='auto_roles'"
            ).fetchone()

            if existing_table:
                cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(auto_roles)").fetchall()}
                if "panel_name" not in cols:
                    self.conn.execute("ALTER TABLE auto_roles RENAME TO auto_roles_old")
                    self.conn.execute("""
                        CREATE TABLE auto_roles (
                            guild_id TEXT NOT NULL,
                            panel_name TEXT NOT NULL,
                            role_id INTEGER NOT NULL,
                            label TEXT NOT NULL,
                            emoji TEXT,
                            description TEXT,
                            PRIMARY KEY (guild_id, panel_name, role_id)
                        )
                    """)
                    self.conn.execute("""
                        INSERT INTO auto_roles (guild_id, panel_name, role_id, label, emoji, description)
                        SELECT guild_id, '기본', role_id, label, emoji, description FROM auto_roles_old
                    """)
                    self.conn.execute("DROP TABLE auto_roles_old")
            else:
                self.conn.execute("""
                    CREATE TABLE auto_roles (
                        guild_id TEXT NOT NULL,
                        panel_name TEXT NOT NULL,
                        role_id INTEGER NOT NULL,
                        label TEXT NOT NULL,
                        emoji TEXT,
                        description TEXT,
                        PRIMARY KEY (guild_id, panel_name, role_id)
                    )
                """)

    @commands.Cog.listener()
    async def on_ready(self):
        rows = self.conn.execute("SELECT guild_id, panel_name, message_id FROM role_panels").fetchall()
        for row in rows:
            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                continue
            self.bot.add_view(
                RolePanelView(self, guild, row["panel_name"]),
                message_id=int(row["message_id"]),
            )

    def _get_guild_panels(self, guild_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM role_panels WHERE guild_id = ? ORDER BY rowid ASC",
            (str(guild_id),),
        ).fetchall()

    def _get_panel(self, guild_id: int, panel_name: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM role_panels WHERE guild_id = ? AND panel_name = ?",
            (str(guild_id), panel_name),
        ).fetchone()

    def _get_panel_roles(self, guild_id: int, panel_name: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM auto_roles WHERE guild_id = ? AND panel_name = ? ORDER BY rowid ASC",
            (str(guild_id), panel_name),
        ).fetchall()

    def _parse_hex_color(self, color_str: str | None) -> discord.Color:
        if not color_str:
            return discord.Color.default()
        cleaned = color_str.strip().lstrip("#")
        if len(cleaned) == 6:
            try:
                return discord.Color(int(cleaned, 16))
            except ValueError:
                pass
        return discord.Color.default()

    def _build_panel_embed(self, guild: discord.Guild, panel_row: sqlite3.Row) -> discord.Embed:
        panel_name = panel_row["panel_name"]
        items = self._get_panel_roles(guild.id, panel_name)
        lines = []
        for item in items:
            role = guild.get_role(int(item["role_id"]))
            if not role:
                continue
            prefix = f"{item['emoji']} " if item["emoji"] else "• "
            desc = f" — {item['description']}" if item["description"] else ""
            lines.append(f"{prefix}**{item['label']}** ({role.mention}){desc}")

        header_desc = panel_row["description"] or "아래 버튼을 눌러 원하는 역할을 받거나 해제할 수 있습니다."
        full_desc = f"{header_desc}\n\n" + ("\n".join(lines) if lines else "_아직 등록된 역할이 없습니다. `/role add`로 역할을 추가해 주세요._")

        embed = discord.Embed(
            title=panel_row["title"],
            description=full_desc,
            color=0x808080,
        )
        embed.set_footer(text=f"{guild.name} | 패널: {panel_name}")
        return embed

    async def _sync_panel_message(self, guild: discord.Guild, panel_name: str):
        """특정 패널의 역할 목록이나 설정이 바뀔 때 디스코드 메시지를 실시간 갱신합니다."""
        panel_row = self._get_panel(guild.id, panel_name)
        if not panel_row:
            return

        channel = guild.get_channel(int(panel_row["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return

        try:
            msg = await channel.fetch_message(int(panel_row["message_id"]))
            await msg.edit(
                embed=self._build_panel_embed(guild, panel_row),
                view=RolePanelView(self, guild, panel_name),
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    async def create_or_update_panel(self, guild: discord.Guild, panel_name: str, title: str, description: str | None, target_channel: discord.TextChannel) -> tuple[bool, str]:
        """Settings Cog에서도 호출할 수 있는 패널 생성/갱신 공용 메서드입니다."""
        cleaned_name = panel_name.strip()
        if not cleaned_name or len(cleaned_name) > 30:
            return False, "❌ 패널 식별 이름은 1자 이상 30자 이하로 입력해 주세요."

        old_panel = self._get_panel(guild.id, cleaned_name)
        if old_panel:
            old_ch = guild.get_channel(int(old_panel["channel_id"]))
            if isinstance(old_ch, discord.TextChannel):
                try:
                    old_msg = await old_ch.fetch_message(int(old_panel["message_id"]))
                    await old_msg.delete()
                except Exception:
                    pass

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO role_panels (guild_id, panel_name, title, description, channel_id, message_id)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(guild_id, panel_name) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    channel_id = excluded.channel_id
                """,
                (str(guild.id), cleaned_name, title.strip(), description.strip() if description else None, target_channel.id),
            )

        panel_row = self._get_panel(guild.id, cleaned_name)
        try:
            view = RolePanelView(self, guild, cleaned_name)
            sent_msg = await target_channel.send(embed=self._build_panel_embed(guild, panel_row), view=view)
        except discord.Forbidden:
            return False, "❌ 해당 채널에 메시지를 보낼 권한이 없습니다."

        with self.conn:
            self.conn.execute(
                "UPDATE role_panels SET message_id = ? WHERE guild_id = ? AND panel_name = ?",
                (sent_msg.id, str(guild.id), cleaned_name),
            )

        return True, (
            f"✅ **{cleaned_name}** 패널이 {target_channel.mention} 채널에 생성되었습니다.\n"
            f"이제 `/role add panel:{cleaned_name} role_name:...` 명령어로 이 패널에 버튼들을 추가하세요!"
        )

    async def delete_panel(self, guild: discord.Guild, panel_name: str, delete_roles: bool = False) -> tuple[bool, str]:
        """Settings Cog에서도 호출할 수 있는 단일 패널 삭제 공용 메서드입니다."""
        cleaned_name = panel_name.strip()
        panel_row = self._get_panel(guild.id, cleaned_name)
        if not panel_row:
            return False, f"❌ `{cleaned_name}` 이름의 패널을 찾을 수 없습니다."

        ch = guild.get_channel(int(panel_row["channel_id"]))
        if isinstance(ch, discord.TextChannel):
            try:
                msg = await ch.fetch_message(int(panel_row["message_id"]))
                await msg.delete()
            except Exception:
                pass

        if delete_roles:
            roles_rows = self._get_panel_roles(guild.id, cleaned_name)
            for r_row in roles_rows:
                role = guild.get_role(int(r_row["role_id"]))
                if role:
                    try:
                        await role.delete(reason=f"역할 패널({cleaned_name}) 일괄 삭제")
                    except discord.Forbidden:
                        pass

        with self.conn:
            self.conn.execute("DELETE FROM auto_roles WHERE guild_id = ? AND panel_name = ?", (str(guild.id), cleaned_name))
            self.conn.execute("DELETE FROM role_panels WHERE guild_id = ? AND panel_name = ?", (str(guild.id), cleaned_name))

        return True, f"🗑️ **{cleaned_name}** 패널이 삭제되었습니다."

    async def delete_all_panels(self, guild: discord.Guild):
        """서버 초기화 시 모든 패널 메시지와 DB 데이터를 삭제합니다."""
        panels = self._get_guild_panels(guild.id)
        for p in panels:
            ch = guild.get_channel(int(p["channel_id"]))
            if isinstance(ch, discord.TextChannel):
                try:
                    msg = await ch.fetch_message(int(p["message_id"]))
                    await msg.delete()
                except Exception:
                    pass

        with self.conn:
            self.conn.execute("DELETE FROM auto_roles WHERE guild_id = ?", (str(guild.id),))
            self.conn.execute("DELETE FROM role_panels WHERE guild_id = ?", (str(guild.id),))

    async def panel_name_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        """생성된 패널 이름을 자동완성으로 제안합니다."""
        if not interaction.guild:
            return []
        panels = self._get_guild_panels(interaction.guild.id)
        return [
            app_commands.Choice(name=f"{p['panel_name']} ({p['title']})"[:100], value=p["panel_name"])
            for p in panels
            if current.lower() in p["panel_name"].lower() or current.lower() in p["title"].lower()
        ][:25]

    role_group = app_commands.Group(
        name="role",
        description="서버별 다중 자동 역할 패널을 관리합니다.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @role_group.command(name="panel_create", description="새로운 역할 선택 패널을 생성합니다. (같은 이름 입력 시 위치/제목 갱신)")
    @app_commands.describe(
        name="패널 식별 이름 (예: 게임, 알림, 성별)",
        title="패널 임베드 제목 (예: 🎮 게임 역할 선택)",
        description="패널 상단 안내 문구 (선택사항)",
        channel="패널을 생성할 텍스트 채널 (생략 시 현재 채널)",
    )
    async def panel_create(self, interaction: discord.Interaction, name: str, title: str, description: str | None = None, channel: discord.TextChannel | None = None):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            return await interaction.response.send_message("❌ 텍스트 채널만 지정할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        _, msg = await self.create_or_update_panel(interaction.guild, name, title, description, target_channel)
        await interaction.followup.send(msg, ephemeral=True)

    @role_group.command(name="panel_delete", description="특정 역할 선택 패널 메시지와 데이터를 삭제합니다.")
    @app_commands.describe(
        name="삭제할 패널 이름",
        delete_roles="이 패널에 연결된 역할들도 서버에서 함께 삭제할지 여부 (기본: False)",
    )
    @app_commands.autocomplete(name=panel_name_autocomplete)
    async def panel_delete(self, interaction: discord.Interaction, name: str, delete_roles: bool = False):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        _, msg = await self.delete_panel(interaction.guild, name, delete_roles)
        await interaction.followup.send(msg, ephemeral=True)

    @role_group.command(name="add", description="지정한 패널에 역할 버튼을 추가합니다. (서버에 없는 이름이면 자동 생성)")
    @app_commands.describe(
        panel="역할 버튼을 추가할 패널 이름",
        role_name="부여할 역할 이름 (예: 발로란트) - 기존 역할이 없으면 새로 생성됩니다",
        label="버튼에 표시할 이름 (생략 시 역할 이름과 동일하게 설정)",
        emoji="버튼에 표시할 이모지 (선택사항)",
        description="임베드에 표시할 짧은 설명 (선택사항)",
        color="새 역할 생성 시 적용할 HEX 색상 코드 (예: #FF4655, 선택사항)",
    )
    @app_commands.autocomplete(panel=panel_name_autocomplete)
    async def role_add(self, interaction: discord.Interaction, panel: str, role_name: str, label: str | None = None, emoji: str | None = None, description: str | None = None, color: str | None = None):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        panel_name = panel.strip()
        if not self._get_panel(interaction.guild.id, panel_name):
            return await interaction.response.send_message(f"❌ `{panel_name}` 패널이 존재하지 않습니다. 먼저 `/role panel_create`로 패널을 만들어 주세요.", ephemeral=True)

        cleaned_role_name = role_name.strip()
        if not cleaned_role_name or len(cleaned_role_name) > 100:
            return await interaction.response.send_message("❌ 역할 이름은 1자 이상 100자 이하로 입력해 주세요.", ephemeral=True)

        if cleaned_role_name.lower() in ("@everyone", "everyone", "@here", "here"):
            return await interaction.response.send_message("❌ `@everyone`이나 `@here`는 역할로 등록할 수 없습니다.", ephemeral=True)

        target_role = discord.utils.find(
            lambda r: r.name.lower() == cleaned_role_name.lower(),
            interaction.guild.roles,
        )
        created_new = False

        if target_role is None:
            role_color = self._parse_hex_color(color)
            try:
                target_role = await interaction.guild.create_role(
                    name=cleaned_role_name,
                    color=role_color,
                    mentionable=True,
                    reason=f"자동 역할 패널({panel_name}) 설정 ({interaction.user})",
                )
                created_new = True
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "❌ 봇에게 **'역할 관리(Manage Roles)'** 권한이 없어 새 역할을 생성할 수 없습니다.", ephemeral=True)
            except discord.HTTPException as e:
                return await interaction.response.send_message(f"❌ 역할 생성 중 오류가 발생했습니다: {e}", ephemeral=True)
        else:
            if target_role.is_default() or target_role.managed:
                return await interaction.response.send_message("❌ `@everyone`이나 봇/연동 전용 역할은 등록할 수 없습니다.", ephemeral=True)

            if interaction.guild.me and target_role >= interaction.guild.me.top_role:
                return await interaction.response.send_message(f"❌ 봇의 최고 역할({interaction.guild.me.top_role.mention})보다 높거나 같은 기존 역할은 부여할 수 없습니다. 봇 역할을 위로 올려주세요.", ephemeral=True)

        existing = self._get_panel_roles(interaction.guild.id, panel_name)
        if len(existing) >= 25 and not any(int(r["role_id"]) == target_role.id for r in existing):
            return await interaction.response.send_message("❌ 패널당 최대 25개의 버튼까지만 등록할 수 있습니다.", ephemeral=True)

        display_label = (label or cleaned_role_name).strip()

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO auto_roles (guild_id, panel_name, role_id, label, emoji, description)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, panel_name, role_id) DO UPDATE SET
                    label = excluded.label,
                    emoji = excluded.emoji,
                    description = excluded.description
                """,
                (
                    str(interaction.guild.id),
                    panel_name,
                    target_role.id,
                    display_label,
                    emoji.strip() if emoji else None,
                    description.strip() if description else None,
                ),
            )

        await self._sync_panel_message(interaction.guild, panel_name)

        status_badge = "🆕 새 역할을 생성하여" if created_new else "🔗 기존 역할을 연결하여"
        await interaction.response.send_message(f"✅ {status_badge} **{panel_name}** 패널에 {target_role.mention} (**{display_label}**) 버튼을 추가했습니다.", ephemeral=True)

    @role_group.command(name="remove", description="특정 패널에서 역할 버튼을 제거합니다.")
    @app_commands.describe(
        panel="역할을 제거할 패널 이름",
        role="목록에서 제거할 역할",
        delete_server_role="서버에서도 해당 역할을 완전히 삭제할지 여부 (기본: False)",
    )
    @app_commands.autocomplete(panel=panel_name_autocomplete)
    async def role_remove(self, interaction: discord.Interaction, panel: str, role: discord.Role, delete_server_role: bool = False):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        panel_name = panel.strip()
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM auto_roles WHERE guild_id = ? AND panel_name = ? AND role_id = ?",
                (str(interaction.guild.id), panel_name, role.id),
            )

        if cur.rowcount == 0:
            return await interaction.response.send_message(f"❌ **{panel_name}** 패널에 {role.mention} 역할이 등록되어 있지 않습니다.", ephemeral=True)

        await self._sync_panel_message(interaction.guild, panel_name)

        extra_msg = ""
        if delete_server_role:
            try:
                role_name_backup = role.name
                await role.delete(reason=f"자동 역할 패널({panel_name}) 제거 및 삭제 ({interaction.user})")
                extra_msg = f"\n🗑️ 서버에서도 `@{role_name_backup}` 역할이 완전히 삭제되었습니다."
            except discord.Forbidden:
                extra_msg = "\n⚠️ 봇 권한 부족으로 서버 역할 자체는 삭제하지 못했습니다."

        await interaction.response.send_message(f"🗑️ **{panel_name}** 패널에서 역할 버튼이 제거되었습니다.{extra_msg}", ephemeral=True)

    @role_group.command(name="list", description="현재 서버에 생성된 모든 역할 패널 현황을 확인합니다.")
    async def panel_list(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 서버 내에서만 사용할 수 있습니다.", ephemeral=True)

        panels = self._get_guild_panels(interaction.guild.id)
        if not panels:
            return await interaction.response.send_message("ℹ️ 아직 생성된 역할 패널이 없습니다. `/role panel_create`로 생성해 주세요.", ephemeral=True)

        embed = discord.Embed(
            title=f"📋 {interaction.guild.name} 역할 패널 목록",
            color=0x808080,
        )
        for p in panels:
            roles = self._get_panel_roles(interaction.guild.id, p["panel_name"])
            role_mentions = [
                f"<@&{r['role_id']}>"
                for r in roles
                if interaction.guild.get_role(int(r["role_id"]))
            ]
            ch_text = f"<#{p['channel_id']}>"
            roles_text = ", ".join(role_mentions) if role_mentions else "등록된 역할 없음"
            embed.add_field(
                name=f"• {p['panel_name']} — {p['title']}",
                value=f"채널: {ch_text} | 역할 ({len(role_mentions)}개): {roles_text}",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(RolePanel(bot))