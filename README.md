# Discord Atelier

Discord Atelierは、自分のWindows PCでDiscordの会話Botを動かすアプリです。Botごとに名前や話し方を設定でき、会話の中で過去の投稿や共有フォルダーの資料を探せます。

## セットアップ

1. WindowsにPython 3.11以降をインストールします。Python LauncherとTcl/Tkも必要です。
2. [Discord Developer Portal](https://discord.com/developers/applications)で自分のBotを作成し、Botトークンを用意します。名前での呼びかけや会話履歴を使うには、Botの設定で `Message Content Intent` を有効にしてください。
3. `Guild Install` のスコープに `bot` を追加し、インストールリンクからサーバーに招待します。使いたいチャンネルで閲覧・送信・履歴の閲覧・リアクションの追加を許可してください。
4. 配布ZIPを展開し、`Atelier.cmd` をダブルクリックします。初回は必要なパッケージをダウンロードします。
5. 「接続・利用設定」にBotトークン、OpenAIのAPIキー、サーバーID、チャンネルIDを入力し、「保存して起動・再起動」を押します。「利用者 ID」を空欄にすると、指定チャンネルの全員が使えます。

## 使い方

チャンネルでBotにメンションするか、「Botの名前、前に出た企画案を探して」のように話しかけてください。Botは同じチャンネルに返信します。メンションがなくても、Botは会話に加わるかどうかを判断します。この機能を止めたいときは、設定画面で「1日の返信判定上限」を0にしてください。

「人格」でBotの話し方を、「共有フォルダー」で資料の場所と読み書きの権限を設定できます。「Botが自主的に編集」を選んだフォルダーには、Botが自分でメモを書きます。回答に使う投稿や資料の本文はOpenAI APIに送信されるため、共有フォルダーにはチャンネルの参加者に見せてよい資料を置いてください。

設定画面を閉じてもBotは動き続けます。「ログオン時に起動」を選ぶと、次回からWindowsへのサインイン時に起動します。停止・再起動やAPI予算の残量確認には通知領域のAtelierアイコンを使います。残量はこのBotの使用量から計算した推定値です。

## 開発

セットアップ後、PowerShellで次のコマンドを実行できます。変更を提案するときは、プルリクエストに動作確認の内容を添えてください。

```powershell
.\.venv\Scripts\python.exe -m unittest -v
.\scripts\package-app.ps1
```

配布用ZIPは `build/Discord-Atelier.zip` に生成されます。
