# OpsNotes v0.5

ByteStash と Trilium Notes を Docker で動かしていましたが、他の作業と並行するとメモリ不足になりやすく、もっと軽量にコマンドとメモを管理できるツールが欲しくて作りました。
Docker Desktop も管理者権限もない、ロックダウンされた業務PCでも、uv があれば Python 実行環境ごと自動で揃って動きます。
管理者権限が必要な操作はありません。

管理画面は単独利用（`127.0.0.1` 限定）を前提にしており、必要なノートだけ LAN 内で閲覧専用の一時共有リンクを発行できます。

<p align="center">
  <img src="docs/images/terminal_banner.png" alt="OpsNotes Terminal Banner" width="850">
</p>

---

## 📸 画面イメージ

| コマンドスニペット管理 | Markdown ノート & draw.io 作図・挿入 |
| :---: | :---: |
| <img src="docs/images/web_ui_snippets.png" alt="スニペット一覧" width="460"> | <img src="docs/images/web_ui_notes.png" alt="ノート一覧・エディタ" width="460"> |

---

## 主な機能

**コマンドスニペット管理**
`{{TARGET_IP}}` のようなプレースホルダを書いておくと、コピー時に入力欄が出て値を埋め込める。よく使う変数はデフォルト値を登録可能。使用回数・お気に入り・ピン留めで並び替えできる。

