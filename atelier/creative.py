"""A bounded README-led exploration of a single guild's workshop."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import aiohttp
import discord
from atelier.history import History
from atelier.servers import Server, resolve_channel
from atelier.websites import site_directory
from atelier.workshop_thread import memo_text
from atelier.webpage import expand_url, read_page


def public_channel(channel):
    if not isinstance(channel, discord.TextChannel) or not channel.guild.me:
        return False
    for member in (channel.guild.default_role, channel.guild.me):
        permissions = channel.permissions_for(member)
        if not permissions.view_channel or not permissions.read_message_history:
            return False
    return all(o.view_channel is not False and o.read_message_history is not False
               for o in channel.overwrites.values())



async def recent_conversation(channels, state):
    """Sample one public conversation, rotating through up to three channels per visit."""
    ids = sorted(channels)
    seen = dict(state.get("seen", {}))
    state["seen"] = seen
    last = state.get("last_channel")
    if last in ids:
        start = ids.index(last) + 1
        ids = ids[start:] + ids[:start]
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    for cid in ids[:3]:
        state["last_channel"] = cid
        channel = channels[cid]
        if not public_channel(channel):
            continue
        rows = []
        try:
            async for post in channel.history(limit=25, oldest_first=False):
                if post.created_at < cutoff or post.id <= seen.get(cid, 0):
                    break
                if post.webhook_id or not post.content.strip():
                    continue
                mine = post.author.id == channel.guild.me.id
                if post.author.bot and not mine:
                    continue
                rows.append({"speaker": "自分" if mine else "参加者", "id": str(post.id),
                             "text": post.content[:300], "date": post.created_at.date().isoformat()})
                if len(rows) == 8:
                    break
        except discord.HTTPException:
            continue
        if any(row["speaker"] == "参加者" for row in rows) and public_channel(channel):
            seen.pop(cid, None)
            seen[cid] = int(rows[0]["id"])
            state["seen"] = dict(list(seen.items())[-500:])
            return {"channel": cid, "messages": rows[::-1]}
    return None


def reference(files, request):
    """Search or excerpt a readable, non-workshop share without granting edit rights."""
    try:
        if "path" in request:
            name = request["path"]
            path = files.document(name)
            root = files.roots.get(name.partition("/")[0])
            if not root or root.sandbox or files.policy(path) != root:
                raise ValueError
            return files.read_lines(name, request.get("start", 1), request.get("count", 30))
        folder = request.get("folder")
        if not isinstance(folder, str) or files.search_folder(folder)[0].sandbox:
            raise ValueError
        return files.search_tree(folder, request.get("pattern", "*"), request.get("query", ""))
    except (OSError, ValueError):
        return {"error": "共有資料の対象や検索条件を確認してください。"}


async def browse(request, urls):
    template = request.get("url")
    if not isinstance(template, str) or template not in urls:
        return {"error": "登録済みのURLか、取得済みのリンクを選んでください。"}
    try:
        target = expand_url(template, request.get("values", {}))
        page = await read_page(target, include_links=True)
        urls.update(page.get("links", {}))
        return page
    except (ValueError, TimeoutError, aiohttp.ClientError, OSError, LookupError):
        return {"error": "URLの形式、置換値またはページの取得に問題があります。"}


async def revisit(files, folder, guild_id, channels, sessions, compose, *, server=None, budget=50,
                  allow_files=False, allow_web=False, web_limit=10, continuity=False, provider="openai"):
    if budget <= 0:
        return
    index = files.workshop_index(folder)
    root = files.roots[folder]
    scope = json.dumps([str(guild_id), str(root.path)])
    state = sessions.workshop_state(scope)
    cursors = dict(state.get("cursors", {}))
    server = server or Server("", {}, dict.fromkeys((c.id for c in channels.values()), ""))
    directory = server.directory(guild_id, channels.values())
    public = {cid: channels[cid] for cid in directory["channels"] if public_channel(channels[cid])}
    conversation = await recent_conversation(public, state) if public else None
    context = {"README": index["guide"], "files": index["documents"], "folders": index["directories"],
               "server": directory, "previous": {k: state[k] for k in ("last_work", "next", "reflections") if k in state}}
    handoff_key = "handoff" if provider == "openai" else f"handoff:{provider}"
    if continuity and state.get(handoff_key):
        context["previous"]["handoff"] = state[handoff_key]
    if allow_files:
        context["references"] = [item for item in files.catalog() if not item["sandbox"]]
    day = datetime.now(timezone.utc).date().isoformat()
    remaining = sessions.workshop_remaining(day, web_limit, web=True) if allow_web else 0
    websites = site_directory(sessions.path.parent, guild_id) if remaining else {}
    if websites:
        context["websites"] = websites
    urls = set(websites)
    first_links = {}
    if conversation:
        context["conversation"] = conversation
    previous = {k: v for k, v in context["previous"].items() if k != "last_work"}
    if budget >= 4 and (conversation or previous):
        proposal = await compose({"phase": "idea", "conversation": conversation, "previous": previous})
        budget -= 1
        idea = proposal.get("idea") if isinstance(proposal, dict) else None
        if isinstance(idea, str) and idea.strip():
            context["idea"] = idea.strip()[:450]
    last_work = state.get("last_work")
    if last_work in index["documents"]:
        try:
            name = f"{folder}/{last_work}"
            if files.policy(files.document(name)) == root:
                context["last_excerpt"] = files.read(name)[-800:]
        except (ValueError, OSError):
            pass
    reads, results = {}, []
    drafts = 0
    channel = history = None
    for turn in range(budget):
        if conversation and not public_channel(public[conversation["channel"]]):
            return
        if channel is not None and not public_channel(channel):
            return
        allowed = ["write", "next", "skip"]
        if turn + 1 < budget:
            allowed.append("read")
            if public:
                allowed.append("search")
            if context.get("references"):
                allowed.append("reference")
            if urls and remaining:
                allowed.append("web")
                context["web_remaining"] = remaining
                if first_links and not any(p.get("web", {}).get("links") == first_links for p in results[-3:]):
                    context["first_links"] = first_links
            if drafts < 3:
                allowed.append("draft")
        result = await compose({**context, "results": results[-3:], "turn": turn + 1,
                                "remaining": budget - turn, "allowed_actions": allowed})
        if not isinstance(result, dict):
            return
        action = result.get("action")
        if action not in allowed:
            return
        if conversation and not public_channel(public[conversation["channel"]]):
            return
        if channel is not None and not public_channel(channel):
            return
        if action == "skip":
            break
        if action == "draft":
            draft = result.get("text")
            if not isinstance(draft, str) or not draft.strip():
                return
            drafts = 3 if draft == context.get("draft") else drafts + 1
            context["draft"] = draft[:6000]
            continue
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
        if action == "reference":
            page["reference"] = await asyncio.to_thread(reference, files, result)
        elif action == "web":
            if datetime.now(timezone.utc).date().isoformat() != day or not sessions.take_workshop_call(
                    day, web_limit, web=True):
                return
            remaining -= 1
            context["web_remaining"] = remaining
            if not remaining:
                context.pop("first_links", None)
            page["web"] = await browse(result, urls)
            if not first_links:
                first_links = page["web"].get("links", {})
        elif action == "read":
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
                    excerpt = raw if len(raw) <= 4500 else raw[:2100] + "\n…中略…\n" + raw[-2350:]
                    page.setdefault("documents", {})[item] = excerpt
                except (OSError, ValueError):
                    continue
        else:
            requested_channel = result.get("channel", "")
            cid = resolve_channel(requested_channel, directory["channels"])
            if cid not in public or not public_channel(public[cid]):
                page["history"] = {"error": "対象を特定できません。channels 一覧の公開チャンネルIDを指定してください。"}
                if results and results[-1] == page:
                    break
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
        if page not in results:
            drafts = 0
        if len(results) >= 2 and page == results[-1] == results[-2]:
            break
        results.append(page)
    else:
        return
    state.pop(handoff_key, None)
    handoff = memo_text(result.get("handoff"))
    if continuity and action in ("write", "next", "skip") and handoff:
        state[handoff_key] = handoff[:600]
    reflection = result.get("reflection")
    if isinstance(reflection, str) and reflection.strip():
        state["reflections"] = (state.get("reflections", []) + [reflection.strip()[:240]])[-5:]
    if action != "next":
        state.pop("next", None)
        if action == "write" and isinstance(result.get("next"), str) and result["next"].strip():
            state["next"] = result["next"].strip()[:300]
    state["cursors"] = dict(list(cursors.items())[-32:])
    sessions.workshop_state(scope, state)
