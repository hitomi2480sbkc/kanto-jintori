# 関東1都6県 リアル陣取り合戦システム

関東1都6県の全346市区町村（政令指定都市は行政区単位、東京都島嶼部は除外）を対象とした、3人×2チーム対抗のリアルタイム陣取り合戦Webシステムおよびクエスト難易度設計用データ分析ツールです。

- **開催時間**: 08:30〜20:30（管理人画面から変更可能）
- **スタート地**: たまプラーザ駅（地図上にピン表示）
- **勝敗条件**: 獲得した市区町村の総面積（km²）＋ミッションボーナス面積
- **クラウド常時稼働対応**: **Render.com（無料）＋ PostgreSQL（無料）** でPC電源OFFでも24時間稼働し、獲得陣地・クエスト・証拠写真まですべてデータベースに永続保存されます。

---

## 1. PCなしで動かす手順（Render.com 無料プラン＋PostgreSQL）

`render.yaml`（Render Blueprint）が同梱されているため、**WebサーバーとPostgreSQLデータベースをまとめて1クリックで構築**できます。Gitコマンドも不要です。

### ステップ1: GitHubにフォルダをアップロードする
1. [GitHub](https://github.com/) にログインし、右上の **「+」→「New repository」** をクリックして新しいリポジトリ（例: `kanto-jintori`、PrivateでもOK）を作成します。
2. 作成直後の画面で **「uploading an existing file」** をクリックします。
3. このフォルダ（`陣取り合戦`）の中身をドラッグ＆ドロップして **「Commit changes」** を押します。
   - ※ `.env` や `data/game.db` はアップロード不要です（アップロードしても `.gitignore` に記載されています）。
   - ※ `app/`, `data/kanto_municipalities.geojson`, `data/municipalities_master.csv`, `static/`, `scripts/`, `requirements.txt`, `render.yaml` が含まれていればOKです。

### ステップ2: Render で 1クリック構築（Blueprint）
1. [Render.com](https://render.com/) にGitHubアカウントで無料ログインします。
2. 右上の **「New +」→「Blueprint」** をクリックし、ステップ1で作った `kanto-jintori` リポジトリを選択します。
3. `render.yaml` が自動認識され、以下2つが同時に作成されます：
   - **Web Service**: `kanto-jintori`（無料プラン）
   - **PostgreSQL**: `kanto-jintori-db`（無料プラン・`DATABASE_URL` 自動接続済み）
4. **「Apply」** を押して2〜3分待つと、専用URL（例: `https://kanto-jintori.onrender.com`）が発行されます！

### ステップ3: パスワード・PINの変更（本番前）
Renderの `kanto-jintori` 画面 → **「Environment」** タブから以下を好きな値に変更して保存します：
- `ADMIN_PASSWORD`（初期値: `admin1234`）
- `TEAM_A_PIN`（初期値: `1111`）
- `TEAM_B_PIN`（初期値: `2222`）

### ステップ4: 当日のスリープ防止（おすすめ・無料）
Render無料プランは15分間アクセスがないとスリープします。ゲーム当日（08:30〜20:30）を完全無停止にするには、無料の [UptimeRobot](https://uptimerobot.com/) で以下URLに **5分おき監視（HTTP Monitor）** を1件登録しておくと、1日中スリープせず即座に反応します：
```
https://あなたのURL.onrender.com/health
```

---

## 2. Google Maps API で「土曜8:30たまプラーザ発」の実測所要時間を取得する

初期状態では全346市区町村の正確な面積（国土数値情報ベース）と推定所要時間が入っていますが、Google Maps Directions API を使うことで全346自治体の**土曜日 朝8:30 たまプラーザ駅発・公共交通機関の実測所要時間**へ一括更新できます。

1. [Google Cloud Console](https://console.cloud.google.com/) で **Directions API** を有効化してAPIキーを発行します。
2. `.env` ファイルに `GOOGLE_MAPS_API_KEY=...`（さらにRenderのPostgreSQLへ直接反映したい場合は Render の External Database URL を `DATABASE_URL=...`）を記入します。
3. ターミナルで以下を実行します：
   ```powershell
   python scripts/fetch_transit_times.py --update-difficulty
   ```
4. `data/municipalities_master.csv` と `static/charts/*.png` が実測値で更新されるので、GitHubに上書きアップロード（または `DATABASE_URL` 直接同期）すればクラウド側にも反映されます。

---

## 3. 各画面のURL
- **参加者画面（スマホ最適化・リアルタイム地図）**: `https://あなたのURL/`
- **管理人ダッシュボード**: `https://あなたのURL/admin`
- **所要時間 × 面積 難易度設計グラフ**: `https://あなたのURL/analytics`
- **ヘルスチェック**: `https://あなたのURL/health`

---

## 4. ローカルPCで動作確認したい場合（任意）
`start.bat` をダブルクリック、または `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000` でローカルSQLiteモードとして起動できます。
