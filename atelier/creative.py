"""A bounded README-led exploration of a single guild's workshop."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
from atelier.history import History
from atelier.servers import Server, resolve_channel




def public_channel(channel):
    if not isinstance(channel, discord.TextChannel) or not channel.guild.me:
        return False
    for member in (channel.guild.default_role, channel.guild.me):
        permissions = channel.permissions_for(member)
        if not permissions.view_channel or not permissions.read_message_history:
            return False
    return all(o.view_channel is not False and o.read_message_history is not False
               for o in channel.overwrites.values())



async def revisit(files, folder, guild_id, channels, sessions, compose, *, server=None):
    index = files.workshop_index(folder)
    root = files.roots[folder]
    scope = json.dumps([str(guild_id), str(root.path)])
    state = sessions.workshop_state(scope)
    cursors = dict(state.get("cursors", {}))
    server = server or Server("", {}, dict.fromkeys((c.id for c in channels.values()), ""))
    directory = server.directory(guild_id, channels.values())
    context = {"README": index["guide"], "files": index["documents"], "folders": index["directories"],
               "server": directory, "previous": dict(state)}
    reads, results = {}, []
    channel = history = None
    for turn in range(3):
        allowed = ["write", "next", "skip"]
        if turn < 2:
            allowed.extend(("read", "search"))
        result = await compose({**context, "results": list(results), "turn": turn + 1,
                                "allowed_actions": allowed})
        if not isinstance(result, dict):
            return
        action = result.get("action")
        if action not in allowed:
            return
        if action == "skip":
            break
        if channel is not None and not public_channel(channel):
            return
        if action == "next":
            content = result.get("content")
            if not isinstance(content, str) or not content.strip():
                return
            state["next"] = content.strip()[:300]
            break
        if action == "write":
            target = result.get("path")
            mode = result.get("mode")
            content = result.get("text")
            if not isinstance(target, str) or not isinstance(content, str) or not content.strip():
                return
            name = f"{folder}/{target}"
            path = files.document(name, edit=True)
            if files.policy(path) != root or target.casefold() == "readme.md":
                return
            if mode == "create":
                if target.rpartition("/")[0] not in index["directories"]:
                    return
            elif mode in ("append", "replace"):
                if target not in reads or files.read(name) != reads[target]:
                    return
            else:
                return
            old = result.get("old") if mode == "replace" else None
            if mode == "replace" and (not isinstance(old, str) or not old or old not in reads[target]):
                return
            if mode == "append" and content.strip() in reads[target]:
                break
            files.sandbox_note(name, content, replace=old, append=mode == "append")
            state["last_work"] = target
            break
        page = {}
        if action == "read":
            requested = result.get("files", [])
            if not isinstance(requested, list):
                return
            for item in requested[:3]:
                if not isinstance(item, str) or item not in index["documents"]:
                    continue
                try:
                    name = f"{folder}/{item}"
                    if files.policy(files.document(name)) != root:
                        continue
                    raw = files.read(name)
                    reads[item] = raw
                    page.setdefault("documents", {})[item] = raw[:4500]
                except (OSError, ValueError):
                    continue
        else:
            requested_channel = result.get("channel", "")
            cid = resolve_channel(requested_channel, directory["channels"])
            if cid is None or not public_channel(channels[cid]):
                page["history"] = {"error": "対象を特定できません。channels 一覧の公開チャンネルIDを指定してください。"}
                results.append(page)
                continue
            if channel is not None and channels[cid] != channel:
                return
            channel = channels[cid]
            if history is None:
                message = SimpleNamespace(channel=channel, guild=channel.guild, author=channel.guild.me,
                                          id=discord.utils.time_snowflake(datetime.now(timezone.utc), high=True))
                history = History(channel, message, True)
            topic = str(result.get("topic") or result.get("query") or "探索")[:100]
            author = result.get("author_id") or ""
            key = f"{cid}/{topic}" + (f"/{author}" if author else "")
            if result.get("around"):
                data = await history.call("read_context", json.dumps({"message_id": result["around"]}))
            else:
                data = await history.call("search_history", json.dumps({
                    "before": result.get("before") or cursors.get(key), "query": result.get("query", ""), "author_id": author}))
                if data.get("before"):
                    cursors[key] = data["before"]
            page["history"] = data
        results.append(page)
    else:
        return
    if action != "next":
        state.pop("next", None)
    state["cursors"] = dict(list(cursors.items())[-32:])
    sessions.workshop_state(scope, state)
