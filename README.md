# hermes-freeagent-bind 🧠

**Hermes Agent に「別の AI の意見」「出典つきの検索」「考えた手順の記録」を追加する MCP サーバーです。**

普段の会話を担当する AI（メイン LLM）が、必要なときだけ別のモデル（サブ LLM）へ相談したり、
論文・百科事典・GitHub を調べたりします。**最終的な判断はメイン LLM が行います。**

- Python 3.11 以上。サーバーの実行に追加ライブラリは不要です（stdlib のみ）。
- 14 個のツール。推論は **18 プロバイダ**（Nous / OpenRouter / NVIDIA NIM / Hugging Face / Groq / Cloudflare Workers AI / Gemini API / Vercel AI Gateway / Ollama Cloud / Z.ai（GLM）/ Mistral / ModelScope / Cerebras / SambaNova / Novita / SiliconFlow / LongCat / opencode Zen）、検索は **30 ソース（既定 6 ＋ 明示指定 24）** に対応します。
- Free と判定されたモデル・無料クレジット枠を利用します。**無制限無料ではなく、提供元の利用枠・権限・契約条件が適用されます。**
- 状態は SQLite（WAL）1 ファイルに保存します。stdio と Streamable HTTP の両方で動きます。

**Hermes Agentが正式リリースに伴いhermes-freeagent-bindも正式リリース版になりました。**

> **まず試すなら**：「出典つきで調べて」は知識検索、「この設計の弱点を別の AI にも聞いて」は相談です。
> 検索や思考ノートの記録は、推論バックエンドがなくても使えます。別の AI に答えさせるには、
> プロキシへの接続、または推論用 API キーが必要です。

## 🧭 この README の読み進め方

- **初めて使う**：できること・できないこと → はじめに設定する → 会話での頼み方。
- **検索先を選びたい**：知識バックエンド。追加ソースは使いたいものだけ指定します。
- **動かない・回答が少ない**：つまずいたとき → 出力の読み方。
- **設定を調整したい**：API キーの設定・環境変数。
- **KANBAN のワーカーに使わせたい**：KANBAN のワーカーから使うとき。

## 📑 目次

- 🎯 できること・できないこと
- 🚀 はじめに設定する
- 💬 会話での頼み方
- 🧰 どのツールを使うか
- 🧠 複雑な問題を段階的に考える（freeagent_think）
- 📊 出力の読み方
- 🔧 つまずいたとき
- 🚧 期待しないこと
- 🔑 API キーの設定
- 📚 知識バックエンド
- 🤖 自動的に使わせたいとき
- 🤖 KANBAN のワーカー・Kanban Swarm から使うとき
- 🛑 停止・再開する
- 💾 データの保存と外部送信
- ⚙ 環境変数
- 🧩 Hermes 以外で使うとき
- 🧪 検証・開発者向け情報
- 📄 ライセンス

## 🎯 できること・できないこと

このサーバーは **MCP（AI に外部の道具を追加する仕組み）** で Hermes に接続します。
利用者が各ツールを直接操作するのではなく、会話を担当する AI が必要に応じて呼び出します。

| この README での呼び方 | 意味 |
|---|---|
| メイン LLM | あなたと会話し、ツールを選び、最終回答をまとめる AI |
| サブ LLM | メインから依頼を受けて答える別の AI モデル |
| 知識検索 | 論文・百科事典・コード登録簿などから出典を取得する機能。検索自体にサブ LLM は使いません |

| やりたいこと | できること | 注意点 |
|---|---|---|
| 設計案の見落としを探す | 同じ問いを複数のモデルに聞き、一致点・対立点を返す | 同じ誤りに賛成することもあります。多数決は正しさの保証ではありません |
| 出典を探す | 30 の検索先（論文・百科・パッケージ・脆弱性・標準・議論・アーカイブ）から URL と説明を取得する | 検索結果の関連性・情報の正確さは別途確認が必要です。既定は 6 ソースで、追加は明示指定 |
| 出典を読ませて回答させる | 取得した説明やアブストラクトをサブ LLM に渡す | 論文の全文を読む機能ではありません。引用番号の検査も内容の正しさは判定しません |
| 多数の文章を分類・要約する | 同じ指示を各要素へ並列適用し、必要なら統合する | `map` は 1 回最大 64 件。超過分は処理されず、先頭 64 件だけになるため、100 件なら分割してください |
| 長い検討の続きを忘れない | 計画・仮説・改訂・分岐を思考ノートへ記録する | AI の知能が増えるわけではありません |

重要な決定や安全に関わる判断で、サブ LLM の回答をそのまま採用する用途には向きません。
また、別のモデルへの相談は待ち時間を増やします。簡単な質問では使わない方が速いことがあります。

## 🚀 はじめに設定する

