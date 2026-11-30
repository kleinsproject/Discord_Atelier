"""Directory-scoped UTF-8 materials for Discord. Configuration stays on the host."""
import json
from fnmatch import fnmatchcase
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

LIMIT = 16_000
SEARCH_LIMIT = 512_000
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".log"}
IGNORED_DIRS = {".git", ".hg", ".svn", ".ssh", ".aws", ".gnupg", ".venv", "node_modules"}
PART = re.compile(r"[\w-][\w .()-]{0,110}")
EDIT = re.compile(r"共有資料「([^」]+)」の「([^」]+)」を「([^」]*)」に(?:変更|置換)して[。！]?", re.DOTALL)
CREATE = re.compile(r"共有資料「([^」]+)」を「([^」]+)」で作成して[。！]?", re.DOTALL)


def safe_part(part):
    if not PART.fullmatch(part) or part.endswith((" ", ".")):
        return False
    if hasattr(os.path, "isreserved"):
        return not os.path.isreserved(part)
    return not PureWindowsPath(part).is_reserved()


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def readable_part(part):
    return (bool(part) and not part.endswith((" ", ".")) and part.casefold() not in IGNORED_DIRS
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', part)
            and not (os.path.isreserved(part) if hasattr(os.path, "isreserved") else PureWindowsPath(part).is_reserved()))


@dataclass(frozen=True)
class Directory:
    path: Path
    read: bool
    edit: bool
    description: str
    keywords: tuple
    sandbox: bool


