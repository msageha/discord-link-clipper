# discord-link-clipper

[![CI](https://github.com/msageha/discord-link-clipper/actions/workflows/ci.yaml/badge.svg?event=pull_request)](https://github.com/msageha/discord-link-clipper/actions/workflows/ci.yaml)

Discord のテキストチャンネルに投稿されたリンクの内容を取り出して要約し、Obsidian の vault に 1 リンク 1 ノートの Markdown で保存する bot です。vault を iCloud Drive に置けば、iPhone を含むほかの端末の Obsidian から読めます。

| リンク                                     | 取り出す内容                                               |
| ------------------------------------------ | ---------------------------------------------------------- |
| X (x.com・twitter.com・fxtwitter.com など) | 投稿の本文・引用元・画像。動画があれば音声を文字起こしする |
| TikTok                                     | 説明文と、動画の音声の文字起こし                           |
| それ以外 (zenn.dev・テックブログなど)      | 記事の本文・タイトル・著者・公開日                         |

要約は Claude Code (`claude -p`) が、ログイン済みのサブスクリプションで行います。文字起こしは mlx-whisper を使い、Mac の上で動かします。

## 必要なもの

- Apple Silicon の Mac で、ログインしたまま動き続けるもの
- [mise](https://mise.jdx.dev/)
- Claude Code (`claude` が PATH にあり、ログイン済み)
- iCloud Drive を有効にし、Obsidian の vault を iCloud Drive に置いていること

## セットアップ

1. [Discord Developer Portal](https://discord.com/developers/applications) で application を作り、Bot の設定で **Message Content Intent** を有効にして token を発行します。
2. OAuth2 の URL Generator で scope に `bot` を選び、権限に View Channels・Read Message History・Send Messages・Add Reactions を付けた URL から、bot を自分の server に招待します。private チャンネルでは、チャンネルの権限設定に bot を追加します。
3. ツールと依存を入れ、token を Keychain に保存します (token は入力を伏せたプロンプトで聞かれます)。`mise install` は、`mise.lock` に固定した版のツールを入れ、git hook の登録と `uv sync` も行います。

   ```sh
   mise trust
   mise install
   mise exec -- fnox set DISCORD_BOT_TOKEN
   ```

4. リポジトリの直下に `mise.local.toml` を作り、取り込むチャンネルの ID (Discord の開発者モードで、チャンネルを右クリックして「ID をコピー」) と、ノートの保存先を書きます。保存先は bot 専用のフォルダにし、先に作っておきます。bot は、投稿されたリンクと同じ投稿・記事を指すノート (frontmatter の `url` で判定します) を丸ごと書き換えるので、手書きのノートは置かないでください。

   ```toml
   [env]
   DISCORD_CHANNEL_ID = "<channel-id>"
   NOTES_DIR = "/Users/<user>/Library/Mobile Documents/iCloud~md~obsidian/Documents/<vault>/Clippings"
   ```

5. 手前で起動して動きを確かめ、Ctrl-C で止めます。初回の文字起こしでは、whisper のモデル (約 1.6 GB) をダウンロードします。

   ```sh
   mise run start
   ```

6. ログイン中は常に動くよう、launchd に登録します。ログは `~/Library/Logs/discord-link-clipper.log` に出ます。登録を外すときは `mise run uninstall-agent` を実行します。

   ```sh
   mise run install-agent
   ```

## 使い方

チャンネルにリンクを投稿すると、bot が元のメッセージにリアクションを付けます。

- ⏳: 取り込み中
- ✅: メッセージのすべてのリンクをノートに保存した
- ❌: 取り込めなかったリンクがある。bot が理由を返信する

❌ のメッセージに 🔁 のリアクションを付けると、そのメッセージを取り込み直します。✅ のメッセージに付けると、ノートを作り直します。同じ URL のノートが既にあれば、新しいノートは作らずにそのノートを置き換えます。

bot が止まっていた間に投稿されたメッセージは、次の起動時に取り込みます。最初の起動では、チャンネルの過去のメッセージもすべて取り込みます。

## ノートの形式

ファイル名は `<投稿日> <要約のタイトル>.md` です。frontmatter に `title`・`source` (`x` / `tiktok` / `article`)・`url`・`author`・`published`・`clipped`・`discord` (元のメッセージへのリンク)・`tags` を持ち、本文には要約・要点と、元の本文・文字起こし (折りたたみ) が入ります。タグは、保存先の既存のノートで使われているタグを優先して付けます。

## 制約

- X の投稿は、非公式の [FxTwitter API](https://docs.fxembed.com/) から取得します。FxTwitter が止まっている間は ❌ になるので、復旧後に 🔁 で取り込み直してください。
- 長い記事・文字起こしは、先頭の 5 万文字だけを要約に使います。ノートには全文を残します。
- 要約は普段の Claude Code と同じ利用上限を消費します。
- 記事が指定する画像 (og:image) は、ノートを開いた端末が任意の宛先を読み込まないよう、ノートに埋め込みません。
- 記事の取得は公開アドレスの宛先に限ります。LAN 内やループバックのアドレスを指す URL・リダイレクトは ❌ になります。TikTok の動画と短縮 URL の転送は yt-dlp が TikTok の応答に従って取得するので、この検査の対象外です。
- TikTok は、yt-dlp が対応する形の URL (`www.tiktok.com/@<user>/video/<id>`・`vm.tiktok.com`・`vt.tiktok.com`・`www.tiktok.com/t/<code>` など) だけを取り込みます。

## 開発

[dope-corp/template](https://github.com/dope-corp/template) の構成 (mise・fnox・prek の git hook・CI・Renovate・Claude Code) に、Python の検査を足しています。hook・CI・Renovate・Claude Code の詳細は template の README にあり、ここにはこのリポジトリで違う点だけを書きます。

| 対象     | このリポジトリでの扱い                                                                                                                                                                                                                                                  |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python   | uv が `.python-version` の版を入れ、依存を `uv.lock` で固定する。`pyproject.toml` の `exclude-newer` で、公開から 7 日未満の版は解決に使わない                                                                                                                          |
| git hook | template の hook に、ruff による import の並べ替えと整形 (commit するファイルだけ) と、`mise run lint` (ruff・ty。Python・`pyproject.toml`・`uv.lock` の変更時) を足す                                                                                                  |
| CI       | template と同じ `prek`・`actions-lint / zizmor`・`actions-lint / arbitre`・`gitleaks / gitleaks`・`pr-title / pr-title`。`prek` job が `mise run lint` も実行するので、`verify` job は置かない                                                                          |
| Renovate | [msageha/.github の preset](https://github.com/msageha/.github/blob/main/renovate-preset.json) に、`uv.lock` の間接依存を更新する `lockFileMaintenance` (CI が通れば自動 merge) を足す。`.python-version` は依存の wheel の対応を確かめてから手で上げるので、更新しない |
| secret   | `DISCORD_BOT_TOKEN` だけを fnox の keychain provider で macOS の Keychain に置く。template の fnox daemon は使わない                                                                                                                                                    |

## GitHub リポジトリ設定

個人アカウントのリポジトリです。template の README では organization が担う設定を、このリポジトリに直接行っています。

| 設定              | 内容                                                                                                                                                                                                                                                                                           |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| merge 方式        | squash のみ・commit title は PR タイトル・merge 後にブランチを削除・wiki 無効                                                                                                                                                                                                                  |
| Actions の許可    | GitHub 公式・verified creator と `jdx/mise-action@*`・`anthropics/claude-code-action@*`・msageha/.github の reusable workflow だけ。SHA pin を必須にする                                                                                                                                       |
| Actions の権限    | `GITHUB_TOKEN` の既定は読み取りだけ。`GITHUB_TOKEN` による PR の作成・承認を禁止する                                                                                                                                                                                                           |
| Dependabot alerts | 有効にする。Renovate の脆弱性の更新は、この alert から作られる                                                                                                                                                                                                                                 |
| GitHub App        | Renovate と Claude をこのリポジトリに入れる (それぞれの App の設定の Repository access で追加する)                                                                                                                                                                                             |
| issue・PR の雛形  | アカウントの既定 ([msageha/.github](https://github.com/msageha/.github)) を使う                                                                                                                                                                                                                |
| secret            | `CLAUDE_CODE_OAUTH_TOKEN` をリポジトリの secret にする (下のコマンド)                                                                                                                                                                                                                          |
| main の保護       | ruleset「Protect main」で、変更を PR の squash merge に限り、`prek`・`actions-lint / zizmor`・`actions-lint / arbitre`・`gitleaks / gitleaks`・`pr-title / pr-title` の成功を必須にする。リポジトリの管理者は、PR の merge に限って条件を bypass できる。main への commit は git hook も止める |
| secret の検出     | secret scanning と push protection を有効にする。commit 時の hook と CI の gitleaks でも検出する                                                                                                                                                                                               |
| 脆弱性の報告      | private vulnerability reporting を有効にし、公開の issue を使わずに報告を受ける                                                                                                                                                                                                                |

```sh
claude setup-token
gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo msageha/discord-link-clipper
```

`claude setup-token` の token は発行から 1 年で失効するので、失効する前に発行し直して secret を更新します。

## ライセンス

Copyright (C) 2026 Mizuki Sango (msageha)

[AGPL-3.0-only](LICENSE) で公開しています。配布するときは、著作権表示を残し、受け取る人にソースコードを同じライセンスで提供する必要があります。改変版をネットワーク越しに使わせるときも、使う人にソースコードを同じように提供する必要があります。

## タスク

`mise run <task>` で実行します。一覧は `mise.toml` の `[tasks]` から hook が生成します。

<!-- dprint-ignore-start -->
<!-- mise-tasks -->
## `docs`

- **Usage:** `docs`

README.md のタスク一覧を mise.toml から生成し直す

## `format`

- **Usage:** `format`

Python のソースを整形し、import を並べ替える

## `install-agent`

- **Usage:** `install-agent`

ログイン中に bot を常駐させる launchd の agent を登録し、(再) 起動する

## `lint`

- **Usage:** `lint`

Python の lint・整形・型を検査する

## `pre-commit`

- **Usage:** `pre-commit`

全ファイルに pre-commit の hook を実行する (CI の prek job と同じ検査)

## `start`

- **Usage:** `start`

bot を手前で起動する

## `uninstall-agent`

- **Usage:** `uninstall-agent`

launchd の agent を止めて登録を外す
<!-- /mise-tasks -->
<!-- dprint-ignore-end -->
