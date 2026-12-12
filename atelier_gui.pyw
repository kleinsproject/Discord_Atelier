"""Local Windows settings and process controls for Discord Atelier."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from dotenv import dotenv_values, set_key

from atelier.core import ids
from atelier.servers import Server, channel_rows, discord_id, dump_servers, load_servers
from atelier.key_status import key_notice
from atelier.failures import Failure, WARNING
from atelier.providers import PROVIDERS, memory_settings, settings
from atelier.shared_files import SharedFiles
from atelier.website_tab import WebsiteTab
from atelier.version import RELEASES, check_release, installed_version, running_version, zip_version
from atelier.updater import prepare, update_lock
from tray import start_tray
from atelier.windows_instance import preview_provider, tray_visible

ROOT = Path(__file__).resolve().parent
FIELDS = {
    "DISCORD_TOKEN": "Discord Bot トークン",
    "DISCORD_USER_IDS": "利用者 ID（空欄で全員）", "BOT_NAME": "呼び名（任意）",
    "DAILY_CALL_LIMIT": "1日の回答上限",
    "AMBIENT_DAILY_LIMIT": "1日の返信判定上限",
    "WORKSHOP_DAILY_LIMIT": "1日の自主活動上限（往復）",
    "WORKSHOP_WEB_LIMIT": "1日のWeb閲覧上限（ページ）",
}


def control(action):
    result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                             str(ROOT / "install-startup.ps1"), "-Action", action],
                            capture_output=True, text=True, errors="replace", timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Windowsでの操作に失敗しました。")
    return result.stdout.strip()


def validate(values, personality, rules):
    if not values["DISCORD_TOKEN"]:
        raise ValueError("Discord Bot トークンを入力してください。")
    settings(values)
    routes = load_servers(values)
    if not routes and values["DISCORD_DM_ENABLED"] != "1":
        raise ValueError("サーバーを登録するか、個人チャットを有効にしてください。")
    if values["DISCORD_USER_IDS"]:
        ids(values["DISCORD_USER_IDS"])
    for key, low, high in (("DAILY_CALL_LIMIT", 1, 1000), ("AMBIENT_DAILY_LIMIT", 0, 1000),
                           ("WORKSHOP_DAILY_LIMIT", 0, 1000), ("WORKSHOP_WEB_LIMIT", 0, 1000)):
        if not values[key].isdecimal() or not low <= int(values[key]) <= high:
            raise ValueError(f"{FIELDS[key]}は {low}〜{high} の整数で指定してください。")
    if len(personality.encode()) > 12000:
        raise ValueError("人格設定は12,000バイト以内で入力してください。")
    SharedFiles(ROOT, rules=rules)


class Settings:
    def __init__(self, window):
        self.window = window
        self.reader = ThreadPoolExecutor(max_workers=1)
        self.refresh_timer = None
        self.pending_version = None
        self.restart_until = 0
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.release = zip_version(ROOT)
        self.update_check = self.reader.submit(check_release, self.release) if self.release else None
        window.title(f"Discord Atelier v{self.release}" if self.release else "Discord Atelier")
        window.minsize(660, 570)
        window.option_add("*Font", "{Yu Gothic UI} 10")
        shell = ttk.Frame(window, padding=14)
        shell.pack(fill="both", expand=True)
        self.status = ttk.Label(shell, text="稼働状態を確認中…")
        self.status.pack(anchor="w", pady=(0, 8))
        self.version = ttk.Label(shell)
        if self.release:
            self.release_button = ttk.Button(shell)
        else:
            self.version.pack(anchor="w", pady=(0, 6))
        tabs = ttk.Notebook(shell)
        tabs.pack(fill="both", expand=True)
        env = ttk.Frame(tabs, padding=12)
        ai = ttk.Frame(tabs, padding=12)
        files = ttk.Frame(tabs, padding=12)
        for page, title in ((env, "基本設定"), (ai, "AI設定"), (files, "共有フォルダー")):
            tabs.add(page, text=title)
        values = dotenv_values(ROOT / ".env.example", interpolate=False)
        saved = dotenv_values(ROOT / ".env", interpolate=False)
        values.update(saved)
        self.fields = {}
        env.columnconfigure(1, weight=1)
        ai.columnconfigure(1, weight=1)
        for key, label in FIELDS.items():
            if key.startswith("WORKSHOP_"):
                continue
            page = ai if key.endswith("_LIMIT") else env
            row = page.grid_size()[1]
            ttk.Label(page, text=label).grid(row=row, column=0, sticky="w", pady=3, padx=(0, 8))
            var = tk.StringVar(value=values.get(key) or "")
            self.fields[key] = var
            ttk.Entry(page, textvariable=var, show="*" if key == "DISCORD_TOKEN" else "").grid(
                row=row, column=1, sticky="ew")
        row = ai.grid_size()[1]
        ttk.Label(ai, text="回答サービス").grid(row=row, column=0, sticky="w")
        selector = ttk.Combobox(ai, values=[p.label for p in PROVIDERS.values()], state="readonly")
        selector.grid(row=row, column=1, sticky="ew")
        provider = values.get("AI_PROVIDER", "openai")
        selector.current(list(PROVIDERS).index(provider) if provider in PROVIDERS else 0)
        self.fields["AI_PROVIDER"] = tk.StringVar()
        panels = {}
        for ident, service in PROVIDERS.items():
            panel = panels[ident] = ttk.Frame(ai)
            panel.columnconfigure(1, weight=1)
            entries = [(ident.upper() + "_MODEL", "モデル ID"), (ident.upper() + "_API_KEY",
                       "API キー（任意）" if not service.usage else "API キー")]
            if not service.usage:
                entries.append((ident.upper() + "_BASE_URL", "接続先 URL（/v1 まで）"))
            for index, (key, label) in enumerate(entries):
                var = self.fields[key] = tk.StringVar(value=values.get(key) or "")
                ttk.Label(panel, text=label).grid(row=index, column=0, sticky="w", padx=(0, 8))
                ttk.Entry(panel, textvariable=var, show="*" if key.endswith("_KEY") else "").grid(
                    row=index, column=1, sticky="ew", pady=3)
            info = ttk.LabelFrame(panel, text="記憶", padding=10)
            info.grid(row=len(entries), column=0, columnspan=2, sticky="ew", pady=12)
            for key, enabled in memory_settings(values, ident).items():
                var = self.fields[key] = tk.StringVar(value="1" if enabled else "0")
                if key.endswith("_CHAT_MEMORY"):
                    label = "チャットで以前の話を引き継ぐ（チャンネル・DMごと）"
                    hint = "直近6往復より前の会話も保存し、長くなったら要約します。"
                else:
                    label = "自主創作で活動中のやり取りを引き継ぐ"
                    hint = ("OpenAIで履歴を圧縮し、次回に創作の経緯を残します。" if ident == "openai"
                            else "直近のやり取りと途中のメモを使い、次回に創作の経緯を残します。")
                ttk.Checkbutton(info, text=label, variable=var, onvalue="1", offvalue="0").pack(anchor="w")
                ttk.Label(info, text=hint, wraplength=545).pack(anchor="w", padx=18, pady=(0, 4))
            help_text = ("履歴の入力や要約で利用料が増えることがあります。" if service.usage
                         else "モデルによっては長い会話で処理が遅くなります。")
            help_text += "変更はBotの再起動後に反映されます。"
            ttk.Label(info, text=help_text, wraplength=545).pack(anchor="w", pady=4)

        def select_provider(event=None):
            ident = list(PROVIDERS)[selector.current()]
            self.fields["AI_PROVIDER"].set(ident)
            if event is not None:
                preview_provider(int(window.wm_frame(), 16), ident)
            for panel in panels.values():
                panel.grid_remove()
            panels[ident].grid(row=row + 1, column=0, columnspan=2, sticky="ew")

        selector.bind("<<ComboboxSelected>>", select_provider)
        select_provider()
        servers = ttk.Frame(tabs, padding=12)
        tabs.insert(2, servers, text="サーバー・DM")
        legacy = saved.get("DISCORD_GUILD_ID", "")
        self.servers = load_servers(saved)
        self.server_list = tk.Listbox(servers, exportselection=False)
        self.server_list.pack(fill="both", expand=True)
        self.refresh_servers()
        toolbar = ttk.Frame(servers)
        toolbar.pack(fill="x", pady=5)
        for label, action in (("追加", "add"), ("編集", "edit"), ("登録を外す", "remove")):
            ttk.Button(toolbar, text=label, command=lambda a=action: self.edit_server(a)).pack(side="left", padx=2)
        self.dm = tk.BooleanVar(value=values.get("DISCORD_DM_ENABLED", "1") == "1")
        ttk.Checkbutton(servers, text="個人チャットに返信する（利用者IDの設定を適用）", variable=self.dm).pack(anchor="w")
        persona = ttk.LabelFrame(env, text="人格", padding=6)
        persona_row = env.grid_size()[1]
        env.rowconfigure(persona_row, weight=1)
        persona.grid(row=persona_row, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.personality = tk.Text(persona, wrap="word", height=10, width=50, undo=True)
        scroll = ttk.Scrollbar(persona, command=self.personality.yview)
        scroll.pack(side="right", fill="y")
        self.personality.configure(yscrollcommand=scroll.set)
        self.personality.pack(side="left", fill="both", expand=True)
        note = ROOT / "share.md"
        self.personality.insert("1.0", (note if note.exists() else ROOT / "share.example.md").read_text(encoding="utf-8-sig"))
        config = ROOT / "file_access.json"
        if config.exists():
            self.rules = json.loads(config.read_text(encoding="utf-8-sig"))
        elif (ROOT / ".env").exists():
            self.rules = {"共有": {"path": "shared_files", "read": True, "edit": True}}
            (ROOT / "shared_files").mkdir(exist_ok=True)
        else:
            self.rules = {}
        if legacy:
            for rule in self.rules.values():
                rule.setdefault("guild_id", legacy)
        self.listing = tk.Listbox(files, exportselection=False)
        self.listing.pack(fill="both", expand=True)
        self.refresh_files()
        toolbar = ttk.Frame(files)
        toolbar.pack(fill="x", pady=5)
        for label, callback in (("追加", lambda: self.folder_dialog(None)), ("編集", self.edit_folder),
                                ("登録を外す", self.remove_folder)):
            ttk.Button(toolbar, text=label, command=callback).pack(side="left", padx=2)
        self.websites = WebsiteTab(tabs, ROOT, self.servers)
        tabs.insert(3, self.websites, text="Webアクセス")
        foot = ttk.Frame(shell)
        workshop = ttk.Frame(tabs, padding=12)
        tabs.add(workshop, text="自主創作")
        ttk.Label(workshop, wraplength=585, text=(
            "会話が15分途切れると、Botは1日1回、作品を書いたり続きを考えたりします。")).pack(anchor="w")
        ttk.Label(workshop, wraplength=585, text=(
            "「共有フォルダー」で「Botが自主的に編集」を選び、README.md に作業場の使い方を書きます。")).pack(anchor="w", pady=8)
        limit = ttk.Frame(workshop)
        limit.pack(anchor="w", pady=(4, 2))
        for i, (key, default) in enumerate((("WORKSHOP_DAILY_LIMIT", "50"), ("WORKSHOP_WEB_LIMIT", "10"))):
            self.fields[key] = tk.StringVar(value=values.get(key, default))
            ttk.Label(limit, text=FIELDS[key]).grid(row=i, column=0, sticky="w")
            ttk.Spinbox(limit, from_=0, to=1000, width=6, textvariable=self.fields[key]).grid(
                row=i, column=1, padx=8, pady=2)
            ttk.Label(limit, text="0で停止、最大1,000").grid(row=i, column=2)
        ttk.Label(workshop, wraplength=585, text=(
            "Web閲覧も自主活動の往復に含みます。全作業場で共通、毎朝9時（日本時間）にリセット。")).pack(anchor="w")
        permissions = ttk.LabelFrame(workshop, text="自主創作で許可する行動", padding=8)
        permissions.pack(fill="x", pady=10)
        for key, default, label in (
            ("WORKSHOP_FILES", "0", "同じサーバーのほかの共有資料を読む"),
            ("WORKSHOP_HISTORY", "1", "登録済みの公開チャンネルの会話を読む"),
            ("WORKSHOP_WEB", "0", "登録したサイトを読む"),
        ):
            var = self.fields[key] = tk.StringVar(value="1" if values.get(key, default) == "1" else "0")
            ttk.Checkbutton(permissions, text=label, variable=var, onvalue="1", offvalue="0").pack(anchor="w", pady=2)
        ttk.Label(workshop, wraplength=585, text=(
            "読んだ内容は回答サービスに送られます。変更は再起動後の自主創作にのみ反映されます。")).pack(anchor="w")
        help_page = ttk.Frame(tabs, padding=12)
        tabs.add(help_page, text="ヘルプ")
        ttk.Label(help_page, text="エラーリアクション").pack(anchor="w")
        ttk.Label(help_page, text=f"{WARNING} がエラーの目印です。続く絵文字が原因を示します。").pack(anchor="w", pady=(4, 8))
        for failure in Failure:
            ttk.Label(help_page, text=f"{failure.emoji}　{failure.label}").pack(anchor="w")
        foot.pack(fill="x", pady=(10, 0))
        self.startup = tk.BooleanVar()
        ttk.Checkbutton(foot, text="ログオン時に起動", variable=self.startup,
                        command=lambda: self.action("Enable" if self.startup.get() else "Disable")).pack(side="left")
        for label, callback in (("保存", self.save), ("保存して起動・再起動", self.apply)):
            ttk.Button(foot, text=label, command=callback).pack(side="left", padx=2)
        self.stop_button = ttk.Button(foot, text="停止", command=lambda: self.action("Stop"), state="disabled")
        self.stop_button.pack(side="left", padx=2)
        ttk.Button(foot, text="状態確認", command=self.refresh).pack(side="left", padx=2)
        self.show_tray = ttk.Button(foot, text="トレイに表示", command=start_tray)
        self.show_tray.pack(side="left", padx=2)
        self.refresh_timer = window.after(100, self.refresh)
        self.saved_form = self.form_state()

    def form_state(self):
        return (tuple(v.get() for v in self.fields.values()), self.personality.get("1.0", "end-1c"),
                dump_servers(self.servers), self.dm.get(), json.dumps(self.rules, sort_keys=True))

    def install_release(self, tag):
        if self.form_state() != self.saved_form:
            messagebox.showinfo("更新の前に", "編集中の設定を保存してから更新してください。", parent=self.window)
            return
        dialog = tk.Toplevel(self.window)
        dialog.title("Discord Atelier の更新")
        dialog.transient(self.window)
        dialog.protocol("WM_DELETE_WINDOW", lambda: None)
        dialog.grab_set()
        ttk.Label(dialog, text="配布ファイルと必要なパッケージを準備しています…", padding=16).pack()
        self.window.protocol("WM_DELETE_WINDOW", lambda: None)
        task = self.reader.submit(prepare, ROOT, tag)

        def ready():
            if not task.done():
                dialog.after(200, ready)
                return
            stage = None
            try:
                import win32con
                import win32gui
                from atelier.windows_instance import tray_process
                stage = task.result()
                hwnd, pid = tray_process()
                command = [sys._base_executable, "-I", str(stage / "apply.py"), str(os.getpid())]
                if pid:
                    command.append(str(pid))
                subprocess.Popen(command, cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception as exc:
                if stage:
                    shutil.rmtree(stage, ignore_errors=True)
                dialog.destroy()
                self.window.protocol("WM_DELETE_WINDOW", self.close)
                messagebox.showerror("更新できません", str(exc), parent=self.window)
                return
            try:
                if hwnd and win32gui.IsWindow(hwnd):
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            finally:
                self.close()
        dialog.after(100, ready)

    def refresh_servers(self):
        self.server_list.delete(0, "end")
        for gid, server in self.servers.items():
            self.server_list.insert("end", f"{server.label}  {gid}    読み書き {len(server.write)}件　読み取り {len(server.read)}件")

    def edit_server(self, action):
        selection = self.server_list.curselection()
        if action != "add" and not selection:
            return
        old = None if action == "add" else list(self.servers)[selection[0]]
        if action == "remove":
            del self.servers[old]
            self.refresh_servers()
            return
        server = self.servers.get(old, Server("", {}, {}))
        dialog = tk.Toplevel(self.window)
        dialog.title("サーバーの設定")
        dialog.transient(self.window)
        gid = tk.StringVar(value=str(old or ""))
        label = tk.StringVar(value=server.label)
        for title, var in (("サーバーID", gid), ("サーバーのラベル", label)):
            ttk.Label(dialog, text=title).pack(anchor="w", padx=8)
            ttk.Entry(dialog, textvariable=var).pack(fill="x", padx=8)
        boxes = []
        ttk.Label(dialog, text="1行に1チャンネル。IDの後に空白を入れてラベルを付けられます。").pack(padx=8, pady=6)
        for title, channels in (("読み取り・書き込み可能", server.write), ("読み取りのみ", server.read)):
            ttk.Label(dialog, text=title).pack(anchor="w", padx=8)
            box = tk.Text(dialog, height=5, width=52, wrap="none")
            box.pack(fill="both", expand=True, padx=8)
            box.insert("1.0", "\n".join(f"{cid} {name}".rstrip() for cid, name in channels.items()))
            boxes.append(box)

        def accept():
            try:
                key = discord_id(gid.get().strip())
                if key != old and key in self.servers:
                    raise ValueError("このサーバーIDは登録済みです。")
                updated = dict(self.servers)
                updated.pop(old, None)
                updated[key] = Server(label.get().strip(), *(channel_rows(box.get("1.0", "end")) for box in boxes))
                self.servers = load_servers({"DISCORD_SERVER_CHANNELS": dump_servers(updated)})
            except ValueError as exc:
                return messagebox.showerror("登録できません", str(exc), parent=dialog)
            self.refresh_servers()
            dialog.destroy()
        ttk.Button(dialog, text="反映", command=accept).pack(pady=8)
        dialog.grab_set()

    def refresh_files(self):
        self.listing.delete(0, "end")
        for name, rule in self.rules.items():
            self.listing.insert("end", f"{name}    {rule['path']}")

    def selected(self):
        index = self.listing.curselection()
        return list(self.rules)[index[0]] if index else None

    def edit_folder(self):
        name = self.selected()
        if name:
            self.folder_dialog(name)

    def remove_folder(self):
        name = self.selected()
        if name:
            del self.rules[name]
            self.refresh_files()

    def folder_dialog(self, old):
        dialog = tk.Toplevel(self.window)
        dialog.title("共有フォルダー")
        dialog.transient(self.window)
        rule = self.rules.get(old, {})
        fields = {}
        for i, (key, label, value) in enumerate((
            ("name", "登録名", old or ""), ("path", "フォルダー", rule.get("path", "")),
            ("description", "用途", rule.get("description", "")),
            ("keywords", "キーワード（カンマ区切り）", ", ".join(rule.get("keywords", []))),
            ("guild_id", "対象サーバー ID", rule.get("guild_id", str(next(iter(self.servers), "")))))):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky="w", padx=6, pady=4)
            fields[key] = tk.StringVar(value=value)
            ttk.Entry(dialog, textvariable=fields[key], width=44).grid(row=i, column=1)
        def browse():
            path = filedialog.askdirectory(parent=dialog, mustexist=True)
            if path:
                fields["path"].set(path)
        ttk.Button(dialog, text="参照", command=browse).grid(row=1, column=2)
        flags = {}
        for i, (key, label) in enumerate((("read", "閲覧"), ("edit", "所有者が編集"), ("sandbox", "Botが自主的に編集"))):
            flags[key] = tk.BooleanVar(value=rule.get(key, key == "read"))
            ttk.Checkbutton(dialog, text=label, variable=flags[key]).grid(row=5, column=i)
        def accept():
            name = fields["name"].get().strip()
            if name != old and name in self.rules:
                return messagebox.showerror("登録名", "同じ登録名があります。", parent=dialog)
            config = {key: var.get() for key, var in flags.items()}
            config.update(path=fields["path"].get().strip(), description=fields["description"].get(),
                          keywords=[v.strip() for v in fields["keywords"].get().split(",") if v.strip()])
            guild = fields["guild_id"].get().strip()
            if not guild.isascii() or not guild.isdecimal() or int(guild) < 1:
                return messagebox.showerror("サーバー ID", "半角数字で指定してください。", parent=dialog)
            config["guild_id"] = guild
            updated = {n: r for n, r in self.rules.items() if n != old}
            updated[name] = config
            try:
                SharedFiles(ROOT, rules=updated)
            except (ValueError, OSError) as exc:
                return messagebox.showerror("登録できません", str(exc), parent=dialog)
            self.rules = updated
            self.refresh_files()
            dialog.destroy()
        ttk.Button(dialog, text="設定に追加", command=accept).grid(row=6, column=1, pady=6)
        dialog.grab_set()

    def save(self):
        try:
            values = {k: v.get().strip() for k, v in self.fields.items()}
            values["DISCORD_SERVER_CHANNELS"] = dump_servers(self.servers)
            values["DISCORD_DM_ENABLED"] = "1" if self.dm.get() else "0"
            personality = self.personality.get("1.0", "end-1c")
            validate(values, personality, self.rules)
            with tempfile.TemporaryDirectory(dir=ROOT) as temp:
                staged = Path(temp)
                env = staged / ".env"
                if (ROOT / ".env").exists():
                    shutil.copyfile(ROOT / ".env", env)
                for key, value in values.items():
                    if key == "DISCORD_SERVER_CHANNELS":
                        # Keep literal dollar signs in labels through dotenv interpolation.
                        value = value.replace("$", r"\u0024")
                    set_key(env, key, value)
                (staged / "share.md").write_text(personality, encoding="utf8")
                (staged / "file_access.json").write_text(json.dumps(self.rules, ensure_ascii=False, indent=2), encoding="utf8")
                for filename in ("share.md", "file_access.json", ".env"):
                    os.replace(staged / filename, ROOT / filename)
            self.status.config(text="設定を保存しました。接続・フォルダー・自主創作の変更は再起動で反映します。")
            self.saved_form = self.form_state()
            self.websites.configure_servers(self.servers)
            preview_provider(int(self.window.wm_frame(), 16))
            return True
        except (OSError, ValueError) as exc:
            messagebox.showerror("設定を保存できません", str(exc))
            return False

    def apply(self):
        if self.save():
            self.action("Restart")

    def action(self, action):
        try:
            control(action)
            self.restart_until = monotonic() + 12 if action == "Restart" else 0
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("操作できません", str(exc))
        self.refresh()

    def refresh(self):
        try:
            self.startup.set(control("Check") == "enabled")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("自動起動設定を確認できません", str(exc))
        self.poll_versions()

    def poll_versions(self):
        if self.refresh_timer is not None:
            self.window.after_cancel(self.refresh_timer)
        if self.update_check is not None and self.update_check.done():
            newer = self.update_check.result()
            self.update_check = None
            if newer or newer is None:
                if newer:
                    self.release_button.configure(text=f"{newer} に更新", command=lambda: self.install_release(newer))
                else:
                    self.release_button.configure(text="更新を確認できませんでした（リリース一覧を開く）",
                                                  command=lambda: os.startfile(RELEASES))
                self.release_button.pack(before=self.status, anchor="w", pady=(0, 6))
        if not self.release and self.pending_version is None:
            self.pending_version = self.reader.submit(installed_version)
        if self.release or self.pending_version.done():
            if not self.release:
                installed = self.pending_version.result()
                self.pending_version = None
            running = running_version()
            if running == "停止中" and monotonic() < self.restart_until:
                running = "起動待ち"
            if not self.release:
                self.version.config(text=f"アプリ {installed}　／　稼働版 {running}")
            self.stop_button.configure(state="disabled" if running in ("停止中", "起動待ち") else "normal")
            self.show_tray.configure(state="disabled" if tray_visible() else "normal")
            status = {"停止中": "Botプロセスは停止中", "起動待ち": "Botを起動しています…",
                      "不明": "稼働版を確認できません"}
            label = status.get(running, "Botプロセスは起動中")
            notice = key_notice(ROOT / "data", dotenv_values(ROOT / ".env", interpolate=False).get("AI_PROVIDER", "openai"))
            self.status.config(text=f"{label}　／　{notice}" if notice else label)
            delay = 500 if running == "起動待ち" else 3000
        else:
            delay = 100
        self.refresh_timer = self.window.after(delay, self.poll_versions)

    def close(self):
        preview_provider(int(self.window.wm_frame(), 16))
        if self.refresh_timer is not None:
            self.window.after_cancel(self.refresh_timer)
        self.reader.shutdown(wait=False, cancel_futures=True)
        self.window.destroy()


if __name__ == "__main__":
    from atelier.windows_icon import init_process, setup_window
    from atelier.windows_instance import claim_settings, mark_settings
    if zip_version(ROOT):
        lock = update_lock(ROOT)
        if lock is None:
            raise SystemExit
        lock.close()
    start_tray()
    settings_instance = claim_settings()
    if settings_instance is None:
        raise SystemExit
    init_process()
    app = tk.Tk()
    app.withdraw()
    try:
        Settings(app)
        setup_window(app)
        app.deiconify()
        mark_settings(int(app.wm_frame(), 16))
        app.mainloop()
    except (OSError, ValueError) as exc:
        messagebox.showerror("起動できません", str(exc))