class SharedFiles:
    def __init__(self, workspace, guild_id=None, *, rules=None, allow_unbound=True):
        config = workspace / "file_access.json"
        if rules is None and config.exists():
            rules = json.loads(config.read_text(encoding="utf-8-sig"))
        elif rules is None:
            rules = {"共有": {"path": "shared_files", "read": True, "edit": True}}
            (workspace / "shared_files").mkdir(exist_ok=True)
        if not isinstance(rules, dict):
            raise ValueError("file_access.json の形式を確認してください。")
        self.roots = {}
        used = set()
        for alias, rule in rules.items():
            if (not safe_part(alias) or not isinstance(rule, dict) or not {"path", "read", "edit"} <= rule.keys()
                    or rule.keys() - {"path", "read", "edit", "description", "keywords", "sandbox", "guild_id"}
                    or type(rule["read"]) is not bool or type(rule["edit"]) is not bool
                    or not isinstance(rule["path"], str) or not rule["path"].strip()):
                raise ValueError("各資料フォルダーに別名、path、read、edit を指定してください。")
            description = rule.get("description", "")
            keywords = rule.get("keywords", [])
            sandbox = rule.get("sandbox", False)
            if (not isinstance(description, str) or not isinstance(keywords, list)
                    or not all(isinstance(word, str) for word in keywords) or type(sandbox) is not bool
                    or (sandbox and not (rule["read"] and rule["edit"]))):
                raise ValueError("description、keywords、sandbox と読み書き権限の設定を確認してください。")
            path = (workspace / rule["path"]).absolute()
            if ".." in path.parts or not path.is_dir() or path in used:
                raise ValueError("資料フォルダーの存在と重複を確認してください。")
            self.check_chain(path)
            used.add(path)
            enabled = (allow_unbound if "guild_id" not in rule else
                       guild_id is not None and str(rule["guild_id"]) == str(guild_id))
            self.roots[alias] = Directory(path, enabled and rule["read"], enabled and rule["edit"],
                                          description, tuple(keywords), enabled and sandbox)

    def catalog(self):
        return [dict(name=name, description=r.description, keywords=r.keywords, sandbox=r.sandbox)
                for name, r in self.roots.items() if r.read]

    def read_guide(self, alias):
        if not self.roots[alias].sandbox:
            raise ValueError("作業場の設定を確認してください。")
        path = self.document(f"{alias}/README.md")
        if not self.existing(path, SEARCH_LIMIT):
            raise ValueError("READMEを読み込めません。")
        with path.open("rb") as stream:
            return stream.read(2048).decode("utf-8-sig", errors="ignore")

    def workshop_index(self, alias):
        root = self.roots[alias]
        if not root.sandbox:
            raise ValueError("自主編集が許可されていません。")
        guide = self.read_guide(alias)
        folders = re.findall(r"(?:^|[\s(`])((?:[\w.-]+/)+)", guide)
        pending = [""] + list(dict.fromkeys(f.rstrip("/") for f in folders))[:12]
        seen, docs, directories = set(), [], []
        while pending and len(seen) < 24 and len(docs) < 180:
            folder = pending.pop(0)
            if folder in seen:
                continue
            seen.add(folder)
            name = f"{alias}/{folder}" if folder else alias
            try:
                listing = self.browse(name)
            except (ValueError, OSError):
                continue
            directories.append(folder)
            docs.extend(p[len(alias)+1:] for p in listing["documents"])
            pending.extend((folder + "/" if folder else "") + d for d in listing["subfolders"])
        return {"guide": guide, "documents": docs[:180], "directories": directories}

    def guides(self):
        guides = {}
        for alias, root in self.roots.items():
            if root.sandbox:
                try:
                    guides[alias] = self.read_guide(alias)
                except (ValueError, OSError):
                    continue
        return guides

    def browse(self, folder):
        root, start = self.search_folder(folder)
        folders = []
        docs = []
        notes = []
        for path in start.iterdir():
            if not readable_part(path.name) or linked(path) or self.policy(path) != root:
                continue
            if path.is_dir():
                folders.append(path.name)
                if path.name.casefold() in {"docs", "notes", "進捗", "ドキュメント"}:
                    self.check_chain(path)
                    for child in path.iterdir():
                        if (readable_part(child.name) and child.suffix.lower() in TEXT_SUFFIXES
                                and self.policy(child) == root and self.existing(child, SEARCH_LIMIT)):
                            notes.append(f"{folder}/{path.name}/{child.name}")
                            if len(notes) >= 40:
                                break
            elif path.suffix.lower() in TEXT_SUFFIXES and self.existing(path, SEARCH_LIMIT):
                docs.append(path.name)
        return {"folder": folder, "subfolders": sorted(folders)[:100],
                "documents": [f"{folder}/{name}" for name in sorted(docs)[:100]],
                "notes": sorted(notes)[:40]}

    def search_folder(self, folder):
        parts = folder.split("/")
        root = self.roots.get(parts[0])
        if not root or not root.read or not all(readable_part(p) for p in parts[1:]):
            raise ValueError("フォルダーを確認してください。")
        start = root.path.joinpath(*parts[1:])
        if self.policy(start) != root:
            raise ValueError("子フォルダーの設定を確認してください。")
        self.check_chain(start)
        return root, start

    @staticmethod
    def check_chain(path):
        if any(linked(p) for p in (*reversed(path.parents), path)):
            raise ValueError("リンク先の資料は利用できません。")

    def policy(self, path):
        # Nested exceptions override parent permissions, including via the parent's alias.
        return max((r for r in self.roots.values() if path.is_relative_to(r.path)),
                   key=lambda r: len(r.path.parts))

    def document(self, name, *, edit=False):
        if not isinstance(name, str):
            raise ValueError("共有資料名を確認してください。")
        parts = name.split("/")
        if len(parts) == 1:
            parts.insert(0, "共有")
        root = self.roots.get(parts[0])
        validate = safe_part if edit else readable_part
        if (not root or not all(validate(p) for p in parts[1:])
                or Path(parts[-1]).suffix.lower() not in ({".txt", ".md"} if edit else TEXT_SUFFIXES)):
            raise ValueError("資料は「フォルダー別名/資料名.md」または .txt で指定してください。")
        path = root.path.joinpath(*parts[1:])
        rule = self.policy(path)
        if not (root.edit and rule.edit if edit else root.read and rule.read):
            raise ValueError("このフォルダーではその操作が許可されていません。")
        self.check_chain(path.parent)
        return path

    @staticmethod
    def existing(path, limit=LIMIT):
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and not linked(path) and info.st_nlink == 1 and info.st_size <= limit

    def names(self):
        names = []
        scanned = 0
        for alias, root in self.roots.items():
            if not root.read:
                continue
            pending = [root.path]
            while pending:
                directory = pending.pop()
                self.check_chain(directory)
                for path in directory.iterdir():
                    scanned += 1
                    if len(names) >= 100 or scanned > 5000:
                        return sorted(names)
                    if not safe_part(path.name) or linked(path) or self.policy(path) != root:
                        continue
                    if path.is_dir():
                        pending.append(path)
                    elif path.suffix.lower() in {".txt", ".md"} and self.existing(path):
                        names.append(alias + "/" + path.relative_to(root.path).as_posix())
        return sorted(names)

    def read(self, name):
        return self.read_path(self.document(name))

    def search_tree(self, folder, pattern="*", query=""):
        if (not isinstance(folder, str) or not isinstance(pattern, str) or not 1 <= len(pattern) <= 128
                or not isinstance(query, str) or len(query) > 100):
            raise ValueError("検索条件を確認してください。")
        root, start = self.search_folder(folder)
        pending = [start]
        matches = []
        sections = []
        overflow = False
        def results(limited):
            hits = sections + matches
            return dict(matches=hits[:12], limited=limited or overflow or len(hits) > 12, skipped=skipped)
        scanned = consumed = skipped = 0
        needle = query.casefold()
        while pending:
            directory = pending.pop()
            try:
                self.check_chain(directory)
                for path in directory.iterdir():
                    scanned += 1
                    if scanned > 5000:
                        return results(True)
                    if not readable_part(path.name) or linked(path) or self.policy(path) != root:
                        continue
                    if path.is_dir():
                        pending.append(path)
                        continue
                    if path.suffix.lower() not in TEXT_SUFFIXES or not fnmatchcase(path.name.casefold(), pattern.casefold()):
                        continue
                    if not self.existing(path, SEARCH_LIMIT):
                        skipped += 1
                        continue
                    name = folder + "/" + path.relative_to(start).as_posix()
                    if needle:
                        consumed += path.stat().st_size
                        if consumed > 8_000_000:
                            return results(True)
                        try:
                            content = self.read_path(path, SEARCH_LIMIT)
                        except (OSError, ValueError):
                            skipped += 1
                            continue
                        lines = content.splitlines()
                        for i, line in enumerate(lines, 1):
                            if needle in line.casefold():
                                hit = dict(name=name, line=i, text=line[:160])
                                heading = re.fullmatch(r"(#{1,6})\s+(.+?)\s*", line)
                                if (heading and path.suffix.lower() in {".md", ".markdown"}
                                        and heading[2].casefold() == needle and len(sections) < 3):
                                    end = i
                                    for following in lines[i:i + 40]:
                                        if re.match(r"^#{1," + str(len(heading[1])) + r"}\s", following):
                                            break
                                        end += 1
                                    excerpt = "\n".join(lines[i-1:end])[:1800]
                                    hit.update(excerpt=excerpt, through_line=i + excerpt.count("\n"))
                                    sections.append(hit)
                                elif len(matches) < 12:
                                    matches.append(hit)
                                else:
                                    overflow = True
                    else:
                        matches.append(dict(name=name))
                    if not needle and len(matches) >= 12:
                        return results(True)
            except (OSError, ValueError):
                skipped += 1
        return results(False)

    def read_lines(self, name, start=1, count=20):
        if type(start) is not int or start == 0 or type(count) is not int or not 1 <= count <= 80:
            raise ValueError("行範囲を確認してください。")
        lines = self.read_path(self.document(name), SEARCH_LIMIT).splitlines()
        index = start - 1 if start > 0 else max(0, len(lines) + start)
        return dict(name=name, start_line=index + 1, total_lines=len(lines),
                    text="\n".join(lines[index:index + count])[:4000])

    def excerpt(self, name, query):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 100:
            raise ValueError("検索語は1〜100文字で指定してください。")
        path = self.document(name)
        lines = self.read_path(path, limit=SEARCH_LIMIT).splitlines()
        for index, line in enumerate(lines):
            if query.strip().casefold() in line.casefold():
                start = max(0, index - 2)
                return {"name": name, "line": index + 1, "start_line": start + 1,
                        "text": "\n".join(lines[start:index + 25])[:4000]}
        return {"name": name, "found": False}

    def read_path(self, path, limit=LIMIT):
        if not self.existing(path, limit):
            raise ValueError("この資料は読み込めません。")
        with path.open("rb") as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"資料は{limit:,}バイトまでです。")
        return data.decode("utf-8")

    def edit(self, question, *, owner):
        change = EDIT.fullmatch(question)
        create = CREATE.fullmatch(question)
        if not (change or create):
            return None
        if not owner:
            raise ValueError("共有資料を編集できるのはこのBotの所有者です。")
        name = (change or create)[1]
        return self.write(name, change[3] if change else create[2], change[2] if change else None)

    def sandbox_note(self, name, text, replace=None, *, append=False):
        if not isinstance(text, str) or not text.strip() or (replace is not None and
                (not isinstance(replace, str) or not replace)):
            raise ValueError("本文と変更元を確認してください。")
        path = self.document(name, edit=True)
        if not self.policy(path).sandbox:
            raise ValueError("ゆらが自分で書ける場所の外です。")
        if type(append) is not bool or (append and replace is not None):
            raise ValueError("追記と置換は個別に指定してください。")
        return self.write(name, text, replace, append=append)

    def write(self, name, text, replace, *, append=False):
        path = self.document(name, edit=True)
        updating = replace is not None or append
        if append:
            old = self.read_path(path)
            entry = text.strip()
            if ("\n" + entry + "\n") in ("\n" + old.replace("\r\n", "\n") + "\n"):
                return f"共有資料「{name}」には記録済みです。"
            separator = "" if not old or old.endswith(("\n", "\r")) else "\n"
            content = (old + separator + entry + "\n").encode("utf-8")
        elif replace is not None:
            old = self.read_path(path)
            if old.count(replace) != 1:
                raise ValueError("変更元の文章が1か所だけに一致するように指定してください。")
            content = old.replace(replace, text).encode("utf-8")
        else:
            content = text.encode("utf-8")
        if len(content) > LIMIT:
            raise ValueError("資料は16,000バイトまでです。")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp = tmp.name
        try:
            with open(temp, "wb") as f:
                f.write(content)
            self.document(name, edit=True)
            if updating:
                if self.read_path(path) != old:
                    raise ValueError("資料が変更されたため、編集をやり直してください。")
                os.replace(temp, path)
            else:
                os.link(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return f"共有資料「{name}」を{'更新' if updating else '作成'}しました。"
