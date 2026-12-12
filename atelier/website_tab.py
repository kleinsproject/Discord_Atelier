"""Settings page for per-server web references."""

import re
import tkinter as tk
from tkinter import messagebox, ttk


from atelier.websites import COMMON, WebsiteBook


class WebsiteTab(ttk.Frame):
    def __init__(self, tabs, root, servers):
        super().__init__(tabs, padding=12)
        self.root = root
        ttk.Label(self, text="調べものに使うサイトを全サーバー共通または個別に登録します。DMには共有しません。").pack(anchor="w")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=6)
        ttk.Label(bar, text="登録先").pack(side="left")
        self.server = ttk.Combobox(bar, state="readonly")
        self.server.pack(side="left", fill="x", expand=True, padx=6)
        self.server.bind("<<ComboboxSelected>>", lambda _: self.reload())
        ttk.Button(bar, text="再読み込み", command=self.reload).pack(side="left")
        self.listing = ttk.Treeview(self, columns=("note", "url"), show="headings", height=6, selectmode="browse")
        for key, label, width in (("note", "説明", 300), ("url", "URL", 270)):
            self.listing.heading(key, text=label)
            self.listing.column(key, width=width)
        self.listing.pack(fill="both", expand=True)
        self.listing.bind("<<TreeviewSelect>>", lambda _: self.select())
        self.listing.bind("<Double-1>", lambda e: self.edit(self.selected()) if self.listing.identify_row(e.y) else None)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=6)
        self.add = ttk.Button(bar, text="追加", command=lambda: self.edit(None))
        self.change = ttk.Button(bar, text="編集", command=lambda: self.edit(self.selected()))
        self.remove = ttk.Button(bar, text="削除", command=self.delete)
        for button in (self.add, self.change, self.remove):
            button.pack(side="left", padx=(0, 5))
        self.status = ttk.Label(self, wraplength=570)
        self.status.pack(anchor="w")
        self.configure_servers(servers)

    def configure_servers(self, servers):
        index = self.server.current()
        current = self.server_ids[index] if index >= 0 else None
        self.server_ids = [COMMON, *servers]
        names = ["全サーバー共通"] + [f"{s.label}  {gid}".strip() for gid, s in servers.items()]
        self.server.configure(values=names)
        self.server.current(self.server_ids.index(current) if current in self.server_ids else int(bool(servers)))
        self.reload()

    def reload(self):
        self.listing.delete(*self.listing.get_children())
        self.book = None
        index = self.server.current()
        info = "「サーバー・DM」でサーバーを登録して保存してください。"
        if index >= 0:
            try:
                self.book = WebsiteBook(self.root / "data", self.server_ids[index])
                for i, page in enumerate(self.book.pages):
                    self.listing.insert("", "end", iid=str(i), values=(page.note.split("\n")[0], page.url))
                info = ("今後参加するサーバーも含め、すべてのサーバーの回答に使います。"
                        if self.server_ids[index] == COMMON else
                        "共通のサイトも使えます。同じURLがある場合、このサーバーの説明を優先します。")
                info += "変更はすぐに保存されます。"
            except (OSError, ValueError) as exc:
                info = f"ページ一覧を開けません。{exc}"
        self.status.configure(text=info)
        self.add.configure(state="normal" if self.book else "disabled")
        self.select()

    def selected(self):
        selected = self.listing.selection()
        return self.book.pages[int(selected[0])] if selected and self.book else None

    def select(self):
        state = "normal" if self.selected() else "disabled"
        self.change.configure(state=state)
        self.remove.configure(state=state)

    def delete(self):
        page = self.selected()
        if page and messagebox.askyesno("ページを削除", f"この説明とURLを登録から削除しますか？\n\n{page.note}\n{page.url}", parent=self):
            try:
                self.book.save(page)
                self.reload()
            except (OSError, ValueError) as exc:
                messagebox.showerror("削除できません", str(exc), parent=self)

    def edit(self, page):
        dialog = tk.Toplevel(self)
        dialog.title("ページを編集" if page else "ページを追加")
        dialog.transient(self.winfo_toplevel())
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="説明　どんなときに使うページか、Botに伝えましょう。").pack(anchor="w")
        note = tk.Text(body, width=64, height=6, wrap="word", undo=True)
        note.pack(fill="both", expand=True, pady=6)
        ttk.Label(body, text="URL　固定のページはそのまま貼り付けてください。").pack(anchor="w")
        url = ttk.Entry(body, exportselection=False)
        url.pack(fill="x", pady=6)
        if page:
            note.insert("1.0", page.note)
            url.insert(0, page.url)
        helper = ttk.LabelFrame(body, text="検索語などを入れ替える場合", padding=8)
        helper.pack(fill="x", pady=6)
        ttk.Label(helper, text="URLの中で変えたい部分を選び、変数名を付けます。何度でも追加できます。").pack(anchor="w")
        bar = ttk.Frame(helper)
        bar.pack(fill="x", pady=5)
        ttk.Label(bar, text="変数名").pack(side="left")
        variable = ttk.Entry(bar, width=16)
        variable.insert(0, "term")
        variable.pack(side="left", padx=6)

        def insert():
            key = variable.get().strip()
            if not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", key):
                return messagebox.showerror("変数名", "英字から始め、半角英数字と _ を使ってください。", parent=dialog)
            if not url.selection_present():
                return messagebox.showinfo("URL", "URLの中で置き換えたい文字を選択してください。", parent=dialog)
            start = url.index("sel.first")
            url.delete(start, "sel.last")
            url.insert(start, "{" + key + "}")
            url.focus_set()
            url.icursor(start + len(key) + 2)
            url.xview(start)

        ttk.Button(bar, text="選択範囲を変数にする", command=insert).pack(side="left")
        ttk.Label(helper, text="例　https://ja.wikipedia.org/wiki/{term}\n説明には「{term} に日本語の記事名を入れる」のように書けます。").pack(anchor="w")

        def save():
            try:
                self.book.save(page, note.get("1.0", "end-1c"), url.get())
            except (OSError, ValueError) as exc:
                return messagebox.showerror("保存できません", str(exc), parent=dialog)
            dialog.destroy()
            self.reload()

        ttk.Button(body, text="ページを保存", command=save).pack(side="right")
        ttk.Button(body, text="キャンセル", command=dialog.destroy).pack(side="right", padx=6)
        dialog.grab_set()
        note.focus_set()
