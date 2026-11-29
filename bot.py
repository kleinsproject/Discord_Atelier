"""Discord entry point derived from hypixol's PixolBot and Cog lifecycle."""
import asyncio
import logging
import math
import os
from datetime import date
from time import monotonic
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv
from openai import AsyncOpenAI

from cogs.chat import ChatCog
from atelier.core import Quota, ids, load_note, server_channels
from atelier.key_status import check_key
from atelier.sessions import Sessions, battery_cycle
from atelier.shared_files import SharedFiles
from atelier.version import record_running_version

HERE = Path(__file__).resolve().parent


class PixolBot(commands.Bot):
    def __init__(self, content, members=False):
        super().__init__(command_prefix=(), help_command=None,
                         intents=discord.Intents(guilds=True, guild_messages=True, dm_messages=True, message_content=content,
                                                members=members),
                         allowed_mentions=discord.AllowedMentions.none())
        self.ai = AsyncOpenAI(timeout=45, max_retries=0)
        legacy = os.getenv("DISCORD_GUILD_ID", "").strip()
        routes = os.getenv("DISCORD_SERVER_CHANNELS")
        if routes is None:
            routes = f"{legacy}={os.getenv('DISCORD_CHANNEL_IDS', '')}" if legacy else ""
        self.routes = server_channels(routes)
        self.dm_enabled = os.getenv("DISCORD_DM_ENABLED", "1") == "1"
        users = os.getenv("DISCORD_USER_IDS", "").strip()
        self.allowed_users = ids(users) if users else None
        self.alias = os.getenv("BOT_NAME", "").strip()
        self.ambient_limit = int(os.getenv("AMBIENT_DAILY_LIMIT", "80"))
        if not 0 <= self.ambient_limit <= 1000:
            raise ValueError("AMBIENT_DAILY_LIMIT は0〜1000")
        self.model = os.getenv("OPENAI_MODEL", "gpt-6-luna")
        daily = int(os.getenv("DAILY_CALL_LIMIT", "40"))
        if not 1 <= daily <= 1000:
            raise ValueError("DAILY_CALL_LIMIT は1〜1000")
        self.quota = Quota(daily=daily)
        self.note = HERE / "share.md"
        load_note(self.note)
        self.sessions = Sessions(HERE / "data" / "sessions.sqlite3")
        self.files_by_guild = {gid: SharedFiles(HERE, gid, allow_unbound=str(gid) == legacy) for gid in self.routes}
        self.budget = float(os.getenv("BATTERY_MONTHLY_USD", "99"))
        self.renewal = int(os.getenv("BATTERY_RENEWAL_DAY", "1"))
        if not math.isfinite(self.budget) or self.budget <= 0 or not 1 <= self.renewal <= 31:
            raise ValueError("バッテリーの月額と更新日を確認してください。")
        self.presence_lock = asyncio.Lock()
        self.last_battery = None
        self.last_update = -float("inf")

    async def setup_hook(self):
        await check_key(self)
        await self.add_cog(ChatCog(self))
        self.add_listener(self.on_sent_message, "on_message")

    async def on_sent_message(self, msg):
        if self.user and msg.author.id == self.user.id:
            await self.update_battery()

    def record_usage(self, usage):
        if self.model != "gpt-6-luna":
            return
        details = usage.input_tokens_details
        cached = getattr(details, "cached_tokens", 0) or 0
        writes = getattr(details, "cache_write_tokens", 0) or 0
        regular = max(0, usage.input_tokens - cached - writes)
        cost = (regular * .10 + cached * .01 + writes * .125 + usage.output_tokens * .50) / 1_000_000
        self.sessions.battery_spend(battery_cycle(date.today(), self.renewal), cost)

    async def update_battery(self):
        async with self.presence_lock:
            def label():
                if self.model != "gpt-6-luna":
                    return "⚡ —%"
                spent = self.sessions.battery_spend(battery_cycle(date.today(), self.renewal))
                return f"⚡ {max(0, 100 * (1 - spent / self.budget)):.1f}%"
            value = label()
            if value == self.last_battery:
                return
            await asyncio.sleep(max(0, self.last_update + 5 - monotonic()))
            value = label()
            await self.change_presence(activity=discord.CustomActivity(value))
            self.last_battery, self.last_update = value, monotonic()
            logging.info("Battery presence sent: %s", value)

    async def on_ready(self):
        logging.info("Discord ready; message_content=%s members=%s", self.intents.message_content, self.intents.members)
        self.last_battery = None
        await self.update_battery()

    async def close(self):
        await self.ai.close()
        await super().close()


async def run():
    token = os.environ["DISCORD_TOKEN"]
    async with discord.Client(intents=discord.Intents.none()) as probe:
        await probe.login(token)
        flags = probe.application.flags
        content = flags.gateway_message_content or flags.gateway_message_content_limited
        members = flags.gateway_guild_members or flags.gateway_guild_members_limited
    async with PixolBot(content, members) as bot:
        await bot.start(token)


def main():
    load_dotenv(HERE / ".env")
    data = HERE / "data"
    data.mkdir(exist_ok=True)
    # Windows releases the file lock on process exit, including a crash.
    with (data / "instance.lock").open("a+b") as guard:
        if os.name == "nt":
            import msvcrt
            guard.seek(0)
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return
            if os.fstat(guard.fileno()).st_size == 0:
                guard.write(b"1")
                guard.flush()
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                            handlers=[RotatingFileHandler(data / "bot.log", maxBytes=500000,
                                                          backupCount=2, encoding="utf-8")])
        logging.getLogger("httpx").setLevel(logging.WARNING)
        if os.name == "nt":
            from tray import start_tray
            record_running_version(data)
            start_tray()
        asyncio.run(run())


if __name__ == "__main__":
    main()


