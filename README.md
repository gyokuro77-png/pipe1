# 配管材料 在庫管理Webアプリ

給水管・排水管（VP/VU/HIVPなど）と口径（100A/75Aなど）ごとに、パイプ（直管）と継手の在庫を社員間で共有管理するWebアプリです。

## 主な機能

- パイプ・継手を「管種 × 口径（継手は継手種も）× 保管場所」の単位で在庫管理
- 使用（持ち出し）・追加（購入）を記録すると在庫数が自動で増減し、履歴が残る
- 保管場所の登録・編集・削除
- 写真をアップロード（カメラ撮影 or アルバム選択）すると、AIが管種・継手種・口径を推定して入力を補助（推定できない項目は手入力）
- スマホでの操作を想定し、一覧画面から最小タップで使用/追加を記録可能

## ファイル構成

```
app.py          Flaskアプリ本体（APIルーティング）
models.py       データモデル（Location / Item / Transaction / MasterOption）
vision.py       写真からの自動判定（Anthropic APIを利用、任意機能）
static/         フロントエンド（index.html / app.js / style.css）
requirements.txt
Dockerfile
Procfile        Railway/Heroku系プラットフォーム用
render.yaml     Render.com用のBlueprint設定例
```

## ローカルでの動作確認

```bash
python -m venv venv
source venv/bin/activate   # Windowsは venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

ブラウザで `http://localhost:5000` を開くと使用できます。初回起動時にSQLiteデータベース（`instance/inventory.db`）が自動生成され、管種・継手種・口径の代表的な選択肢もあらかじめ登録されます。

## クラウドへのデプロイ（社外からもアクセスしたい場合）

このアプリは環境変数 `DATABASE_URL` が未設定の場合はSQLite（ファイルDB）を、設定されている場合はそちらのデータベース（PostgreSQLなど）を使います。**無料で済ませたい場合は、[Neon](https://neon.tech)などの無料Postgresに`DATABASE_URL`を向けるのがおすすめです**（下記Render.comの手順を参照）。SQLiteのままクラウドに置く場合は、永続ディスク（Persistent Disk / Volume）を割り当てないと再デプロイのたびにデータが消えるので注意してください。

以下、代表的なホスティング先での手順の概要です（いずれもアカウント作成やリポジトリ連携はご自身で行っていただく必要があります）。

### Render.com を無料のまま使う場合（推奨構成）

`render.yaml`は**完全無料で使える構成**に変更済みです。ポイントは「Renderの有料要素である永続ディスクを使わず、外部の無料Postgres（[Neon](https://neon.tech)）にデータを置く」ことです。

| 要素 | 選択 | 費用 |
|---|---|---|
| Webサービス | Render Free（512MB/0.1CPU） | $0 |
| データベース | Neon 無料Postgres（0.5GB、期限なし、カード登録不要） | $0 |
| 写真ファイル | 保存しない（一時利用のみ、再起動で消える） | $0 |

制約として、Render無料Webサービスは15分操作がないとスリープし、次のアクセスで数十秒〜1分の起動待ちが発生します。写真ファイルは在庫記録の入力補助として使うだけで、記録そのもの（品目名・数量・履歴）はNeon側のデータベースに残るため、実務上の支障は基本的にありません。

手順:
1. [neon.tech](https://neon.tech) で無料アカウントを作成し、プロジェクトを作成。接続文字列（`postgresql://...`）をコピーしておく
2. このフォルダの中身をGitHubリポジトリにpush
3. Renderのダッシュボードで「New +」→「Blueprint」→ 対象リポジトリを選択（`render.yaml`を自動検出）
4. サービスの Environment 画面で `DATABASE_URL` に手順1でコピーした接続文字列を設定
5. 写真自動判定を使う場合は、同じ画面で `ANTHROPIC_API_KEY` を追加（[console.anthropic.com](https://console.anthropic.com) で取得）
6. デプロイ完了後に発行されるURLを社員に共有

写真ファイルも長期保存したい場合は、`render.yaml`末尾のコメントを参考に永続ディスクを追加してください（$0.25/GB/月ほどの有料オプションになります）。

### Railway / Fly.io を使う場合
- `Procfile` を利用してWebサービスとしてデプロイ
- `instance/` ディレクトリに対して永続ボリュームを作成しマウント
- 環境変数 `ANTHROPIC_API_KEY`（任意）を設定

### Dockerを使う場合
```bash
docker build -t pipe-inventory .
docker run -p 5000:5000 -v pipe_inventory_data:/app/instance -e ANTHROPIC_API_KEY=xxxx pipe-inventory
```

## 写真自動判定機能について

- 環境変数 `ANTHROPIC_API_KEY` が設定されている場合のみ有効になります。未設定の場合は自動的に手入力モードにフォールバックします。
- 写真に写った刻印文字や形状からAIが「管種・継手種・口径」を推定しますが、**精度は保証されません**。推定結果は必ず確認画面で確認・修正してから登録される仕組みになっています。
- 判定できなかった項目は空欄のまま返るので、その場で入力してください。

## データのバックアップ

SQLiteを使う場合、`instance/inventory.db` をコピーすればバックアップになります。本格運用でより安全性を高めたい場合は、`DATABASE_URL` にPostgreSQLなどの接続文字列を設定することで、マネージドDBに切り替えられます（コード変更不要）。

## 今後の拡張候補

- 社員ログイン（現状は担当者名をテキスト入力する簡易方式）
- 発注目安を下回った際のメール/Slack通知
- CSV入出力によるExcel連携
