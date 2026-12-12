"""Discord entry point derived from hypixol's PixolBot and Cog lifecycle."""
import asyncio
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv
from openai import AsyncOpenAI

from cogs.chat import ChatCog
from atelier.core import Quota, ids, load_note
from atelier.servers import load_servers
from atelier.providers import ChatClient, memory_settings, settings
from atelier.key_status import check_key
from atelier.sessions import Sessions
from atelier.shared_files import SharedFiles
from atelier.version import record_running_version

HERE = Path(__file__).resolve().parent


class PixolBot(commands.Bot):
    def __init__(self, content, members=False):
        super().__init__(command_prefix=(), help_command=None,
                         intents=discord.Intents(guilds=True, guild_messages=True, dm_messages=True, message_content=content,
                                                members=members),
                         allowed_mentions=discord.AllowedMentions.none())
        self.provider, self.model, key, base = settings(os.environ)
        self.ai = (AsyncOpenAI(api_key=key, timeout=45, max_retries=0) if self.provider == "openai"
                   else ChatClient(base, key, self.provider))
        legacy = os.getenv("DISCORD_GUILD_ID", "").strip()
        self.servers = load_servers(os.environ)
        self.routes = {gid: server.write for gid, server in self.servers.items()}
        self.dm_enabled = os.getenv("DISCORD_DM_ENABLED", "1") == "1"
        users = os.getenv("DISCORD_USER_IDS", "").strip()
        self.allowed_users = ids(users) if users else None
        self.alias = os.getenv("BOT_NAME", "").strip()
        self.ambient_limit = int(os.getenv("AMBIENT_DAILY_LIMIT", "80"))
        self.workshop_limit = int(os.getenv("WORKSHOP_DAILY_LIMIT", "50"))
        memory = memory_settings(os.environ, self.provider)
        self.workshop_memory = memory[self.provider.upper() + "_WORKSHOP_MEMORY"]
        self.chat_memory = memory[self.provider.upper() + "_CHAT_MEMORY"]
        self.workshop_web_limit = int(os.getenv("WORKSHOP_WEB_LIMIT", "10"))
        if not 0 <= self.workshop_web_limit <= 1000:
            raise ValueError("WORKSHOP_WEB_LIMIT は0〜1000")
        self.workshop_files = os.getenv("WORKSHOP_FILES", "0") == "1"
        self.workshop_history = os.getenv("WORKSHOP_HISTORY", "1") == "1"
        self.workshop_web = os.getenv("WORKSHOP_WEB", "0") == "1"
        if not 0 <= self.workshop_limit <= 1000:
            raise ValueError("WORKSHOP_DAILY_LIMIT は0〜1000")
        if not 0 <= self.ambient_limit <= 1000:
            raise ValueError("AMBIENT_DAILY_LIMIT は0〜1000")
        daily = int(os.getenv("DAILY_CALL_LIMIT", "40"))
        if not 1 <= daily <= 1000:
            raise ValueError("DAILY_CALL_LIMIT は1〜1000")
        self.quota = Quota(daily=daily)
        self.note = HERE / "share.md"
        load_note(self.note)
        self.sessions = Sessions(HERE / "data" / "sessions.sqlite3")
        self.files_by_guild = {gid: SharedFiles(HERE, gid, allow_unbound=str(gid) == legacy) for gid in self.routes}

    async def setup_hook(self):
        await check_key(self)
        await self.add_cog(ChatCog(self))

    async def on_ready(self):
        logging.info("Discord ready; message_content=%s members=%s", self.intents.message_content, self.intents.members)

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
    # A long-running tray may still carry settings from before the last edit.
    load_dotenv(HERE / ".env", override=True)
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


