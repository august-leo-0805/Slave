import json
import os
from pathlib import Path
import random
import sqlite3
import time
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands


CATEGORIES: dict[str, str] = {
    "korean": "한식",
    "chinese": "중식",
    "japanese": "일식",
    "western": "양식",
    "dessert": "디저트",
    "bunsik": "분식",
    "etc": "기타",
    "breakfast": "아침",
    "lunch": "점심",
    "dinner": "저녁",
    "late_night": "야식",
}


class Menu(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

        self.spam_window_seconds = 60
        self.spam_threshold = 5
        self.spam_candidates = ["하이디라오", "판다익스프레스", "편의점"]

        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = data_dir / "menu.db"
        self.bot_db_path = data_dir / "bot.db"
        self.menu_file = data_dir / "menu_data.json"

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

        self.bot_conn = sqlite3.connect(self.bot_db_path, check_same_thread=False, timeout=10.0)
        self.bot_conn.row_factory = sqlite3.Row

        self._init_db()
        self._migrate_json_if_needed()

    def cog_unload(self):
        if self.conn:
            self.conn.close()
        if self.bot_conn:
            self.bot_conn.close()

    def _init_db(self):
        col_defs = ",\n                    ".join(f"{col} INTEGER NOT NULL DEFAULT 0" for col in CATEGORIES)
        with self.conn:
            self.conn.execute(f"""
                CREATE TABLE IF NOT EXISTS menu_items (
                    menu_name TEXT PRIMARY KEY,
                    {col_defs}
                )
            """)

        self.bot_conn.execute("PRAGMA journal_mode=WAL;")
        with self.bot_conn:
            self.bot_conn.execute("""
                CREATE TABLE IF NOT EXISTS menu_usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    used_at REAL NOT NULL
                )
            """)
            self.bot_conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_menu_usage_logs_user_time
                ON menu_usage_logs (user_id, used_at)
            """)

    def _record_and_check_spam(self, user_id: int, now: Optional[float] = None) -> tuple[bool, int]:
        """사용 시각을 기록하고, 최근 설정된 시간 내 사용 횟수가 임계값 이상인지 반환합니다.
        (현재 호출 포함 임계값 이상이면 True)
        """
        current_time = time.time() if now is None else now
        cutoff = current_time - self.spam_window_seconds

        with self.bot_conn:
            self.bot_conn.execute(
                "INSERT INTO menu_usage_logs (user_id, used_at) VALUES (?, ?)",
                (user_id, current_time),
            )
            self.bot_conn.execute(
                "DELETE FROM menu_usage_logs WHERE used_at < ?",
                (cutoff,),
            )
            row = self.bot_conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM menu_usage_logs
                WHERE user_id = ? AND used_at >= ?
                """,
                (user_id, cutoff),
            ).fetchone()

        count = int(row["cnt"]) if row else 0
        return count >= self.spam_threshold, count

    def _build_menu_embed(self, title: str, description: str, field_name: str, field_value: str, footer_text: str, color: int = 0x808080) -> discord.Embed:
        """메뉴 추천용 신형 임베드를 구성합니다."""
        embed = discord.Embed(title=title, description=description, color=color)
        embed.add_field(name=field_name, value=field_value, inline=False)
        embed.set_footer(text=footer_text)
        return embed

    def _set_menu_category(self, menu_name: str, column: str, enabled: bool = True):
        if column not in CATEGORIES:
            return
        val = 1 if enabled else 0
        with self.conn:
            self.conn.execute(
                f"""
                INSERT INTO menu_items (menu_name, {column})
                VALUES (?, ?)
                ON CONFLICT(menu_name) DO UPDATE SET
                    {column} = excluded.{column}
                """,
                (menu_name, val),
            )

    def _migrate_json_if_needed(self):
        """menu_data_2.json의 menu_list, time_data를 menu_items 테이블로 이관합니다."""
        if not self.menu_file.exists():
            return

        try:
            with open(self.menu_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ menu_data_2.json 로드 오류: {e}")
            return

        cmd_data = data.get("menu_command") if isinstance(data, dict) else None
        if not isinstance(cmd_data, dict):
            return

        ko_to_col = {label: col for col, label in CATEGORIES.items()}

        for section in ("menu_list", "time_data"):
            sec_data = cmd_data.get(section)
            if not isinstance(sec_data, dict):
                continue
            for ko_cat, items in sec_data.items():
                col = ko_to_col.get(ko_cat)
                if not col or not isinstance(items, list):
                    continue
                for menu_name in items:
                    if isinstance(menu_name, str) and menu_name.strip():
                        self._set_menu_category(menu_name.strip(), col, True)

        backup_path = self.menu_file.with_suffix(".json.bak")
        if not backup_path.exists():
            os.replace(self.menu_file, backup_path)

    def get_menus_by_category(self, category: Optional[str] = None) -> tuple[list[str], str]:
        if category:
            raw = category.strip()
            ko_to_col = {label: col for col, label in CATEGORIES.items()}
            col = ko_to_col.get(raw) or (raw.lower() if raw.lower() in CATEGORIES else None)
            if col:
                rows = self.conn.execute(
                    f"SELECT menu_name FROM menu_items WHERE {col} = 1"
                ).fetchall()
                return [row["menu_name"] for row in rows], CATEGORIES[col]

        rows = self.conn.execute("SELECT menu_name FROM menu_items").fetchall()
        return [row["menu_name"] for row in rows], "전체 메뉴"

    @app_commands.command(name="menu", description="머먹을지 Slave가 추천해줍니다.")
    @app_commands.describe(category="추천받고 싶은 카테고리 (선택사항)")
    async def recommend_menu(self, interaction: discord.Interaction, category: Optional[str] = None):
        is_spam, recent_count = self._record_and_check_spam(interaction.user.id)

        if is_spam:
            food = random.choice(self.spam_candidates)
            window_minutes = self.spam_window_seconds // 60
            window_label = f"{window_minutes}분" if self.spam_window_seconds % 60 == 0 else f"{self.spam_window_seconds}초"

            embed = self._build_menu_embed(
                title="🍴 메뉴 추천 시스템",
                description=f"{interaction.user.mention}님, 고민을 많이 하시네요.",
                field_name="오늘의 추천",
                field_value=f"✨ **{food}**",
                footer_text=f"{window_label} 동안 {recent_count}번 돌리셨어요.",
            )
            return await interaction.response.send_message(embed=embed)

        target_list, display_category = self.get_menus_by_category(category)

        if not target_list:
            return await interaction.response.send_message("❌ 추천할 메뉴 데이터가 없습니다.", ephemeral=True)

        food = random.choice(target_list)
        embed = self._build_menu_embed(
            title="🍴 메뉴 추천 시스템",
            description=f"{interaction.user.mention}님, **{display_category}** 카테고리에서 골라봤어요!",
            field_name="오늘의 추천",
            field_value=f"✨ **{food}**",
            footer_text="팁: 메뉴 카테고리를 정하면, 더 정확한 결과를 얻을수 있어요",
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Menu(bot))