必要なものは **Python 3.11 以上・Hermes Agent・このリポジトリのファイル** です。
Hermes の準備がまだなら、先に[公式ドキュメント](https://hermes-agent.nousresearch.com/docs/)でインストールしてください。
以下は **Bash / Git Bash 用** のコマンドです。`<…>` は自分の環境の値に置き換えてください。

### 1. リポジトリを取得する

既に取得済みなら、この手順は不要です。

```bash
git clone https://github.com/loosephoto/hermes-freeagent-bind.git
cd hermes-freeagent-bind
python --version
python -c "import sys; from pathlib import Path; print(sys.executable); print(Path('src/freeagent/__main__.py').resolve().as_posix())"
```

最後のコマンドで、Python とサーバー本体の絶対パスが分かります。
このリポジトリは `PYTHONPATH=src` だけで動きます（`pip install -e .` は任意）。
Windows の `args` や `PYTHONPATH` では `C:/…` のように `/` を使うと、JSON の `\` エスケープを避けられます。

### 2. Hermes に登録する（stdio）

```bash
hermes config set mcp_servers.freeagent-bind.command '<Python の絶対パス>'
hermes config set mcp_servers.freeagent-bind.args '["-m", "freeagent", "stdio"]'
hermes config set mcp_servers.freeagent-bind.env.PYTHONPATH '<リポジトリ>/src'
hermes config set mcp_servers.freeagent-bind.connect_timeout 45
hermes config set mcp_servers.freeagent-bind.enabled true
```

`hermes mcp add` は対話式なので、対話できない環境では上の `config set` を使ってください。
`pip install -e .` した場合は `python -m freeagent` の代わりに `freeagent stdio` コマンドも使えます。

### 3. 相談も使うなら、推論の接続を用意する

**知識検索と、サブを呼ばない思考ノートだけなら、この手順は不要です。** 相談も使うなら、次のどちらかを用意します。

- **Nous**：Hermes 側で Portal にログイン済みであることを確認し、別のターミナルで `hermes proxy start`。
  未ログインなら `hermes portal` でログインします。プロキシは動かしたままにします。
  `%LOCALAPPDATA%\hermes\proxy_token` があれば、サーバーが自動で読みます。
- **API キーを使う方法**：OpenRouter / NVIDIA / Groq など、使いたい提供元のキーを設定します。
  全部のキーを用意する必要はありません（[入手先と設定方法](#-api-キーの設定)）。

**別の提供元を使うなら、Nous プロキシの起動は必須ではありません。**

### 4. 接続と実際の応答を確認する

```bash
hermes mcp test freeagent-bind
```

`Connected` と **14 tools** が出れば、サーバーの登録・接続は成功です。
**これだけではモデルが回答できることまでは確認していません。** Hermes を再起動してから、会話で次を試してください。

**まず検索を確認します（推論の接続は不要）。**

```text
freeagent_lookup で「大規模言語モデル」を wikipedia と wikidata から調べて。
```

**手順 3 で相談用の接続を用意した場合だけ、モデルの実応答も確認します。**

```text
freeagent_ask で「接続できました」と一言だけ答えさせて。
```

検索は成功するのに相談だけ失敗する場合は、プロキシ・キー・利用枠を確認します。
設定・キーの変更は実行中のサーバーには自動反映されません。**再起動が確実**です。

### 5. 複数クライアントで 1 プロセスを共有する（HTTP モード・任意）

**既定は stdio です（1 クライアント = 1 プロセス）。何も指定しなければ従来どおりです。**

KANBAN のワーカーや複数の Bot から同時に使うと、stdio ではクライアントごとに別プロセスが立ちます。
永続ストアは SQLite で共有されますが、プロセス内のレート制御・クールダウン中の待ち合わせは分かれます。
HTTP モードでは **1 プロセスを複数クライアントが共有**します。

```bash
# サーバーを HTTP モードで起動する（動かしたままにする）
PYTHONPATH=src python -m freeagent http --host 127.0.0.1 --port 8791
```

```bash
# Hermes 側は url で登録する（command / args は使わない）
hermes config set mcp_servers.freeagent-bind.url http://127.0.0.1:8791/mcp
hermes config unset mcp_servers.freeagent-bind.command
hermes config unset mcp_servers.freeagent-bind.args
hermes config set mcp_servers.freeagent-bind.enabled true
```

`hermes mcp add freeagent-bind http://127.0.0.1:8791/mcp` でも登録できます。

- 待受は既定で **127.0.0.1 のみ**。`--host 0.0.0.0` にするなら `FREEAGENT_HTTP_TOKEN` を必ず設定してください（未設定だと同一ネットワークの誰でも呼べます）。認証は `Authorization: Bearer <値>` です。
- Host / Origin ガードがあり、loopback 以外の `Host` ヘッダや外部 `Origin` からの要求は 403 になります。
- サーバーを再起動しても、クライアントが古い `Mcp-Session-Id` を持ったままで続けて呼べます（セッションを引き継ぎます）。
- 死活確認は `GET /healthz` です（Host ガードのみ・Bearer 不要・秘密は返しません）。

#### Windows で常駐させる（見張りつき・黒いウィンドウを出しません）

手で起動したプロセスはログオフで消えるので、Windows では「ログオン時に起動し、落ちたら戻す」配線を置けます。

```bash
python scripts/windows/install_service.py --dry-run   # 何をするか表示だけ（書き込まない）
python scripts/windows/install_service.py --start     # 配置・登録・即起動
```

| 部品 | 場所 |
|---|---|
| 監視・起動 VBS（WMI で生存確認、WinHttp で `/healthz` を確認、2 回連続無応答で再起動、`worker-8791.lock` で直列化） | `%LOCALAPPDATA%\hermes\freeagent-service\Hermes_Freeagent.vbs` |
| サーバー起動（pythonw で黒窓なし。`.env` → `freeagent.env` を読み、セッション由来の env を落とす） | `<repo>\scripts\windows\run_server.pyw` |
| サービス用 env（キーだけ。値は利用者が書く） | `%LOCALAPPDATA%\hermes\freeagent-service\freeagent.env` |
| ログオン起動（委譲ランチャ） | `…\Startup\Hermes_Freeagent.vbs` |
| 5 分ごとの監視タスク | `Hermes_Freeagent_Watchdog`（`schtasks`。wscript.exe で同じ VBS） |
| ログ | `%LOCALAPPDATA%\hermes\logs\freeagent-autostart.log` / `freeagent-watchdog.log` |

- 待ち受けは `127.0.0.1:8791`。`FREEAGENT_HTTP_PORT` / `FREEAGENT_HTTP_HOST` でランチャの待ち受けは変えられますが、**Windows の見張り VBS（`Hermes_Freeagent.vbs`）は `127.0.0.1:8791` を前提に監視・ロック・再起動を行うため、変更すると監視が働きません**（手動で `python -m freeagent http` を起動する場合は変更できます）。
- 死活確認: `GET /healthz` → `{"ok":true,"name":"hermes-freeagent-bind","version":"1.1.0","tools":14,"pid":…,"uptime_s":…,"port":8791,"sessions":…}`。
- 常駐ランチャは起動時に `%LOCALAPPDATA%\hermes\.env` と `%LOCALAPPDATA%\hermes\freeagent-service\freeagent.env` を読みます（既存の環境変数は上書きしません）。
- **Linux / macOS 用の常駐配線は同梱していません。** `PYTHONPATH=src python -m freeagent http --host 127.0.0.1 --port 8791` を systemd `--user` などで常駐させてください。

## 💬 会話での頼み方

引数を覚える必要はありません。最初は用途を普通の言葉で頼み、選ばれなければツール名を添えてください。

**設計のレビュー**

```text
この設計案の弱点を freeagent_panel で 2 つのモデルに聞いて。
共通する指摘と、意見が割れた指摘を分けて。実際に答えたモデル数も示して。
```

**根拠のある調査**

```text
freeagent_lookup で「宇宙エレベータの材料研究」を arxiv と crossref から調べて。
関連する論文を 5 件選び、出典 URL と公開年を示して。検索結果だけで断定しないで。
```

**複数の文章の整理**

```text
freeagent_map で、以下のタイトル 30 件を各 1 行に要約して。
失敗した項目があれば一覧に残して。最後に reduce で全体の傾向を 3 行にまとめて。
```

**複雑な検討を継続する**

```text
freeagent_think で、この設計案を手順に分解してから検討して。
前提が変わったら改訂し、別案は分岐して採用・棄却を記録して。
```

## 🧰 どのツールを使うか

**まずは 4 つだけ覚えれば十分です。** 検索結果なら `lookup`、第二意見なら `ask`、
複数の意見なら `panel`、検討の記録なら `think`。出典を渡して回答まで頼むなら `grounded` を使います。

| 目的 | ツール | 使い分け |
|---|---|---|
| モデルを探す・応答できるか確かめる | `freeagent_models` | `probe=true` は実際の推論を行い、利用枠を消費します |
| 1 モデルに下読み・下書きを頼む | `freeagent_ask` | 第二意見を 1 回だけ欲しいとき。model 省略時は品質統計から選抜 |
| 同じ問いを複数モデルに聞く | `freeagent_panel` | 一致点・食い違いを知りたいとき。`refine` で 1 つに統合も可 |
| 複数の問いを複数モデルに当てる | `freeagent_fanout` | プロンプト×モデルの比較。プロンプトは最大 16 件、合計は既定で最大 40 呼び出し |
| 出典を読ませてから答えさせる | `freeagent_grounded` | 検索＋サブ LLM の回答。`search_query` で検索語を分離可能 |
| 出典つきの検索結果だけを取る | `freeagent_lookup` | LLM による生成なし。`limit` は各ソースの件数 |
| 同じ指示で多数の要素を処理する | `freeagent_map` | 最大 64 件。超過分は実行されず `items_dropped` に件数を返します。`reduce` で統合 |
| 前提を更新しながら往復相談する | `freeagent_consult` | discuss / review。`main_reply` で同じ `session_id` を再開。再開時はクールダウン中のモデルを外します |
| 計画・仮説・改訂・別案を記録する | `freeagent_think` | 下の節を参照 |
| サブが自分で知識検索する | `freeagent_agent` | 読み取り専用の調査ループ。回答の `[n]` を根拠番号と照合 |
| 失敗の理由・遅さを記録から知る | `freeagent_diagnose` | 決定論（モデル呼び出し 0 回・ネットワーク 0 回）。traces を集計（`swarm` / `card` で絞り込み可） |
| 依頼してよいかの裁定・完了報告の検査 | `freeagent_admit` | 決定論（モデル呼び出し 0 回）。受付の判定と `report` の形だけの検査 |
| Hermes 本体を別プロセスで動かす | `freeagent_delegate` | **既定では無効**（`FREEAGENT_ALLOW_AGENT=1` で有効）。実作業の副作用がありえます |
| Kanban Swarm の協調・検証・起票・観測 | `freeagent_swarm` | `plan` / `launch`（opt-in・`dry_run`可）/ `post` / `context` / `status` / `list` / `verify` / `synthesize`。`kanban.db` は read-only のみ |

複数モデルを使うツールは、`models` を省略すると、資格情報・品質統計・クールダウンなどを考慮して候補を選びます。
**選んだ全モデルの応答を保証するものではありません。** 初回は `size=2` 程度で試すと切り分けやすくなります。

モデルを固定したい場合は、`freeagent_models` が返す `ref`（`provider/model`）を使います。
廃止・不適合だったモデル（404 / 422 など）は一定時間（既定 6 時間）選抜から自動で外れます。

## 🧠 複雑な問題を段階的に考える（freeagent_think）

`freeagent_think` は、長い検討の途中経過を SQLite に記録する「思考台帳」です。
同じ `session_id` に追記していくことで、前の手順を消さずに改訂・分岐・仮説の検証を残せます。

- `plan`：手順の一覧。再送すると `id` と `done` を継承し、抜けた項目は `retired` になります。
- `subgoal` / `subgoal_done`：計画のどの項目に紐づく思考かを示します。
- `revises_thought`：以前の思考を改訂（古い思考は改訂済みとして残ります）。
- `branch_from_thought` / `branch_id` / `resolve_branch`：代替案を分岐して探索し、採用・棄却を記録します。
- `kind="hypothesis"` と `tests_hypothesis` / `hypothesis_status`：前提や原因を仮説として検証します。
- `view=true`：台帳の現在の状態を読み戻します。
- `verify` / `propose_alternatives`：要所だけ別モデルの反証・別案を得ます（推論の接続が必要）。

モデルを呼ばずに記録だけする使い方もできます（検索と同じく、推論バックエンドなしで動きます）。

## 📊 出力の読み方

**最初は「実際に答えた数」「失敗したモデルやソース」「出典 URL」を確認してください。**
合意度や確信度が高くても、正しいと確認できたわけではありません。

画面用の日本語は `content`、AI が読み取る詳細データは `structuredContent` に入ります。

| 項目・表示 | 読み方 |
|---|---|
| `answered` / `failed` | 回答した数 / 失敗した数。依頼した数と区別してください |
| `agreement` | 結論の言い回しが似ている度合い。正答率ではありません |
| `served_by` | 実際に答えたモデル（代替が効いた場合に元の指定と変わります） |
| `cited_ok` | `freeagent_agent` が返す、本文を実際に注入した出典番号を少なくとも 1 つ引用したか。**文章が出典に裏付けられているかは検査していません** |
| `unsupported_citations` | `freeagent_agent` が返す、本文を実際に注入していない引用番号 |
| `truncated` | トークン上限で回答が打ち切られた可能性。完全な回答として扱わないでください |
| `timed_out` | 知識取得の締め切りに間に合わなかったソース |
| `citations` / `citation_count` | `lookup` の引用はトップレベルの `citations` に統合されます |
| `selection` | 選ばれたモデルと理由（`resumed_from` / `dropped_cooling` など） |
| `free_models` / `providers` | `freeagent_models` の在庫と、各提供元が使える状態か |

モデル一覧は「利用候補」であって「生存保証」ではありません。`freeagent_models` で `probe=true` を使うと実際に回答するか確認できますが、利用枠を消費します。初回は 2〜4 件程度にしてください。

## 🔧 つまずいたとき

まず「登録」「検索」「推論」のどこで失敗しているかを分けます。

| 症状 | 確認・対処 |
|---|---|
| ツールが出てこない | `hermes mcp test freeagent-bind` で登録と接続を確認。設定変更後は Hermes を再起動 |
| 接続テストは成功したが回答できない | 接続テストは 14 ツールの発見まで。`freeagent_ask` で実応答を試し、キー・利用枠・プロキシを確認 |
| 検索はできるが相談だけ失敗する | 推論の接続問題です。キー未設定なら設定。Nous を使うなら `hermes proxy start` |
| `nous` が `WinError 10061` | ローカルプロキシが停止しています。他プロバイダが使えるなら全体は止まりません |
| `401`、認証を示す `403` | キー・トークン権限を確認。HF では **Make calls to Inference Providers** が必要。変更後は再起動 |
| NVIDIA が `404` / `422` | 未有効・廃止・不適合のモデルです。サーバーは自動で 6 時間選抜から外します（`FREEAGENT_DEAD_MODEL_TTL`）。一覧の件数を信用せず少数を `probe=true` で確認 |
| `429` / クールダウン | 枠や頻度の制限。待つ、`size`・並列度を減らす、別モデルへ。プローブの連打は避ける |
| タイムアウトする | 下の「タイムアウトの考え方」を参照。`FREEAGENT_KB_DEADLINE`（知識検索全体）と `FREEAGENT_HTTP_TIMEOUT`（1 要求）を見直す |
| 回答が空 | 問いを短くするか、別モデルへ。`freeagent_diagnose` でエラー内訳を確認 |
| OpenAlex だけ `503` / `429` | 匿名検索が制限されることがあります。他ソースの結果は利用可能です |
| arXiv が `406` / `429` | 提供元の拒否・制限。間隔制御（3 秒）でも失敗する場合は他ソースで続行してください |
| GitHub 検索が `403` / `429` になる | トークン未設定だと匿名の検索枠が狭いです。`FREEAGENT_GITHUB_TOKEN` か `GITHUB_TOKEN` を設定してください |
| 検索結果が問いと合わない | 言語・検索語を変えてソースを絞る。英語で引くソース（arxiv / openreview / ia / nvd / terraform / zbmath）は日本語のままだと 0 件なので、HTTP を出さずに理由を返します |
| `⏱` が付いた検索ソースがある | 知識取得の締め切り（`FREEAGENT_KB_DEADLINE`）に間に合いませんでした。問いを絞るか別ソースを指定してください |
| 依頼した数より回答が少ない | 候補不足、推論失敗、クールダウンなど。`selection` とモデルごとのエラーを確認 |
| 思考ノートが見つからない | `session_id` の違いを確認。閲覧はエラー、思考の追加なら新規開始 |
| AI が自分から使わない | 登録だけで自動利用は保証されません。まず会話でツール名を指定。必要なら「自動的に使わせたいとき」 |
| HTTP モードが起動しない（ポート使用中） | 別のプロセスが 8791 を使っています。`--port` を変えるか、動いているプロセスを止めます |
| HTTP で `401` | `FREEAGENT_HTTP_TOKEN` を設定したのにヘッダを送っていません。`Authorization: Bearer <値>` を付けます |
| HTTP で `403` | `Host` / `Origin` がループバック以外です。`FREEAGENT_HTTP_ALLOW_HOST` を使うか、ブラウザ以外の正しい Host で呼びます |

### ⏳ タイムアウトの考え方（接続と読み取りを分離）

`FREEAGENT_HTTP_CONNECT_TIMEOUT`（既定 5 秒）は **接続（TCP / TLS）の上限** で、
名前解決で見つかった全 IP アドレスでこの予算を共有します。沈黙する IP が混じっていても待ち時間は 5 秒で頭打ちです。
`FREEAGENT_HTTP_TIMEOUT`（既定 60 秒）は 1 回の HTTP 要求の読み取り上限です。

- 知識検索全体の締め切りは `FREEAGENT_KB_DEADLINE`（既定 8 秒）で、遅いソースは `⏱` として打ち切られ、残りのソースは影響を受けません。
- ツール呼び出し全体の壁時計予算は `FREEAGENT_CALL_BUDGET`（既定 240 秒）です。

## 🚧 期待しないこと

**この MCP を入れても「超高性能」にはなりません。** メインの能力を置き換えるのではなく、
追加の意見と出典を集め、検討の道筋を残すための補助です。

| 期待されやすいこと | 実際の制約 |
|---|---|
| モデルの数だけ正しくなる | 同じ誤りに賛成することがあります。多数決・合意度は正しさの保証ではありません |
| 無制限に無料で使える | 提供元の無料枠・レート制限・契約条件が適用されます。無料枠の確認フラグが無い提供元は使えません |
| 速くなる | 複数モデルへの相談は待ち時間が増えます。簡単な質問では使わない方が速いことがあります |
| 論文の全文を読める | 取得するのは説明・抄録・目録までです |
| 検索結果が常に正しい | 関連性・最新性・出典の信頼性は別途確認が必要です |
| すべてのモデルが回答する | 廃止・クールダウン・レート制限で脱落します。`answered` と `failed` を確認してください |
| AI が自動で必ず使う | ツール選択はメイン LLM の判断です。確実に使いたい場面ではツール名を指定してください |

## 🔑 API キーの設定

**キーは「推論（サブ LLM）用」と「知識検索用」の 2 系統に分かれます。** 使う提供元だけ設定してください。
キーがあること、モデル一覧が見えること、実際に推論できることは別です。

### 📝 どこに書くか

- **常駐 HTTP（推奨）**：`%LOCALAPPDATA%\hermes\.env`（Windows）または `~/.hermes/.env`（Linux / macOS）に 1 行 1 つ `KEY=VALUE` で書きます。常駐ランチャが起動時に読みます。常駐サーバー固有の設定だけを `%LOCALAPPDATA%\hermes\freeagent-service\freeagent.env` に分けても構いません。
- **stdio**：Hermes の MCP 設定の `env` に渡します（`hermes config set mcp_servers.freeagent-bind.env.<変数名> <値>`）。stdio のサーバーは `.env` を自動で読みません。

反映には**サーバーの再起動**が必要です。値を変更したら Hermes / 常駐サーバーを再起動してください。
`KEY=1  # 説明` のように行末コメントを書くと値に混ざります。説明は別の行に書いてください。

### 推論（サブ LLM）のキー

| プロバイダ | キー（環境変数） | 追加で必要な確認フラグ | メモ |
|---|---|---|---|
| **Nous**（キー不要） | — | — | `hermes proxy start` のローカルプロキシ（既定 `http://127.0.0.1:8645/v1`）。`FREEAGENT_BASE_URL` / `FREEAGENT_API_KEY` で差し替え可 |
| **OpenRouter** | `OPENROUTER_API_KEY` | — | `:free` モデルでもキーは必須 |
| **NVIDIA NIM** | `NVIDIA_API_KEY` | — | 無料クレジット枠。一覧に廃止が混在するので `probe=true` を推奨 |
| **Hugging Face** | `HF_TOKEN`（別名 `HUGGINGFACE_API_KEY`） | `FREEAGENT_HF_CREDITS=1` | **既定では在庫に出しません**。有効にすると返るようになります |
| **Groq** | `GROQ_API_KEY` | `FREEAGENT_GROQ_FREE_TIER=1` | 許可モデルのみ |
| **Cloudflare Workers AI** | `CLOUDFLARE_API_TOKEN` ＋ `CLOUDFLARE_ACCOUNT_ID` | `FREEAGENT_CLOUDFLARE_FREE_PLAN=1` | Workers Free plan の確認 |
| **Gemini API** | `GEMINI_API_KEY` | `FREEAGENT_GEMINI_FREE_TIER=1` と `FREEAGENT_GEMINI_UNPAID_DATA_ACK=1` | 両方必要 |
| **Vercel AI Gateway** | `AI_GATEWAY_API_KEY` | `FREEAGENT_VERCEL_FREE_TIER=1` | |
| **Ollama Cloud** | `OLLAMA_API_KEY` | `FREEAGENT_OLLAMA_FREE_PLAN=1` | |
| **Z.ai（GLM）** | `GLM_API_KEY` | `FREEAGENT_ZAI_FREE_TIER=1` | 一覧に出ない $0 Flash を補完 |
| **Mistral** | `MISTRAL_API_KEY` | `FREEAGENT_MISTRAL_FREE_PLAN=1` | |
| **ModelScope** | `MODELSCOPE_API_KEY` | `FREEAGENT_MODELSCOPE_FREE_PLAN=1` | |
| **Cerebras** | `CEREBRAS_API_KEY` | `FREEAGENT_CEREBRAS_FREE_TRIAL=1` | |
| **SambaNova** | `SAMBANOVA_API_KEY` | `FREEAGENT_SAMBANOVA_FREE_TIER=1` | |
| **Novita** | `NOVITA_API_KEY` | `FREEAGENT_NOVITA_FREE_CREDITS=1` | |
| **SiliconFlow** | `SILICONFLOW_API_KEY` | `FREEAGENT_SILICONFLOW_FREE_TIER=1` | |
| **LongCat** | `LONGCAT_API_KEY` | `FREEAGENT_LONGCAT_FREE_PLAN=1` | |
| **opencode Zen** | `OPENCODE_ZEN_API_KEY`（別名 `OPENCODE_GO_API_KEY`） | `FREEAGENT_OPENCODE_FREE_TIER=1` | `-free` のモデルのみ許可 |

- 確認フラグは「無料枠・プランの条件を確認した」という申告です（未設定＝その提供元は無効）。
- 接続先を差し替えたいときは `FREEAGENT_<提供元>_BASE_URL`（例 `FREEAGENT_ZAI_BASE_URL`）を使えます。

### 知識検索のキー・設定

| 変数名 | 対象 | メモ |
|---|---|---|
| `FREEAGENT_GITHUB_TOKEN`（または `GITHUB_TOKEN`） | github | 任意。未設定は匿名の検索枠で、設定すると枠が広がります（検索対象はリポジトリ） |
| `FREEAGENT_CINII_APPID` | cinii | このソースを使うなら必須（未設定は HTTP を出さない） |
| `FREEAGENT_LIBRARIESIO_KEY` | librariesio | このソースを使うなら必須（未設定は HTTP を出さない） |
| `FREEAGENT_ZBMATH_ACK=1` | zbmath | 利用規約への同意の申告（未設定は HTTP を出さない） |
| `FREEAGENT_QIITA_TOKEN` | qiita | 任意。未認証は 60 回/時、設定すると 1,000 回/時 |
| `FREEAGENT_NVD_API_KEY` | nvd | 任意。設定すると間隔が 6 秒 → 0.6 秒（`FREEAGENT_NVD_INTERVAL` で上書き可） |

## 📚 知識バックエンド

**検索先は 30 ソースです。何も指定しなければ既定の 6 ソースだけを使います。**
`sources` を指定すると、指定したソースだけを検索します（既定の 6 ソースに追加されるのではありません）。

**まず「何を探したいか」で選んでください**（30 ソースすべてが、どれかの行に入っています）。

| 探したいもの | ソース |
|---|---|
| 百科事典・用語・構造化データ | `wikipedia` / `wikidata` |
| 論文（プレプリント・書誌・OA） | `arxiv` / `crossref` / `openalex` / `doaj` / `inspirehep` / `datacite` / `openaire` |
| 会議論文の採択・撤回まで | `openreview` |
| 日本語文献の書誌 | `cinii`（appid 必須） |
| 数学の書誌・MSC 分類 | `zbmath`（規約同意が必須） |
| パッケージ・ライブラリ | `npm` / `crates` / `librariesio`（キー必須） |
| インフラ・IaC モジュール | `terraform` |
| 既知の脆弱性 | `osv` / `nvd` |
| 標準文書・整数列・ML モデル | `ietf` / `oeis` / `hfhub` |
| コード・リポジトリ | `github` / `swh` |
| ドキュメント・API リファレンス | `mdn` / `devdocs` |
| 研究データ・研究機関 | `zenodo` / `ror` |
| 開発者の議論・技術記事 | `hn` / `qiita` |
| 当時の一次資料（マニュアル・書籍・ソフト） | `ia` |

先に知っておくと迷わない 3 点:

- **英語の語で指定するソース**: `arxiv` / `openreview` / `ia` / `nvd` / `terraform` / `zbmath`。日本語のままでは 0 件になるため、サーバーは HTTP を出さずに理由を返します。
- **利用者自身のキー・登録が要るソース**: `cinii`（appid） / `librariesio`（API キー） / `zbmath`（規約同意の申告）。未設定なら案内を返して HTTP を出しません。
- **summary が抄録ではなく目録・属性の整形になるソース**: `ror` / `swh` / `ia` / `hfhub` / `zenodo` / `zbmath`。

**取得するのは説明・抄録・目録までで、原典の全文を取得する機能ではありません。**

### 📗 既定の 6 ソース

| ソース名 | 取得するもの | 注意点 |
|---|---|---|
| `wikipedia` | 検索結果と記事の導入部 | 言語は問いから自動（日本語・中国語・韓国語なら `ja`、それ以外は `en`。`lang` で明示も可） |
| `wikidata` | QID・ラベル・説明・構造化データ | ラベルがない項目もあります |
| `arxiv` | プレプリントのメタデータ・アブストラクト | 3 秒間隔で直列化。英語の語で指定。プレプリントは査読済みとはなりません |
| `crossref` | DOI・論文のメタデータ・公開されているアブストラクト | アブストラクトがない論文もあります |
| `openalex` | 論文のメタデータ・被引用数・アブストラクト | 匿名検索の制限がある場合があります |
| `github` | リポジトリ検索（`api.github.com/search/repositories`） | **リポジトリ検索のみ**（Issue / コード検索は対象外）。トークンは任意で、設定すると検索枠が広がる。ライセンス情報を含まない |

### 📘 明示指定で使う 24 ソース

通常の検索には自動で追加されません。表の名前を会話で指定してください。

| ソース名 | 取得するもの | 注意点 |
|---|---|---|
| `datacite` | DOI メタデータ・抄録、研究データ | `datacite_kind`: `all` / `arxiv` / `dataset` |
| `openaire` | 論文書誌・抄録・掲載先 | 匿名 API（60 秒間隔） |
| `zenodo` | 研究データ・ソフトウェア・論文等の公開メタデータ | 全文・ファイルは取得しない |
| `ror` | 研究機関の候補・種別・国・都市・設立年 | 論文検索ではなく機関情報の補完 |
| `doaj` | オープンアクセス誌の記事メタデータ・抄録 | OA 記事限定 |
| `npm` | npm パッケージの検索結果 | 説明は登録者の自己申告 |
| `crates` | crates.io のクレート検索結果 | 説明は登録者の自己申告 |
| `cinii`（**appid 必須**） | CiNii Research の日本語文献の書誌 | 抄録は返らないので書誌のみ |
| `osv` | パッケージの既知脆弱性（ID・概要・別名 CVE・深刻度・影響パッケージ） | パッケージ名か CVE/GHSA などの ID で引く |
| `ietf` | RFC / Internet-Draft の書誌と抄録 | 文書は英語。`RFC 9110` / `draft-...` など |
| `inspirehep` | 素粒子物理の文献 | DOI があれば DOI を出典 URL にします |
| `oeis` | 整数列（A 番号・名前・先頭項） | CC BY-SA 4.0 で出典表示が必須 |
| `hfhub` | Hugging Face Hub のモデル | ライセンス・品質はモデルごとに異なります |
| `hn` | Hacker News の投稿 | 帰属表示が必須。grounded ではコメントも検索します |
| `swh` | Software Heritage のリポジトリ URL・取得方式 | コード本文は取得しません |
| `librariesio`（**キー必須**） | パッケージ登録簿の横断検索 | 説明は登録者の自己申告 |
| `ia` | Internet Archive のアイテム（マニュアル・書籍・ソフト等） | 英語の語で指定。summary は目録・注記 |
| `qiita` | Qiita の技術記事（本文抜粋・タグ・Likes 等） | 未認証は 60 回/時（トークンで 1,000 回/時） |
| `openreview` | OpenReview の会議論文と査読状態 | 英語の語で指定。撤回済みの確認にも使えます |
| `mdn` | MDN Web Docs の Web 技術ドキュメント | 帰属表示が必須。Web 技術に特化 |
| `devdocs` | DevDocs の API 索引 | `doc` で docset slug を指定（例 `python~3.14`）。本文は取得しない |
| `nvd` | NIST NVD の CVE（キーワードで引ける） | 英語の語か CVE 番号。`FREEAGENT_NVD_API_KEY` で間隔短縮 |
| `terraform` | Terraform Registry の公開モジュール | 英語の語で指定。説明は公開者の自己申告 |
| `zbmath`（**規約同意が必須**） | 数学の書誌と MSC 分類、レビュー抜粋 | 英語の語で指定。`FREEAGENT_ZBMATH_ACK=1` が必要 |

### 💡 目的別の頼み方

| 目的 | 頼み方の例 | ソース名 |
|---|---|---|
| 論文検索を広げる | 「量子計算の論文を DataCite と OpenAIRE から探して」 | `datacite`, `openaire` |
| 研究データを探す | 「DataCite の dataset モードと Zenodo でグラフェンの研究データを探して」 | `datacite`, `zenodo` |
| 日本語文献を探す | 「CiNii で圧電材料の文献を探して。書誌情報だけでよい」 | `cinii` |
| パッケージを探す | 「npm と crates.io で JSON スキーマ検証のパッケージを探して」 | `npm`, `crates` |
| 既知の脆弱性を調べる | 「OSV で jinja2 の既知脆弱性を調べて」 | `osv` |
| 脆弱性クラスから CVE を探す | 「NVD で sql injection の CVE を調べて」 | `nvd` |
| インフラのモジュールを探す | 「Terraform Registry で aws vpc のモジュールを探して」 | `terraform` |
| 標準文書を調べる | 「IETF で RFC 9110 の概要を調べて」 | `ietf` |
| 数学の書誌を引く | 「zbMATH で moduli space の論文を調べて」 | `zbmath` |
| 開発者の議論を探す | 「Hacker News で Rust の所有権についての議論を探して」 | `hn` |
| 会議論文と採択状況を調べる | 「OpenReview で mixture of experts の論文と採択状況を調べて」 | `openreview` |
| 当時の一次資料を探す | 「Internet Archive で FORTRAN のマニュアルを探して」 | `ia` |

## 🤖 自動的に使わせたいとき

**登録しただけでは、自分からは使われません。** 会話でツール名を指定すれば確実に使えます。
ツール名を言わない場合でも使われやすくしたいときは、Hermes が毎ターン読む指示ファイル（`SOUL.md`）に判断規則を書きます。

- 置き場所：`%LOCALAPPDATA%\hermes\SOUL.md`（Windows）または `~/.hermes/SOUL.md`（Linux / macOS）。プロファイルを使っている場合は `profiles/<name>/SOUL.md`。
- 書くことの例：「設計の検討・比較・調査では `freeagent_think` / `freeagent_panel` / `freeagent_lookup` を優先する。1 問 1 答の事実確認では使わない。」
- 書き換えたら **Hermes を再起動**します。
- 判断規則は「いつ使うか」の目安で、使うかどうかの最終判断はモデルです。確実に使いたい場面ではツール名を指定してください。

## 🤖 KANBAN のワーカー・Kanban Swarm から使うとき

ワーカーは**カードの担当プロファイル**として起動し、そのプロファイルの `mcp_servers` だけを見ます。
メインのプロファイルに登録してあっても、ワーカーのプロファイルに無ければツールは見えません。

```bash
hermes -p <ワーカーのプロファイル> mcp test freeagent-bind
```

複数のワーカーが同時に動く環境では、stdio（ワーカーごとに 1 プロセス）より **HTTP モード（1 プロセスを共有）** がおすすめです。
HTTP に切り替えると、SQLite の状態だけでなく、プロセス内のレート制御も共有されます。HTTP トランスポートはセッション単位でキャンセルを分離し、未使用セッションは `FREEAGENT_HTTP_SESSION_TTL`（既定 3600 秒）で自動回収します。

### Kanban Swarm 連携（`freeagent_swarm`）

Hermes の **Kanban Swarm v1**（`root` ブラックボード → 並列ワーカー → `verifier` ゲート → `synthesizer`）に合わせて、次の分担で使います。

- **境界の原則**: 作業状態とスケジューリングの持ち主は常に Hermes KANBAN です。このサーバーは `kanban.db` を **厳格な read-only（`?mode=ro` + `PRAGMA query_only=ON`）** でしか開かず、書き込み・作成は一切行いません。
- **計画・起票（親 / オーケストレータ）**: `freeagent_swarm(action="plan", goal=..., profiles=[...])` で構成案と CLI コマンドを作り、`launch`（`dry_run=true` で事前確認可）で `hermes kanban swarm --json` を起票します。`launch` は既定無効（`FREEAGENT_ALLOW_AGENT=1` または `FREEAGENT_ALLOW_SWARM_LAUNCH=1` で opt-in）で、フェンス環境（`HERMES_DELEGATED_CHILD_CONTEXT` / `HERMES_KANBAN_TASK`）では拒否します。**注意**: 常駐 HTTP をワーカーと共有する構成で起票フラグを有効にすると、ワーカーからも HTTP 経由で `launch` を呼べるようになるため、起票を親だけに絞りたい場合は stdio の親セッションまたは別ポートで設定してください。
- **並列ワーカーの協調**: 各ワーカーは `freeagent_think(card=<担当カードID>, swarm=<root_id>)` で自分専用の思考台帳に記録し（他ワーカーと競合なし）、共有事項・引き継ぎ・詰まりは `freeagent_swarm(action="post", swarm_id=<root_id>, card=<担当ID>, kind="blackboard"|"handoff"|"finding"|"blocker", ...)` で追記します。`kind="blackboard"` は Hermes root カードへそのまま貼れる `kanban_comment_body`（`[swarm:blackboard] {...}`）を返し、異なるワーカーが同一キーへ異なる値を書いた場合は競合を自動検出します。
- **横断参照・進捗確認**: `context` で全ワーカーの思考台帳・共有ブラックボード（`kanban.db` と `state.db` のマージ＋未同期キー）・ノート・`traces` 要約を一括取得できます。`status` / `list` で Swarm の現在地と一覧を確認できます。
- **Verifier ゲート & Synthesizer 統合**: Verifier は `verify(card=<VerifierのカードID>)` で全ワーカー完了・検証証拠（`evidence.commands` / `criteria`）・未解決ブロッカー・必須キー・ブラックボード競合を決定論で検査し（`review_with_llm=true` で別モデル査読も fail-closed で追加可）、そのまま `kanban_complete(metadata=gate_metadata)` または `kanban_block(reason=block_reason)` に渡せます（Verifier 以外のカードや未指定呼び出しではゲート記録と検査緩和を拒否します）。Synthesizer は `synthesize` でゲート通過を確認した統合バンドル（任意で `use_llm=true` の下書き）を取得できます。
- **Swarm 単位の診断**: `freeagent_diagnose(swarm=<root_id>)` で Swarm 全体およびカード別の呼び出し回数・失敗内訳を集計できます。

## 🛑 停止・再開する

```bash
# 停止（設定は残す）
hermes config set mcp_servers.freeagent-bind.enabled false
# 再開
hermes config set mcp_servers.freeagent-bind.enabled true
```

変更後に Hermes を再起動してください。**停止のためにキーを削除したり、接続を壊したりする必要はありません。**
保存済みの統計・セッションは無効化だけでは削除しません。

## 💾 データの保存と外部送信

**「読み取り専用」は外部サイトやリポジトリを書き換えないという意味です。ローカルへの保存はあります。**

- 保存先は `FREEAGENT_STATE_DIR`。既定は Windows が `%LOCALAPPDATA%\hermes-freeagent-bind`、Linux / macOS が `$XDG_STATE_HOME/hermes-freeagent-bind`（未設定なら `~/.local/state/hermes-freeagent-bind`）。
- `state.db`（SQLite・WAL）に、traces（呼び出し記録）・モデル品質統計・クールダウン・クォータ・相談セッション・思考台帳・受付記録・Swarm 共有ノートとカード対応を保存します。
- 同じ `FREEAGENT_STATE_DIR` を複数のプロセスで共有できます（stdio と常駐 HTTP の併用でも同じ SQLite を使います）。
- 相談セッションには問いや回答、思考台帳には検討内容が保存されます。**自動では消えません**（traces だけは起動時の保守で `FREEAGENT_TRACE_KEEP_DAYS` 既定 30 日より古い行を削除します）。
- 起動時の保守で `<state>/backups/` に状態 DB のバックアップを日次で作成し、直近 5 世代を残します（`FREEAGENT_BACKUP_KEEP` / `FREEAGENT_BACKUP_INTERVAL_H`）。
- 推論のプロンプトや根拠は選ばれたモデルの提供元へ、検索語は指定した検索サービスへ送ります。**機密・個人情報を渡す前に、提供元の利用条件と保存方針を確認してください。**
- `freeagent_delegate` と `freeagent_swarm(action="launch")` は Hermes CLI を別プロセスで起動する例外です。`FREEAGENT_ALLOW_AGENT=1`（または `FREEAGENT_ALLOW_SWARM_LAUNCH=1`）で許可する前に、作業の副作用を理解してください。

### 保守（バックアップ・剪定・VACUUM）

起動時（stdio / http とも）に保守が 1 回走ります（`FREEAGENT_MAINTENANCE=0` で無効。失敗してもサーバーは止めません）。

- traces の剪定（`FREEAGENT_TRACE_KEEP_DAYS` 既定 30 日）と、削除した行があるときの VACUUM
- 日次バックアップ（前回から `FREEAGENT_BACKUP_INTERVAL_H` 既定 24 時間未満ならスキップ、`FREEAGENT_BACKUP_KEEP` 既定 5 世代）

手動・スケジュール実行:

```bash
PYTHONPATH=src python -m freeagent maintain [--backup] [--vacuum] [--prune-days N] [--keep-last N] [--json]
```

## ⚙ 環境変数

**通常は既定のままで使えます。** 変えるのは、各プロバイダのキーと `FREEAGENT_STATE_DIR`（置き場を移したいとき）くらいです。

| 変数 | 既定 | 意味 |
|---|---|---|
| `FREEAGENT_STATE_DIR` | OS 標準（上記） | SQLite の置き場所。一時領域に置かない |
| `FREEAGENT_CALL_BUDGET` | 240 | 1 ツール呼び出しの壁時計予算（秒・0 で無制限） |
| `FREEAGENT_MAX_WORKERS` | 8 | 並列ワーカー上限 |
| `FREEAGENT_KB_DEADLINE` | 8 | 知識検索全体の締め切り（秒） |
| `FREEAGENT_HTTP_TIMEOUT` | 60 | 1 HTTP 要求の上限（秒） |
| `FREEAGENT_HTTP_CONNECT_TIMEOUT` | 5 | 接続タイムアウト（解決した全 IP でこの予算を共有する fail fast） |
| `FREEAGENT_DEAD_MODEL_TTL` | 21600 | 廃止・不適合モデル（`gone` / `http_404` / `http_410` / `http_422`）を選抜から外す長期クールダウン秒（0 で無効） |
| `FREEAGENT_TRACE_KEEP_DAYS` | 30 | 起動時の traces 保持日数（0 で剪定しない） |
| `FREEAGENT_BACKUP_DIR` | `<state>/backups` | バックアップ先 |
| `FREEAGENT_BACKUP_KEEP` | 5 | 残すバックアップ世代数 |
| `FREEAGENT_BACKUP_INTERVAL_H` | 24 | バックアップ間隔（時間・0 で毎回） |
| `FREEAGENT_MAINTENANCE` | 1 | 起動時の自動保守（0 で無効） |
| `FREEAGENT_TRACE_DISABLED` | 空 | `1` で traces の記録を止める |
| `FREEAGENT_MAX_PROMPTS_PER_CALL` / `FREEAGENT_MAX_MODELS_PER_CALL` | 16 / 16 | 1 回の呼び出しの件数上限 |
| `FREEAGENT_MAX_MAP_ITEMS` / `FREEAGENT_MAX_CALLS_PER_RUN` | 64 / 40 | `map` の最大件数 / `fanout` の最大呼び出し数 |
| `FREEAGENT_COALESCE_WAIT` | 5 | 同じ呼び出しの合流待ち（秒） |
| `FREEAGENT_PROVIDER_ORDER` | 18 社の既定順 | 在庫・選抜の順序（先頭は `nous`） |
| `FREEAGENT_QUOTA_RPD` / `FREEAGENT_QUOTA_RPD_<PROVIDER>` | 0 | 1 日あたりの要求上限（0 で無効・原子的に予約） |
| `FREEAGENT_HTTP_TOKEN` | 空 | HTTP の Bearer 必須化（空なら loopback の Host/Origin ガードのみ） |
| `FREEAGENT_HTTP_ALLOW_HOST` | 空 | Host ガードで追加許可するホスト名 |
| `FREEAGENT_HTTP_SESSION_TTL` | 3600 | HTTP の未使用セッション自動回収までの秒数（0 で無効・SSE 接続中は除外） |
| `FREEAGENT_HTTP_PORT` / `FREEAGENT_HTTP_HOST` | 8791 / 127.0.0.1 | 常駐ランチャ（`run_server.pyw`）の待ち受け。**Windows の監視 VBS は 8791 / 127.0.0.1 固定前提**（変える場合は VBS 側も同じ値に直す必要あり） |
| `FREEAGENT_ENV_FILE` / `FREEAGENT_KEEP_SESSION_ENV` | 空 | 常駐ランチャが読む追加の env ファイル / セッション env 除去の無効化 |
| `FREEAGENT_ALLOW_AGENT` | 空 | `freeagent_delegate` と `freeagent_swarm(action="launch")` の有効化（`1` で有効。既定は無効） |
| `FREEAGENT_ALLOW_SWARM_LAUNCH` | 空 | `freeagent_swarm(action="launch")` のみを単独で有効化（`1` で有効。既定は無効） |
| `FREEAGENT_KANBAN_DB` | 空 | `freeagent_swarm` が read-only で参照する `kanban.db` パスの明示上書き（省略時は `HERMES_KANBAN_DB` → `HERMES_KANBAN_BOARD` / `kanban/current` → `default` へ自動解決。不在・アーカイブ済みボードは `default` にフォールバック） |
| `FREEAGENT_HERMES_BIN` | `hermes` | delegate / swarm launch が起動する Hermes CLI（パス or コマンド） |
| `FREEAGENT_ADMIT_MODE` | 空 | admit の accept_mode 上書き（off / observe / auto） |
| `FREEAGENT_BASE_URL` / `FREEAGENT_API_KEY` | `http://127.0.0.1:8645/v1` / 空 | `nous`（Hermes proxy）の接続先とキー。キー未設定時は `LOCALAPPDATA` がある環境で `%LOCALAPPDATA%\hermes\proxy_token` を読む（`FREEAGENT_PROXY_TOKEN_FILE` で差し替え可） |
| `FREEAGENT_<PROVIDER>_BASE_URL` | — | 提供元の接続先を差し替え（例 `FREEAGENT_ZAI_BASE_URL`） |
| `FREEAGENT_HF_CREDITS` / `FREEAGENT_GROQ_FREE_TIER` / `FREEAGENT_CLOUDFLARE_FREE_PLAN` / `FREEAGENT_GEMINI_FREE_TIER` / `FREEAGENT_GEMINI_UNPAID_DATA_ACK` / `FREEAGENT_VERCEL_FREE_TIER` / `FREEAGENT_OLLAMA_FREE_PLAN` / `FREEAGENT_ZAI_FREE_TIER` / `FREEAGENT_MISTRAL_FREE_PLAN` / `FREEAGENT_MODELSCOPE_FREE_PLAN` / `FREEAGENT_CEREBRAS_FREE_TRIAL` / `FREEAGENT_SAMBANOVA_FREE_TIER` / `FREEAGENT_NOVITA_FREE_CREDITS` / `FREEAGENT_SILICONFLOW_FREE_TIER` / `FREEAGENT_LONGCAT_FREE_PLAN` / `FREEAGENT_OPENCODE_FREE_TIER` | 空 | 各提供元を有効にする確認フラグ（`=1` で有効。上の提供元表を参照） |
| `FREEAGENT_GITHUB_TOKEN` / `FREEAGENT_CINII_APPID` / `FREEAGENT_LIBRARIESIO_KEY` / `FREEAGENT_ZBMATH_ACK` / `FREEAGENT_QIITA_TOKEN` / `FREEAGENT_NVD_API_KEY` / `FREEAGENT_NVD_INTERVAL` | 空 | 知識ソースのキー・ゲート・間隔 |

## 🧩 Hermes 以外で使うとき

Claude Code などの MCP クライアントからも stdio で使えます。ただし既定の `nous` は Hermes のプロキシが必要です。
Hermes がない環境では API キーを使う提供元を選びます（[必要なキー・条件](#-api-キーの設定)）。

## 🧪 検証・開発者向け情報

```bash
# 全テスト（ネットワーク不要・FakeHttp ベース）
PYTHONPATH=src:. python -m unittest discover -s tests -t .

# ゲート（compileall → 全テスト）
python scripts/check.py
```

```
src/freeagent/
  __main__.py            CLI（stdio / http / maintain）
  maintenance.py         SQLite 保守（日次バックアップ・traces 剪定・VACUUM）
  protocol.py            MCP JSON-RPC（initialize / tools/list / tools/call / progress / cancel）
  transport_stdio.py     1 行 1 JSON-RPC・並列 dispatch・終了時 drain
  transport_http.py      Streamable HTTP（POST/GET SSE/DELETE・セッション・Host/Origin/トークン・/healthz）
  render.py              structuredContent → テキスト
  providers.py           ProviderSpec 18 社・カタログ・選抜・call_model・分類・クールダウン・クォータ
  source_spec.py         SourceSpec・共通ヘルパー・レート制御・fetch
  sources_builtin.py     既定 6 ソースの URL ビルダーとパーサ
  sources_extra.py       追加 24 ソース（SourceSpec 1 行＋パーサ。custom / gate / precheck）
  sources.py             レジストリ（30）・search_source・knowledge_lookup
  tools/                 think / ask(ask,panel,map,fanout) / knowledge(lookup,grounded) / models(models,diagnose)
                         / consult / agent / delegate / admit / swarm
  core/
    ctx.py               Settings / Ctx / CallScope(contextvars) / 予算
    store.py             SQLite(WAL) スキーマと原子的操作（traces・思考台帳・Swarm 共有ノート）
    kanban_ro.py         Hermes kanban.db の厳格 read-only リーダー（トポロジ・ブラックボード・進捗）
    runner.py            run_parallel / Coalescer
    httpc.py             UrllibHttp（http.client・to_thread・bounded_connect）
    util.py
tests/                   184 テスト（FakeHttp・実 stdio サブプロセス往復・HTTP ガード・セッション分離・Swarm・kanban_ro・保守）
scripts/check.py         compileall + 全テスト
scripts/windows/
  run_server.pyw         常駐サーバー起動（pythonw・env 読み込み・セッション env 除去・ログ）
  Hermes_Freeagent.vbs   監視・起動 VBS（@@REPO@@ はインストーラが置換）
  install_service.py     サービスディレクトリ・スタートアップ・監視タスクの登録
```

- CI（GitHub Actions）は ubuntu-latest / windows-latest × Python 3.11〜3.13 で `pip install -e .` → `python scripts/check.py` を実行します。
- 実測（2026-12-22・開発環境）: テスト 184 件緑（約 13.5 秒）。`tools/list` は 14 ツール・17,043 文字（compact JSON・description 合計 2,045 文字）。追加 24 ソース中 20 本で実データの引用を確認。zenodo は接続予算の共有で 25 秒期限切れ → 1.39 秒（英語）/ 2.51 秒（日本語）で 3 件取得。既定ソースは wikipedia 0.86 / crossref 2.32 / openalex 1.75 / github 0.38 / mdn 0.47 / zenodo 1.50 秒（各 2 件）。

## 📄 ライセンス

MIT — [LICENSE](LICENSE)

データは各提供元（arXiv / Crossref / OpenAlex / Wikimedia / GitHub、明示指定の DataCite / OpenAIRE / Zenodo / ROR / DOAJ / npm / crates.io / CiNii / OSV / IETF / INSPIRE-HEP / OEIS / Hugging Face / Hacker News / Software Heritage / Libraries.io / Internet Archive / Qiita / OpenReview / MDN Web Docs / DevDocs / NVD / Terraform Registry / zbMATH）の条件に従って利用し、回答には出典を表示してください。
