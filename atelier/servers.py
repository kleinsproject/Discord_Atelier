"""Per-guild Discord history and posting settings."""
import json
from dataclasses import dataclass, asdict

from atelier.core import server_channels


def discord_id(value):
    if not isinstance(value, (int, str)) or not str(value).isascii() or not str(value).isdecimal() or not 0 < int(value) < 2**64:
        raise ValueError("Discord ID は半角の正の整数で指定してください。")
    return int(value)


@dataclass
class Server:
    label: str
    write: dict
    read: dict

    def directory(self, gid, channels):
        entries = {}
        for channel in channels:
            cid = channel.id
            if cid in self.write or cid in self.read:
                entries[str(cid)] = dict(name=channel.name, label=self.write.get(cid, self.read.get(cid, "")),
                                         access="読み書き" if cid in self.write else "読み取り")
        return dict(id=str(gid), label=self.label, channels=entries)


def channel_rows(rows):
    channels = {}
    for row in rows.splitlines():
        if not row.strip():
            continue
        token, *label = row.split(maxsplit=1)
        cid = discord_id(token)
        if cid in channels:
            raise ValueError("同じチャンネルIDが重複しています。")
        channels[cid] = label[0].strip() if label else ""
    return channels


def dump_servers(servers):
    return json.dumps({str(gid): asdict(server) for gid, server in servers.items()}, ensure_ascii=False)


def load_servers(env):
    legacy = env.get("DISCORD_GUILD_ID", "")
    value = env.get("DISCORD_SERVER_CHANNELS", f"{legacy}={env.get('DISCORD_CHANNEL_IDS', '')}" if legacy else "")
    if not value.lstrip().startswith("{"):
        return {gid: Server("", dict.fromkeys(sorted(ids), ""), {}) for gid, ids in server_channels(value).items()}
    servers = {}
    for key, data in json.loads(value).items():
        gid = discord_id(key)
        if gid in servers or not isinstance(data, dict) or not isinstance(data.get("label"), str):
            raise ValueError("サーバーのIDとラベルを確認してください。")
        groups = []
        for field in ("write", "read"):
            group = data.get(field)
            if not isinstance(group, dict) or not all(isinstance(label, str) for label in group.values()):
                raise ValueError("チャンネルのIDとラベルを確認してください。")
            parsed = {discord_id(cid): label for cid, label in group.items()}
            if len(parsed) != len(group):
                raise ValueError("同じチャンネルIDが重複しています。")
            groups.append(parsed)
        if groups[0].keys() & groups[1].keys():
            raise ValueError("各チャンネルIDはどちらか一方に登録してください。")
        servers[gid] = Server(data["label"], *groups)
    return servers


def resolve_channel(selector, entries):
    selector = str(selector).strip().removeprefix("<#").removesuffix(">").removeprefix("#")
    if selector in entries:
        return selector
    matches = [cid for cid, entry in entries.items() if selector and selector in (entry["name"], entry["label"])]
    return matches[0] if len(matches) == 1 else None