**draw.io 作図・挿入**
ノート内から draw.io の日本語 UI をワンクリックで呼び出し、ネットワーク構成図やシステム図を直感的に作図・埋め込み可能。Cisco / AWS / Azure / GCP / Kubernetes などの公式シェイプに対応。作図結果は SVG として Markdown に即座に挿入され、後からいつでもキャンバスで再編集できる。[diagrams.net](https://www.diagrams.net/) が公式提供する埋め込み API を使用しています。

**Markdown ノート**
Split-View のライブプレビュー、500ms 間隔の自動保存、文字色・マーカーのリッチエディタ、リスト自動継続、ブロック単位の双方向スクロールシンクロ（SVG / draw.io コード中はプレビューを図の位置にホールド）に対応。「開く」から `.md` / `.txt` / `.csv`（自動で Markdown テーブル変換）を読み込んで DB に追加できる。「出力」メニューから **PDF / Markdown / PNG / JSON**（画像同梱・他環境へ追記インポート可）の 4 形式で書き出し可能。障害対応ノートはワンクリックでポストモーテムに展開でき、TF-IDF で内容の近いノートをサイドバーに自動表示する。

**ひな形（テンプレート）管理**
標準ひな形（インシデント初動ログ / ポストモーテム / 作業手順書）に加え、独自のカスタムひな形を自由に追加・編集・削除可能。いま開いているノートからのひな形化や、`{{DATE}}`・`{{TIME}}` の自動展開にも対応。

**一時共有リンク（LAN 内・閲覧専用）**
ノート単位で有効期限付き（1時間 / 24時間 / 7日間 / 手動停止まで）のランダムトークン URL（`http://<プライベートIP>:8420/share/<token>`）を発行可能。リンクを知っている同じネットワーク内の相手に閲覧専用ページ（画像・draw.io 構成図・PDF 印刷対応）だけを安全に共有でき、いつでもワンクリックで共有停止できる。

**画面・操作性**
サイドバーとノート一覧はリサイズ・折りたたみ可能。Ctrl+K で全文検索（SQLite FTS5）。VS Code 風のテーマを複数搭載し、`styles/` に CSS を置くだけでカスタムテーマも追加できる。

**データ保全**
SQLite の WAL モードでノート・スニペット・画像・カスタムひな形を単一ファイル管理。世代管理バックアップ（1〜100世代、既定20）とワンクリックのロールバックに対応し、ロールバック前には直前の状態を自動退避する。全データの JSON エクスポート / 追記インポートも可能。

---

## 🎨 テーマ

VS Code Light+ をデフォルトとし、ダーク・ライト合わせて 8 種類のビルトインテーマと、`styles/` に CSS を配置するだけで追加できるカスタムテーマ（3 種類同梱）に対応しています。

### ビルトインテーマ

| VS Code Dark+ | VS Code Light+ |
| :---: | :---: |
| <img src="docs/images/theme_vscode_dark.png" alt="VS Code Dark+" width="460"> | <img src="docs/images/theme_vscode_light.png" alt="VS Code Light+" width="460"> |

| Catppuccin Mocha | Catppuccin Latte |
| :---: | :---: |
| <img src="docs/images/theme_catppuccin_mocha.png" alt="Catppuccin Mocha" width="460"> | <img src="docs/images/theme_catppuccin_latte.png" alt="Catppuccin Latte" width="460"> |

| Ayu Dark | Ayu Light |
| :---: | :---: |
| <img src="docs/images/theme_ayu_dark.png" alt="Ayu Dark" width="460"> | <img src="docs/images/theme_ayu_light.png" alt="Ayu Light" width="460"> |

| Ayu Mirage | Monokai |
| :---: | :---: |
| <img src="docs/images/theme_ayu_mirage.png" alt="Ayu Mirage" width="460"> | <img src="docs/images/theme_monokai_ristretto.png" alt="Monokai" width="460"> |

### カスタムテーマ（同梱）

| Dark Terminal | Kawaii Pop | Minimal |
| :---: | :---: | :---: |
| <img src="docs/images/theme_dark_terminal.png" alt="Dark Terminal" width="300"> | <img src="docs/images/theme_kawaii.png" alt="Kawaii Pop" width="300"> | <img src="docs/images/theme_minimal.png" alt="Minimal" width="300"> |

> テーマ配色は各プロジェクト（[Catppuccin](https://github.com/catppuccin/catppuccin)・[Ayu](https://github.com/ayu-theme/ayu-colors)・Monokai）のカラースキームを参考に実装しています。

---

## セキュリティと動作前提

OpsNotes は自分のPC（`127.0.0.1`）で単独利用する前提のツールで、ログイン認証はありません。LAN 内の一時共有リンクを他PCから閲覧できるよう既定で `0.0.0.0` で待ち受けますが、ミドルウェアにより以下の厳格なアクセス制御を行っています。

- **管理画面・全 API**：`127.0.0.1` / `::1`（自PC）からの接続のみ許可（`X-Forwarded-For` 等の偽装ヘッダーは無視し、TCP 接続元 IP のみで判定）
- **外部 IP（LAN 内の他PC）**：有効な一時共有リンクの閲覧専用ページ（`GET /share/<token>`）と、そのノート本文が参照している画像のみ許可。その他の全画面・API（`/`, `/api/*`, `/docs` 等）および GET 以外の全メソッドは **`403 Forbidden`** で遮断
- **トークン保護**：`secrets.token_urlsafe(24)`（192bit 乱数）で発行し、期限切れ・手動停止・元ノート削除（`ON DELETE CASCADE`）で即時失効
- **XSS / 越境アクセス対策**：CORS 全許可なし、Markdown/SVG プレビューの DOMPurify サニタイズ、draw.io postMessage の送信元検証、画像アップロードの 10MB 上限・SVG 除外
- **セキュリティヘッダー**：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、共有ページの `Cache-Control: no-store` を付与
- ※ 通信は平文 HTTP のため、パスワードや秘密鍵を含むノートは共有リンクを発行しない運用を推奨します。

---

## 🚀 クイックスタート

必要なのは [uv](https://docs.astral.sh/uv/) だけです。**Python のインストールも `pip install` も不要**です。uv が適切なバージョンの Python を自動で取得し、依存ライブラリを解決します。

### 1. uv をインストール

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 2. 起動

```bash
uv run --with-requirements requirements.txt server.py
```

ブラウザで `http://127.0.0.1:8420` にアクセスしてください。

初回はPythonと依存ライブラリの取得が走りますが、2回目以降はキャッシュが効いて数秒で起動します。プロジェクト内に `.venv` は作られず、uv のキャッシュ領域で完結します。

> **補足**: システムに Python が入っていても、uv は自身が管理する Python（`~/.local/share/uv/python/`）を使うため、環境を汚しません。特定バージョンで動かしたい場合は `--python 3.11` のように指定できます。

---

## 🔧 設定（環境変数）

常駐時の挙動は環境変数で制御します。すべて省略可能です。

| 変数 | 既定値 | 説明 |
| :--- | :--- | :--- |
| `OPSNOTES_HOST` | `0.0.0.0` | 待ち受けアドレス（管理画面は `127.0.0.1` 限定、共有リンクのみ LAN 公開。完全ローカル限定にする場合は `127.0.0.1`） |
| `OPSNOTES_PORT` | `8420` | 待ち受けポート |
| `OPSNOTES_SHARE_HOST` | (自動検出) | 共有リンクに埋め込むプライベート IP / ホスト名を手動指定する場合に設定 |
| `OPSNOTES_OPEN_BROWSER` | exe時 `1` / 通常 `0` | `1` で起動時に自動でブラウザを開く（二重起動時は既存画面のみ開く） |
| `OPSNOTES_RELOAD` | `0` | `1` でソース変更時の自動リロードを有効化（開発用） |
| `OPSNOTES_LOG_FILE` | (未設定) | 指定するとログをファイルへ出力（5MB×3世代でローテーション。ウィンドウレス exe 時は自動で `data/opsnotes.log`） |
| `OPSNOTES_BANNER` | `1` | `0` で起動時の ASCII アートバナー出力を無効化 |
| `OPSNOTES_BANNER_FONT` | `ansi_shadow` | バナーのフォント名（`ansi_shadow`, `speed`, `slant`, `doom` 等） |
| `OPSNOTES_BANNER_THEME` | `emerald` | バナーのカラーテーマ（`emerald`, `cyberpunk`, `sunset`, `ocean`, `matrix`） |

`.env.example` を `.env` にコピーして書き換えれば、起動のたびにシェルで指定しなくても反映されます（`.env` は git 管理外）。シェルで直接指定した場合はそちらが優先されます。

`OPSNOTES_RELOAD=1` はファイル監視の常駐プロセスが増えCPUを消費し続けるため、常駐運用では有効にしないでください。

---

## 📦 Windows 用スタンドアロン exe ビルド（タスクトレイ常駐）

Python や uv を入れていない Windows PC でもダブルクリック起動できるフォルダ形式（`--onedir` / `--noconsole`）の `OpsNotes.exe` をビルドできます。

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

ビルドが完了すると `dist\OpsNotes\` に以下が生成されます。

- `OpsNotes.exe`：ON ロゴアイコン付き実行ファイル。起動すると黒いターミナル画面を出さずにタスクトレイへ常駐し、自動でブラウザを開きます（トレイ右クリックから「OpsNotes を開く」「終了」が可能）。
- `styles/`：カスタム CSS テーマ追加用フォルダ。
- `data/`：初回起動時に `OpsNotes.exe` と同じフォルダへ自動作成され、`opsnotes.db`・自動バックアップ・`opsnotes.log` が保存されます。既存の DB を引き継ぐ場合は `data\opsnotes.db` をコピーしてください。

---

## ⏰ Windows で常駐させる（タスクスケジューラ）

ログオンのたびに自動起動し、コンソール画面を出さずにバックグラウンドで動かす手順です。Docker は不要で、管理者権限も要りません。

### 1. セットアップ（初回のみ）

```powershell
# uv のインストール（未導入の場合）
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# プロジェクトのフォルダへ移動
cd C:\opsnotes

# 仮想環境の作成（Python 本体も uv が自動取得します）
uv venv --python 3.11
uv pip install -r requirements.txt

# ログの出力先を指定（絶対パスで指定してください）
setx OPSNOTES_LOG_FILE "C:\opsnotes\logs\opsnotes.log"
```

`setx` の設定を反映させるため、一度 PowerShell を開き直してください。

### 2. タスクとして登録

`pythonw.exe` はコンソール画面を持たない Python です。これを使うことで黒い窓が出ません。

```powershell
schtasks /create /TN "OpsNotes" /SC ONLOGON /RL LIMITED /F ^
  /TR "\"C:\opsnotes\.venv\Scripts\pythonw.exe\" \"C:\opsnotes\server.py\""
```

パスは実際の配置場所に読み替えてください。`server.py` を**絶対パスで渡すことが重要**です（タスクスケジューラは作業ディレクトリを指定できないため）。

### 3. 異常終了時の自動復旧を設定

`schtasks` コマンドでは設定できないため、GUI で行います。

1. 「タスク スケジューラ」を開き、登録した **OpsNotes** を右クリック →「プロパティ」
2. **「設定」タブ** を開く
3. 「タスクが失敗した場合の再起動間隔」に **1 分**、「再起動試行回数」に **3 回** を設定
4. 「タスクを停止するまでの時間」の**チェックを外す**（常駐させるため）

### 4. 動作確認

```powershell
# 今すぐ起動
schtasks /run /TN "OpsNotes"

# 状態の確認
schtasks /query /TN "OpsNotes" /V /FO LIST | findstr /C:"状態" /C:"前回の結果"

# ヘルスチェック（{"status":"ok"} が返れば正常）
curl http://127.0.0.1:8420/api/health
```

ブラウザで `http://127.0.0.1:8420` を開けば利用できます。

### 5. ログの確認

```powershell
Get-Content C:\opsnotes\logs\opsnotes.log -Tail 20 -Wait
```

コンソールが出ないため、動作状況の確認はこのログが頼りになります。起動に失敗する場合もここに記録されます。

### 6. 停止・削除

```powershell
schtasks /end /TN "OpsNotes"      # 停止
schtasks /delete /TN "OpsNotes" /F # タスクごと削除
```

### 補足: 応答しなくなった場合の検知

タスクスケジューラはプロセスの生死しか見ないため、「起動しているが応答しない」状態は検知できません。必要であれば、`/api/health` を定期的に確認して異常時に再起動するタスクを別途登録してください。

```powershell
# 5分ごとにヘルスチェックし、失敗したらタスクを再起動する例
schtasks /create /TN "OpsNotes-Watchdog" /SC MINUTE /MO 5 /RL LIMITED /F ^
  /TR "powershell -WindowStyle Hidden -Command \"try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 http://127.0.0.1:8420/api/health | Out-Null } catch { schtasks /end /TN 'OpsNotes'; Start-Sleep 2; schtasks /run /TN 'OpsNotes' }\""
```

---

## 🖥️ デスクトップアプリ風に起動する方法（PWAライク）
Google Chrome または Microsoft Edge で `http://127.0.0.1:8420` を開いた状態で：
- **Edge の場合**: 画面右上のメニュー「...」→「アプリ」→「OpsNotes をアプリとしてインストール」
- **Chrome の場合**: 画面右上のメニュー「...」→「保存して共有」→「ページをアプリとしてインストール」

これでタスクバーにピン留めでき、アドレスバーのない独立したデスクトップウィンドウとして快適に利用できます。

---

## 📂 ディレクトリ構成
```
OpsNotes/
├── server.py              # FastAPI バックエンド、IPアクセス制御、一時共有、タスクトレイ常駐
├── database.py            # SQLite FTS5、画像/共有リンク/ひな形管理、データ保全・ロールバック
├── similarity.py          # TF-IDF 関連ノート推薦エンジン
├── build_exe.ps1          # Windows スタンドアロン exe ビルドスクリプト (PyInstaller)
├── requirements.txt       # 依存ライブラリ (fastapi, uvicorn, python-dotenv, pyfiglet)
├── README.md              # 仕様書 & 利用ガイド
├── docs/                  # ドキュメントアセット
│   └── images/            # README掲載用スクリーンショット
├── data/                  # データベース保管ディレクトリ
│   ├── opsnotes.db        # メインSQLiteデータベース (WAL)
│   └── backups/           # 自動バックアップ (.db)
├── styles/                # カスタムテーマCSS格納ディレクトリ
│   ├── dark-terminal.css
│   ├── kawaii.css
│   └── minimal.css
└── static/
    ├── index.html         # メインSPA UI (v0.5)
    ├── favicon.ico        # ON ロゴアイコン (exe / ブラウザタブ共用)
    ├── favicon.png        # ON ロゴ PNG (タスクトレイ / ファビコン)
    ├── css/
    │   ├── theme.css      # テーマカラーパレット定義
    │   └── style.css      # UIスタイル・レイアウト・アニメーション
    └── js/
        ├── app.js         # メインエントリーポイント & ペインリサイズ制御
        ├── api.js         # REST API通信クライアント
        ├── themes.js      # テーマ切り替えマネージャー
        ├── snippets.js    # スニペットカード＆パラメータ置換
        ├── notes.js       # Markdownノート・ファイル読込・4形式出力・スクロール同期・一時共有・カスタムひな形
        ├── drawio.js      # draw.io 連携 & SVG埋め込み・サニタイズ
        ├── search.js      # Ctrl+K 全文検索モーダル
        └── backup.js      # データ保全・世代数設定・ロールバック制御
```
