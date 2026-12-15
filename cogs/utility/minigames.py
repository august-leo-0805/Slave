import random
import discord
from discord import app_commands
from discord.ext import commands


NUMBER_EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def build_progress_bar(ratio: float, length: int = 10) -> str:
    filled = round(ratio * length)
    return "█" * filled + "░" * (length - filled)


class PollView(discord.ui.View):
    def __init__(
        self,
        author_id: int,
        question: str,
        options: list[str],
        multi_vote: bool = False,
        anonymous: bool = False,
    ):
        super().__init__(timeout=86400)
        self.author_id = author_id
        self.question = question
        self.options = options
        self.multi_vote = multi_vote
        self.anonymous = anonymous
        self.closed = False
        self.votes: dict[int, set[int]] = {i: set() for i in range(len(options))}

        for idx, opt in enumerate(options):
            short_label = opt if len(opt) <= 40 else opt[:37] + "..."
            btn = discord.ui.Button(
                label=short_label,
                emoji=NUMBER_EMOJIS[idx],
                style=discord.ButtonStyle.secondary,
                row=idx // 5,
            )
            btn.callback = self._make_vote_callback(idx)
            self.add_item(btn)

        close_btn = discord.ui.Button(
            label="투표 종료",
            emoji="🔒",
            style=discord.ButtonStyle.danger,
            row=(len(options) - 1) // 5 + 1,
        )
        close_btn.callback = self.on_close
        self.add_item(close_btn)

    def _make_vote_callback(self, option_idx: int):
        async def callback(interaction: discord.Interaction):
            if self.closed:
                return await interaction.response.send_message("❌ 이미 종료된 투표입니다.", ephemeral=True)

            uid = interaction.user.id
            already_voted_this = uid in self.votes[option_idx]

            if self.multi_vote:
                if already_voted_this:
                    self.votes[option_idx].remove(uid)
                    msg = f"➖ **{self.options[option_idx]}** 투표를 취소했습니다."
                else:
                    self.votes[option_idx].add(uid)
                    msg = f"➕ **{self.options[option_idx]}**에 투표했습니다."
            else:
                # 단일 선택 모드: 기존 투표 제거 후 선택/토글
                for idx in self.votes:
                    self.votes[idx].discard(uid)

                if already_voted_this:
                    msg = f"➖ **{self.options[option_idx]}** 투표를 취소했습니다."
                else:
                    self.votes[option_idx].add(uid)
                    msg = f"✅ **{self.options[option_idx]}**에 투표했습니다."

            await interaction.response.edit_message(embed=self.build_embed(), view=self)
            await interaction.followup.send(msg, ephemeral=True)

        return callback

    async def on_close(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 투표 생성자 또는 관리자만 투표를 종료할 수 있습니다.", ephemeral=True)

        self.closed = True
        for child in self.children:
            child.disabled = True

        await interaction.response.edit_message(embed=self.build_embed(), view=self)
        self.stop()

    def build_embed(self) -> discord.Embed:
        all_voters = set()
        for voters in self.votes.values():
            all_voters.update(voters)

        total_votes = sum(len(v) for v in self.votes.values())
        max_votes = max((len(v) for v in self.votes.values()), default=0)

        status_text = "🔒 종료된 투표" if self.closed else "🟢 투표 진행 중"
        mode_tags = [
            "중복 투표 가능" if self.multi_vote else "1인 1표",
            "익명" if self.anonymous else "공개",
        ]

        embed = discord.Embed(
            title=f"📊 {self.question}",
            description=f"**{status_text}** · {' | '.join(mode_tags)}",
            color=0x808080,
            timestamp=discord.utils.utcnow(),
        )

        for idx, opt in enumerate(self.options):
            voters = self.votes[idx]
            count = len(voters)
            ratio = (count / total_votes) if total_votes > 0 else 0.0
            pct = round(ratio * 100, 1)
            bar = build_progress_bar(ratio)

            crown = " 👑" if (self.closed and count > 0 and count == max_votes) else ""
            value_lines = [f"`{bar}` **{count}표** ({pct}%){crown}"]

            if not self.anonymous and voters:
                mentions = ", ".join(f"<@{uid}>" for uid in list(voters)[:15])
                if len(voters) > 15:
                    mentions += f" 외 {len(voters) - 15}명"
                value_lines.append(f"└ {mentions}")

            embed.add_field(
                name=f"{NUMBER_EMOJIS[idx]} {opt}",
                value="\n".join(value_lines),
                inline=False,
            )

        embed.set_footer(text=f"총 참여 인원: {len(all_voters)}명 (총 {total_votes}표) · 같은 버튼을 다시 누르면 취소됩니다.")
        return embed


class LadderRerollView(discord.ui.View):
    def __init__(
        self,
        author_id: int,
        participants: list[str],
        mode: str,
        count: int,
        items: list[str],
        title: str,
        source_label: str,
    ):
        super().__init__(timeout=3600)
        self.author_id = author_id
        self.participants = participants
        self.mode = mode
        self.count = count
        self.items = items
        self.title = title
        self.source_label = source_label

        reroll_btn = discord.ui.Button(
            label="다시 돌리기",
            emoji="🔄",
            style=discord.ButtonStyle.primary,
        )
        reroll_btn.callback = self.on_reroll
        self.add_item(reroll_btn)

    async def on_reroll(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 사다리를 실행한 사람만 다시 돌릴 수 있습니다.", ephemeral=True)

        embed = build_ladder_embed(
            participants=self.participants,
            mode=self.mode,
            count=self.count,
            items=self.items,
            title=self.title,
            source_label=self.source_label,
            requester=interaction.user,
        )
        await interaction.response.edit_message(embed=embed, view=self)


def build_ladder_embed(
    participants: list[str],
    mode: str,
    count: int,
    items: list[str],
    title: str,
    source_label: str,
    requester: discord.abc.User,
) -> discord.Embed:
    shuffled = participants[:]
    random.shuffle(shuffled)

    embed = discord.Embed(
        title=f"🪜 {title}",
        description=f"대상 ({len(participants)}명): {source_label}",
        color=0x808080,
        timestamp=discord.utils.utcnow(),
    )

    if mode == "team":
        mid = (len(shuffled) + 1) // 2
        team_a = shuffled[:mid]
        team_b = shuffled[mid:]

        embed.add_field(
            name=f"🔵 1팀 ({len(team_a)}명)",
            value="\n".join(f"• {p}" for p in team_a) or "없음",
            inline=True,
        )
        embed.add_field(
            name=f"🔴 2팀 ({len(team_b)}명)",
            value="\n".join(f"• {p}" for p in team_b) or "없음",
            inline=True,
        )

    elif mode == "match":
        shuffled_items = items[:]
        random.shuffle(shuffled_items)
        lines = []
        for idx, person in enumerate(participants):
            result_item = shuffled_items[idx] if idx < len(shuffled_items) else "통과 (꽝)"
            lines.append(f"`{idx + 1:02d}.` {person} ➔ **{result_item}**")

        embed.add_field(
            name="🎯 사다리 매칭 결과",
            value="\n".join(lines),
            inline=False,
        )

    else:  # "pick": 벌칙자 / 당첨자 뽑기
        pick_count = min(count, len(shuffled))
        winners = set(shuffled[:pick_count])

        lines = []
        for idx, person in enumerate(participants, 1):
            if person in winners:
                lines.append(f"`{idx:02d}.` {person} ➔ 🎉 **당첨!**")
            else:
                lines.append(f"`{idx:02d}.` {person} ➔ 통과")

        embed.add_field(
            name=f"🎉 추첨 결과 (당첨 {pick_count}명)",
            value="\n".join(lines),
            inline=False,
        )

    embed.set_footer(text=f"Requested by {requester.name} · 🔄 버튼으로 재추첨 가능", icon_url=requester.display_avatar.url)
    return embed


class MiniGame(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="poll", description="서버원들이 버튼으로 직접 참여하는 실시간 투표를 생성합니다.")
    @app_commands.describe(
        question="투표 주제 (예: 오늘 밤 무슨 게임 할까요?)",
        options="선택지 목록 (쉼표 ','로 구분, 최대 10개 / 예: 롤, 발로란트, 배그, 이터널 리턴)",
        multi_vote="복수 선택 허용 여부 (기본값: False / 1인 1표)",
        anonymous="익명 투표 여부 (기본값: False / 투표자 공개)",
    )
    async def create_poll(self, interaction: discord.Interaction, question: str, options: str, multi_vote: bool = False, anonymous: bool = False):
        parsed_options = [opt.strip() for opt in options.split(",") if opt.strip()]
        # 중복 선택지 제거 (순서 유지)
        unique_options = list(dict.fromkeys(parsed_options))

        if len(unique_options) < 2:
            return await interaction.response.send_message("❌ 선택지는 쉼표(`,`)로 구분해 **최소 2개 이상** 입력해 주세요.\n예시: `롤 내전, 발로란트, 배그`", ephemeral=True)

        if len(unique_options) > 10:
            return await interaction.response.send_message("❌ 선택지는 최대 **10개**까지만 등록할 수 있습니다.", ephemeral=True)

        view = PollView(
            author_id=interaction.user.id,
            question=question.strip(),
            options=unique_options,
            multi_vote=multi_vote,
            anonymous=anonymous,
        )
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @app_commands.command(name="ladder", description="음성 채널 인원 또는 직접 입력한 인원으로 사다리타기(벌칙자 뽑기/랜덤 팀 나누기)를 실행합니다.")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="벌칙자 / 당첨자 뽑기 (기본값)", value="pick"),
            app_commands.Choice(name="랜덤 팀 나누기 (1팀 vs 2팀)", value="team"),
            app_commands.Choice(name="1:1 결과 매칭 (당첨 항목 직접 입력)", value="match"),
        ]
    )
    @app_commands.describe(
        mode="사다리 진행 방식 선택",
        count="당첨자/벌칙자 인원 수 ('벌칙자 뽑기' 모드일 때 사용, 기본값: 1명)",
        participants="참가자 목록 (생략 시 현재 접속 중인 음성 채널 인원을 자동으로 불러옵니다)",
        items="'1:1 결과 매칭' 모드일 때 배정할 결과 항목 (쉼표로 구분 / 예: 치킨, 커피, 꽝, 면제)",
        title="사다리 제목 (선택사항)",
    )
    async def run_ladder(self, interaction: discord.Interaction, mode: str = "pick", count: app_commands.Range[int, 1, 20] = 1, participants: str | None = None, items: str | None = None, title: str | None = None):
        target_list: list[str] = []
        source_label = ""

        if participants:
            target_list = [p.strip() for p in participants.split(",") if p.strip()]
            source_label = "직접 입력 명단"
        else:
            if not interaction.guild or not isinstance(interaction.user, discord.Member):
                return await interaction.response.send_message("❌ 서버의 음성 채널에 입장하거나 `participants`에 참가자를 직접 입력해 주세요.", ephemeral=True)

            if not interaction.user.voice or not interaction.user.voice.channel:
                return await interaction.response.send_message("❌ 현재 음성 채널에 접속해 있지 않습니다.\n음성 채널에 들어간 상태에서 실행하거나 `participants`에 쉼표(`,`)로 이름을 입력해 주세요.", ephemeral=True)

            vc = interaction.user.voice.channel
            human_members = [m for m in vc.members if not m.bot]
            target_list = [m.mention for m in human_members]
            source_label = f"🔊 **{vc.name}** 채널 인원"

        if len(target_list) < 2:
            return await interaction.response.send_message("❌ 사다리타기를 진행하려면 **최소 2명 이상**의 참가자가 필요합니다.", ephemeral=True)

        parsed_items = [i.strip() for i in items.split(",") if i.strip()] if items else []
        if mode == "match" and not parsed_items:
            return await interaction.response.send_message("❌ `1:1 결과 매칭` 모드를 사용할 때는 `items`에 결과 항목을 쉼표(`,`)로 입력해 주세요.\n예시: `커피 쏘기, 면제, 꽝, 설거지`", ephemeral=True)

        default_titles = {
            "pick": "사다리타기 당첨자 추첨",
            "team": "사다리타기 랜덤 팀 분배",
            "match": "사다리타기 1:1 결과 매칭",
        }
        final_title = title.strip() if title else default_titles[mode]

        embed = build_ladder_embed(
            participants=target_list,
            mode=mode,
            count=count,
            items=parsed_items,
            title=final_title,
            source_label=source_label,
            requester=interaction.user,
        )
        view = LadderRerollView(
            author_id=interaction.user.id,
            participants=target_list,
            mode=mode,
            count=count,
            items=parsed_items,
            title=final_title,
            source_label=source_label,
        )
        await interaction.response.send_message(embed=embed, view=view)


async def setup(bot):
    await bot.add_cog(MiniGame(bot))