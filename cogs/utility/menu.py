import json
import os
from pathlib import Path
import random
import sqlite3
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
        base_path = Path(__file__).resolve().parents[2]
        data_dir = base_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = data_dir / "menu.db"
        self.menu_file = data_dir / "menu_data.json"

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self._migrate_json_if_needed()

    def cog_unload(self):
        if self.conn:
            self.conn.close()

    def _init_db(self):
        col_defs = ",\n                    ".join(
            f"{col} INTEGER NOT NULL DEFAULT 0" for col in CATEGORIES
        )
        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute(f"""
                CREATE TABLE IF NOT EXISTS menu_items (
                    menu_name TEXT PRIMARY KEY,
                    {col_defs}
                )
            """)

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
        target_list, display_category = self.get_menus_by_category(category)

        if not target_list:
            return await interaction.response.send_message("❌ 추천할 메뉴 데이터가 없습니다.", ephemeral=True)

        food = random.choice(target_list)
        embed = discord.Embed(
            title="🍴 메뉴 추천 시스템",
            description=f"{interaction.user.mention}님, **{display_category}** 카테고리에서 골라봤어요!",
            color=0x808080,
        )
        embed.add_field(name="오늘의 추천", value=f"✨ **{food}**", inline=False)
        embed.set_footer(text="팁: 메뉴 카테고리를 정하면, 더 정확한 결과를 얻을수 있어요")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Menu(bot))