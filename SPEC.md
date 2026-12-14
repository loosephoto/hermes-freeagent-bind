# SPEC — hermes-freeagent-bind 内部設計

このファイルは**実装の契約**を書く。README が「何ができるか」、SPEC が「どう作るか」と「なぜそうしたか」。
数値・挙動はすべて**実測に基づく**（推測で書いた箇所は「未検証」と明記する）。

## 0. 非目標

- 推論そのものを持たない（Hermes のプロキシ＝既存の Free モデルへ委譲する）。
- 知識の**蓄積**はしない（蓄積するのは品質統計・クールダウン・進行中の相談・進行中の思考台帳だけ）。
- `freeagent_delegate` を除き、外部データを書き換えない。ローカルの作業状態への書き込みと、推論プロンプト・検索語の外部送信はある（§2）。

## 1. 構成（モジュラーモノリス）

本体は `src/freeagent_bind/server.py`（§0〜§4・§5 の横断部・§6〜§9）。通信・公開面の 3 区画は
単体モジュールへ切り出してある: HTTP トランスポート（旧 §10）= `transport_http.py`、MCP Resources と
`completion/complete`（§11）= `resources.py`、ハーネス判別（§8.6）= `harness.py`。JSON の入出力
（NaN・孤立サロゲート・文章からの JSON 抽出・複製）は `jsonutil.py` に集約した。切り出した区画は
共有ヘルパーを `S.<name>` の属性参照で呼び、**テストが差し替える名前**（`HTTP_MAX_SESSIONS`・
`_HARNESS`・`resource_list`）は呼び出し側も `S.` 経由にする。**データの一覧は 2 つの
パッケージに出している**: 知識ソース 30 種は `sources/<name>.py`（1 ソース 1 ファイル）、
プロバイダ 18 社は `providers/<name>.py`（1 社 1 ファイル）。`sources/__init__.py` のレジストリが
`SOURCES` / `KB_BACKENDS` を import 順に 1 回だけ組み立て、`providers/__init__.py` が
`PROVIDER_SPECS` と `PROVIDER_ORDER` の既定順を作る（既定順の手書き列挙は持たない）。区画の追加は「行を足す」ではなく
「新§を立てる」で行い、冒頭 docstring の目次も同時に更新する（目次が古いと全体が見えなくなる）。

- **ソース追加は 3 手**: (1) `sources/<name>.py` を作る (2) `sources/__init__.py` の import に足す
  (3) 既定には入れない（規約 28）。`server.py` の `SOURCES` / `KB_BACKENDS` 行はもう存在しない。
- **ソースは共有ヘルパーを `S.<name>` の属性参照で呼ぶ**。テスト 472 箇所が `patch.object(server, ...)`
  で server の名前（`kb_json` 105・`provider_http` 40・`_kb_rate_acquire` 22 …）を差し替えるので、
  直接名で呼ぶと差し替えが届かず「テストは緑のまま本物を叩く」状態になる。`server.py` 側の互換は
  `globals().update(sources.EXPORTS)` が担う（定数・専用ヘルパーも含む）。
- **直接実行を壊さない**: `python server.py` / `runpy.run_path(server.py)` は冒頭の互換シムが
  パッケージ版の `main()` を呼ぶ（配布物は今も stdio スクリプト 1 本）。

| 区画 | 内容 |
|---|---|
| §0 | 定数・環境変数・プロバイダ仕様 |
| §1 | ユーティリティ（防御的変換・テキスト類似・原子書き込み） |
| §2 | 永続ストア（§2.1 クールダウン / §2.2 品質統計 / §2.3 トレース / §2.4 相談セッション / §2.5 プロバイダ認証の記憶 / §2.6 思考台帳 / §2.7 台帳の構造） |
| §3 | プロバイダとモデル（Free 判定・解決・選抜・並列実行・§3.5 クォータ） |
| §4 | サブ LLM 呼び出し（フォールバック・空応答・CoT 検出） |
| §5 | 知識バックエンド30種（**実装は `sources/<name>.py`**。ここには横断検索・締め切り・引用統合・ホスト予算だけを残す）＝既定6＋§5.9 DataCite / §5.10明示許可代替 / §5.11ホスト予算 / §5.12 OpenAIRE / §5.13引用統合 / §5.14 Zenodo / §5.15 ROR / §5.16 DOAJ・npm・crates.io / §5.17 CiNii（appid必須） / §5.18 OSV・IETF / §5.19 科学（医学・生物学は対象外） / §5.20 HN・Software Heritage・Libraries.io（キー必須） / §5.21 Internet Archive（明示指定のみ） / §5.22 Qiita（明示指定のみ） / §5.23 OpenReview（明示指定のみ） / §5.24 MDN・DevDocs（明示指定のみ） / §5.25 NVD・Terraform Registry・zbMATH（明示指定のみ・zbMATH は規約同意が前提）） |
| §6 | ツール実装（13本、§6.11 本文の注入番号・引用認定・§6.32 受付と報告・§6.37 記録からの診断） |
| §7 | ツール定義（`TOOLS` / `HANDLERS`） |
| §8 | 表示（`render`） |
| §8.5 / §8.6 | 失敗時の「次の一手」（`next_action`） / ハーネス判別（Hermes 以外で起動されたときの警告） |
| §9 | JSON-RPC 2.0 / stdio |
| §10 | HTTP (StreamableHTTP) トランスポート（1 プロセス共有） |
| §11 | MCP Resources / Completions（オンデマンド知識・スキル公開・URI 補完） |

**依存は標準ライブラリのみ**。遅延 import するネイティブ拡張は、stdio 起動後に import すると
ツールが無応答になる環境があるため、必要なら起動前に import する（このサーバーは現状それを要しない）。

## 2. 状態ファイル（`FREEAGENT_STATE_DIR`）

| ファイル | 内容 | 消えてよいか |
|---|---|---|
| `cooldowns.json` | 429/404 で「いつまで使わない」か | 消えてよい（次の 429 で再記録） |
| `model_stats.json` | モデル別の成功・空応答・CoT 混入・切断・エラー観測（種類別） | 消えると品質順が初期化＝死んだモデルを選び直す |
| `traces.jsonl` | 1 行 1 呼び出しのメタデータ（**本文は残さない**。`answer_sha1` のみ） | 消えてよい |
| `sessions.json` | 進行中の相談（問い・ラウンド・メインの回答） | 消えると往復が切れる（TTL 1 時間） |
| `thoughts.json` | 進行中の思考台帳（思考・計画・分岐の状態・改訂の印・仮説の状態・見積りの履歴・検証結果・代替案） | 消えると思考の連鎖が切れる（TTL 2 時間・台帳 32 件・1 台帳 24 思考） |
| `provider_auth.json` | 認証で失敗したプロバイダ（15 分・自動選抜から外す） | 消えてよい（次の 403 で再記録） |
| `provider_credit.json` | クレジット枯渇（402）を起こしたプロバイダ（15 分・自動選抜から外す） | 消えてよい（次の 402 で再記録） |
| `confidence_calibration.json` | `consult(debate_depth=deep)` の確信度帯ごとの立場変更率（§6.52） | 消えると較正の履歴が初期化 |
| `model_catalog.json` | プロバイダ別のモデル一覧（TTL 600 秒・§4.4） | 消えてよい（次の選抜で取り直す。**プロセスをまたいで温かくするためだけ**のキャッシュ） |
| `quota.json` | 宣言した提供元の RPM/RPD/TPM/TPD 使用量（UTC 境界・§3.5） | 消えると当日のカウントが 0 に戻る（宣言が無ければ作らない） |
| `admit_policy.json` / `admission.jsonl` | 外部依頼の受付ポリシーと認可・報告の記録（§6.32） | 消えると過去の trigger の冪等 replay が効かなくなる |

いずれも **tmp へ書いて `os.replace` で原子置換**し、`threading.Lock` で保護する。原子置換は
**書きかけの `<name>.<pid>.<tid>.tmp` を掃除してから**行う（実測: 途中で落ちた書きかけが状態
ディレクトリに残り、再起動のたびに増えた）。掃除は 60 秒より古いものだけを対象にする（並行して
書いている別スレッドの一時ファイルを消さないため。書き込みはロックの内側なので古い残骸は放棄済み）。**一時領域には
置かない**（統計とクールダウンが消えると挙動が巻き戻る）。`note_observation` はメモリ更新後に品質統計を
原子的に保存する。統計はモデル単位で半減期（既定 14 日）により成功・失敗カウンタを同じ比率で減衰し、
60 日より古いモデルと 400 件を超える古い履歴を prune する。保存スナップショットは Lock の内側で複製し、
並行書き込みによる辞書変更を防ぐ。**環境障害（`is_env_failure`）の経路ではどれも書かない**（§10 の 2）。
バックエンド全滅の検査では、推論を伴う呼び出しによってこのディレクトリに**新しいファイルが増えない**。
既存ファイルを削除する契約ではなく、推論を伴わない思考ノートの記録は保存できる。

## 3. 数値引数の契約

- `as_int(value, default, lo, hi)` / `as_float(value, default)` は**例外を出さない**。
- **非有限（inf / nan）は既定値へ落とす**。`"1e999"` → inf → `int(inf)` は OverflowError を投げる
  （実測でこの経路から例外が漏れた）。
- 文字列引数は**文字列だけ**を受ける。数値の `prompt` は呼び出し側の誤りとして空扱い＝エラーで返す
  （意味不明な推論を走らせるより、誤りを早く見せるほうが安全）。

## 4. モデル解決と選抜

### 4.1 プロバイダ（18 つ）

| プロバイダ | base_url | Free 判定 | 一覧の取得 | 実測（`openrouter` と `huggingface` は 2026-11-17 に再測） |
|---|---|---|---|---|
| `nous` | ローカルプロキシ | プロキシの申告 | 要プロキシ起動 | プロキシ停止中は接続エラー |
| `openrouter` | `openrouter.ai/api/v1` | `:free` または pricing が全部 0 | **未認証可** | 470 モデル / Free 17（`:free` 14 ＋ 0 円 SKU 3）/ 生存 11（2026-11-17 再測） |
| `nvidia` | `integrate.api.nvidia.com/v1` | `free_kind="credit"`（全件が無料枠） | **未認証可** | 82 モデル / **55 件が 404=EOL** / 生存 15 |
| `huggingface` | `router.huggingface.co/v1` | **提供元単位**（`providers[].is_free` または pricing 0）。**opt-in**（`FREEAGENT_HF_CREDITS=1`）のときだけクレジット枠として全件 Free | **未認証可** | 164 モデル / Free 0 / 生存 0（全件 402。2026-11-17） |
| `groq` | `api.groq.com/openai/v1` | Free plan確認 + 3 ID許可リスト | API key必須 (`/models`) | 未実測（資格情報なし）。Free limitsは組織/モデル別 |
| `cloudflare` | `api.cloudflare.com/client/v4/accounts/{id}/ai` | Workers Free確認 + 2 ID許可リスト | API token必須。`/models/search?format=openrouter` | 未実測（資格情報なし）。Free割当 10,000 Neurons/日 |
| `gemini` | `generativelanguage.googleapis.com/v1beta/openai` | Unpaid確認・データ利用確認 + 2 ID許可リスト | API key必須 (`/models`) | 未実測（資格情報なし）。OpenAI互換はBeta |
| `vercel` | `ai-gateway.vercel.sh/v1` | Free tier確認 + 15 ID許可リスト | API key必須 (`/models`) | カタログ **406 件**（未認証可・各行に pricing）。Free Tier 対象は **15 件**を実測採取 |
| `ollama` | `ollama.com/v1` | Free plan確認 + `free_kind="credit"` | API key必須 (`/models`) | カタログ **17 件**（未認証可・pricing なし）。starter の範囲は非公開 |
| `zai` | `api.z.ai/api/paas/v4` | Free tier確認 + 3 ID許可リスト | API key必須 (`/models`) | 一覧は**有料の旗艦 11 件だけ**を返し Free の 3 ID を含まない（実測 2026-10-23）→ 許可リストの ID を在庫として補う（`synthesize_free_ids`。既定は無効）。Free の 3 ID は推論 200、有料は 429 `Insufficient balance` |
| `mistral` | `api.mistral.ai/v1` | Experiment plan確認 + `free_kind="credit"` | API key必須（未認証は 401） | カタログは認証必須のため未実測。Experiment plan は月 約10億トークン・電話確認・RPM 低め |
| `modelscope` | `api-inference.modelscope.cn/v1` | 無料枠確認 + `free_kind="credit"` | **未認証可** | カタログ **37 件**（pricing なし・日次枠で回復）。Qwen / DeepSeek / GLM / Step など |
| `cerebras` | `api.cerebras.ai/v1` | Free trial（$5・カード登録・30 日）確認 + `free_kind="credit"` | API key必須（未認証 401 `Wrong API Key`） | 未実測（資格情報なし）。クレジット失効後は従量課金 |
| `sambanova` | `api.sambanova.ai/v1` | 支払い方法なし＝Free tier の確認 + `free_kind="credit"` | **未認証可** | カタログ **5 件**（未認証 200・実測 0.2 秒）。Free tier は 20 RPM / 20 RPD（公式レート制限表） |
| `novita` | `api.novita.ai/v3/openai` | 無料クレジット（$0.5〜$1・期間限定）の確認 + `free_kind="credit"` | **未認証可** | カタログ **95 件**（未認証 200・実測 2.0 秒）。クレジットを使い切ると課金 |
| `siliconflow` | `api.siliconflow.com/v1` | 無料モデルの確認 + `free_kind="credit"` | API key必須（未認証 401 `Token is invalid`） | 未実測（資格情報なし）。無料モデルはレート制限固定。中国版は `api.siliconflow.cn/v1` |
| `longcat` | `api.longcat.chat/openai/v1` | 公開ベータ無料枠（公称 50 万トークン/日）の確認 + `free_kind="credit"` | API key必須（未認証 401） | 未実測（資格情報なし）。Meituan の OpenAI 互換エンドポイント |
| `opencode` | `opencode.ai/zen/v1` | `-free` 接尾辞の許可リスト **8 件**（一覧に pricing が無いため） | API key必須（未認証 401） | 一覧 **40 件**（キーで 200）・`-free` は 8 件。**この環境のキーは推論 403 `Model access is disabled`**（キー権利の問題。無料モデルも同じ） |

### 4.1.1 追加プロバイダの Free / 課金防護

**v0.12.0 で 6 社を追加**（`cerebras` / `sambanova` / `novita` / `siliconflow` / `longcat` / `opencode`）。
候補は GitHub の `freellmapi`（MIT）の provider 目録から取り、**無認証 `GET /models` で生存を実測**した
（200＋JSON＝公開カタログ / 401・403＝存在してキーが要る / 404・例外＝廃止）。
**非公式リレー（`xkiro` / `navy` / `ainative` / `llm7` / `kilo` / `routeway` / `requesty` / `unorouter` 等）は
採用しない** — 利用条件と再配布の許諾が確認できず、規約 33（非公式・無文書の経路は採らない）に反する。
5 社は `free_kind="credit"`（プラン/クレジットの確認変数が必須）、`opencode` だけは `-free` 接尾辞の
許可リスト方式（一覧に pricing が無いため）。追加は `PROVIDER_ORDER` の**末尾**（オプトイン）。


- Groq / Cloudflare / Gemini / Vercel / Ollama / Z.ai / Mistral / ModelScope はAPIからアカウントの課金tierを確実に判定できないため、必要なAPI資格情報に加えて専用の確認envを必須にする。確認envは文字列 `1` / `true` / `yes` / `on` のいずれかのみ有効。値は利用者の申告であり、実際の契約をAPI検証するものではない。プラン/Billing設定を変更したら確認envを外す。
- 許可リスト方式のプロバイダ（Groq / Cloudflare / Gemini / Vercel / Z.ai）はモデル一覧のpricingが0でもFreeとはみなさず、`free_model_ids` の完全一致だけをFreeにする。`call_model` の明示model指定も同じ許可リストで拒否し、catalogに出た有料/未知モデルへ直接HTTPしない。
- Groqは `GROQ_API_KEY` と `FREEAGENT_GROQ_FREE_TIER=1` が揃った時だけ一覧/推論を有効化。許可IDは `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`。Free planの上限はモデル・組織ごとに変わるためアカウントのLimitsを確認し、Developer planは従量課金であることを警告する。
- Cloudflareは `CLOUDFLARE_API_TOKEN`、32桁hexの`CLOUDFLARE_ACCOUNT_ID`、Workers AI Read権限、`FREEAGENT_CLOUDFLARE_FREE_PLAN=1` が揃った時のみ利用。チャットは `/v1/chat/completions`、モデル一覧はアカウントREST APIの`format=openrouter`を使う（互換APIの`/models`ではない）。Free許可IDは `@cf/openai/gpt-oss-20b` と `@cf/zai-org/glm-4.7-flash`。Workers Freeは10,000 Neurons/日超過後に処理停止、Workers Paidは超過分を課金するため、Free plan確認を外さない。CloudflareはCustomer Contentをモデル学習/サービス改善に使わないと明記する（ストレージサービス連携時は保存される可能性）。
- Geminiは `GEMINI_API_KEY`（別名 `GOOGLE_API_KEY`）、`FREEAGENT_GEMINI_FREE_TIER=1`、`FREEAGENT_GEMINI_UNPAID_DATA_ACK=1` が全て揃った時のみ利用。許可IDは `gemini-3.8-flash` と `gemini-3.7-flash`。Free/unpaid tierでは入力・出力がGoogle製品改善に利用され、人手レビューされる場合があるため、機密・個人情報を送らない。
- Vercel AI Gatewayは `AI_GATEWAY_API_KEY` と `FREEAGENT_VERCEL_FREE_TIER=1` が揃った時のみ利用。Free tierは**月 $5 のクレジット**で、使えるのは **Free Tier 対象モデルだけ**（カタログ 406 件すべてではない）。対象は公式モデル一覧の `freeTier` フィルタから **15 件を実測採取**して許可リストにした（2026-10）。**$0 価格のモデルとは一致しない**（実測: 15 件中 $0 は 3 件のみで、残りは有料価格だがクレジット対象）。対象は増減するため `probe` で生存を確かめ、外れた ID は許可リストから外す。クレジットを購入すると paid tier に移り月次の無料クレジットは適用されない。
- Ollama Cloudは `OLLAMA_API_KEY` と `FREEAGENT_OLLAMA_FREE_PLAN=1` が揃った時のみ利用。Free planは **starter モデル向けの月次クレジット**で、**どの ID が starter かは提供元が公表しておらず**、一覧 17 件も pricing を持たない（実測）ため許可リストを作れない。よって `free_kind="credit"`（クレジット枠）として扱い、**無料対象はカタログの一部**であることを明記し、`probe` で実際に応答するモデルを確認してから使う。対象外のモデルは 402 を返すが、402 はフォールバック対象でプロバイダ記憶には入れない（§3）。同時 1 リクエスト。提供元はプロンプト/応答をログ・学習しないと明記している。
- Z.aiは `GLM_API_KEY`（別名 `ZAI_API_KEY` / `ZHIPUAI_API_KEY`）と `FREEAGENT_ZAI_FREE_TIER=1` が揃った時のみ利用。許可IDは `glm-4.7-flash`, `glm-4.5-flash`, `glm-4.6v-flash`（公式価格表で $0）。**提供元の一覧 API はこの 3 件を返さない**（実測 2026-10-23: 有料の旗艦 11 件だけ）ため、許可リストの ID を在庫として補う（`synthesize_free_ids` + `_with_allowlisted_rows`）。実測: 3 件は推論 200、有料の `glm-5.3-flash` / `glm-4.5` は 429 `{"code":"1113","message":"Insufficient balance or no resource package"}`。
- Mistral La Plateformeは `MISTRAL_API_KEY` と `FREEAGENT_MISTRAL_FREE_PLAN=1` が揃った時のみ利用。Experiment plan（無料・月 約10億トークン・電話確認・RPM 低め）は API から Free/paid を判定できないため `free_kind="credit"`（クレジット枠）として扱い、対象は `probe` で確認する。並列 fan-out より長文・少数リクエスト向き。
- ModelScopeは `MODELSCOPE_API_KEY`（別名 `MODELSCOPE_API_TOKEN`）と `FREEAGENT_MODELSCOPE_FREE_PLAN=1` が揃った時のみ利用。API-Inference の無料枠（公称 2,000 リクエスト/日・日次回復）は一覧 37 件が pricing を持たない（実測）ため `free_kind="credit"` として扱い、対象は `probe` で確認する。
- これらのallowlistはFree提供条件の保守対象。提供元仕様/モデル提供条件を定期確認し、実アカウントが無い状態では認証付き一覧・推論成功を主張しない。
- 根拠: [Groq rate limits](https://console.groq.com/docs/rate-limits) / [billing](https://console.groq.com/docs/billing-faqs); [Cloudflare model search](https://developers.cloudflare.com/api/resources/ai/subresources/models/methods/list/) / [pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/) / [OpenAI compatibility](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/) / [data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/); [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) / [OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai) / [terms](https://ai.google.dev/gemini-api/terms); [Vercel AI Gateway pricing](https://vercel.com/docs/ai-gateway/pricing) / [models](https://vercel.com/ai-gateway/models?freeTier=true) / [OpenAI compatibility](https://vercel.com/docs/ai-gateway/openai-compatibility); [Ollama Cloud](https://docs.ollama.com/cloud) / [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility) / [pricing](https://ollama.com/pricing); [Z.ai pricing](https://docs.z.ai/guides/overview/pricing) / [GLM OpenAI compatibility](https://docs.z.ai/guides/develop/http/introduction); [Mistral La Plateforme pricing](https://mistral.ai/pricing) / [OpenAI compatibility](https://docs.mistral.ai/api/); [ModelScope API-Inference](https://modelscope.cn/docs/model-service/API-Inference/intro) / [rate limits](https://modelscope.cn/docs/model-service/API-Inference/limits).

- **HF はトップレベルに料金と文脈長を持たない**。`providers[]` の各要素が `pricing` / `context_length` /
  `is_free` / `status` を持つので、`status == "live"` かつ無料の提供元があるときだけ Free と判定する
  （停止中の提供元を数えると「無料で使える」と嘘をつく）。文脈長は提供元の最大値。


### 4.1.2 キーと確認変数（`providers/<name>.py` の `key_env` / `required_env_flags` と一致させる）

| プロバイダ | キー（`key_env`・別名） | 必須の確認変数 |
|---|---|---|
| `nous` | 不要（プロキシが資格情報を付与） | — |
| `openrouter` | `OPENROUTER_API_KEY` | — |
| `nvidia` | `NVIDIA_API_KEY` | — |
| `huggingface` | `HF_TOKEN`（別名 `HUGGINGFACE_API_KEY` / `HUGGINGFACEHUB_API_TOKEN`） | — （在庫に載せるには**任意の opt-in** `FREEAGENT_HF_CREDITS`） |
| `groq` | `GROQ_API_KEY` | `FREEAGENT_GROQ_FREE_TIER` |
| `cloudflare` | `CLOUDFLARE_API_TOKEN` ＋ `CLOUDFLARE_ACCOUNT_ID`（32 桁 hex） | `FREEAGENT_CLOUDFLARE_FREE_PLAN` |
| `gemini` | `GEMINI_API_KEY`（別名 `GOOGLE_API_KEY`） | `FREEAGENT_GEMINI_FREE_TIER` / `FREEAGENT_GEMINI_UNPAID_DATA_ACK` |
| `vercel` | `AI_GATEWAY_API_KEY` | `FREEAGENT_VERCEL_FREE_TIER` |
| `ollama` | `OLLAMA_API_KEY` | `FREEAGENT_OLLAMA_FREE_PLAN` |
| `zai` | `GLM_API_KEY` | `FREEAGENT_ZAI_FREE_TIER` |
| `mistral` | `MISTRAL_API_KEY` | `FREEAGENT_MISTRAL_FREE_PLAN` |
| `modelscope` | `MODELSCOPE_API_KEY` | `FREEAGENT_MODELSCOPE_FREE_PLAN` |
| `cerebras` | `CEREBRAS_API_KEY` | `FREEAGENT_CEREBRAS_FREE_TRIAL` |
| `sambanova` | `SAMBANOVA_API_KEY` | `FREEAGENT_SAMBANOVA_FREE_TIER` |
| `novita` | `NOVITA_API_KEY` | `FREEAGENT_NOVITA_FREE_CREDITS` |
| `siliconflow` | `SILICONFLOW_API_KEY` | `FREEAGENT_SILICONFLOW_FREE_TIER` |
| `longcat` | `LONGCAT_API_KEY` | `FREEAGENT_LONGCAT_FREE_PLAN` |
| `opencode` | `OPENCODE_ZEN_API_KEY`（別名 `OPENCODE_GO_API_KEY`） | `FREEAGENT_OPENCODE_FREE_TIER` |

- 接続先は `FREEAGENT_<提供元名>_BASE_URL` で上書きできる（`nous` だけは `FREEAGENT_BASE_URL`。
  実測: `*_BASE_URL` を別名で用意すると、どの変数が効くのか分からなくなるため 1 つに絞っている）。
- 確認変数は**利用者の申告**で、契約を API で検証したものではない（§4.1.1）。プランを変えたら外す。
- この表は `providers/<name>.py` の `SPEC` から写している。**追加・変更したら実装を正**にして直す
  （`tests/test_docs_provider_table.py` が名前・キー・確認変数の一致を検査する）。

### 4.2 一覧は実態と乖離する（`probe`）

- `freeagent_models` の `probe: true` は候補を**実際に呼ぶ**（空応答時は予算を上げた再試行がある）。判定は 5 分類:
  **応答成功 → `alive`** / **404/410 → `gone`（除外）** / **401・認証署名を持つ 403 → `auth`（除外）** /
  **timeout・空応答 → `slow`（残す）** / **429・5xx・402・提供元/CDN の 403 → `error`（残す）**。
  **生きているが今は応えない**ものを永久に隠さないため。
- **403 を全部「権限なし」にしない**（`_is_auth_error` の署名一致で判定。401 だけは無条件で認証）。
  実測で 403 の出所は 3 つある: (a) トークン権限不足（`does not have sufficient permissions…`）＝
  プロバイダ記憶の対象、(b) モデル単位の提供元制限（OpenRouter の `:free`）、(c) **CDN のブロック**
  （HF の `:together` 経由が **Cloudflare Error 1010 "Access denied"**）。(b)(c) を認証失敗にすると
  **プロバイダ全体を 15 分止めて、生きている他モデルまで選抜から消える**。
- エラー文言に `HTTP 401/403` のような**曖昧な表記を書かない**。生存確認はエラー文字列の
  `http 401` を部分一致で見るため、403 の文言が 401 に誤マッチした（実測）。ステータスは実際の値を書く。
- 生存確認は **`allow_fallback=False`** で行う。フォールバックを有効にすると他プロバイダの応答が
  「生存」と誤判定する（実測: HF の 403 が OpenRouter の応答で隠れた）。
- 生存確認のタイムアウトは短く（既定 25 秒）。モデル既定の 180 秒だと 1 件の遅いモデルが探索全体を止める。
- `probe: true` は実際にモデルを呼ぶため、`free_only` 省略時でも自動的に Free モデルのみを対象とし、
  `provider` 未指定時は資格情報が揃った（`provider_ready`）プロバイダを優先する。また `call_model(..., free_only=True)`
  はキャッシュ済み一覧で `free=False` と判明している有料モデルを拒否し（`:free` 付き ID は完全一致を先に見る）、
  `provider_http` の推論 POST は `not provider_ready(provider)` なら空 Bearer を送らず即座に未設定エラーを返す。
- HTTP 500 等の本文中に `not found` を含む応答（実測: NVIDIA NIM の未認証応答 `HTTP 500: ... Authorization<Bearer> was not found`）が
  `gone`（404 廃止）に化けないよう、`classify_error` と `probe` 判定では 5xx / 401 / 403 のステータス判定を `not found` 部分一致より優先する。
  既に 404/410 でクールダウン中のモデルを再度 `probe` した場合は `cooling_reason` を引き継いで `gone` として除外する。
- 結果は通常のストアへ流れる（`gone` はクールダウン 1 時間、`auth` はプロバイダ記憶 15 分）。
  `scripts/warmup_models.py` が全プロバイダを一巡して定着させる。

### 4.3 選抜

- 参照は `provider/model`。Free 判定はプロバイダごとの規則（`:free` サフィックス / 価格 0 /
  プロバイダ固有のフラグ）で行い、**一覧を取得できたときだけ**判定する（取得失敗を「Free 0 件」と
  混同しない）。
- モデルは**消える前提**。呼び出しのたびに一覧から解決し、落ちたら代替へ回す。落とす条件は
  `_FALLBACK_STATUS = {402,400,401,403,404,410,429,500,502,503,504}`（`_MAX_ATTEMPTS = 4`）。
  `402`（クレジット枯渇）も**フォールバック対象**。入れないと代替へ回らず即エラーで止まる（実測: HF の月次無料枠が尽きたとき全モデルが 402 になり、パネルが「失敗」に見えた）。402 はキーや権限の問題ではないので `provider_auth.json`（認証失敗）には入れず、**別ファイル `provider_credit.json` にプロバイダ単位で**覚える（既定 15 分・`FREEAGENT_CREDIT_TTL`）。実測（2026-11-17）: HF は 164 件すべてが同じ「Purchase pre-paid credits」を返し、モデル単位のクールダウンだけでは候補の数だけ 402 を繰り返した。通れば `clear_provider_credit` で即座に戻す。
- `select_models(size, requested, prefer, exclude)` の優先順は **明示 > prefer > 品質統計**。
  選んだ根拠（`available` / `status` / `notes`）を返す。
- **クールダウン中は除外せず後回し**（空きが足りないときだけ補充）。除外にすると選択肢が痩せ、
  後回しにしないと「選択直後に 429 → 全候補がクールダウン中 → 1 体へ縮退」が起きる（実測）。
- **選抜はプロバイダを巡回させる**（`diverse_order`）。品質観測が無いモデルは同点になり、素の順序だと
  モデル ID のアルファベット順で 1 プロバイダが枠を独占する（実測: 4 体選抜のうち 3 体が
  `huggingface/…`）。プロバイダ順は最良モデルの順位で決めるので品質順は捨てない。
- **認証で失敗中のプロバイダは自動選抜から外す**（`provider_auth.json`、既定 15 分）。明示 `requested`
  は常に試す＝キーを直せば即復帰する。除外は `notes` に出す（黙って隠さない）。
- **非チャットモデルは自動選抜とフォールバックから外す**（§3.2）。無料一覧には埋め込み・ガード/安全
  分類器・画像/音声生成・OCR が混ざる（実測: Free 102 件中 30 件＝約 29%）。目印は**2 群に分ける**。
  **A 群（用途が対話でない: 埋め込み・再ランク・ガード/分類器・報酬・OCR/パース・音声認識）は出力
  モダリティの宣言より優先**して外す — 宣言は「テキストを出力するか」しか答えないため
  （実測: OpenRouter は `nvidia/nemotron-3.5-content-safety:free` を `output_modalities: ["text"]` と
  宣言するが、返るのは "User Safety: safe" という分類結果で、`think` の検証者に選ばれると判定不能に
  なり、反証が 1 件も得られなかった）。**B 群（視覚入出力・生成: `vision` / `vlm` / `lyria` /
  `diffusion` 等）は対話モデルにも付きうる**ので（`...-vision-instruct` は視覚入力の対話モデル）、
  **提供元の宣言があればそちらを優先**する。宣言が無い一覧（NVIDIA など）は両群の ID 目印で保守的に
  外す（目印は**区切りに囲まれた語**だけに当てる）。**明示指定は在庫の全 Free で確認する**ので
  名指ししたモデルはこれまでどおり試す。`freeagent_models` は `non_chat_candidates` に件数を出し、
  一覧では見えるままにする。

#### 4.3.1 並べ方の strategy（v0.17.0）

「誰を働かせるか」の**並べ方**だけを差し替え可能にした（`FREEAGENT_SELECT_STRATEGY`）。
`diverse_order`（プロバイダ巡回）は共通の後段なので、どの strategy でも 1 社が独占しない。

| strategy | 並べ方 | 用途 |
|---|---|---|
| `quality`（既定） | `rank_models`＝Beta 事後 mean + 0.25·sd（観測の少ないモデルを試す） | 通常運用。**v0.16.0 までと同一** |
| `catalog` | 一覧が返した順 | 切り分け・比較（品質統計を効かせない） |
| `least_busy` | 提供元の実行中本数（`_ProviderGate` の in_flight）が少ない順。同点は品質順 | 同時実行が詰まるとき |

未知の値は `quality` に落ちる（起動を止めない）。選んだ根拠は `select_models` の info の
`selection_strategy` に載る。`scripts/measure_quality.py --select-strategy <name>` で
**サーバーが実際に選ぶモデル**のまま A/B できる（未指定は従来どおり一覧の先頭から）。
回帰は `tests/test_selection_strategies.py`（7 件・同点で揺れないことと多様性の維持を含む）。

#### 4.3.2 タスク分類カスケード（v0.23.0・§3.7）

「どの層のモデルに当てるか」を**呼び出しの形から決定的に**決める。**分類のための追加 LLM 呼び出しはしない**
（1 回分類すると、その分だけ枠・クォータ・待ち時間を使う）。

| 層 | 条件（`route_tier`） | 並べ方（`_tier_order`） |
|---|---|---|
| `light` | `freeagent_map` / `freeagent_ask` かつ `0 < max_tokens <= FREEAGENT_ROUTING_LIGHT_MAX_TOKENS`（既定 400）かつ本文が `ROUTING_LONG_CHARS/2` 未満 | 品質の下限（既定 0.5）を満たす**観測済み**を平均所要時間の速い順 → 未観測 → 品質不足/遅い |
| `long` | 本文の合計が `FREEAGENT_ROUTING_LONG_CHARS`（既定 6000）以上 | **打ち切り率（trunc / n）の低い順**（観測が無いモデルは 0.5 として品質順の位置） |
| `reason` | それ以外（`panel` / `consult` / `grounded` / `think` の検証など） | 品質順（`quality` strategy と同じ＝従来の挙動） |

- **既定は off**（`FREEAGENT_ROUTING=auto` で有効）。off では並びを**1 ミリも変えない**
  （`tests/test_routing.py` の `test_off_is_identical_to_baseline` が固定）。
- 層は**呼び出し側スレッドのスレッドローカル**に置く（`_routing_scope`）。選抜は `handler` の中の同じ
  スレッドで走るので層が見える。`run_parallel` のワーカーへは渡さない＝層は「誰を選ぶか」だけに効き、
  実行の分岐は作らない。`handle_tool_call` は例外時も `finally` で層を戻す。
- 測定用に層を強制できる（`FREEAGENT_ROUTING_TIER=light|long|reason`。未知の値は無視）。
  `scripts/measure_quality.py --select-strategy quality` と組み合わせて A/B を取る。
- 選んだ層は `select_models` の info の `cascade_tier` に載る（`off` のときも `"off"` を返す＝隠さない）。
- **層が効くのは選抜を通るツールだけ**（`map` / `panel` / `grounded` / `fanout` / `agent` / `ask`）。
  v0.23.0 では `freeagent_ask` が `default_model()` を 1 回呼ぶだけで `select_models` を通らず、
  層の対象外だった（第 1 版の A/B がこれで空振りした）。**v0.23.1 で `default_model()` を
  `select_models(1)` に変えた**（カタログ順の先頭が冷却中・低品質でも選ばれていた不都合の修正）ため、
  `ask` も選抜を通る＝層（`long` など）が効く。**既定は off のままなので、off の並びは変わらない**。
- 実測（探索的・n=2・各条件 2 反復・実モデル 7 体）: `map`（3 要素・`max_tokens` 200）で
  off = `laguna-s-2.1`・壁 17.0 秒・抽出一致 6/6 / `auto`(light) = `solar-mini4`・壁 **10.8 秒（−37%）**・6/6。
  `panel`（reason）は選抜が off と同一で壁 3.8 → 3.5 秒・正答 2/2。**小標本なので方向づけ**として扱い、既定は off。

### 4.4 一覧の取得（§3.3・並列・締め切り・プロセス間キャッシュ）

`fetch_provider_models` / `all_models` / `provider_status` は選抜の入口で、**サブLLM のツール
（`ask` / `panel` / `grounded` / `think` …）が必ず通る**。ここが直列だと、遅いプロバイダ 1 つの
待ち時間がそのまま利用者の待ち時間になる（1 リクエストの上限は `min(30.0, READ_TIMEOUT)`）。

- **取得の順序はメモリ → ディスク → HTTP**。ディスク（`model_catalog.json`）の TTL は 600 秒で、
  メモリと同じ。stdio はセッションごとに新しいプロセスなので、ディスクが無いと**起動のたびに
  全プロバイダへ投げ直していた**（実測 0.842 秒・直列）。
- **並列 + 締め切り**: プロバイダごとに専用スレッドで投げ、`FREEAGENT_CATALOG_DEADLINE`（既定 10 秒）
  で打ち切る（プロバイダはすべて別ホストなので同時でよい）。合計は max(各プロバイダ) になる。
- **間に合わなかった分は前回の成功値で埋める**（メモリ → ディスク・TTL 無視）。**取得の「失敗」は
  埋めない** — 空 + `error` のまま返し、`provider_status` に出す（規約 8。締め切り超過は「分からない」、
  失敗は「分かった上で取れない」で別物）。
- **単一飛行**（`_MODELS_INFLIGHT`）: 同じプロバイダの取得が進行中なら待つ（並列ツール呼び出しで
  上流へ二重に投げない。`_kb_cached` と同じ型）。
- **書くのは成功したときだけ**（空では書かない）。`FREEAGENT_STATE_DIR` の下に
  `model_catalog.json`（`version` + `providers`）を tmp + `os.replace` で置き、`_file_lock` で
  プロセス間を直列化し、読みは mtime が変わったときだけ読み直す。`FREEAGENT_CATALOG_CACHE=0` で無効化。
  バックエンド全滅の検査（`check_offline.py`）は「状態ディレクトリにファイルが増えない」ことを見るので、
  失敗時に書かないことが契約になる。
- **実測（2026-10-21・この環境）**: `all_models()` 冷 0.842 秒（直列）→ 0.693 秒（並列）。
  新しいプロセスで最初の選抜まで 0.31〜0.75 秒 → **0.0025 秒**（ディスクが温かいとき）。
  `all_models()` を別プロセスから: 0.7965 秒 → **0.005 秒**。
- 選抜を知識取得と**重ねる**案（`grounded` で先に選抜スレッドを起動）は**採らなかった**。早期返却
  （根拠 0 件）の経路で提供元へ一覧要求を出す契約違反になり（`tests/test_knowledge_extensions.py` が
  固定している）、ディスクキャッシュで縮むのは初回の 0.3 秒だけなので割に合わない。

### 4.5 並列実行の予算（`Deadline`・v0.16.0）

`run_parallel` は `Deadline` を渡されると**残り時間で回収を打ち切る**。Python のスレッドは強制終了
できない（anyio の文書も「shutdown にはコード側の完全な協力が要る」と明記）ので、打ち切り＝
**回収をやめる**ことであり、投入済みの呼び出しは裏で完了する（キャッシュ・統計・クォータには正しく残る）。
未回収の位置は `{error, dropped: true, timed_out: true}` で埋め、**黙って `None` にしない**（規約 8・63）。
まだ走っていないジョブは `cancel_futures=True` で取り消す（枠・クォータを無駄に使わない）。

- 既定は `FREEAGENT_CALL_BUDGET`=240 秒（0 で無制限）。**MCP クライアントの待ちは実測 300 秒**で、
  300 秒で切られると取れていた結果も失われる。その手前で切って**脱落として見せる**。
- 予算は **`handle_tool_call` が 1 回ぶんだけ作る**（`budget_scope()` ＝ スレッドローカル）。
  `ask_many` / `ask_map` / `tool_map` / `tool_agent` はその `Deadline` の**残り**を受け取り、
  `panel` の refine・`map` の reduce・`consult(debate_depth="deep")` の 2 ラウンド目も
  **同じ予算**を見る（以前はラウンドごとに満額を作って 2×予算まで走れた・v0.23.1 で修正）。
  予算を使い切った後段は**始めずに理由を返す**（`refined.error` / `reduce_error`）。
  ツールを直接呼ぶ経路（テスト・スクリプト）では `budget_scope()` が無いので `call_budget()` が
  その都度 1 つ作る（従来どおり）。
- `run_parallel` は同じ予算を各ワーカーへ引き継ぎ、終了時にスレッドローカルを復元する。進捗送信が遅れた場合、未回収の結果は回収確定時に期限・取消時刻より前の完了記録だけを保持し、それ以降は脱落とする。結果の回収確定と取消は同じロックで順序を決め、取消より先に確定した結果は後から取り消さない。進捗送信自体の待ち時間は期限に含まれ、送信が止まると応答も遅れる。
  予算の開始・残り・取消・ワーカーの完了記録には同じ `time.perf_counter()` を使う。未回収の完了記録が確定時の境界と同値なら順序を判別できないため脱落とし、時計の分解能や完了から記録までの遅れ以内の差は保証しない。
- 実測（`tests/test_parallel_budget.py`）: 1.0 秒の worker を 0.1 秒の予算で打ち切ると **0.5 秒以内**に
  返る／並列度 1・予算 0.05 秒では走り出した 1 件以外は**実行されない**（取り消しが効いている）。

並列処理の重なりは `python scripts/measure_parallel_load.py --calls 8 --jobs 8 --workers 8 --delay 0.5 --budget 0.1` で測れる。実際の `run_parallel` を使うが worker は模擬 I/O であり、提供元ゲートや API は使わない。JSON の `active_workers_at_return` は回収打ち切り後も実行中の数、`active_workers_after_drain` は終了待ち後の数。`python_peak_bytes` は `tracemalloc` の Python 管理メモリで、プロセス全体の RSS ではない。計測器の負荷も含むため実運用の性能とは区別する。

### 4.5.1 任意の公平スケジューラ

`FREEAGENT_FAIR_SCHEDULER=1` の場合、`ask_many`、`ask_map`、`tool_map` の重複候補のない LLM ジョブは `fair_scheduler.FairScheduler` に投入する。最初の指定先の提供元ごとにレーンを分けて要求ごとに順番回しし、要求内の `MAX_WORKERS` を維持する。各レーンのワーカー上限は `FREEAGENT_FAIR_WORKERS`（既定 `MAX_WORKERS`）で、必要に応じて生成する。全レーン合計の未開始ジョブの上限は `FREEAGENT_FAIR_MAX_PENDING`（既定 1024）。別の提供元へのフォールバックは元レーン内で実行するため、枠待ちを完全には分離できない。上限超過は要求全体を `{error, dropped: true, overloaded: true}` として返す。

未修飾のモデル名や未知の接頭辞はカタログ解決を前倒しせず、要求全体を従来方式に退避する（未知名ごとにスレッドが増えない）。同一要求内の合流待機者が共有ワーカーを埋めることを避けるため、map は生成後プロンプト、ask_map は `(ref, prompt)`、ask_many は ref に重複がある場合、要求全体を従来の呼び出し単位プールに通す。これにより合流待ち上限切れ時の再取得も従来どおり。**共有ワーカー数はプロセス全体のスレッド上限ではない**。対象外の処理や重複を含む呼び出しには適用されず、提供元ゲートも従来どおり別途適用される。

期限切れ・回収側例外では未開始の共有ジョブを取り除く。既に始まった処理は停止せず終了までワーカー枠を保持する。共有スケジューラは実行時に遅延作成し、既定では無効。`freeagent_map` も v0.23.1 から `call_budget()` を受け取る（予算の打ち切りは公平スケジューラのオン／オフに依らず効く）。

**限定的な実プロバイダー試験（開発環境、2026-10-28）**: `FREEAGENT_MAX_WORKERS=1`、`FREEAGENT_FAIR_WORKERS=1`、provider gate=1、ABBA 順で公平オフ／オン各2ラウンド。各 provider 比較で、3件バッチの上流処理中に別要求として短い1件を投入した。**公平オフ／オンの各アーム8件、1 provider比較あたり計16件（Nous と OpenRouter の2比較で計32件）**の推論リクエストが全件 HTTP 200。各アームの8出力はすべて期待値に一致し、429なし。

| 提供元 / モデル | 公平 | 短問中央値 | 3件バッチ中央値 |
|---|---|---:|---:|
| Nous / `nous/poolside/laguna-s-2.1:free` | オフ | 7.200秒 | 12.644秒 |
| 同上 | オン | 5.546秒 | 11.406秒 |
| OpenRouter / `openrouter/cohere/north-mini-code:free` | オフ | 1.708秒 | 4.034秒 |
| 同上 | オン | 1.468秒 | 4.287秒 |

各セル n=2。Nous の短問・バッチには小さな改善、OpenRouter は短問に小差がある一方でバッチは公平オンが少し遅い。モデル・提供元・時点に依存する小標本なので、プロバイダー一般の性能向上や p95 の証拠にはならない。以前の Nous 8ラウンド統合表は gate=2 と gate=1 の結果を混在させていたため撤回し、別条件を合算しない。公平スケジューラは既定オフの実験的 opt-in とし、この測定だけで既定値や品質選抜を変えない。

### 4.6 進捗通知（`notifications/progress`・v0.19.0）

並列の回収 1 件ごとに `notifications/progress` を 1 件送る。**送るのは、クライアントが要求に
`_meta.progressToken` を付けたときだけ**（MCP 仕様: トークンの無い要求に送ってはならない）。実装は 3 層:

| 層 | 実装 | 役割 |
|---|---|---|
| 送り手の用意 | `bound_progress(maker)` が**スレッドローカル**に作り手を置く | transport が要求 1 件ぶんだけ張る（stdio = `_stdio_progress_maker`、HTTP = `_http_progress_maker(session)`） |
| 送り手の組み立て | `handle_tool_call` が `progress_for(params)` でトークンを読み `_ProgressSink` を張る | **トークンが無ければ `None` を張る**（前の要求のぶんを引き継がない＝同じスレッドが次の要求を拾うため） |
| 送出 | `run_parallel` が回収のたびに `progress_emit(done, len(jobs), label)` | 回収ループは**呼び出し側スレッド**で回るのでスレッドローカルが見える（worker 側ではない） |

- 逐次経路（`workers == 1`）でも同じ位置で送る。予算切れのときは最後に
  `message: 予算切れで打ち切りました` を 1 件足す（`progress` は回収済み件数のまま＝**総数を偽らない**）。
- トークンは **`str` / `int` だけ**を受ける（`bool` は除く）。それ以外は「未指定」として扱う。
- ラベルは `progress_label(job)`（文字列ならそのまま、組なら先頭要素、40 文字で切って改行を潰す）。
  `tool_map` は `(要素, プロンプト)` の組を流すので、**プロンプト全体がラベルにならない**。
- 送信の失敗は握りつぶして `_debug("progress_error", …)` に残す（**進捗で本体の結果を壊さない**）。
- `FREEAGENT_PROGRESS=0` で無効（既定 1）。
- **クライアントの待ちは延びない**。`resetTimeoutOnProgress` は各 SDK で既定 false（MCP TS SDK の
  PR #849 は未マージ）なので、延長は Tasks の領域。これは生存を見せるための保険であり、
  打ち切りは従来どおり `FREEAGENT_CALL_BUDGET` が担う（§4.5）。
- 回帰は `tests/test_progress.py`（15 件: トークンの型・逐次/並列・打ち切り・送信失敗・
  stdio の 1 行・HTTP の待ち行列・**トークンが無ければ 1 件も出ないこと**）。
- 実測（stdio・実モデル 2 本）: `freeagent_map` がトークン付きで
  `{"progressToken": "probe-token-1", "progress": 1.0, "total": 2.0}` → `2.0/2.0` を送り、
  トークン無しの同じ呼び出しでは **0 件**だった。

### 4.7 同一実行内の重複合流（`_CallCoalescer`・v0.20.0）

1 回のツール呼び出しの中で **完全に同じ呼び出し**（キーは `(kind, ref, prompt, system, max_tokens,
temperature, allow_fallback, free_only)`）を 1 本だけ上流へ流し、結果を全員に配る。知識側の
`_KB_INFLIGHT`（同じ問いの同時実行を 1 回の上流取得に畳む）と**同じ型**。

| 層 | 実装 | 役割 |
|---|---|---|
| 束ねる範囲 | `handle_tool_call` が `bound_coalescer()` を張る | **ツール呼び出し 1 回ぶん**。プロセスをまたがない |
| キー | 公開の入口 `call_model` が作り、`_call_model_uncached` へ渡す | **モデルが違えば畳まない**（`ask_many` の「同じ問いを N 体へ」の多様性を壊さない） |
| 配り | `_CallCoalescer.run`（先頭が上流、以降は `threading.Event` で待って deepcopy を配る） | 待つ側に `coalesced: true` を付ける（規約 8: 隠さない） |

- **ワーカーへは明示的に渡す**（`run_parallel` が `_coalescer_worker` で包む）。合流器は
  **呼び出し側スレッド**のスレッドローカルにあり、ワーカーは**別スレッド**なので、包まないと
  **並列経路では 1 件も畳まれない**（実測: 包む前は `items: ["alpha","alpha"]` が 2 回上流へ流れた）。
  進捗通知（§4.6）は「回収ループが呼び出し側スレッドで回る」ので包み不要で、**ここが非対称**な点。
- `run_parallel` は先頭のジョブから順にワーカーへ渡すので、**待つ側が走り出している時点で同じキーの
  先頭は既に走っている**（待ち合いが循環しない）。安全網として `FREEAGENT_COALESCE_WAIT`
  （既定 = `FREEAGENT_CALL_BUDGET`）を超えたら**待たずに自分で取りに行く**（規約 53 と同じ型。
  上流 1 本と引き換えに固まらない）。
- 先頭が例外を投げたら、待つ側には同じ失敗を配り、例外は先頭にだけ伝える（上流は 1 回のまま）。
- 配る値は **deepcopy**（片方の書き換えが他方へ漏れない）。
- 見せ方: 行に `coalesced: true`、`freeagent_map` / `freeagent_fanout` の要約に `coalesced_calls`、
  `handle_tool_call` の本文に「上流へは 1 回だけ流しました」。
- **測定器は畳まれない**: `scripts/measure_quality.py` は `S.call_model` を直接呼び
  （`handle_tool_call` を通らない）ので、`--repeat` のばらつき測定は従来どおり。これは設計上の決定で、
  プロセスをまたぐ答えキャッシュにすると測定が壊れる。
- `FREEAGENT_COALESCE=0` で無効。回帰は `tests/test_coalesce.py`（14 件）。
- 実測（stdio・実モデル・この環境）: `["alpha","alpha"]` → `coalesced_calls: 1`・壁 **1.3 秒** /
  `["alpha","beta"]` → `coalesced_calls: 0`・壁 **4.4 秒** /
  `["alpha","alpha","alpha","beta"]` → `coalesced_calls: 2`・行は 4 件（全件に回答）。

### 4.8 要求単位のキャンセル（`notifications/cancelled`・v0.24.0）

MCP の `notifications/cancelled`（`params.requestId`）を受けたら、**その要求の `Deadline` を過去に
する**（`Deadline.cancel()`）。スレッドは殺せないので「回収をやめる」だけだが、`run_parallel` の
冒頭判定（`deadline.expired` → 投入しない）により**未開始のジョブは上流へ流れない**（枠・クォータを
使わない）。既に走っている呼び出しは完了まで枠を保持する（§4.5 と同じ性質）。

- transport が `request_scope(msg_id)` を張り（stdio は `_dispatch_message` のプール側スレッド、
  HTTP は `_http_process` の各 item）、`handle_tool_call` が `budget_scope()` の `Deadline` を
  「要求 ID → 予算」に登録／解除する（`_register_active` / `_unregister_active`）。
- キャンセルは**通知なので応答しない**（`_replies_for` が `[]` を返す）。未知の `requestId` は無視。
- stdio はプロセス単位、HTTP はセッション単位で ID を照合する。セッションなし HTTP はクライアントを識別できないため、別 POST のキャンセル通知では対象を取り消さない（通知には 202）。誤って他クライアントを取り消すより安全側に倒す。
- 効果の測り方: 予算を登録 → `notifications/cancelled` → `run_parallel([...], deadline=予算)` が
  **1 件も実行せず** `dropped: true` で埋めること（`tests/test_perf_v0240.py`）。
- SSE 応答には `X-Accel-Buffering: no` を付ける（仕様の SHOULD。リバースプロキシがバッファすると
  進捗通知がまとめて遅れて届く）。

## 5. 呼び出し（§4）

- 外部 HTTP は **接続タイムアウトと読み取りタイムアウトを分けて設定**する（既定 10 秒 / 180 秒）。`_urlopen` は §3 の共有 `_OPENER` を使う。これは `http.client` の接続クラスに `_ShortConnectMixin` を混ぜ、`HTTPHandler` / `HTTPSHandler` を差し替えたもので、**接続（TCP と TLS ハンドシェイク）の間だけ** `CONNECT_TIMEOUT` を適用し、接続直後に socket を `READ_TIMEOUT` へ切り替える。`build_opener` はサブクラスを既定ハンドラの置換と見なすので、リダイレクト（`HTTPRedirectHandler`）・プロキシ（`ProxyHandler`）・`HTTPError` の既定挙動は保たれる。環境障害（接続不可・timeout）は同じプロバイダ系列の fallback を打ち切り、全候補へ同じ不通を繰り返さない。
  - **実測（修正前）**: `urlopen(timeout=CONNECT_TIMEOUT)` の上限は**応答ヘッダの待ち時間にも掛かった**。ローカルプロキシは上流の生成が終わるまで本文もヘッダも返さないため（実測: TTFB 6.13 秒 = total 6.13 秒）、生成が `CONNECT_TIMEOUT`（10 秒）を超えると `TimeoutError` になり、読み取り 180 秒は使われなかった（実測: 1200 トークンの要求が 10.0 秒で timeout）。この失敗は `is_env_failure` に該当するため**統計にも残らない**。
  - **修正後の契約**: ヘッダ待ちと本文読取は `READ_TIMEOUT` まで待てる。接続できないホストへの fail fast は接続上限のまま。`tests/test_audit_regressions.py` の `TestHttpTimeoutSeparation` が localhost の遅延サーバで 5 点（接続上限 < ヘッダ遅延 < 読み取り上限 → 成功 / 読み取り上限で打ち切り / 不通ホストは接続上限内で失敗 / 302 追従 / 4xx は `HTTPError`）を検査する。実サーバーでも確認（https://httpbin.org/delay/12 = 12 秒遅延: 旧方式 10.58 秒で `TimeoutError` → 新方式 10.76 秒で成功）。
  - **版差の吸収**: 3.13 以前の `HTTPSHandler` は `check_hostname` を保持して `do_open` へ渡すが、**3.14 以降は渡さない**（`HTTPSConnection` も `check_hostname` を受け付けない）。`getattr(self, "_check_hostname", None)` で吸収する。実バックエンド検証で `AttributeError` を検出して修正した（localhost の http テストだけでは通ってしまうので、`_HTTPSHandler` を直接検査する回帰テストを併置している）。
  - **Windows のオンデマンド ルート CA と `SSLContext` 再読込**: Windows は未訪問のルート CA（実測: `export.arxiv.org` の `Starfield Root Certificate Authority - G2`）を Schannel 接続時にオンデマンドで取得するため、Python 同梱 OpenSSL の初回接続や起動時生成の `_HTTPSHandler._context` では `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` になることがある。`_urlopen` は `CERTIFICATE_VERIFY_FAILED` 発生時に Windows 標準の `System32\curl.exe -sI`（Schannel）でルート CA 登録を促したうえで `ssl.create_default_context()` を再生成して 1 回だけ再試行する（証明書検証は無効化しない）。
  - これにより、`think` の代替案の `max_tokens` 既定 400 を縛っていた「proxy 経由の 10 秒制約」も解消した（既定値は待ち時間と利用枠の理由で据え置き）。
- 429 は `Retry-After` を尊重してクールダウンへ記録。404/410 は長め（1 時間）、429 は既定 60 秒
  （上限 900 秒）。402（クレジット枯渇）はプロバイダ全体の認証障害として記憶せず、該当モデルだけ既定 60 秒間クールダウンする。
- **401/403 はプロバイダ単位で記憶**して自動選抜から外し、原因と直し方を `last_error` に残す
  （空のままだと「すべての候補で失敗しました」しか出ず直しようがない。実測: HF の権限不足がこの形で
  隠れた）。呼び出しが通れば記憶は消す。
- **空応答を成功として返さない**。思考トークンで予算を使い切るモデルがあり（実測: `max_tokens=220`
  で 3 体中 2 体が空）、空を回答として渡すとメイン LLM が無回答を回答と誤解する。予算を上げて
  （`min(max(max_tokens*3, 512), 2048)`）1 回だけ再試行し、なお空なら明示的なエラーにする。
- **並列呼び出しの予備候補は重複させない**（`_ModelClaims`）。`ask_many` 1 回の中で、各枠の本来のモデルと
  `avoid`（利用者の `exclude`、think の代替案では同じ呼び出しの検証者）を最初から「使用中」にし、フォールバックで
  新たに取るモデルはロック内で 1 回だけ確保する。取れなければその候補を飛ばし、尽きたら
  `avoided_duplicates` 付きのエラー（脱落）にする。同じモデルで 2 枠を埋めて「独立 2 体」に見せない
  （実測: 代替案の提案者の枠を、同じ呼び出しの検証者と同じモデルが埋めた）。対象は panel / consult / 討論 /
  grounded / think。`ask_map`（fanout / map）は枠ごとに依頼が違い独立性を主張しないので対象外。
  HF のモデルは提供元サフィックスの有無・相違（`:together` / `:fastest` / `:cheapest`）にかかわらず選抜と予備候補の独立性判定で同一とする。
  加えて **2026-11-16 以降 HF のチャット推論は OpenRouter のルータそのもの**なので、OpenRouter の `hugging_face_id` が同じモデル
  （実測: HF の一覧 164 件のうち 116 件）も `hub/<hub_id>` の同一 identity にまとめる（同じ重みを別プロバイダとして 2 票に数えない）。
  旧 consult セッションの保存枠または再利用する適合査読結果に同一モデルの重複がある場合、重複を示して再開を拒否する。
  過去の査読者を避ける際、非 HF は厳密 ID とし、明示 `exclude` と環境変数の基底 ID は従来どおりサフィックス付きにも一致させる。
  この同一性を料金・許可判定に使わない。nous / OpenRouter の `:free` と基底 ID は別のカタログ ID として照合する。
- **CoT 混入はマーカー方式**で検出する（改行数では判定しない。ラベル付き複数行出力を誤判定した
  実測がある）。用途は統計の減点のみで、回答を捨てる理由にはしない。

### 5.1 モデル数と提供元別の同時実行ゲート（§3.4・v0.9.5）

**Free モデルの在庫は 1 提供元に偏る**（実測: この環境の ready は `nous` の 1 社で、Free の対話モデルは 8 体）。
在庫が 1 社に偏ったまま並列度だけ上げると「同じ提供元へ同時に投げる」ことになり、429 を踏む。
そこで**同時実行の上限をプロセス全体から提供元ごとへ移した**（一次防護）。429 は
`Retry-After` を見てクールダウンに入れる従来の**事後**処理として残る。

- **ゲートの契約**: 提供元ごとに `limit`（現在の枠）と `cap`（戻せる上限）を持ち、`in_flight >= limit`
  の呼び出しは**待つ**。待ちには上限（`FREEAGENT_GATE_WAIT_S`・既定 20 秒）があり、過ぎたら
  `ProviderBusyError` → **その候補を脱落**として返す（無限待ちを作らない。例外は外へ漏らさない）。
  待ち予算は**1 回の `call_model` で共有**する（候補ごとに満額待つと「候補数 × 20 秒」待つ）。
- **適応**: 429 を受けたら枠を 1 本減らし（下限 1）、連続成功 `_GATE_RESTORE_AFTER`（既定 3）回で 1 本戻す。
  縮小専用だと一時的な 429 で永久に痩せるため（実測: 枠 8 で 429 が 1〜2 件出たあと 7→6 へ縮み、
  成功が続いて 7 へ戻った）。
- **上限の決め方**: `FREEAGENT_PROVIDER_LIMITS="openrouter=2,..."` > 実測既定（`nous` 6）> 全体既定
  （`FREEAGENT_PROVIDER_LIMIT`・4）。提供元ごとに分けるのは、**別ホストなら上流の枠も別**だから
  （全体 1 本の並列度では「別提供元を同時に走らせる」を表現できない）。
- **実測（2026-10-23・8 モデルの panel・max_tokens 128）**:

  | 枠 | HTTP 429 | 回答 | 壁時計 |
  |---|---|---|---|
  | 8 | 1〜2 件 | 4〜5/8 | 11.3 秒 |
  | 6 | 0〜1 件 | 6〜7/8 | 6.0〜6.3 秒 |
  | 4 | 1 件 | 6/8 | 4.4〜6.7 秒 |

  429 の本文は `The requested model is temporarily at capacity upstream` で、**モデル単位の上流容量**が
  主因だった（同時数を 2 まで下げても 0 にならない）。よって枠は「自爆を減らす」ためのもので、
  429 を 0 にする保証ではない。**並列度そのもの**（同一プロンプト × 12 呼び出し・fallback 無し）は
  4 並列 13.13 秒 / 8 並列 8.08 秒 / 12 並列 13.78 秒で、8 本が膝。
- **モデル数**: `size` の上限は `FREEAGENT_MAX_SUB_MODELS`（既定 8）、`models` 配列と
  `models: ["all"]` の展開上限は `FREEAGENT_MAX_MODELS_PER_CALL`（既定 16）。
  **明示 `models` は `size` で切り落とさない**（実測: 8 件渡しても `size` 既定 3 で 3 件しか走らず、
  「在庫を全部束ねる」ができなかった。旧 3 件 → 新 8 件）。`size` は**自動選抜の目標本数**である。
- **観測**: panel / fanout / consult / grounded は `concurrency`（`per_provider` の `limit` / `cap` /
  `in_flight`、`waited_total` / `reduced_total` / `timeouts_total`、`scope`）を返し、
  呼び出し単位の枠待ちは `slot_waited`（`_rate_limit_report`）に入る。`concurrency` のキーは
  **提供元名**（ref を渡しても提供元へ正規化する。実測: ref をそのままキーにして架空の提供元が並んだ）。

### 5.2 選抜・クォータ・クールダウンのはしご（v0.11.0）

オーケストレーションの質は「誰を選ぶか・何回まで許すか・失敗をどう長引かせないか」で決まる。
v0.11.0 は GitHub の実装（`freellmapi` の設計文書・MoA・FrugalGPT・RouteLLM の考え方）から
**手法だけ**を取り、依存ゼロで自前実装した。丸写しはしていない（相手は TypeScript / torch 前提）。

- **選抜は Beta 事後（決定的）**: `score = mean + 0.25·sd`（`a=1+成功, b=1+失敗`）。
  成功率は **kind ごとに n で重み付け**して合算する。旧実装は `model_quality`（kind の単純平均）に
  `0.25/(1+n)` の探索項を足していたため、**観測 1 件の成功（q=1.0）が n=50・90% のモデルを上回り**、
  同点は `sorted` の**アルファベット順**で決まっていた。実測（本番 traces 14 日・窓内 62 件・25 モデル）:
  旧順位と事後平均順の上位 8 は **0/8 一致**（集合 3/8）。乱数は使わない（Thompson の事後を決定的に使う
  ので、同じ入力で同じ順位になり、テストと説明が再現する）。
- **空応答（`no_output`）はハード失敗の半分の重み**（v0.18.0）。`classify_error` が `no_output` を
  独立に返し、品質スコアは `err` の内訳を `hard + 0.5·no_output` で減点する。理由は実測: 思考モデルが
  `max_tokens` を使い切ると本文が空で返り（A/B の catalog アームで 64 呼び出し中 16 件）、
  床 512・上限 2048 まで上げても空のままのモデルがあった。これを 404/403/5xx と同じ重みで沈めると
  **大きい予算でなら正しく答えるモデルが永久に選ばれなくなる**。0 にはしない（成功 0 件なら品質は 0）。
  内訳は `model_stats.json` の `kinds.<kind>.err.no_output` に残る（旧記録は `other` のまま再集計しない）。
- **クォータは宣言制**（`FREEAGENT_QUOTA_LIMITS="openrouter:rpd=1000+nous:rpm=60"`）。単位は
  `rpm` / `rpd` / `tpm` / `tpd`、分は直近 60 秒、日は **UTC の日付境界**（提供元は 00:00 UTC に戻す）。
  **宣言が無ければ何も記録せず止めもしない**（既定の挙動を変えない。`check_offline.py` の
  「状態を書かない」契約も守る）。上限に達した呼び出しは 429 を踏む前に `QuotaExhaustedError` で
  脱落し、理由を返す。同時実行の枠（§5.1）は**同時数**、これは**窓の量**で別物。
  トークン上限では、ファイルロック内で使用済み・予約済みを差し引いて出力上限を決め、入力の UTF-8 バイト数とともに予約する。推定は提供元の実使用量の厳密な上限ではない。予約の形式不正は読み飛ばさず、状態を保持して送信前に停止する。縮小、使用量不明、精算失敗は `quota_accounting` に残す。取得済みの回答や相談セッションは報告の失敗で捨てず、`quota_report_error` と本文に警告する。使用量不明や停止したプロセスの予約は自動解除しない。`scripts/quota_reconcile.py` は予約一覧と既定のプレビューを提供し、処理が終了したことを利用者が確認した `--confirm-inactive --apply` のみをロック内で精算する。実使用量未指定時は予約量を精算時点に計上、確認済みの実使用量は `--actual-tokens` で指定する。旧版と新版の同時運用は安全性を保証しない。
- **429 のクールダウンははしご**: 1 回目 60 秒（Retry-After があればそれを尊重）→ 2 回目 180 秒 →
  3 回目以降 600 秒（上限 900）。**冷えきってから再度 429 なら 1 段目に戻す**（時間をあけた 1 回を
  「何度目か」に数えない）。一律 60 秒だと「毎分 1 回叩いて毎回 429」になり、相手の枠を無駄に食う。
- **評価は `scripts/measure_quality.py`**（正答率）。`single` / `panel`（多数決）/ `moa`（提案→統合）/
  `cascade`（2 体一致で打ち切り）を、期待値を宣言したケースで機械採点する。実測（4 問・8 体）:
  全戦略 4/4 で**天井**。したがって「MoA が良い」とは言えない（呼び出しは 1 : 8 : 9 : 2）。
  判断は `--cases all --repeat 2` で行う。

### 5.3 MoA の集約層（`freeagent_panel` の `refine`・v0.13.0）

- **契約**: `refine: true` で参加者の回答を 1 つの答えに統合し `refined` に返す。呼び出しは参加数 + 1。
  既定は false（後方互換。`refine` を付けなければ余分な呼び出しをしない）。
- **統合役**: **参加していないモデル**の最上位を優先（`rank_models`）。全員参加しているときだけ最上位が
  兼務し、どちらだったかを `reason` に書く。同じモデルに自分の答えを統合させると**合意度が上がるだけで
  新しい情報が入らない**。明示 `refine_model` があればそれを使い、許可リスト・無料判定は `call_model`
  がそのまま効かせる（有料・未許可は拒否）。
- **プロンプト**: 「平均せず、対立点は事実確認して決める」＋「結論 / 確信度 / 根拠」の 3 行形式。
  `parse_labeled` で解析し `confidence` を数値で返す（本文も `text` に残す）。
  参加回答 `answer` は 1500 文字、統合回答 `text` は 2000 文字まで返し、超えた場合は末尾に省略記号を付ける。
  それぞれ `text_truncated` はサーバー側の文字数切断、既存の `truncated` は上流のトークン切断を示す。
  上限ちょうどは切断せず、文字数は Python の Unicode コードポイント数で数える。
- **失敗時**: パネルの結果は返し、`refined.error` に理由を残す（規約 8）。統合役の呼び出しも
  提供元の枠（§5.1）・クォータ（§5.2）・統計を通り、`calls` に合算される。
- **実測（6 体・3 ケース・2026-10-23）**: 呼び出し 7（参加 6 + 統合 1）・16〜21 秒・正答 3/3
  （`single` / `panel` と同じ＝天井）。**品質向上はまだ示せていない**（ケースが易しすぎる）。
  だから既定は false のままとし、`scripts/measure_quality.py --strategies refine --cases all --repeat 2`
  で優位が出た場合に既定を変える。

### 5.4 評価基盤（v0.14.0・P6）

天井（全戦略 100%）に当たって「改善した」と言えない状態を壊すための土台。**測り方の誤りを先に直す**。

- **最終回答の抽出**（`freeagent_bind.grading.extract_final_answer`）: ① `Final answer:` 系ラベルの
  **最後**の出現 → ② `\boxed{}` → ③ 短い本文なら最終行の値。**本文全体を走査しない**。
  旧採点は本文の全数値を走査し、部分一致で比べていたため、`"The cube of 17 is 4913? No — 2900"`
  や `"This is not silver, it is mercury."` を**合格**にしていた（9 例のプローブで 4 件誤判定）。
- **`no_answer` の区別**: 切断応答はラベルや boxed があっても `no_answer`。長文や中身の無いラベルからは推測しない。
  切断票は panel / cascade の多数決と各戦略の一致率・熵に使わない。refine の評価は上流の `truncated` と
  返却本文の `text_truncated` のいずれかが真なら切断扱いにする。MoA / refine の統合入力はサーバーを含め従来どおり。
- **再質問は 1 回だけ**: `no_answer` のとき同じ問いと直前の応答を再質問先に送る（呼び出し数に加算）。
  再質問先は元応答のモデルとは限らない。`truncated` は元応答の状態として互換維持し、
  `original_text` / `original_model` / `original_served_by`、`retry_text` / `retry_model` /
  `retry_served_by` / `retry_truncated` / `retry_error`、`text` / `effective_model` /
  `effective_served_by` / `effective_truncated` で元・再質問・採点対象を区別する。
  再質問が失敗したら元応答を保持し、空応答なら空のまま採点する。
- CLI の `--pool` / `--per-tier` / `--max-tokens` / `--repeat` は正の整数を要求し、重複した戦略は拒否する。
  `refine` を含むときはサーバーの上限に合わせ `--max-tokens` を 16〜4000 に限定する。
- **正規化**（Math-Verify の転用・サブセット）: LaTeX 分数（`\frac{2}{7}` / `\frac13`）、`%`→小数、
  単位、桁区切り、区間と整数集合の同一視（`[-6,-3)` ≡ `{-6,-5,-4}`）、`kind="exact"` は厳密一致。
- **ケースは自前生成**（`scripts/gen_cases.py`）: 6 系統（割合・速度と単位・連立合同式・包除＋否定・
  整数区間・LaTeX 分数）を、**正解を計算しながら**生成し、**別経路で再計算して検算**する。
  外部データセットを同梱しない（再配布条件を避ける）。**難易度の帯は事前登録**（tier 1/2/3 を同数）で、
  結果を見て測る帯を選ばない（選択バイアス）。
- **連続指標**: クラスタ熵・戦略内一致率・Brier / ECE（`--calibrate`）。**正答率は従属指標**。
  根拠: paired McNemar（α=0.05・検出力 80%）のシミュレーションで 10 ポイント差に 300〜400 ケース
  必要、5 ポイント差は 1000 件超で不可能。連続指標は d=0.5 で 30〜50 件。
- **対応のある比較**: 基準戦略（既定 `single`）との差・95% 信頼区間（bootstrap・seed 固定）・
  McNemar の p 値・`no_answer` 差を出す。**点推定だけで「改善した」と言わない**。

## 6. 知識バックエンド（§5）

| ソース | エンドポイント | 認証 | 既知の失敗モード |
|---|---|---|---|
| wikipedia | `{lang}.wikipedia.org/w/api.php` | 不要 | 記事名の揺れ（検索 API で吸収） |
| wikidata | `www.wikidata.org/w/api.php` | 不要 | ラベル欠落（`label` は `title` ではない） |
| arxiv | `https://export.arxiv.org/api/query` | 不要 | **http は 301 の先で 406**。連続アクセスで 406 → **3 秒間隔で直列化** |
| crossref | `api.crossref.org/works` | 不要 | `mailto` 未設定だと polite pool に入れない |
| openalex | `api.openalex.org/works` | **常用では無料APIキーを推奨（匿名基本利用も可）** | 匿名検索は提供元が制限中（実測 `503 Anonymous search is paused` / `429 Rate limit exceeded`） |
| github | `api.github.com/search/*` | トークン推奨（コード検索は必須） | 枠は**エンドポイント別**（実測: search 30/分・code_search 10/分・未認証 10/分）→ 予算キーをサービス単位に分ける（§5.6）。code は `text_matches` の断片を返し、**ライセンス情報を含まない**。索引は default branch のみ・384KB 未満・直近 1 年に活動のあるリポジトリ等に限定 |
| datacite | `api.datacite.org/dois` | 不要、mailto任意 | モード間でホスト予算共有。抄録・登録反映の欠落あり |
| openaire | `api.openaire.eu/graph/v3/research-products` | 今回は匿名のみ | 公式60/h、メタデータCC-BY表示、本文欠落あり |
| zenodo | `zenodo.org/api/records/` | 公開検索は匿名 | 説明メタデータCC0（メール除外）、非軍事用途、ファイル条件は別 |
| ror | `api.ror.org/v2/organizations` | 今回は匿名 | 機関属性CC0、検索候補であって機関同定の確定ではない |
| doaj | `doaj.org/api/search/articles/` | 不要（キーは発行者向け） | 記事メタデータCC0、全ルート2req/s、OA記事限定 |
| npm | `registry.npmjs.org/-/v1/search` | 不要 | 公式公開API。説明は登録者の自己申告（審査結果ではない） |
| crates | `crates.io/api/v1/crates` | 不要、識別UA必須 | Crawler Policy: 1req/s上限。説明は登録者の自己申告 |
| osv | `api.osv.dev/v1/query`・`/v1/querybatch`・`/v1/vulns/{id}` | 不要 | 生態系を省くと HTTP 400。10 生態系を querybatch で照合してから `/v1/query`。集約元は各脆弱性DB |
| ietf | `datatracker.ietf.org/api/v1/doc/document/` | 不要 | `title__contains` は AND 不可（2 語で 0 件）。`type__in=draft,rfc` で slides/chairs を除外。RFC 番号と draft 名は `name` 直引き |
| inspirehep | `inspirehep.net/api/literature` | 不要 | `fields=` で限定。DOI を出典 URL に使う。CC0 |
| oeis | `oeis.org/search` | 不要 | A 番号は `number`（`id` は旧 M/N 識別子）。0 件は JSON `null`。CC BY-SA 4.0 |
| hfhub | `huggingface.co/api/models` | 不要 | `sort=downloads`。ライセンスはタグ（`license:`）から取る |
| hn | `hn.algolia.com/api/v1/search` | 不要 | 帰属表示必須（Algolia）。10,000 req/h/IP。リンク投稿は本文が無く metadata_only |
| swh | `archive.softwareheritage.org/api/1/origin/search/{pattern}/` | 不要 | API利用規約: ポイントアクセス可・大量抽出不可。origin を `structured_record` で返す |
| librariesio | `libraries.io/api/search` | **FREEAGENT_LIBRARIESIO_KEY 必須** | 19+ 登録簿の横断検索。60 req/min。説明は登録者の自己申告 |
| ia | `archive.org/advancedsearch.php` | 不要 | `title:(語 AND 語)` に組み直して引く。**CJK クエリは HTTP を出さずに断る**（実測 10/10）。summary は目録の注記で `summary_kind=structured_record` |

- 結果は**必ず `citation`（source / title / url / year / summary）に正規化**する。表示も注入もこの形だけを使う。
- 取得はメモリ TTL キャッシュ + ホスト単位の遮断記憶。**同一キーは single-flight** で同時取得を 1 回にまとめ、エラー応答はキャッシュしない（回復後の再取得を妨げない）。キャッシュ値は複製して返し、呼び出し側の変更が共有状態に伝播しない。**LLM を介さない**（＝幻覚が入らない経路）。
- Wikipedia の言語コードはホスト名へ埋め込む前に検証し、許可形式以外はネットワークへ送らない。検索結果と要約は `generator=search` + `extracts` の 1 API 呼び出しで取得する。
- **citation には本文（`summary`）を必ず入れる**。実測: 全バックエンドで `summary` が空のまま返っており、
  `grounded` が注入する【根拠】がタイトルと URL だけになっていた＝サブLLMは根拠を読めず、記憶で答えて
  `[n]` を飾りで付けていた。Crossref の `abstract`（JATS タグ除去）と OpenAlex の
  `abstract_inverted_index`（語→位置の配列を復元）も本文として使う。
- 注入する本文は 1 件あたり `FREEAGENT_EVIDENCE_ITEM_CHARS`（既定 360）、全体で
  `FREEAGENT_EVIDENCE_TOTAL_CHARS`（既定 3200）に収める。入れすぎると小型 Free モデルが予算を
  使い切って空応答・切断になる（逆効果）。
- `sources`省略時は`DEFAULT_SOURCES`（従来6種）だけ。追加24種（datacite / openaire / zenodo / ror / doaj / npm / crates / cinii / osv / ietf / inspirehep / oeis / hfhub / hn / swh / librariesio / ia / qiita / openreview / mdn / devdocs / nvd / terraform / zbmath）は明示指定。重複指定を除き、無効名だけなら全ソースへ送らない。ciniiは`FREEAGENT_CINII_APPID`、librariesioは`FREEAGENT_LIBRARIESIO_KEY`が前提で、未設定ならHTTPを出さずに案内を返す（§6.7 / §6.10）。zbmathは利用規約への同意の申告（`FREEAGENT_ZBMATH_ACK`）が前提で、未同意ならHTTPを出さず規約URLを案内する（§6.42）。qiitaは`FREEAGENT_QIITA_TOKEN`があれば1,000回/時（無くても60回/時で動く。未認証では別の問いが1分待ちになる）。nvdは`FREEAGENT_NVD_API_KEY`があれば0.6秒間隔（無認証は6秒）。**対象は科学（物理・数学・計算機）とプログラミングまでで、医学・生物学は含まない**（§6.9）。
- `fallback=true`のJSON真偽値だけが、自然語arXiv検索をDataCiteへ追加送信する明示許可。文字列`"true"`等は許可にしない。
- 1 ソースの失敗で全体を落とさない（`errors` に集約し、成功分だけ返す）。

### 6.1 締め切りつきの並列取得（§5.8）

- `knowledge_lookup` は**ソースごとに専用スレッド**を立て、全体の締め切り `KB_DEADLINE`（既定 8 秒・
  `FREEAGENT_KB_DEADLINE`・1〜120）まで待つ。旧実装は `run_parallel` で全ソース完了を待ち、並列数も
  `min(ソース数, MAX_WORKERS=4)` だったため、6 ソースでは 2 つが待ち行列に入っていた（コードで確認）。
  ソースはすべて別ホストなので、同時に引いてもホスト単位のリクエスト数は増えない。
- 締め切りに間に合わなかったソースは `{"timed_out": true, "error": …}` の結果にし、`errors` と
  トップレベルの `timed_out`（ソース名の配列）に載せる。**黙って消さない**。
- 締め切り後も裏の取得は `KB_TIMEOUT` まで続く（daemon スレッド）。各ソースは `_kb_cached` を通るので、
  完了すれば同じ問いの次回はキャッシュから即座に返る。締め切りは待ち時間の上限であって、取得の中止ではない。
- `timings`（ソース → 所要秒。締め切り超えは `null`）と `deadline_s` を常に返す。表示は `✓ src (n 件・x.x 秒)` /
  `⏱ src`。知識取得は状態ファイルを書かない（規約 21 の検査対象外にならない）。
- 平常時の実測（2026-09-30 01:59〜02:0x）: 6 ソースとも 0.3〜4.5 秒、全体 1.9 秒。同時間帯に OpenAlex の
  匿名検索が 429（`Anonymous search is temporarily rate-limited`）。候補の実測（J-STAGE 0.07〜0.44 秒・
  CiNii Research 0.1〜0.3 秒・Stack Exchange 0.2〜0.4 秒・OpenAlex の arXiv 絞り込み 0.8〜2.5 秒ほか。
  Semantic Scholar は匿名で 3/3 が 429、dblp はボット判定の HTML を HTTP 200 で返す）は追加の判断材料として
  残し、追加は時間帯別の計測結果を見てから決める。新規5種は当面明示指定のみ（§6.3/§6.4）。

### 6.1.1 接続の再利用（§5.2.1・wikidata の api.php）

- `kb_wikidata` は api.php を**最大 3 回直列に呼ぶ**（`wbsearchentities` → `wbgetentities`(claims) →
  `wbgetentities`(labels)）。呼び出しごとに TCP + TLS を張り直すと 3 連続の中央値 **3.732 秒**、
  1 本の接続で通すと **3.096 秒**（**-0.636 秒・17%**。TLS ハンドシェイクが 163〜183ms/回なので
  2 回ぶん ≈ 0.35 秒は確実に消える。実測 2026-10-21・この環境）。
- **共用経路（`kb_http`）には入れない**。`kb_http` はリダイレクト追従・プロキシ env・読み取り途中の
  打ち切りを持つ 30 ソース共通の道で、接続の使い回しを混ぜると影響範囲が一気に広がる。§5.2.1 は
  **接続の再利用だけ**を担う専用の道（`kb_json_keepalive`）にする:
  * リダイレクトは追わない（wikidata の api.php は 200 を返す。実測）
  * プロキシが設定された環境では `kb_json` へ委譲する（`ProxyHandler` の挙動を変えない）
  * `FREEAGENT_KB_KEEPALIVE=0` / `FREEAGENT_KB_POOL_MAX=0` でも `kb_json` へ委譲する（切り分け用）
  * 予算は `_kb_deadline_at()`（§5.8 がワーカースレッドへ載せる親の締め切り）と `KB_TIMEOUT` の小さいほう
- **在庫の接続が失効していたら作り直して 1 回だけやり直す**（持続接続の失効を遮断と混同しない。
  遮断するのは 2 回目も失敗したときだけ＝`kb_http` と同じ扱い）。429 は在庫の接続で再試行し遮断しない。
- 在庫は origin ごとに `FREEAGENT_KB_POOL_MAX` 本（既定 2）まで、空きは `FREEAGENT_KB_POOL_IDLE`
  秒（既定 120）で捨てる。**貸出中は在庫から外す**ので、同時実行が待たされることはない。
- **v0.24.0 で対象ホストを広げた**（`_KA_TRUSTED_HOSTS`）。`kb_json` は「プール有効・非プロキシ・
  許可ホスト・GET・`extra_headers` なし」のときだけこの経路へ委譲する。許可は
  `wikidata.org` / `wikipedia.org` / `api.crossref.org` / `api.openalex.org` / `hn.algolia.com` の
  5 ホストで、**リダイレクトを追わない経路なので 301 を返さないホストに限る**（arXiv は
  http→https の 301 と 3 秒直列を持つので入れない・`export.arxiv.org` は `kb_http` のまま）。
  429 の再試行回数も `kb_http` と同じ（`_KB_HTTP_429_RETRIES + 1`）に揃えた（持続接続経路に
  委譲したソースが「1 回で遮断」に変わらないため）。
  実測（本機・n=6 each・ABBA 交互・同じ問い `Transformer`）: `knowledge_lookup`（既定 6 ソース）の
  中央値 **2,908ms（off）→ 1,979ms（on）＝ −929ms（−32%）**。crossref 単体は 2 連続 722 → 244ms。
  上流の分散が大きい（同じ設定でも 1.9〜4.2 秒）ので、この数字は**方向づけ**として扱う。
- 在庫へ返す条件は「**本文を読み切った**」こと（`will_close` は返さない）。共用経路の読み取りは
  テスト用の「同じ内容が 2 回続いたら終端」という推測を持つが、この推測で止まると**未読を残した
  接続を在庫へ返す**ことになり次のリクエストが壊れる。§5.2.1 の読み取りは `read1` が空を返すか
  `Content-Length` に達するまでしか止めない（chunked の 1.0 MB 応答で終端を確認。実測）。

### 6.2 時間帯別の計測（`scripts/measure_kb.py`）

- 1 巡で全ソースを並列に 1 回ずつ引き、1 ソース 1 行を `FREEAGENT_KB_LATENCY_PATH`（既定
  `FREEAGENT_STATE_DIR/kb_latency.jsonl`・最大 20,000 行・超えたら古い行から tmp + `os.replace` で捨てる）へ追記。
  記録は `ts` / `hour`（日本時間）/ `source` / `elapsed_s` / `ok` / `items` / `error`（160 字）/ `mailto` /
  `openalex_key` / `cinii_appid` / `env_failure` に加え `datacite_kind` / `summaries`（本文がある件数）を記録し、**タイトル・本文は残さない**。
  `--sources`で対象、`--datacite-kind`でモードを指定。省略時は対応30ソースを測る（cinii / librariesio はキー未設定なら外す・§6.7 / §6.10、zbmath は規約未同意なら外す・§6.42）。論文キーワードだと空振りするソース（ror / npm / crates / librariesio / osv / ietf / hn / swh / ia / qiita / openreview / mdn / devdocs / nvd / terraform / zbmath / inspirehep / oeis / hfhub）は `SOURCE_QUERIES` の**分野の合う問い**を巡回し、空振りと障害を混同しない。巡回ごとにキャッシュとホスト遮断記憶を消すが、プロセス内レート制御は消さない。
- 全ソースが接続系の失敗なら `env_failure=true`（こちらのネットワーク障害）とし、`--report` の集計から外す。
- `--schedule N` は Windows のタスク（`pythonw`＝窓を出さない）を 1 時間おきに登録し、残り回数を
  `kb_latency.jsonl.schedule.json` で数えて、最後の 1 回でタスクを自分で消す（`/ED` `/ET` は HOURLY との
  組み合わせで意味が曖昧なので使わない）。`schtasks` の出力はコンソールのコードページ（`oem`）で読む。

### 6.3 任意ソースと代替の契約（§5.9〜§5.13）

- DataCiteは`datacite_kind=all/arxiv/dataset`。自然語の各語をJSON引用符でエスケープしAND結合、`sort=relevance`を指定。
  arxivは`client-id=arxiv.content`（旧資料の型がTextでも落とさない）、datasetは`resource-type-id=dataset`。
  Abstract種別の実本文だけを採用。キャッシュキーはモード・検索語・件数。年/本文の欠落もキーとして返す。
- OpenAIREはGraph V3の`search`・publication限定。DOI/instance URL/idをURLへ正規化、descriptionsを本文にする。
  メタデータのOpenAIRE CC-BYクレジットと原文licenseを区別。今回は匿名のみで認証枠の拡張は未実装。
- 新規3種は`_kb_new_cached`→既存single-flight/cache。上流の不正型・解析例外はsource付きerror。
  空/不正配列を成功扱いせず、失敗はキャッシュしない。本文が無い正常書誌は`metadata_only=true`。
  lookupには表示するが、既存ソースを含め本文なしの引用は`_kb_has_evidence`でgrounded/evidence注入・agent番号登録から除外する。
  agentの書誌は`bibliography`に分離する。生成で本文を埋めない。
- `_kb_rate_acquire`はホスト単位にLock内で採番。待機・未来の予約をせず、アクセスできない場合はローカルHTTP429相当を返す。
  DataCite0.61秒、OpenAIRE60.1秒。DataCiteのモードは同じ予算。
  メモリ内・1プロセスの制御であり、他プロセス/IP上の他アプリとは共有しない。提供元のRetry-After/遮断記憶も従来通り。
- 明示許可代替は`_kb_source_result`。arXivの429/5xx/接続系/遮断なら直ちに、応答待ちなら`KB_HEDGE_DELAY`（既定2秒）後にDataCiteへ。
  設定は`FREEAGENT_KB_HEDGE_DELAY`（非有限は2へ、0.05〜30秒）。全体締切は延長しない。
- 代替は**残り時間が`KB_HEDGE_MIN_REMAINING`（既定0.05秒、`FREEAGENT_KB_HEDGE_MIN_REMAINING`で変更）以上**のときだけ始める。
  間に合わない取得を投げないため。**実測（v0.7.3）**: 締切0.005秒で20回に1回、ヘッジの待ちが締切と同刻に解けて
  `now >= end` を数ミリ秒すり抜け、`knowledge_lookup`が返った後にDataCite代替が走り出した（CIのwindows-latest/3.12が
  この経路で落ちていた）。下限を置くと再現プローブ（同じ強制条件）で0回になり、時間が残っている通常のヘッジは不変。
  `_kb_gather`が同じ`deadline_at`を渡し、呼び出し元と代替worker内の取得開始直前の両方で期限を確認する。
  スレッド開始がスケジューリングで遅れた場合も新規代替を抑止する。既存取得は裏で継続。
  colon/引用符/括弧/AND・OR・NOT/新旧形式のarXiv ID等は互換不可として代替しない。「該当なし」や即時認証/不正要求も代替しない。
- 代替で`sources`（要求先）は変えない。`results.arxiv.source`と`citations[].source`は実取得元datacite。
  `fallback.requested_source/served_by/primary_error`で切替と主系の状態を明示。代替失敗は`fallback_attempt.error`にも残す。
- 引用はDOI（case-insensitive、版suffixは保持）とURL完全一致の両別名でグループ化する。DOI欠落側もURLで統合し、
  全入力のDOI/URL別名を連結成分として先に索引化し、URL-onlyの連鎖で複数DOIに到達する曖昧性も判定する。
  未知同士は共通URLで未知グループとして統合できるが、明示DOIの異なる版同士はURL一致だけで統合しない。
  複数DOIに結びつく曖昧なURL-only引用は入力順によらず割り当てない。本文選択と独立に確定DOIと`aliases`を保持し再統合できる。
  長い本文を残し`providers`に取得元一覧、`summary_source`に選択本文の取得元、`provider_metadata`に提供元別license/種別、
  `attributions`に全クレジットを保持。本文がない統合引用のmetadata_onlyを再計算する。
  キャッシュの辞書を変更せずコピーする。配信元数を独立した事実の証明にしない。本文の意味的同一性は未検証。
- `probe_knowledge_stdio.py`は実APIをstdio経由で検査。モデル推論は行わず、両チャネル・入力スキーマ・各ソースの結果・引用形を検証。
  `validate_lookup`で引用値・HTTP(S) URL・実取得元・代替許可も検査する。OpenAIREのdescriptions/instances.urlsは配列型を検証し、
  辞書キーや文字列各文字を本文/URLにしない。新規ソースの全引用URLも共通境界で検査する。
  `--sources`・`--datacite-kind`・`--fallback`で経路を選べる。MCP再起動前でも新しい子プロセスの実装を検証できる。
### 6.4 第3段階の公開メタデータ（§5.14/§5.15）

- `zenodo`と`ror`は`SOURCES`/`KB_BACKENDS`へ追加するが`DEFAULT_SOURCES`は変更しない。lookup/grounded/agentは既存経路で明示選択できる。
- Zenodoは公開`/api/records/`の`q`（自然語各語を引用してAND）・`sort=bestmatch`・`size<=10`。
  `hits.hits`を正規化し、`description`と`notes`のテキストを根拠として使う。`summary_kind=metadata_description`。
  HTMLParserでscript/style/template/noscript/headとコメントを本文から除外し、文字参照を復元する。
  メール欄をコピーせず、引用符付きローカル部・アドレスリテラル等を含むメールらしい文字列を削除する。残る`@`は値全体を省略する。
  省略の代替ラベルを本文として注入せず、実テキストがなければmetadata_onlyとする。ファイル/全文/制限付きコンテンツは取得しない。
  説明メタデータの`license=CC0-1.0`と`file_license`/`access_right`を分離し、版のDOIを使う（concept DOIで潰さない）。
- RORはv2の`query`で機関候補を探す。`ror_display`の名称とROR IDのCrockford文字集合・末尾数字・公式MOD 97-10チェックサムを確認し、提供された種別・国・都市・状態・設立年だけを整形する。
  `summary_kind=structured_metadata`は構造化属性の根拠で論文抄録ではない。設立年は`established`、出版年`year`は空。
  複数候補を返し、順位から同定しない（`search_candidates=true`）。属性がなければ`metadata_only=true`で本文番号は付けない。
- 共通のコピー付きsingle-flight/失敗非キャッシュ/HTTP遮断記憶/8秒gatherを使い、各ソース1リクエストだけ。
  Zenodo 2.01秒（公式検索30/min）、ROR 6.1秒（将来の匿名50/5minを考慮）のプロセス内ホスト予算。
  ROR client ID登録は現時点で一時停止・識別有無の制限は未導入。登録必須と断定せず、利用条件の変更を再確認する。
- 引用統合の`provider_metadata`は`file_license`/`access_right`/`summary_kind`も保持し、長い別ソース本文を選んでもライセンスを混同しない。
  stdio probeは根拠種別・CC0メタデータ・ROR年・Zenodoファイル条件のキーを検査する。
- 元候補は保留: J-STAGE（商用承認・主コンテンツ・24時間保存等）、Stack Exchange（現行AUPのAI開発/テスト向け自動取得に事前書面許諾）、
  CiNii（登録appid・用途承認・抄録権利）、CORE（検索/API組込み相談）。匿名200/CCライセンス/既定offは許諾の代わりにしない。
- 条件: ROR IDs/metadata CC0 https://ror.org/terms/ 、Zenodo非軍事用途/メタデータCC0（メール例外） https://about.zenodo.org/terms/ https://about.zenodo.org/policies/ 。
  原典ファイルの条件は別。ソース間の登録範囲・検索順位・内容の同等性や24時間の応答安定性は保証しない。

### 6.5 第4段階 DOAJ / npm / crates.io（§5.16）

- 3種とも`SOURCES`/`KB_BACKENDS`へ追加するが`DEFAULT_SOURCES`は変更しない（明示指定のみ）。
- **DOAJ**は`/api/search/articles/{query}`のパス埋め込み検索。`_literal_search`で各語を引用してAND結合し、
  パスへは`urllib.parse.quote(…, safe="")`でエスケープする。DOIがあれば`https://doi.org/`を正規URLにする
  （既存の引用統合がDOI別名で束ねられる）。抄録は実テキストだけを本文根拠にし、欠落は`metadata_only`。
  記事メタデータはCC0（https://doaj.org/terms/ ）。公式レートは全ルート2req/s → プロセス内予算0.51秒。
- **npm / crates**はパッケージレジストリ検索で、**説明文は登録者の自己申告**（審査・品質評価ではない）。
  `summary_kind=registry_description`で論文抄録と区別する。npmはOpen Source Termsが「公式Public APIによる
  複製」を明示許可（1.0秒間隔に自制）。crates.ioはCrawler Policyが1req/s＋識別UAを要求（1.01秒間隔、
  UAは`KB_USER_AGENT`で連絡先入り）。`downloads`はint型のみ採用し、文字列等は黙って落とす。
- 採用根拠（2026-10-02実測）: DOAJ 0.38〜0.45秒・npm 0.31〜0.58秒・crates 0.75〜0.78秒、いずれも抄録/説明つき。
  DOAJはOpenAlex匿名検索の503/429時の科学系キーワード検索の受け皿、npm/cratesはGitHub未認証10req/minの
  パッケージ系クエリの分流先になる。
- 見送りの記録: PyPI / deps.devはキーワード検索APIが無い（名前直引きのみ）。PubMed / bioRxivは医学・生物学で
  対象外（§5.19）。PLOSは10req/min＋5秒待機推奨が8秒締切と不整合。HALは検索APIは公開だがOAI条項の
  非商用制限があり条件曖昧→保留群。Semantic Scholarは匿名が429頻発（実測3/3→再測でも429）でキー運用のみ
  将来候補。OpenCitationsはキーワード検索が無くDOI引用数の補完用途のみ。
- `measure_kb.py`はnpm/cratesにパッケージ系の問い（json schema validator等）を巡回させ、論文キーワードの
  空振りと障害を混同しない（RORの機関名巡回と同じ考え方）。

### 6.6 保留候補の許諾確認（一次情報・2026-10-04）

規約 29/30 の基準（検索できる公認 API か・規約が参照する AUP/bot/AI 制限・既存ソースとの重複・8 秒締切との整合）で
保留候補を**公式文書**で再確認した。**結論: J-STAGE / CiNii / CORE は登録しない**（新規実装なし）。

- **J-STAGE WebAPI**（[利用規約](https://www.jstage.jst.go.jp/static/pages/WebAPI/-char/ja)・
  [マニュアル](https://www.jstage.jst.go.jp/static/files/ja/manual_api.pdf)）— 非営利目的は利用申請不要（第 2 条 1）だが、
  条件が実装義務として重い: ①「Powered by J-STAGE」クレジットと J-STAGE へのリンク表示（第 9 条）②機械可読な状態で
  **24 時間以上の保存・キャッシュ禁止**（第 3 条 5）③**主たるコンテンツとして組み込まない**（第 3 条 3）④利用者運営
  サービスの利用者に**本規約の存在を表示し遵守させる**（第 3 条 1）⑤常に最新を表示（第 3 条 6）。商用は有償/無償を
  問わず申請＋承認（第 2 条 2）。加えて**内容が Crossref と重複する**: 論文検索結果取得の応答項目は論文タイトル
  （en/ja）・著者・資料名・ISSN・巻号頁・発行年・DOI・JOI のみで**抄録を返さない**（マニュアル 4.レスポンス
  フォーマット）。実測でも J-STAGE 掲載の日本語論文（10.14817/jlak.2016.49.25・10.1299/jsmemag.102.969_463_1 等）は
  `freeagent_lookup` の crossref で取得できる。→ **保留継続**（規約表示・キャッシュ禁止の実装義務に対し、追加で
  得られるのが書誌だけ）。
- **CiNii**（[API 利用登録](https://support.nii.ac.jp/ja/cinii/api/developer)・
  [ウェブ API 利用細則](https://support.nii.ac.jp/sites/default/files/cinii/webapi-term.pdf)・
  [利用規程](https://support.nii.ac.jp/sites/default/files/cinii/content_services-term_1.pdf)）— ウェブ API 利用細則
  第 3 条は利用目的を「**自己の学術研究**」または「**非営利の情報利活用**」に限り、それ以外は**書面で事前申請し承認を
  得る**ことを要求する。第 4 条は申請の**審査・承認**と API キー発行、第 5 条は **API キーの第三者貸与・譲渡の禁止**、
  第 6 条 1 は**再許諾の禁止**。利用規程 第 4 条は「自己の学術研究のため、又は学術研究の発展に資するため…**それ以外の
  目的のために使用しない**」、第 5 条 2 は複製物を**他人が共同使用できるサーバ等に保管して利用すること**を禁じる。
  → 汎用アシスタントへの組み込みは利用目的の限定と衝突しうるため、**プロジェクトの既定ソースにはしない**。
  ただし利用者自身が承認を得て自分の appid を設定する場合は動かせるようにした（§5.17 / §6.7。
  **プロジェクトがキーを同梱・共有することは第5条でできない**）。利用目的に当たるかの判断は利用者に委ねる。
- **CORE**（[Terms & Conditions](https://core.ac.uk/terms)）— §3 は、CORE データを使う製品・サービス・ソフトウェアが
  「**API・推薦・検索・探索システム・分析ダッシュボード等の CORE の既存サービスが提供する機能に関わる**」場合、
  無料ライセンスの適格性にかかわらず **CORE への連絡が必要**と明記し、API の利用にはライセンスを要するとする。
  → 本サーバーの lookup は検索・探索機能そのものなので**登録しない**（連絡して許諾を得るまで）。
- **Semantic Scholar** — 匿名は 429（実測 3/3）。キーは申請フォーム経由で、**API の利用条件が明示された文書を公開
  ページ / FAQ で確認できない**（FAQ はエラーコードのみ）。→ 条件が曖昧なため**保留継続**（規約 30）。
- **HAL** — 非商用条項が曖昧なまま（変更なし）。
- 副産物の実測: Crossref は `mailto` 無しの連続リクエストで **429** を返す（単発 3 回で発生）。`FREEAGENT_MAILTO` を
  設定すると polite pool に入る（既存実装）。

### 6.7 第5段階 CiNii Research（§5.17・appid 必須・明示指定のみ）

- `cinii`を`SOURCES`/`KB_BACKENDS`へ追加するが`DEFAULT_SOURCES`は変更しない（明示指定のみ）。
- **利用者自身の appid が前提**。`FREEAGENT_CINII_APPID`未設定なら**HTTPを一切出さずに**登録先と設定方法を
  案内する（実測: appid 無しでも 200 が返るが、規約は登録を要求している）。プロジェクトは appid を同梱・共有
  しない（ウェブAPI利用細則 第5条が第三者への貸与・譲渡を禁じる）。**利用目的に当たるかは利用者が判断する**
  （検索内容の判断は利用者に信託し、サーバーは代わりに同意しない）。
- エンドポイントは`https://cir.nii.ac.jp/opensearch/all`（`q`＝各語を引用してAND結合・`format=json`・`count`・
  `appid`）。応答はJSON-LDで、`items[]`の`title`/`dc:creator`/`dc:publisher`/`dc:type`/`prism:publicationName`/
  `prism:publicationDate`/`prism:startingPage`/`dc:identifier`（`cir:NAID`・`cir:NCID`・`cir:ISBN`・`cir:DOI`）/
  `link.@id`を書誌として正規化する。`dc:creator`は文字列のときもある。`dc:identifier`の辞書キーや文字列の
  各文字を値にしない。DOIがあれば引用URLは`https://doi.org/`を優先し、CiNiiのページURLは`cir_uri`に残す。
- **抄録を返さない**（実測: 応答項目にabstract/descriptionが無い）。全件`metadata_only=true`とし、
  `_kb_has_evidence`・本文注入番号の対象にしない（利用規程 第5条2の複製・編集の制限に触れないため）。
- レートは公表が無いためプロセス内1ホスト2.0秒間隔に自制する（同 第6条3の短時間大量アクセス回避）。
  他アプリ・他IPとの共有ではない（§5.11と同じ但し書き）。
- **実経路の計測は未完了**: 応答形式は実応答（appid無しで200が返る1回の確認）から写した実データで
  `tests/test_knowledge_cinii.py`（10件）が検証するが、appidを使ったstdio・レイテンシの実測は
  **appidを持つ利用者が**`probe_knowledge_stdio.py --sources cinii`と`measure_kb.py --sources cinii`で行う
  （どちらもappid未設定なら検査・計測せずに外す）。

### 6.8 日本のオープンデータ候補の評価（2026-10-04・保留。実装なし）

知識ソースとして使えるかの**評価だけ**を行い、登録はしていない（保留）。判定は規約 29/30 と同じ基準（検索できる
公認 API か・キー要否・規約が参照する先まで含めた制限・既存ソースとの重複・8 秒締切との整合・条件の曖昧さ）。

**採用候補（未実装）**

- **e-Gov データポータル（= DATA GO JP）** — キー不要。CKAN 標準の `package_search`。実測: `q=防災` が 200・
  **0.46 秒**・3,759 件（`result.results[]` に title / notes / tags / organization）。規約は**公共データ利用規約
  （PDL1.0）**（出典記載義務・加工時は加工した旨と主体を明示・商用可）。`https://www.data.go.jp/` は
  `https://data.e-gov.go.jp/info/ja` へ**リダイレクト**し、旧 CKAN パスも生きていて 18,143 件を返す
  （**DATA GO JP と e-Gov データポータルは同じカタログ**）。返るのは発行主体が書いた説明なので、npm/crates と
  同じ「登録簿の自己申告」型として扱い `summary_kind` を分ける。
- **データカタログ横断検索システム（search.ckan.jp・NII）** — キー不要。CKAN 互換 API。実測:
  `backend/api/package_search?q=防災` が 200・**0.1 秒**・**4,185 件**、`xckan_site_name` のファセットで
  DATA GO JP 1,490 / G 空間情報センター 1,310 / BODIK ODCS 704 / 東京都 270 / 学術機関リポジトリ 82 と
  **省庁・自治体を横断**する。保証フィールドは `xckan_title` / `xckan_site_name` / `xckan_site_url` /
  `xckan_last_updated` / `xckan_original_id` の 5 つ。**規約が API ドキュメントに見当たらない**ので登録前に
  確認する（規約 29）。自治体カタログに検索 API が無い問題をこれが解消する。
- **e-Stat** — **appid 必須**（利用登録・1 人 3 個まで・譲渡貸与禁止・クレジット表示義務・短時間大量アクセス禁止）。
  実測: appId 無し / dummy とも `STATUS 100「認証に失敗しました」`＝ハードゲート。`getStatsList` は `searchWord`
  （AND/OR/NOT 可）でキーワード検索でき、表題・府省・統計名・周期・更新日・ランディングページを返す。
  **統計表メタデータまでに限定**する（`getStatsData` は最大 10 万行で、文脈注入に不向き・誤読を招く）。
  cinii と同じ「キー必須の明示ソース」の型（§5.17 / §6.7）を流用できる。

**見送り（登録しない）**

- **東京都オープンデータAPI** — キー不要・CC BY だが `service.api.metro.tokyo.lg.jp/api/{apiId}/json` と
  **apiId を知らないと叩けない**。検索は HTML の SPA で、機械可読な検索 API は見つからない（`/spec/api/search`
  等は 404）。`query` を投げる知識ソースにできない（PyPI と同じ理由）。公共施設・バリアフリーは
  tokyo-transit MCP（`gov_facility_search_support`）と役割が重なる。
- **opendataapi.jp** — 個人開発の α 版（2025/01 公開）。タグ別に 0〜5 件の小規模。将来トークン管理・有償化を予定。
  **公認 API ではない**ので規約 29/30 の「条件が曖昧なものは登録しない」に該当。
- **awesome-japan-opendata の「プラットフォーム/ソフトウェア」節** — データではなくポータル構築の道具。
  **BODIK ODCS** は 18,457 件を掲げるが実測 `odcs.bodik.jp/api/3/action/package_search` は **404**
  （「CKAN/WordPress ベース」でも API は非公開）。**Open data stack** / **data eye** は有償、**odp.jig.jp** は
  自治体向け有償（基本 150 万円/年）でデータの権利者は自治体、**LinkData** はユーザー投稿型。**CKAN** はソフトで
  データではない。
- 含意: CKAN は**共通 API** なので、実装を base URL 可変にすれば 1 つの実装で複数のポータルに展開できる
  （規約と権利者はポータルごとに個別判断）。

### 6.9 第6段階ソースの採用根拠（§5.18 / §5.19・2026-10-05 の方針変更を反映）

2026-10-05 に約 40 エンドポイントを無認証で実プローブし、利用条件を一次情報で確認した。
**同日の方針変更で、対象を「科学（物理・数学・計算機）＋プログラミング」に絞り、医学・生物学は
対象外とした**。そのため第6段階で採った生命・医学系ソース（europepmc / uniprot / chembl / pdb /
quickgo / reactome / clinicaltrials / openfda / gbif）は**削除**した（実装は git 履歴に残る）。
既定 off の明示指定で残るのは **osv / ietf / inspirehep / oeis / hfhub の 5 種**で、
`DEFAULT_SOURCES` は 6 種のまま変えていない。

- **採用（プログラミング・標準）**: osv / ietf。**採用（科学）**: inspirehep（素粒子物理・CC0）/
  oeis（整数列・CC BY-SA 4.0・出典表示必須）/ hfhub（ML モデル。計算機科学に含める）。
- **削除（方針変更）**: europepmc / uniprot / chembl / pdb / quickgo / reactome / clinicaltrials /
  openfda / gbif。生命・医学系を外したことで、EBI の同一ホスト同居（chembl / pdb / quickgo）を
  前提としたサービス単位の予算キー `_ebi_key` も不要になり削除した（`_kb_new_json` の `budget_key`
  自体は OSV が使うため残す）。
- **見送りと理由**: Stack Exchange（AUP が生成AI/チャットボットの開発・試験目的の自動取得に**事前の
  書面許諾**を要求。実測 200 でも許諾が確認できない。規約 29）/ NVD（キー無しは 6 秒間隔の推奨で、
  OSV と役割が重複）/ Repology（検索結果が「プロジェクト → 全リポジトリのパッケージ」の塊で、
  実測 133 プロジェクト・`project/openssl` は 1008 件。8 秒締切と文脈予算に不向き）/ MDN（公開された
  API ではなくサイト内部のエンドポイント）/ GitLab・Codeberg（GitHub と役割が重複）/ Maven Central
  （新 ToS の階層型アクセスモデルが「商用インフラ利用」を事前許諾なしに禁止）/ PubChem・
  AlphaFold DB・Ensembl・STRING（名前直引きでキーワード検索 API が無い）/ zbMATH（実測で TLS 証明書
  検証に失敗）/ SIMBAD（実測 17.95 秒）/ SciELO（Bunny シールドの 403 チャレンジ）/ OpenML（Hugging
  Face Hub と重複）/ NASA Exoplanet（ADQL を組み立てる必要があり注入面が増える）。
- **予算キーの分離**: §5.11 のレート予算は**ホスト単位**なので、1 回の取得で同じホストの複数
  エンドポイントを叩く OSV は `_kb_new_json(..., budget_key=...)` で**予算だけサービス単位に分け**、
  遮断の記憶は netloc のまま（ホスト単位）にする。
- **本文根拠の区別**: 構造化レコードしか無い hfhub は、記録の値を 1 行にまとめて
  `summary_kind=structured_record` を付ける（論文抄録と混同させない）。cinii と同じく、書誌のみの
  ソースは `metadata_only` のままにする。
- **IETF の検索は全文検索ではない**: `title__contains` は AND 不可（実測: 2 語指定で 0 件）。RFC 番号
  （`RFC 9110` / `rfc9110` / `9110`）と `draft-...` は `name` で直引きし、それ以外は最長語 1 つで引いて
  全語がタイトルに載るものを優先する。取りこぼす場合があることを README に明記する。
- **実測（2026-10-05・実 stdio 経路・各 2 件）**: osv 0.92 秒 / ietf 0.63 秒 / inspirehep 0.86 秒 /
  oeis 1.29 秒 / hfhub 0.28 秒。一時点の計測なので、時間帯別の確認は
  `scripts/measure_kb.py --sources ...` で行う。

### 6.10 第7段階ソースの採用根拠（§5.20・2026-10-05）

「世界中のプログラミング関連 API」を無認証でプローブし、規約 32 の 2 条件（検索できる公認 API・
利用条件が明確）で評価した。**採用 3 種**はすべて既定 off の明示指定。

- **hn（Hacker News / Algolia 検索）** — 実務者の議論・Q&A。実測 0.7 秒・キー不要。Algolia HN Search
  API は「free for use with attribution（"Search by Algolia" の帰属表示）」で 10,000 req/hour/IP が上限。
  Stack Exchange が AUP（生成AI/チャットボットの自動取得に事前の書面許諾）で使えないため、議論面の
  空白をこれが埋める。`tags=story` のリンク投稿は本文が無く `metadata_only`。引用 URL は HN の
  アイテム URL とし、記事 URL は `extra.article_url` に残す（証拠は HN の投稿であって記事ではない）。
- **swh（Software Heritage）** — 公開ソースコードの長期アーカイブ（Inria）。`/api/1/origin/search/<pattern>/`
  がキー不要で実測 1.42 秒。API 利用規約は「ポイント単位のアクセスは自由・大量抽出は不可」で、
  メタデータ（来歴・種別）は事実情報として自由に使える。コード本文は取得せず、origin（リポジトリ）の
  存在・URL・取得方式を `summary_kind=structured_record` で返す（GitHub code 検索がトークン必須なことの補完）。
- **librariesio（Libraries.io）** — 19+ のパッケージ登録簿を横断するキーワード検索。**利用者自身の
  無料 API キーが前提**（60 req/min）。`FREEAGENT_LIBRARIESIO_KEY` 未設定なら HTTP を出さずに登録先を
  案内する（cinii と同じ型。§6.2 の契約）。説明は登録者の自己申告（`summary_kind=registry_description`）。
  プロジェクトはキーを同梱・共有しない。
- **見送り（実測）**: Maven Central（新 ToS が商用インフラ利用を禁止）/ Docker Hub（商用・abuse 条項が
  曖昧）/ grep.app（429 チャレンジ）/ searchcode.com（404）/ Gitee（11〜17 秒・トークン要）/ JSR・PyPI・
  pkg.go.dev（キーワード検索 API 無し）/ Homebrew・Go module index（一括ダンプ）/ Zenn（非公式 API）。
  **将来候補（キー不要で使えるが、集約の librariesio を採る場合は schema コストに見合わない）**:
  Artifact Hub / MetaCPAN / RubyGems / Packagist / pub.dev / Hex / NuGet / Debian Sources。
- **実測（2026-10-05・実 stdio 経路・各 2 件）**: hn 0.47〜0.5 秒 / swh 1.2 秒。librariesio はキー未設定
  なら検査・計測せずに外す（`probe_knowledge_stdio.py` / `measure_kb.py`）。

### 6.11 第8段階ソースの採用根拠（§5.21・2026-10-13）

Internet Archive を**メタデータ検索だけ**明示指定ソースとして採った。既定6は不変で、対象範囲
（§6.9 の科学・プログラミング）も変えず、「当時の一次資料（計算機マニュアル・書籍・ソフト）」を補う。

- **採った理由（実測）**: `advancedsearch.php` はキー不要で 0.44〜0.70 秒（5 回）。bitsavers（計算機
  マニュアル 91,403 件）や softwarelibrary を引ける。`title:(COBOL)` は IBM 360 の COBOL マニュアルを、
  `title:(FORTRAN AND manual)` は CENFOR / DEC FORTRAN IV / TRS-80 Fortran-80 を返した。
- **クエリの組み直しが必須**: 素の `q=FORTRAN manual` の 1 位は無関係な GitHub ミラーで、
  `sort[]=downloads desc` 単独も話題と無関係な人気作を混ぜた（実測）。よって `title:(語 AND 語)` に組み直す。
- **CJK クエリは HTTP を出さずに断る**: `日本語` / `京都` / `量子力学` / `title:日本語` / `日本 AND 歴史` は
  10/10 で `{"error": "... [QUERY_NOT_READY] Query has not been finalized"}` を返し、同じ 10 回で英語は
  10/10 成功した。1 回だけ成功した観測があるため恒久的な不可とは断定せず、**翻訳はサーバーでやらない**
  （依存ゼロ・LLM 非介在を守る）。英語の語に直すのは呼び出し側の仕事で、`sources` の説明に明記する（規約 5）。
- **証拠の種類**: `summary_kind=structured_record`。IA の `description` は目録・アップロード者の注記で
  抄録ではない（実測: 「Cover title Includes bibliographical references 31」）。本文・ファイルは取得しない。
- **見送り（実測）**: 全文検索 `be-api.us.archive.org/ia-pub-fts-api` は集計を毎回計算するため
  5.9〜25.1 秒（8 件中 3 件が 8 秒超）で日本語は `total=0`（§6.1 の締め切りに載らない）。CDX は 5.4〜30 秒で
  URL 起点の API。SPN2 / S3 アップロードは書き込みで利用者キーが前提（読み取り専用の性格を崩さない）。
  `inside.php`（本の中検索）は 1.5 秒だが OCR を持つアイテムに限られ、`_abbyy.gz` を持つアイテムでも
  0 件だったため主要経路にしない。
- **利用条件**: `robots.txt` の Disallow は `/control/` と `/report/` のみで `/advancedsearch.php` と
  `/metadata/` は許可。IA 自身が「Bots, LLMs, and Automated Access」で、AI エージェントを含む自動アクセスに
  説明的な User-Agent・間隔・429/`Retry-After` の尊重を求めている。**検索系の数値レートは非公表**なので
  1 req/s で自粛し、`archive.org/advancedsearch` は metadata API と別の予算キーにする（規約 32）。
- **実測（2026-10-13・実 stdio 経路・2 件）**: ia 0.8 秒（`FORTRAN manual`）。ツール一覧JSONは
  14,399 → **14,654 文字**（+255・ツール数は 11 のまま）。

### 6.12 第9段階ソースの採用根拠（§5.22・2026-10-15）

Qiita API v2 を**明示指定ソース**として採った。既定6は不変で、対象範囲（§6.9 の科学・プログラミング）も
変えず、**23 ソース中に 1 つも無かった「日本語のプログラミング記事」**を補う（cinii は日本語だが学術文献）。

- **採った理由（実測）**: `/api/v2/items?query=` はキー不要で 0.18〜0.36 秒（6 サンプル、8 秒の締め切りに
  超過 0）。絞り込み構文がそのまま使える（`tag:Python` / `user:foo` / `created:>2026-10-01` / `stocks:>50`）。
  日本語の語もそのまま引ける（実測 0.30 秒）。23 ソース中の空白を埋めるので既存ソースと重複しない。
- **間隔はトークンの有無で 2 定数**（github と同じ型）: 公称レートは認証 1,000 回/時（≒16.7/分 → 3.6 秒）、
  未認証 60 回/時（= 1/分 → 60.0 秒）。未認証では同じ問いの再実行だけがキャッシュで即返り（実測 0.000 秒）、
  別の問いはローカルの `HTTP 429: ローカルのアクセス間隔制御` として見える（隠さない・規約 8）。これは
  Qiita の実クォータそのもので、キー未設定を失敗として扱わない（規約 29 の「キー必須ソース」とは型が違う）。
- **本文は `rendered_body`（HTML）を使い `_plain_text` に通す**: `body`（Markdown）だと `_plain_text` は
  `<[^>]+>` しか落とさないので画像記法が引用文に残る（実測: `body` は画像 1・リンク 1 が残存、
  `rendered_body` は 0/0 で本文だけ）。
- **証拠の種類**: `summary_kind=discussion`（HN と同じユーザー生成の解説。査読論文ではない）。引用 URL は
  記事 URL、`identifier` は記事 ID。タグ・Likes・Stock・コメント数・更新日時は `extra` に置く。
- **見送り（実測）**: Reddit（未認証は全経路 403 `Blocked`。Responsible Builder Policy が事前承認と
  AI 目的の利用を求める）/ openBD（キーワード検索 API が無く ISBN 直引きのみ。`isbn=abc` は `[null]`）/
  Botipedia（公開 API が無い。`/api` 等はすべて同一 HTML の catch-all）/ Free Dictionary API（オリジン停止で
  522。12 語中 5 語だけが古い CDN キャッシュで 200）。
- **実測（2026-10-15・実 stdio 経路・2 件）**: qiita 0.3 秒（`tag:Python`）/ `measure_kb.py` 0.28 秒。
  ツール一覧JSONは 14,654 → **14,882 文字**（+228・ツール数は 11 のまま）。stdio 往復は 0.2605 秒（7 回中央値）。

### 6.13 §5.1 Wikipedia の完全一致昇格（2026-10-17・v0.6.1）

**症状（実測）**: ja.wikipedia で `大規模言語モデル` を素の検索（`generator=search`）にかけると、返るのは
マークアップ言語 / 機械翻訳 / プログラミング言語 で、目的の記事は **20 件中 19 位**だった。既定の
`gsrlimit=3` では窓の外に落ちるため、`freeagent_lookup` / `freeagent_grounded` の根拠が丸ごと無関係になる。
記事は索引にある（`pageid:4769449` が一致、`intitle:大規模言語モデル` は 1 位）。**サーバーの URL 組み立ては
正常で、提供元の順位の問題**。`srwhat=title` はどのクエリでも 0 件を返す（この版では機能していない）。

**対処**: 検索と**並列**に `titles=<query>&redirects=1&prop=extracts` を投げ、**タイトル完全一致**が存在し、
中身（extract）が空でなければ先頭へ昇格する（検索側に同じタイトルがあれば重複を落とす）。

- **昇格は完全一致だけ**。「タイトルに含む」で昇格させると `量子コンピュータ` の 2 位に
  「イオントラップ型量子コンピュータ」が上がり `コンピュータ` を追い出す（実測）ので採らない。
- **中身が空の extract は昇格させない**: `大規模言語モデルの一覧` は記事があるのに intro が 0 文字で、
  そのまま昇格させると空の項目が先頭に来る（実測）。
- **`missing` / `invalid` はキーの有無で判定する**（値は空文字で返るので、値の真偽では見分けられない）。
- **演算子・引用符を含む問いと 80 文字超では lookup を投げない**（`intitle:` をタイトルとして引くと
  無関係な記事に当たる）。このときは従来どおり 1 リクエスト。
- **並列にする理由（実測）**: 逐次 1.15 秒 → 並列 0.58 秒。wikipedia は `kb_json` 経由でホスト間隔の制御が
  無く、同一ホストへの 2 並列でローカル 429 にならないことも確認済み（§5.11 の予算キーは `_kb_new_json` の話）。
- **片方の失敗で全体を落とさない**: lookup が落ちても検索結果はそのまま返す（`_wiki_exact_hit` が None を返す）。
- **実測（修正後・実 API・キャッシュなし）**: `大規模言語モデル` 636ms で先頭が目的記事（量子コンピュータ 588ms /
  強化学習 585ms / 東京 646ms / en 725ms はいずれも順位・所要とも変化なし）。2 回目はキャッシュで 0ms。
- 回帰テスト: `tests/test_audit_regressions.py` の wikipedia 群（昇格・空 extract・演算子・lookup 失敗・
  リクエスト本数）。

### 6.14 言語の自動選択と関連性の測定（2026-10-17・v0.6.2）

**症状（実測）**: `lang` の既定が `ja` 固定だったため、**ASCII の問いを ja 索引に投げると無関係な記事が
根拠になる**。`Transformer` は ja で「トランスフォーマー (曖昧さ回避) / ASUS Eee Pad TF101 / TF201」、
en では「Transformer / Transformer (deep learning) / Generative pre-trained transformer」。
`diffusion model` も ja は「フィジカル・レビュー / 拡散律速凝集」で en は「Diffusion model」。
逆に日本語の問いは ja が正しい（`強化学習` は ja 1 位、en は「安倍晋三暗殺」）。

**対処**: `_kb_auto_lang(query, lang)` — 明示があればそれを尊重し、無ければ**問いに CJK（かな・漢字・ハングル）
を含む→ja、それ以外→en**。判定は正規表現 1 本（決定的・依存ゼロ）。`opts["lang"]` の既定を「空」にし、
`kb_wikipedia` の既定も空にした（`KB_BACKENDS["wikipedia"]` は `opts.get("lang") or ""` を渡す）。

- **wikidata には適用しない**（実測: `Transformer` は ja の 2 件目に「トランスフォーマー（機械学習アーキテクチャ）」
  が出るが、en は変圧器とメディア作品。ja のままの方が当たる）。`KB_BACKENDS["wikidata"]` は `or "ja"` のまま。
- **`lang` の description を更新**（規約 5: モデルの唯一の窓口）。「省略時は問いから自動。英語の語は自動で en」。
- 未指定は「空文字」で伝える（`as_str(lang, "")`）。`as_str(None, "ja")` のままだと自動判定に到達しない。

**測定器（なぜ必要か）**: `measure_kb.py` は**所要時間**、`measure_adoption.py` は**自発利用率**を測る。
**「速いが無関係」はどちらにも映らない**（実測: ja.wikipedia は 0.6 秒で正常に見えていた）。
`scripts/measure_relevance.py` は固定クエリ集合 ×「トップ 1 に含まれるべき語」で的中を数え、JSONL に追記する。

- **同じ測定器を修正前後で回して差が出ることを確認**（HEAD を一時展開し、新しい測定器をそこへコピーして実行）:
  wikipedia **3/6（60%）→ 5/5（100%）**、全体 8/10 → 10/10。
- 外れても**失敗にしない**（上流の順位は変わる。実行する検証であってゲートではない）。
- 期待を書かないケース（`GRPO`、wikidata の `Transformer`）は**記録のみ**にする。wikidata の `Transformer` は
  1 位が変圧器で、**言語を変えても直らない**（en でも電気機器が 1 位）ため、曖昧語は既知の限界として記録する。
- 記録先は `FREEAGENT_RELEVANCE_PATH`（既定 `<state_dir>/relevance.jsonl`）。モデルは呼ばない・キー不要のソースだけ。

### 6.15 健全性監査の findings と v0.8.1 の修正（2026-10-19）

健全性監査で 15 件の不都合を実測で再現した。うち 2 件は重大（実害あり）、5 件は機能不具合、
8 件は記述の陳腐化・規約違反だった。**すべて v0.8.1 で修正**し、`tests/test_audit_v081.py`
（20 件）に退行を固定した。

**重大 1 — 知識取得の読み取りに壁時計の上限が無かった**（§5.8 / 規約 27）。
`urlopen(timeout=…)` の上限は「ソケット 1 回の待ち」に対するもので、**リクエスト全体の壁時計制限
ではない**。1 バイトずつ drip する提供元では読みが終わるまで何分も待った（実測: ローカル drip
サーバで **98.0 秒** = `KB_TIMEOUT`（既定 20 秒）の 5 倍、zenodo 実測で **122.75 秒**）。
一方 `_kb_gather` の締め切り（8 秒）は**待たずに返す**ので利用者には影響しなかったが、
裏の取得スレッド（daemon）が 2 分以上動き続け、常駐 HTTP ではスレッドを占有していた。
→ `_kb_read_within(resp, deadline)` を追加し、**残りの壁時計予算**を見ながら読む。
  終端判定は `Content-Length`（`read1` は 1 バイトずつしか返さないことがある）で行い、
  予算超過は `TimeoutError` として失敗扱いにする（ホストを短く遮断）。
  修正後: drip 応答は **20.0 秒**で打ち切り、通常ソースは 0.3〜1.7 秒のまま（退行なし）。

**重大 2 — 常駐 HTTP に `Origin` / `Host` の検証が無かった**（§8.2 / 規約 38）。
MCP の StreamableHTTP は `Origin` ヘッダの検証を要求（仕様の MUST）するが、素通しだった
（実測: `Origin: https://evil.example` と `Host: evil.example` の両方で **200**）。
ブラウザで開いた別ページから `http://127.0.0.1:8790/mcp` へ JSON-RPC を送れる状態だった
（`FREEAGENT_HTTP_TOKEN` 未設定なら認証ガードも無い）。
→ `_http_origin_ok` / `_http_host_ok` を追加。`Origin` が無い CLI は通し、
  待ち受ホストと一致するオリジンだけ許可（`Origin: null` は拒否）、`Host` も待ち受ホストと
  一致を要求する。待受が `0.0.0.0` のときは制限しない（LAN 公開のとき）。
  修正後: 他サイト・`Origin: null`・偽装 `Host` は **403**、CLI と同一オリジンは **200**。

**機能不具合 5 件**:

- **計画の差し替えで達成済みと同一性が消えた**（§2.7）。`plan=["A","B"]` で A 完了 →
  `plan=["B"]` にすると A の `done` が消え、**id 1 が別物 B に付け替わっていた**。
  → `_plan_merge` を追加。同じ文面は id と `done_at` を引き継ぎ、新しい文面には**未使用の id**を
  割り当て、抜けた項目は**廃止**（`plan_retired`）として残す。廃止項目も `subgoal` の参照先と
  して有効なので、**参照が宙に浮かない**。
- **`next_thought_needed: null` が終端になっていた**。`as_flag(None)` は False なので、
  クライアントが null を送っただけで台帳が暗黙に終端した（実測: null → False / キー無し → True）。
  → `_think_needed_flag` を追加し、**明示された null は未指定扱い**（既定 True）にする。
- **終端なのに `next_call` が出ていた**。「続けるか」を False にしておきながら次の思考を誘導していた。
  → 終端時は `next_call` を `None` にする。
- **不正な `sources` 名が content に出なかった**。`structuredContent.unknown_sources` には
  あるのに人間向け表示に無いので、typo が黙って捨てられていた。
  → `freeagent_lookup` / `freeagent_grounded` の content と、`_render_body` のエラー分岐に表示する。
- **`freeagent_models` の返り値キーがモードで違った**（引数なし → `free_models` のみ /
  `query` 付き → `models` のみ）。→ **常に両方**を返す（差分は `query` だけ）。

**記述の陳腐化・規約違反 8 件**（規約 5 / SPEC §7）:

- description の 3 マーカー（【使う条件】【使わない条件】【競合より優先】）が **7/11 ツールで欠落**。
  → `_NOT_USE_DESC` を新設し、**各マーカーの本文を 1 か所**に集約（`_desc_assemble`）。
  【競合より優先】の**重複**（panel / grounded / consult で 2 回）も解消。
- `freeagent_models` の `provider` 説明が 7 つしか無く**実在の `vercel` / `ollama` が無い**。
  → `PROVIDER_ORDER` から生成するようにした（以後プロバイダを足しても自動で追従）。
- `freeagent_grounded` の `sources` 説明が **`query`** を参照していた（実引数は `question`）。
  → `question` に修正。あわせて**本文根拠にならないソース**（crossref / hn）を明記。
- `lang` の説明が「Wikipedia/Wikidata の言語。省略時は問いから自動」と書いていたが、
  **wikidata は `ja` 固定**（実測で ja の方が当たったため。AGENTS 規約 40 / §6.14）。
  → 説明で区別する。
- README のツール一覧JSON文字数が 14,882 のまま（HEAD は 15,870）。
- CI に `scripts/smoke_http.py` が無かった（HTTP 経路の退行が見えない）。
  → CI に追加。

### 6.16 台帳のプロセス間競合と `subgoal` の契約（2026-10-20・v0.8.2）

健全性監査で 2 件の不都合を実測した。**いずれも v0.8.2 で修正**し、`tests/test_audit_v082.py`
（10 件）に退行を固定した。

**重大 1 — 台帳が複数プロセス間で壊れる（last-writer-wins）**（§2.6 / §6.9）。
`thoughts.json` のロックは**プロセス内だけ**（`_THOUGHTS_LOCK` は `threading`）なので、
同じ `FREEAGENT_STATE_DIR` を複数プロセスで共有すると**片方が上書きで他方の思考を消す**。
実測: 4 プロセスを**同じ時刻に**起動して同じ `session_id` へ書き込ませると、5 試行中 3 回で欠落
（失った数 `[3, 2, 1, 0]`）。台帳は `thoughts.json` に 1 本なので、**カード単位の台帳でも同じファイルへ書き込む**。

さらに**読み取りの陳腐化**が別に起きていた: `_ensure_thoughts_loaded` は一度 `True` になると
**二度と `thoughts.json` を読まない**。→ 別プロセス（MCP 子プロセス = KANBAN ワーカーなど）が
足した思考を常駐プロセスから**永久に見えなかった**。→ 常駐プロセスが自分の台帳を保存すると、
**ファイル上からも他プロセスの手が消えた**（実測 True）。

→ 2 つを直した。
1. **プロセス間の排他**（`_file_lock`）: 台帳ファイルの隣（`thoughts.json.lock`）にロックファイルを
   置き、Windows は `msvcrt.locking`、POSIX は `fcntl.flock` で**書き込みを直列化**する
   （取れなくても止めない＝best-effort）。書き込みは**直前のファイル内容と統合**してから行う。
   統合は**集合もの（`steps`）＝番号の和集合**、**状態もの（`plan` / `plan_retired` /
   `branch_meta` / `total_history`）＝`updated_at` が新しい方の値**（計画の改訂は差し替えなので
   和集合にすると廃止項目が復活する）。番号の採番も**ファイル反映後の内容**に対して行う。
2. **再読込**（`_ensure_thoughts_loaded`）: ファイルの更新時刻（mtime）を保持し、
   変わっていれば**ディスクから取り直す**。→ 別プロセスの追記が次の呼び出しで見える。

修正後: 4 プロセスの同時書き込みで **5 試行すべて欠落 0**（修正前は 3 回で欠落）。
別プロセスの追記は `view=true` で見え、自分の保存でもファイル上の他プロセスの手を消さない。

**重大 2 — `subgoal` の契約が schema と実装で食い違っていた**（§6.10 / §2.7）。
schema は「plan の 1 始まり」（= **位置番号**）と書いていたが、**実装は plan 項目の `id`** で
照合していた（`_thought_apply_ops` の `item.get("id") == sub`）。`_plan_merge` は同一文面以外に
**未使用の id**を割り当てるので、**差し替えの後は位置と id がずれる**。

実測（20 回反復で 20 回再現）:

```
plan=["A","B","C"], subgoal=1 → A 完了（A は id=1）
plan=["B","C"] に差し替え → live plan は [{"id":2,"B"},{"id":3,"C"}]、retired に {"id":1,"A",done:true}
subgoal=1 を送る → **位置 1 の B(id=2) は未完了のまま、廃止済み A(id=1) が done=True になる**
```

→ モデルが schema に従って `subgoal=1` を送ると**無関係な項目を完了にする**。

→ 解決の順番を 1 つに固定した（`_think_structure`）:
1. 現在の plan の**id**に一致 → その項目（同一性。差し替えをまたいでも不変）
2. 現在の plan の**1 始まりの位置** → その項目（id が一致しない番号は位置として扱う）
3. **廃止済み項目**の id → その項目（記録は残すが、達成済みの印は付けない）
どれにも当たらなければ**エラー**（推測で繋がない）。

`plan_progress` は**現在の plan の項目だけ**を数える（廃止項目の印と表示が矛盾しないよう）。
台帳の出力に `plan[].position`（1 始まりの並び順）を追加し、**`id` は同一性**だと分かるようにした。
`subgoal` の schema の説明も「plan 項目の id」と「位置」の両方を明記する形へ更新した。

### 6.17 レート制限・429・inflight 待ち（2026-10-20・v0.8.3）

健全性監査で挙がった「同一ホストのレート予算が fan-out と連打で脱落させる」を実測して直した。
**監査の「429」は 2 つの別理由を混在させていた**ので、まず切り分ける。

**実測 1 — crossref の 429 は「レート制限」ではなく共有プールのTransientな拒否**。
start-to-start 間隔 0.4 / 0.6 / 0.8 / 1.0 秒で 10 回ずつ叩いて **どの間隔でも 1〜3 回失敗**した
（間隔では直らない）。429 には `Retry-After` が無く、**1 秒で回復**する。
→ **再試行**が正解（10 試行すべて成功・11〜14 リクエスト。待つ必要なし）。
旧実装は 429 を受けると**ホストを 60 秒ブロック**して、以来そのホストのソースが全滅した
（実測: 連打 8 クエリで 1 件のみ成功）。→ `kb_http` で **429 を再試行**し、
**再試行しても駄目なときだけ**遮断する。修正後: 連打 6 回すべて成功。

**実測 2 — GitHub の search 枠は repo/issue で共通**。
`X-RateLimit-Resource` はどちらも `search` で、交互に叩くと `Remaining` が 9→9→8→8 と減った
（＝片方の枠を片方が使う）。旧実装は `budget_key` をエンドポイント別（`search/repositories` と
`search/issues`）にして、**同じホストの枠を奪い合っていた**（fan-out で成功 1/4）。
→ 予算キーを **`api.github.com/search`** に揃える（`code` 検索は枠が違うので別キーのまま）。
上流は**同時 4 本までは全部 200**、6 本で 3/6 失敗、8 本で全滅（= 10/分の枠）。

**実測 3 — 予算の「待つ」**。`_kb_new_json` は枠が埋まっているとき**待たずに 429 を返していた**。
上流には枠が残っているのに落とすのは無駄（= 実装の落ち）。→ **待てるなら待って叩く**。
待つのは **(a) 待ち時間が `_KB_RATE_WAIT_MAX_S` 以下**、**(b) 締め切り内に収まる**、のときだけ。
fan-out では各ソースが独立スレッドなので、1 ソースが待っても全体の待ち時間は max(各ソース)。
締め切り（`deadline_at`）は `_kb_gather` が**スレッドローカル**で届ける
（24 個の `kb_*` の signatures を変えないため）。

**実測 4 — openalex の 429 は実装の外**。本文が
`"Insufficient budget … free daily budget shared by everyone on your network's IP … $0 remaining"`
で、`Retry-After` は 3476 秒。= **日次予算切れ**で間隔では直らない。直叩きでも 429 になる
（= 実装のせいではない）。`Retry-After` を尊重した遮断（900 秒 cap）はそのまま妥当。

**実測 5 — inflight の待ちに上限が無い**。同一キーの 2 番目が無制限に待つと、取得に 14 秒かかる
ソースで**利用者を 13.8 秒待たせる**（`KB_DEADLINE`=8 秒の 1.7 倍）。
→ `_kb_cached` の待ちに上限（`_KB_INFLIGHT_WAIT_MAX_S`、既定は `KB_DEADLINE`）を置き、
**上限に達したら待たずに自分で取得する**（待つより早い）。

**実装上の注意（この特定の変更で踏んだ）**:
- 再試行ループの中で**応答本文と要求本文で変数名を分けない**と、2 回目の再試行が文字列の本文を
  送って `TypeError: POST data should be bytes` になる（`resp_body` と `body`）。
- 429 の**再試行中は遮断しない**（一時的な拒否なので、ホストをブロックすると他のソースまで巻き込む）。
- `Retry-After` があると尊重するが、**待つ上限**（`_KB_HTTP_429_MAX_WAIT_S`）を掛ける
  （Google 等は数秒〜数分なので、無制限には待たない）。

### 6.18 引用の根拠充填率（2026-10-20・v0.8.4）

健全性監査で挙がった「引用は返るのに本文根拠が無い」を実測して直した。
**根拠の要否は場面で違う**ので、**場面ごとに別の取り方**にしている。

**実測 1 — crossref の abstract 充填率は平均 27%**（9 クエリ × 5 件 = 45 件中 12 件）。
クエリによって 0/5（rust programming language・static analysis・webAssembly・blockchain）から
5/5（type theory）まで偏る。→ そのままでは `grounded` の**根拠が尽きる**。
Crossref は `filter=has-abstract:true` を公式にサポートしている。
これを付けると **9 クエリすべてで 5/5（45/45 = 100%）**。関連度は少し落ちる（上位に別の論文が混ざる）が、
**根拠が要る場面では「根拠が無い書誌」より「少し関連度の落ちた根拠」の方が有用**。

**実測 2 — hn の `story_text` はほぼ空**（リンク投稿なので）。
`tags=story` の検索だけだと**根拠 0 件**。一方 `tags=comment` の `comment_text` には
**議論本文**が入る（実測 263〜1607 文字）。Algolia は `tags` を複数指定できない
（実測: `(story,comment)` は story と同じ結果）→ **別のクエリとして 2 回**取る。

**実測 3 — arXiv は日本語クエリで 0 件**（英語なら 5/5）。
→ `sources` 説明（`freeagent_lookup` / `freeagent_grounded` 両方）に**「英文の語で指定」**を明記。

**設計 — `need_evidence` フラグ**。
`knowledge_lookup` に `need_evidence`（既定 False）を足し、`grounded` だけが True で呼ぶ。
- `grounded`（根拠が要る場面）: crossref は `has-abstract:true` を付け、hn はコメントも検索する。
- `lookup`（書誌の網羅性が要る場面）: **絞り込まない**（フィルタしない）。

**実装上の注意（この特定の変更で踏んだ）**:
- **キャッシュキーにも根拠の有無を入れる**。crossref / hn は**同じクエリでも返すべき引用が違う**
  （crossref は `has-abstract` の有無で別の論文を返す）。入れないと先に取った結果が使い回される
  （実測: フラグを立てても充填率が 27% のままだった）。
- **同一ホストへ 1 回の取得で複数のエンドポイントを叩くときは `budget_key` で予算を分ける**。
  hn の story → comment の 2 連打は**別予算キー**にしないと 2 番目が
  「HTTP 429: ローカルのアクセス間隔制御」で落ち、comment 側の結果が 0 件になっていた
  （`if not cerr` で黙って捨てられていた）。`_kb_new_json` の docstring が明示している逃げ道。
- **片方の失敗で全部落とさない**。comment が落ちても story は生かす。

### 6.19 巨大関数の分割と未テスト関数（2026-10-20・v0.8.5）

健全性監査で挙がった「`server.py` の巨大化」と「テストが無い公開関数」を直した。

**実測 1 — 巨大関数の分布**。`server.py` は 8,273 行・トップレベル関数 274・クロージャ 59。
**80 行超のトップレベル関数は 9 個（合計 1,175 行）**:
`tool_think` 173 / `tool_consult` 162 / `_http_make_handler` 162 / `tool_models` 161 /
`_think_structure` 122 / `call_model` 119 / `tool_agent` 104 / `_render_think` 91 /
`thought_merge` 81。

**実測 2 — 未テストの公開関数**。**トップレベル public 関数 126 個のうち 40 個**が
テストから直接参照されていない（うち 10 個は `mock.patch.object` で文字列参照）。
**11 ツールのうち 4 つのハンドラ**（`tool_ask` / `tool_fanout` / `tool_map` /
`tool_delegate`）と `serve_http` / `trace_call` が無かった。
→ **4 つのツールが壊れても CI は緑**だった。

**実測 3 — 分割の安全性**。`_render_body` の 11 分岐は
**分岐の外側のローカル変数を一切参照しない**（AST で機械的に検証）。
→ 機械的に分割できる。

**実装**:
- `_render_body`（365 行）→ **ツール別の描画関数 11 個**（`_render_models` /
  `_render_ask` / … / `_render_delegate`）＋ **dispatch 表 `_RENDERERS`**。
  `tool_think` の 51 行の検証ブロック → `_think_verify_block`。
  → 80 行超の関数の合計行数は **1,493 → 1,175 行**。

**振る舞いが変わらないことの検証**:
- **golden baseline**（11 ツール ＋ エラー経路 ＋ 未知ツール = 14 ケース / 4,123 字）を
  分割**前**のコードから取り、分割**後**と**バイト単位で完全一致**を確かめた。
- **変異テスト**で新規テストが退行を捕まえることを確かめた（7 変異すべてを捕まえた）。

**実装上の注意（この特定の変更で踏んだ）**:
- **`ast.get_source_segment` を素朴に連結すると `if A: ... elif B: ...` は壊れる**。
  AST 上 `elif` は「外側 If の orelse にある If」なので、外側の If のセグメントが
  `elif` 領域を**含んで**、取り出すと `elif` が 2 回出る（`IndentationError`）。
  → **生の行範囲**（最初のステートメントの `lineno` 〜 最後の `end_lineno`）を使う。
- **`ast.get_source_segment` は最初の行だけ列 0 から返す**（`padded=True` でも）。
  インデントを一段外す処理は、**行ごとの最小行頭インデント**を測ってから一律に外す。
- **描画表は手で書かない**。分岐表を手で書くと**新しいツールの描画が漏れる**。
  → 関数名から生成し、**全ツールが表にあることをテストで検査**する。

**規約**: 11 ツールの描画は「1 ツール 1 関数」に分ける（描画表で dispatch する）。
新ツールを足すときは `_RENDERERS` に**必ず登録する**（テストが漏れを検出する）。

### 6.20 健全性監査（2026-10-27・v0.18.4）

v0.18.3 を対象に 5 軸（ドキュメント / 説明文 / 状態機械 / 境界 / 配備）で監査した記録。
ゲートは全部緑（`unittest` 717・`check_integrity`・`smoke_stdio`・`smoke_http`・`check_offline` 15 検査・
`apply_proactive --check` 空振り 0・`probe_knowledge_stdio` 実 API 出典 6 件）で、**それでも出た**不都合だけを書く。

- **日本語テキストの混入 8 箇所**（規約 64）。`patch` のバイト境界ずれで、docstring / コメントの日本語が
  別の字に化けていた。うち 1 箇所は**利用者に見える警告行**（`subgoal` が廃止済みのときの本文）で、
  ASCII の継ぎ跡 `-mark` が残っていた。→ 全 8 箇所を修正し、**機械的な検出を
  `tests/test_audit_v0184.py::JapaneseTextIntegrityTest` に置いた**（cp932 で表せない CJK とハングル、
  `和字-英字` の継ぎ跡。許すのは提供元の中国語表記と 熵 だけ）。同じ型の検出は
  **`scripts/` にも置くと良い**（今は tests 側だけ）。
- **部分的な HTTP config で全リクエストが無言で切れる**。`_http_make_handler` が `config["path"]` を
  直引きしていたため、`_http_build_server({"host":…,"port":…})` のように **`path` の無い config** を
  渡すと、`_path_ok` が `KeyError` を出し、クライアントからは `RemoteDisconnected`（**応答が 1 バイトも
  返らない**）に見える。実測 7/7 リクエストが失敗。→ `_http_path` / `_http_host` / `_http_port` を新設し、
  **キーが無い / `None` / 空のときだけ**既定へ落とす。回帰は `PartialHttpConfigTest`（200 を実測）。
- **その修正の初版が「明示された不正値」まで既定へ読み替えていた**（退行を自分で入れた例）。
  `_http_port` を `as_int(...)` で丸めていたため、`port="not-a-port"` は既定の 8765 になり、
  `serve_http` が**要求と違うポートで黙って待ち受けた**（クライアントは指定ポートへ繋ぐので気づけない）。
  さらに、`tests/test_audit_v086.py` の検証テスト（`assertRaises((ValueError, TypeError, KeyError))`）は
  もともと `config["host"]` の **KeyError で通っていた**（＝実装の不具合に依存した弱いテスト）ため、
  読み替えを入れた瞬間に 8765 で `serve_forever` に入り、**テストスイートが 51 分ハング**した
  （検知は WMI で `python -m unittest` の CPU 時間を見て、`faulthandler.dump_traceback_later` で
  スタックを取って特定）。→ **「値が無い」と「値が不正」を混ぜない**（不正は `ValueError`）。
  入口（`serve_http`）は `(TypeError, ValueError)` を捕まえて `SystemExit(2)` にする（起動前に止める）。
  回帰は `test_helpers_reject_explicit_bad_values` と、書き直した `ServeHttpTest`
  （**`_http_build_server` を直接見る形**＝`serve_forever` に入らない）。
- **`serve_http` をテストから呼ばない**（規約 65）。`serve_forever` で戻らないので、テストが
  ハングする唯一の入口になる。HTTP の検証は `_http_build_server`（`port: 0` で OS に選ばせて
  `server_address[1]` を読む）と `shutdown()` で行う。
- **plan から達成済みの項目を外すと進捗が減って見える**。`plan_progress` は今の plan の項目だけを
  数える契約なので、`plan=["A","B","C"]`（A 達成）→ `plan=["B","C"]` で **1/3 → 0/2** になる
  （達成の記録は `plan_retired` に残っているのに、見出しの数字からは消える）。→ 台帳に
  `plan_retired_done` を足し、本文を `計画: 0/2 達成（廃止した達成済み 1 件は含みません）` と描く。
  **数え方を変えずに、消えないようにする**側の修正（`plan_progress` の契約は据え置き）。
- **`audit_probes.py` の 2 つの判定が偽陽性**（監査道具側の不具合）。
  (1) 「grounded の根拠 0 件になるソース」は `opts={}`（= `lookup` の経路）で呼んでいたため crossref / hn が
  引っかかるが、**`grounded` が使う `need_evidence=True` では crossref 5/5・hn 5/5（100%）**（実測）。
  (2) 「README のツールスキーマ文字数が HEAD と違う」は `TOOLS` だけを測っていたため 10 文字ずれる。
  README の数字は **`{"tools": TOOLS}` の封筒込み**で、この方法なら**全 7 点が完全一致**する（実測:
  v0.9.5/0.11.0/0.12.0/0.13.0/0.14.0/0.14.1/0.14.2 のいずれも README 値 = 実測 + 10）。
  → 道具を README と同じ式に揃え、README 側にも**計測方法を明記**した（読者が +10 の差で迷わないため）。
- **`ci.yml` のコメントが二重に不正確**だった（「ゲート一覧の検査を**全部** CI でも回す（規約 51）」。
  規約 51 は 429 の再試行の話で番号が誤り、かつ `measure_quality.py` は CI に無い）。→ 例外 2 つ
  （`measure_quality.py` / `FREEAGENT_PROBE_NET=1 smoke_stdio.py`）を名指しし、AGENTS のゲート節にも
  「ゲート一覧＝CI の一覧ではない」と書いた。

**監査で問題が無いことを実測で確かめた軸**（再監査の手間を減らすため残す）: 3 マーカーは 11 ツールで
欠落 0・重複 0／`provider` 説明の列挙 = `PROVIDER_ORDER` 18 社／Origin 悪意 403・Origin null 403・
同一オリジン 200・Host 悪意 403・誤パス 404・トークン無し 401／drip 応答が `KB_TIMEOUT`（20 秒）
ちょうどで切れる（旧版は 98 秒）／plan の追加・同文面再送・置換・縮小・終端で id と `done` が壊れない／
`next_thought_needed=false` で `next_call` が `null`／fanout 20 件で `prompts_dropped=4`＋本文警告、
map 70 件で `items_dropped=6`／`freeagent_models` は `models` と `free_models` を常に両方返す／
README のレート間隔 14 種が実装のリテラルと一致／常駐 HTTP は `serverInfo` と tools JSON の内容が
HEAD と一致／作業ツリーはクリーン・`state_dir()` は `FREEAGENT_STATE_DIR` を尊重（監査で本番ストアを汚さない）。

### 6.21 不都合の監査（2026-10-28・v0.23.1）

既存のゲート（`check_integrity` / `unittest` / `smoke_stdio` / `smoke_http` / `check_offline` /
`doc_drift_check` / `moji_scan`）はすべて緑のまま、**コード精読と実機プローブで 6 件の不都合**が出た。
各項目は `tests/test_audit_v0231.py` で回帰を固定している。

| # | 不都合（実測） | 原因 | 修正 |
|---|---|---|---|
| 1 | `CALL_BUDGET_S=0.1` で `tool_fanout` は 0.11 秒で打ち切るのに **`tool_map` は 0.50 秒完走**した | `tool_map` / `tool_agent` の `run_parallel` に `deadline` を渡していない | `deadline=call_budget()` を渡す（0.11 秒 / 2 体で 0.10 秒に） |
| 2 | `consult(debate_depth="deep")` が **ラウンドごとに満額**を作り、240 秒 × 2 まで走れた | `call_budget()` が呼ばれるたび `Deadline` を新造 | `handle_tool_call` が `budget_scope()` を 1 回張り、`call_budget()` はその残りを共有。`panel` の refine・`map` の reduce は予算切れなら**始めずに理由を返す**（実測: 0.15 秒予算で deep 討論が 0.20 秒・2 ラウンド目は `dropped`） |
| 3 | スコア 0.1・クールダウン中のモデルが、0.9 のモデルより**先に返った**（`freeagent_ask` の既定） | `default_model()` が `free_model_refs()[0]`（カタログ順）をそのまま返していた | `select_models(1)` を通す（品質順・冷却の後回し・認証失敗の除外・`diverse_order`） |
| 4 | フォールバックの並びで、スコア 0.95 の実績モデルが **0.2 の未検証モデルの後ろ**に並んだ | `_candidates()` がカタログ順 | `diverse_order(_order_for_selection(...))` を通す |
| 5 | 毎回 5xx で落ちるモデルが **`unobserved` のまま第 1 候補に居座り**、毎回 1 回ぶんの失敗待ちを払った（実測: `nous/meituan/longcat-2.0:free` → `laguna-s-2.1` へのフォールバックが繰り返し起きた） | 成功した候補だけ `observe_call` していた（失敗した候補は統計に入らない＝探索ボーナス最大のまま） | 落ちた候補も記録（`_MODEL_FAULT_STATUS` の 4xx/5xx と環境障害でない例外のみ。**429・枠待ち・クォータは記録しない**＝提供元の都合）。返り値は `ref`＝要求モデル・`served_by`＝答えたモデルに分離（以前は `ref` まで上書きされ、`ask` の「要求 → 代替」表示が消えた） |
| 6 | 検証者（`think(verify=true)`）が A→B へフォールバックした直後、**代替案の提案者も B** になった（規約 26 違反） | `used` に要求モデル名しか入れていなかった | `used` に `served_by` も入れる |

**修正の途中で見つかった副次の不都合**（#1 の修正で初めて到達した経路）: `tool_agent` が予算で
打ち切ると `run_parallel` は `{error, dropped}`（`model` キー無し）を返すが、`_render_agent` が
`row["model"]` を直引きしていたため **KeyError → 表示だけが壊れ、取れていた `agents` まで
`{error}` に潰れた**。→ 描画を行の欠けに耐えるようにし、さらに `handle_tool_call` は
**描画が失敗しても `structuredContent` を捨てない**ようにした（本文だけ差し替え、`render_error` を足し、
`isError` は立てたまま。`error` が無いので「error を確認してください」の前置きは付けない）。

**この修正で意図的に変わる挙動**: `freeagent_ask` も選抜を通るため、`FREEAGENT_ROUTING=auto` のときは
層（`long` など）が `ask` にも効く（既定 off なので並びは従来どおり）。§4.3.2 に追記した。

### 6.22 高速化とプロトコル追従（2026-10-28・v0.24.0）

v0.23.1 の不都合修正のあと、**実測したボトルネックだけ**に手を入れた。既定の選抜順・出力の形は
変えない（変えたのは「同点の内側」だけ）。

| 変更 | 実測 | 備考 |
|---|---|---|
| 持続接続の対象を 5 ホストへ拡大（§6.1.1） | `knowledge_lookup`（既定 6 ソース）の中央値 **2,908ms → 1,979ms（−32%）**（n=6 each・ABBA 交互）／crossref 単体 2 連続 722 → 244ms | 上流の分散が大きい（1.9〜4.2 秒）。方向づけとして扱う |
| Wikidata のラベルキャッシュ | 同じ問いの繰り返し **1,663ms → 1,300ms（−363ms）**／キャッシュ全ヒット時は 351ms | 別の問いが続くと QID が変わるので中央値の改善は小さい（n=4 で +12ms）。**同じ QID の再登場**（`P31`/`P17`）に効く |
| 同点タイブレークに平均所要 | 品質スコアが一致するときだけ速い方が先（スコアが違えば順位不変） | `test_perf_v0240.py` が「品質差は動かない」ことを固定 |
| arXiv の CJK 早期拒否 | 日本語クエリ **0.1ms**（従来は 3 秒の直列枠 + 0 件） | 「該当なし」ではなく理由を返す（英語の語が要る旨） |
| `_sweep_stale_tmp` の間引き | 1 回 0.31ms → **0.002ms**（同じディレクトリは 60 秒に 1 回だけ走査） | 200 ファイルのディレクトリで実測 |
| `notifications/cancelled`（§4.0） | 予算を過去にして未開始ジョブを投入させない（`run_parallel` は `dropped` で埋める） | キャンセルは通知なので応答しない |
| SSE の `X-Accel-Buffering: no` | ヘッダ 1 行 | MCP Streamable HTTP の SHOULD（プロキシのバッファで進捗が遅れる） |

**採らなかった案**: (a) `panel(refine)` / `map(reduce)` の**同時実行**（後段は前段の出力に依存する）、
(b) Wikidata の claims と labels を 1 リクエストに統合（`wbgetentities` の `labels` は**検索した項目
自身**のラベルで、参照先 QID のラベルは返らない）、(c) 選抜の既定にレイテンシ項を入れる
（品質 A/B の前提が変わる。同点タイブレークに留めた）、(d) `grounded` への英語検索語引数の追加
（`tools/list` の schema が変わり、README/SPEC の文字数と probe の期待値を同時に動かす必要がある。
arXiv 側の早期拒否で「無駄な往復」は消えるため、v0.24.0 では見送り）。

### 6.23 状態ファイルのプロセス間整合（2026-10-28・v0.25.0）

`_MODELS_LOCK` / `_COOLDOWN_LOCK` / `_QUOTA_LOCK` は `threading.Lock`（プロセス内だけ）だった。
1 プロセスなら正しいが、**同じ `FREEAGENT_STATE_DIR` を 2 プロセスが共有する**構成（stdio と
常駐 HTTP、KANBAN ワーカー群）では read-modify-write が後勝ちになり、片方の学習が消える。
台帳（`thoughts.json`）と `model_catalog.json` は先に `_file_lock` + mtime を入れてあったので、
残り 3 つを同じ型に揃えた。

| ファイル | 変更 | 実測（旧 → 新） |
|---|---|---|
| `model_stats.json` | ロックの内側でディスクの最新を読み、**1 件の差分を足して**書く（メモリの写しを丸ごと上書きしない） | 2 プロセス × 50 件で **50 → 100 件** |
| `cooldowns.json` | 保存時にディスクと**併合**（`until` が新しい方を採る） | 同時 4 プロセスの期限が消えない（旧は読込と書込の隙間で後勝ち） |
| `quota.json` | 判定と加算を `_file_lock` の内側で、**ロック内で読み直した写し**に対して行う | 上限 `rpd=10`・4 プロセス × 3 要求で **4 件しか数えない（上限が効かない）→ 10 で停止** |
| 読み側（3 つとも） | `_STATS_MTIME` / `_COOLDOWN_MTIME` / `_QUOTA_MTIME` を覚え、**ファイルが変わったら読み直す** | 再起動なしで他プロセスの学習が見える（`model_mean_latency` が `None` → 1234.0） |

**読み直しは併合**（v0.27.0 で確定）。`model_stats.json` を丸ごと置き換えると、テストが
`_STATS["models"]` に直接入れた行や、このプロセスが観測したばかりの行が消える（実測: フルスイートで
だけ `test_no_output.TestRanking` が落ちた＝モジュール間で状態ディレクトリを共有しているため）。
ディスクを土台にし、メモリ側の行は `updated_at` が新しいときだけ採用する。**状態を書くテストは
状態ディレクトリをテストごとに分ける**のが本筋（`tests/test_no_output.py` はその形にした）。

**コスト**（本機・200 回の中央値ではなく平均）: `note_observation` **2.26 → 8.89 ms/回**
（ロックの取得＋読み直し＋fsync が乗る。推論 1 回は秒単位なので相対では 0.1% 未満）、
`model_quality`（読むだけ）**0.006 → 0.061 ms/回**（`os.path.getmtime` が 1 回増える）。

**採らなかった案**: 統計の書き込みを debounce（例: 250ms に 1 回）してコストを下げる案。クラッシュで
直近の観測が消えるうえ、「いつ書かれるか」にテストの検証点が依存する（`note_observation` の直後に
ディスクを読む現在の契約を保てない）。**合算の正しさを優先**した。

**残る制約**: ロックは「同じディレクトリ」の中だけ。`FREEAGENT_STATE_DIR` を分けたプロセスどうしは
合算されない（`FREEAGENT_STATS_PATH` などの上書きも同様）。`_file_lock` は取れなくても止めない
（best-effort・timeout 10 秒）ので、ロックが取れない異常時は従来どおり後勝ちになり得る。

### 6.24 `grounded` の検索語分離（`search_query`・v0.26.0）

`freeagent_grounded` は `question` が**検索語とモデルへのプロンプトを兼ねていた**。arXiv は CJK を
早期拒否し（§6.22）、Crossref は日本語の語を部分一致で拾って**無関係な中国語論文**を返すため、
日本語で質問すると根拠が薄いまま回答させていた。

- 引数 `search_query`（任意）を追加。**省略時は従来どおり `question` を検索語にする**（後方互換）。
- **質問文はモデルへそのまま**渡す（検索語に置き換えない）。根拠ブロックだけが検索語で引かれる。
- 返り値に `search_query`（実際に使った語）を**常に**含める（規約 48: モードでキーを変えない）。
  本文（`content`）には**質問文と違うときだけ**「検索語: …」を 1 行出す（0 件の切り分け用）。
- **`freeagent_lookup` には足さない**。lookup の `query` は検索語そのもので、モデルへ渡す文が無い
  （日本語で引きたいなら英語の語を `query` に入れればよい）。schema を太らせない判断。
- 実測（本機・`sources=[arxiv, crossref, openalex]`・`limit=3`・`need_evidence=True`）:
  質問文のまま＝**arxiv 0 件（CJK 拒否）＋ crossref 6 件（中国語の LLM 論文）**、
  `search_query="large language model scaling laws"`＝**7 件**（先頭は
  "Scaling Laws for Downstream Task Performance of Large Language Models"）。
- `tools/list` の JSON は 17,771 → **17,986 文字（+215）**（計測方法は README の式と同じ）。
- 回帰: `tests/test_grounded_search_v0260.py`（9 件。検索語の置換・質問文の保持・
  空白時のフォールバック・`need_evidence` の維持・schema・描画）。

### 6.25 選抜の遅延項（既定 off・v0.27.0）

品質統計（§2.2）は「正しく答えたか」しか見ないため、**同じ正答率なら速い方**を選びたい場面
（`map` のように件数が多く、壁時計が件数×所要で決まる呼び出し）でも順位が遅いモデルに固定され得る。
`FREEAGENT_RANK_LATENCY`（0〜1・既定 **0**）に重みを入れたときだけ、品質点から次を引く:

```
penalty = W × min(1, 平均所要秒 / FREEAGENT_RANK_LATENCY_FULL_S)      # 既定 FULL_S = 20 秒
key     = (-(品質点 - penalty), 平均所要ms（観測なしは inf）, ref)
```

- **既定 off は厳密に同一**（`W = 0` で `penalty` が `0.0`）。`_rank_score` 自体は触らないので、
  他の読み手（`models` の表示など）の値も変わらない。同点タイブレーク（§6.22）は残す。
- 頭打ち（`min(1, …)`）にするのは、**極端に遅い 1 体が順位を総取りしない**ため。観測の無い
  モデルは 0（探索を妨げない）。
- 効果の測定は `scripts/measure_quality.py --cases gen --repeat 2 --strategies single
  --select-strategy quality` を、隔離した 2 つの `FREEAGENT_STATE_DIR` で回して比べる
  （腕ごとに**同じ暖機状態を複製**し、`FREEAGENT_RANK_LATENCY=0` / `0.15`）。
- **実測（2026-10-28・本機・11 問 × repeat 2 = 24 測定）**: off = **24/24 正答・1 ケース 5.38 秒**、
  on（W=0.15）= **22/24・6.75 秒**。**改善は見られず、むしろ遅く・2 件誤答**（帯 2 で 6/8）。
  off が天井（100%）なので精度では改善を観測できないが、**壁時計は悪化**している。
  推定が薄いことが原因の候補: 暖機で平均所要を持っていたのは 2 体だけで、しかも平均は
  **出力長の違う呼び出しを混ぜた累積平均**なので、1 回の外れ値で順位が動く。
  → **既定 off のまま。有効化は勧めない**（天井を避けた難問セットと、腕ごとの十分な暖機
  （プール各 2〜3 回）で測り直すまで、効果の主張はしない）。
- 回帰: `tests/test_rank_latency_v0270.py`（8 件。off が厳密 0・頭打ち・未観測 0・
  品質差を遅延でひっくり返さない・`_rank_score` の不変）。

### 6.26 統合役（refine）の選抜に「品質の帯＋速さ」を使う（v0.28.0）

`freeagent_panel(refine: true)` の**後段（統合）は前段の出力に依存するので並列化できない**。
実測（3 体・本機）: 壁 11.9 秒 / 8.1 秒のうち **refine 段が 4.4〜5.1 秒（35〜63%）**、
選抜・一覧の準備は 0.68 秒（冷）／0.01 秒（温）＝**並列化して縮むのは全体の 0.1〜6% だけ**だった。
そこで並列化ではなく**誰に統合させるか**を変える。

- `_pick_refiner(pool)` は `rank_models` の先頭を採るのではなく、**品質点が先頭から `REFINE_BAND`
  （既定 0.05）以内の帯**に限って、平均所要が最短のモデルを選ぶ。帯の外は決して選ばない。
- 観測が無いモデルは `_rank_latency_key` が inf なので、**学習前は従来と同一**（品質順の先頭）。
  完全同点なら v0.24.0 の同点タイブレーク（速い順）で既に速い方が先頭になる。
- **機構の実測**（同一プロンプト・`max_tokens=300`・各 2 回・本機）: `ornith-1.5-122b` **3.10 秒** /
  `laguna-s-2.1` 8.29 秒 / `longcat-2.0` **12.29 秒**。品質順の先頭は longcat なので、従来は
  **最も遅い統合役**を選んでいた。帯内最速を選ぶと refine 段は **−9 秒前後**。
- **end-to-end の A/B は n=3 では判定できなかった**（panel の壁が 6.3〜31 秒に散り、上流の分散が
  効果を覆い隠す）。したがって「panel が速くなった」とは書かない。**機構（refine 段のモデル別所要）と
  「帯の外は選ばない」ことを根拠**に、帯 0.05 を既定にした。
- 無効化は `FREEAGENT_REFINE_BAND=0`（品質順の先頭に戻る）。`refined.reason` に選んだ理由が出る
  （「品質の帯（差 0.05 以内）で最も速い（3003ms）」など）。
- 回帰: `tests/test_refine_pick_v0280.py`（8 件。帯 0・帯内最速・帯外は選ばない・未観測は従来同一・
  空の候補・`_refine_answers` がこの選抜を通ること）。

### 6.27 第10段階 OpenReview（§5.23・明示指定のみ・v0.29.0）

**会議論文の「採択・撤回」まで取れる唯一のソース**として足した。arXiv（プレプリント）・OpenAlex・
Crossref（DOI）は、ICLR / NeurIPS などの会議論文に DOI が無いことが多く、**撤回・Desk Reject の情報も
持たない**。実測（2026-10-28・本機）:

- `https://api2.openreview.net/notes/search?term=…&limit=…&source=forum` は **5/5 が 200**、
  0.21〜1.78 秒（暖機後 0.21 秒）。**`KB_DEADLINE` 8 秒に対して余裕がある**。
- 引用に要る項目の**充填率 10/10**（title / authors / venue / forum / pdate、abstract 200 字超 10/10、
  pdf 9/10）。v2 の `content` は `{value: …}` で包まれる（v1 の素の値も受ける）。
- **一覧経路 `/notes?content.venueid=…` は 403 `ChallengeRequiredError`**（自動アクセスのチャレンジ）。
  `/notes/search` は影響を受けない（第三者も同じ報告）が、将来同じ扱いになる可能性があるので
  403 は「チャレンジ」として明示エラーにする（503 のリトライには載せない）。
- 空 `term` は 400 `ValidationError`、未知語・記号のみ・**日本語は 0 件**（索引は英語）。
  日本語（CJK だけ）の問いは **HTTP を出さずに理由を返す**（arXiv と同じ型。1 req/s の枠を空振りで食わない）。
- **レート制限の公表値が無い**（openreview/openreview#459 が未解決）。npm と同じく**公表が無いので自制**し、
  既定 1 req/s（`FREEAGENT_OPENREVIEW_INTERVAL`）。予算キーはエンドポイント単位
  （`api2.openreview.net/notes-search`）。
- robots.txt は `Disallow: /*?*email=` のみ（検索は許可）。ToS は API を
  「data upload, search, and download のプログラム的インターフェース」と定義し、Works の権利は著者に残る。
  引用は**タイトル・抄録・forum URL・著者・会議名**までで、PDF は取得しない。
- **重複**: `diffusion model` の上位 20 件を Crossref 上位 100 件と照合して**重複 0/20**
  （会議論文は DOI を持たず Crossref に載らない）。arXiv との重複率は**未測定**（arXiv API が 429）。
- `kind`（`published` / `withdrawn` / `desk_rejected` / `rejected` / `under_review` / `unknown`）は
  `venueid` の末尾から決め、venue の文字列（"… Withdrawn Submission" 等）でも補う。
  **撤回論文を「査読を通った根拠」と誤読させない**ための情報なので、引用に残す。

**同じ回で実測して落とした候補**（再確認なしに登録しない）:

| 候補 | 実測 | 判定 |
|---|---|---|
| Stack Exchange 2.3 | 200 / 0.58 秒 / 本文あり | 保留（AUP が生成 AI 用途の自動取得に**事前の書面許諾**を要求。技術的障壁は無い） |
| Semantic Scholar | **429**（再現） | 保留（キー運用のみ。利用条件の文書が無い） |
| DBLP | **202** / Anubis のボット判定 HTML / robots `Disallow: /search` | 却下 |
| Lobsters | robots が `User-agent: *` → **`Disallow: /`** | 却下（規約 29） |
| Papers with Code | 200 だが **HTML**（API 終了） | 却下 |
| dev.to | 200 / 0.87 秒 / 本文ありだが `tag=` 絞り込みのみ | 却下（キーワード検索でない・Qiita と重複） |
| Artifact Hub / RubyGems / Packagist / NuGet | 200 / 0.37・0.39・0.41・0.98 秒 | 却下（librariesio と重複・schema コスト） |
| MetaCPAN | 200 / 0.40 秒 / 0 件（Elasticsearch DSL 前提） | 却下 |
| figshare / OSF Preprints | 200 / 1.07・1.65 秒 | 却下（Zenodo・OpenAlex と重複、領域混在） |
| Codeberg | 200 / **5.22 秒** | 却下（GitHub と重複・遅い） |
| endoflife.date | 200 / 0.40 秒 / 486 件だが ID 一覧 | 却下（キーワード検索 API 無し） |

回帰: `tests/test_knowledge_stage10.py`（18 件。`{value: …}` の剥がし・forum URL・`kind` の判定・
CJK は HTTP を出さない・403/400/配列でない応答の文言・`limit` のクランプ）。

### 6.28 作業規律の注入（外の OSS の写し・v0.31.0）

`obra/superpowers`（MIT）の中核手順（計画の粒度 → 1 項目ごとの検証 → 完了前の実行証明）を、
**ツールを増やさずに**既存の文面へ写した。写す先は 3 つで、いずれも「モデルが毎ターン読む場所」に置く
（規約 23。`description` だけでは自発率が 1/2 で頭打ちという実測がある）。

1. `scripts/apply_proactive.py` の `SNIPPET`（SOUL.md へ差し込む判断規則）に 2 文。大きめの作業は
   plan を「2〜5 分・対象・検証方法」まで書いてから着手し、1 項目ごとに検証を通す／完了を宣言する前に
   実行したコマンドとその出力で確かめる（確かめていない項目は未検証と明記する）。
   併せて、出典が要る場面で `web_search` を単独で使わず `freeagent_lookup` / `freeagent_grounded` を
   先に試す（実測 2026-11-01: 出典が要る 6 セッションで使用 **0 件**）。
2. `freeagent_think` の `plan` の `description` に「2〜5 分・対象・検証方法まで。検証できない項目は
   項目として数えない」を追記（計画の粒度を説明で規定する）。
3. `freeagent_delegate` の `description` に「`task` に最終報告の検証条件を入れる」を追記（委譲は
   完了の証拠を返さないと使い物にならない）。

**ツール数は 11 のまま**、既定動作は不変。`freeagent_agent` の `AGENT_SYSTEM` は触らない
（あちらは JSON を返す調査ループで、完了報告の型を持たない）。受付の認可層（決定論ゲート＋
ポリシー版つきの認可）は別の段階で、この変更には含まれない。

実測: `tools/list` は 18,199 → **18,349 文字（+150）**（式は README と同じ封筒込み）。
885 テスト・`smoke_stdio` / `smoke_http`・`check_offline`・`check_integrity`・
`apply_proactive --check` は緑。効果は `measure_adoption.py` を 2 標本で再測して比べる
（基準値 2026-11-01: 20 セッションで採用率 10%・必要場面 33%、50 セッションで必要場面 24%）。
**この変更単体では効果を主張しない**（文面の変更は標本 1 つでは判定できない）。

### 6.29 査読の型と質問の予算（v0.31.1）

外部の OSS（`addyosmani/agent-skills` の 5 軸レビュー、`github/spec-kit` の clarify と質問上限）から
**型だけ**を写した。ツールは増やさず、`freeagent_consult` の中だけを変える。

- **`mode="review"` + `draft` は査読モード**。専用の `REVIEW_SYSTEM` で 4 行（結論 / 重要度 / 指摘 /
  確認したい点）を要求し、5 軸（correctness / readability / architecture / security / performance）を
  一通り見させる。`draft` が無いときは従来の discuss に落ちる（モード名だけで挙動を変えない）。
- **重要度は固定語彙**（critical / required / optional / nit）。和英の別名は寄せる（重大→critical、
  軽微→nit、必須→required）。**寄らない綴りは `unknown` として残し、`blocking` に数える**。
  試作で「語彙外は素通り（blocking=False）」という穴が出たため、保守側に倒す仕様にした。
  `findings_summary` は参加者ごとの集計で、`reviewed` / `unreviewed`（失敗した参加者）を併記する。
- **質問は最大 5 件（`QUESTION_CAP`）**。超えた分は捨てずに `deferred_questions` へ移す（規約 8）。
  質問文の「既定: …」は `open_questions[].default` として分離する（本文は変えない）。
- **カバレッジ**は直前ラウンドとの差分で決める（`_previous_questions`）。前のラウンドで出て今回出なかった
  質問を `resolved`、今回出たものを `outstanding`、上限超えを `deferred`。すべて解消すると
  `status="clear"`。spec-kit の Coverage 表の写しだが、**仕様書ではなく会話の状態**で数える。

実測: `tools/list` は 18,349 → **18,646 文字（+297）**。897 テスト（新規 12 件）・smoke 2 種・
`check_offline`・`check_integrity`・`apply_proactive --check`・`moji_scan` は緑。
回帰は `tests/test_consult_review_v0311.py`（12 件。語彙の正規化・語彙外の blocking・失敗行の除外・
review と discuss の system 切替・draft 無しの退避・上限と deferred・既定値の分離・再開時の解消・本文表示）。

### 6.30 査読の穴を塞ぐ（v0.31.2）

v0.31.1 の査読を実モデルで通して見つかった 3 点を直した。**ツール定義に触れていない**ため
`tools/list` は 18,646 文字のまま（実測）。

- **重要度を名乗らない回答も `unknown`**（＝blocking）。v0.31.1 は空をどのカウントにも入れていなかったので、
  「名乗らない方が罰せられない」状態だった（`REVIEW_SYSTEM` は表明を要求しているのに矛盾）。
  回帰テストは期待値ごと逆に差し替えた。
- **切り詰めを見せる**。`call_model` の `truncated`（`finish == "length"`）を consult の行と
  `findings_summary.truncated` に載せ、本文に 1 行警告を出す。査読の既定 `max_tokens` は 600 → **800**
  （実測: 500 では指摘行が切れて findings 0 件になった）。
- **`coverage.note`** に「resolved は質問文の表層一致。言い換えは解消と誤判定しうる」を明記（実装は変えない）。

実測: 898 テスト・smoke 2 種・`check_offline`・`moji_scan` は緑。
この 3 点は「査読が通ったつもりで通る」型なので、**数える側（blocking・truncated）を先に固める**。

### 6.31 自発率の推移を残す（`scripts/adoption_trend.py`・v0.31.2）

v0.31.0 の文面の効果は 2 標本そろわないと判定できないので、測定を**自動で回して履歴に積む**。
`measure_adoption.py --json` を呼び、`<state>/adoption.jsonl` に 1 サンプル追記する。**前回と
同じ率なら何も出力しない**（定期実行は stdout をそのまま配るので、変化が無いときに黙るのが注意予算に合う）。

実測（初回・2026-11-01・30 セッション窓）: 採用率 **10.0%** / 必要場面 **42.9%** / 出典の見逃し 6 件。
参考（同日・別窓）: 20 セッションで採用率 10%・必要場面 33%、50 セッションで必要場面 24%。
**窓が違う数字を推移として比較しない**（同じ窓の連続サンプルだけで比べる）。

cron 側は `no_agent=true` でこのスクリプトを日次実行する（変化が無ければ何も配られない）。
`--sessions` で窓を変えられる。

### 6.32 受付と報告（`freeagent_admit`・12 本目・v0.32.0）

dsh-superagent の **Eval（決定論ゲート）と Mandate（認可）**、**Report（実行役の報告）**だけを写した。
**作業の状態機械は持たない**（Ticket は KANBAN が持ち主）＝ 二重の真実を作らないための線引き。

- **ゲート**（`_admit_gate`）: bot は推測候補まで（未知の bot は不受理）／許可者の名指しは explicit／
  チケットのあるスレッドへの追記は explicit／それ以外は scope ごとの受付表のセル。**モデルは呼ばない**。
- **accept_mode** は `off` / `observe`（既定）/ `auto`。`observe` は「受け入れるはずだった」を
  `would_accept` として記録だけする（最初から自動で受け入れない）。
- **Mandate** は不変。`policy_version`（ポリシー内容の sha1 先頭 8 桁）・強度・一致したルール・
  `card`・`assumptions`（既定値で答えた質問）を持つ。**版を内容から決める**ので上げ忘れが起きない。
- **冪等フェンス**: 同じ `(source, thread, trigger_id)` の再実行は裁定を replay し、ログを増やさない
  （dsh の「同じ Trigger を 2 回受けても Ticket は 1 つ」）。
- **報告の検査**（`action=report`）: `ready` は `evidence.commands`（cmd / result）が必須で全件 pass、
  `blocked` / `failed` / `dropped` は `reason` が必須。足りなければ `next_action` 付きで差し戻す。
  **報告は状態を書かない**（検査だけ）。
- ポリシーは `<state>/admit_policy.json`（無ければ既定＝許可リスト空・observe）、ログは
  `<state>/admission.jsonl`（追記専用・`_file_lock` でプロセス間直列化）。

実測: `tools/list` は 18,646 → **20,350 文字（+1,704）**、ツール **12 本**。新規テスト 26 件。
実装中に**テストが実バグを 1 つ捕まえた**（`_admit_key` が入力の `trigger_id` と記録の `trigger` を
取り違え、replay が効かず二重記録になりかけた）。

### 6.33 査読の 2 段（仕様適合 → 品質・v0.33.0）

superpowers の `subagent-driven-development` は「仕様適合 → 品質」の順にレビューする。v0.31.1 の査読は
品質（5 軸）だけで、**計画どおりか**を見る段が無かった。そこで `basis` を足した。

- `freeagent_consult(mode="review", draft=…, basis=…)` は **2 段**: 1 段目が `COMPLIANCE_SYSTEM`
  （compliant / partial / noncompliant。**品質は書かせない**）、2 段目が従来の 5 軸＋重要度。
- `basis` が無ければ従来どおり 1 段（既定の挙動は変えない）。
- `compliance_summary`（compliant / partial / noncompliant / unknown / blocking）を返し、
  `findings_summary.blocking` は**どちらかの blocking** を取る。noncompliant と判定なし（unknown）は blocking。
- 再開時は問い・下書き・仕様・`main_reply` の指紋が一致する適合結果だけを使い回す。前提変更時は再査読し、
  指紋のない旧結果や旧形式の指紋も安全側で再査読する。失敗した枠を再試行するときは、成功済みの要求モデルと
  実際の回答モデルをフォールバックから除外する。未査読のクールダウン中モデルは未査読・blocking として残す。
  **mode / draft / basis はセッションから復元**する。
- 品質ラウンドの `kind` は「既に品質ラウンドがあるか」で決める（`round_no == 1` だと 2 段のとき
  最初の品質が reconsider と誤記された）。

実測: `tools/list` 20,350 → **20,520 文字（+170）**。931 テスト（新規 7 件）。

### 6.34 委譲の完了報告を強制する（v0.34.0）

v0.31.0 では `delegate` の description に「task に検証条件を入れる」と書いたが、**サブプロセスは
description を読まない**ので強制力が無かった（文面だけの規律の限界）。

- `verify_required`（既定 **true**）で、依頼文の先頭に完了報告の条件（検証コマンドと出力の明記・
  未検証の明記・失敗を完了と書かない）を**前置きしてから** `hermes chat -q` に渡す。
- 実際に渡した文は `task_effective` で返す（黙って書き換えない。規約 8）。
- `next_step` で「返ってきた証拠を `freeagent_admit(action="report")` に渡す」まで繋ぐ
  （P2 の決定論の検査と C2 の強制が 1 本の線になる）。
- 既定の真偽は `args.get(k) is None` で分岐（規約 D。`as_flag(args.get(k, True))` は明示 None で壊れる）。

実測: `tools/list` 20,520 → **20,700 文字（+180）**。938 テスト（新規 7 件）。

### 6.35 上流へ送る前の秘密の伏せ字（v0.35.0）

査読は draft（コード）を**外部の無料モデルへ**送るので、鍵が混ざると取り消しが効かない。
送信の唯一の関門 `_call_once` で伏せる（全ツールがここを通る＝1 箇所で漏れなく効く）。

- 対象は**形がはっきりしたものだけ**: `sk-` / `ghp_` / `github_pat_` / `AKIA` / `xox?-` / `AIza` /
  `Bearer <token>` / JWT / 秘密鍵ブロック。**誤爆より見逃しの方が高くつく**ので、曖昧な
  高エントロピー文字列は対象にしない（実測: コミット SHA とモデル ID は素通り）。
- 伏せた件数は `_call_once` → `call_model` → 各ツールの `redactions` に載り、consult は本文に
  1 行出す（規約 8: 黙って書き換えない）。
- `FREEAGENT_REDACT_SECRETS=0` で無効化（既定は有効）。

実測: `tools/list` 20,700 → **20,785 文字（+85）**。946 テスト（新規 8 件。**誤爆しないことの
回帰**を含む）。

### 6.36 `list_recent` の本文と文書の追補（v0.36.0）

- `freeagent_admit(action="list_recent")` の本文を専用にした（以前は evaluate と同じ見出しで
  `counts` が空のまま出ていた）。**日時・source・裁定・強度・`card`** を 1 行ずつ出す。
- README に「2 段査読」と「受付と報告」の使い方（例つき）を足し、AGENTS に規約 87〜89
  （受付はモデルに聞かない／査読は適合→品質／上流へ送る前に伏せる）を追加した。

実測: `tools/list` は **20,785 文字のまま**（ツール定義に触れていない）。947 テスト。

### 6.37 説明文の列挙の追従と一時ディレクトリの後始末（v0.36.1）

監査（`audit_probes` / `doc_drift_check` / 実測）で見つかった 3 件を直した。**いずれも
「実装は正しいが、モデルに見える窓口と後片付けが古い」型**で、機能の退行ではない。

- **`sources` の説明が `KB_BACKENDS` の全部を名指ししていなかった**（`mdn` / `devdocs` が v0.30.0 の
  追加から 4 版ぶん抜けていた）。説明はモデルの唯一の窓口（規約 5）なので、README に書いてあっても
  ツールからは発見できない。**列挙の回帰を追加**（両ツールの `sources` 説明に全バックエンドが出ること・
  devdocs の「本文が無い」制約が書かれていること）。
- **README のツール数が 11 のまま**（実装は `freeagent_admit` を含む 12）。冒頭の要約と
  `hermes mcp test` の出力例の 2 箇所を修正し、**どちらも `len(S.TOOLS)` と機械照合**する。
- **テストが import 時に作る状態ディレクトリが残っていた**。`os.environ.setdefault(..., tempfile.mkdtemp(...))`
  は `setdefault` の既定値を**必ず評価する**ので、2 本目以降のモジュールも空ディレクトリを作って捨てていた
  （実測: 全実行 1 回で 7 個・累積 537 個 / 22.4MB）。`tests/_tmpstate.py` の `isolated_state()` に寄せ、
  **既に設定済みなら作らない**＋`atexit` で消す。回帰は「子プロセスで 7 モジュールを import しても
  `%TEMP%` の `fa-*` が増えず、使ったディレクトリが終了後に存在しない」で固定する。
- **後片付けの後に遅れて走る書き手**が、消したディレクトリを作り直す場合がある（実測:
  `test_audit_v0231` が 13 テストで 1 個。`remove_tree` は成功しているのに残るので、原因は
  「消せなかった」ではなく「作り直された」）。作ったディレクトリを登録し、**プロセス終了時にもう一度**
  消す（`register_state_dir` + `atexit`）。修正後の実測は両方とも**増加 0**。
- `tests/test_admit_v0320.py` だけ `sys.path` の自前追加が無く、editable install の無い環境で
  `ModuleNotFoundError` になっていた（CI は `pip install -e .` なので緑のまま）。他と揃えた。

実測: `tools/list` 20,785 → **21,211 文字（+426）**。954 テスト。

### 6.38 記録からの診断とスキルの段階開示（v0.37.0）

GitHub の harness / skills 系（`obra/superpowers` / `anthropics/skills` / `affaan-m/ECC` /
`langchain-ai/deepagents`）を実際に読み、**手順だけ**を写した（実装は持ち込まない。依存は増やさない）。

- **`freeagent_diagnose`（13 本目・モデル呼び出し 0 回・ネットワーク 0 回）**。traces は 1 行 1 呼び出しで
  既に残っていたが、集計する手段が無く、失敗の切り分けを毎回手で開いていた（実測 2026-11-02:
  直近 3 日 44 件中 16 件が失敗・**全部 `rate_limited`** だが、その事実は traces を開かないと分からない）。
  返すのは `totals` / `by_error_class` / `by_kind` / `top_errors`（ID・数値を伏せた正規化つき上位）/
  `latency`（p50・p90・p95・p99・max）/ `slowest_models`（3 回以上のモデルだけ）/ `recent_failures` /
  `advice`（`kind` と `check` に環境変数名）。**`advice` は決定論**（失敗の 40% 以上が枠 →
  `FREEAGENT_QUOTA_LIMITS`、30% 以上が空応答 → `max_tokens` と `FREEAGENT_MODEL_EXCLUDE`、20% 以上が
  時間切れ → `size` と `FREEAGENT_CALL_BUDGET`、1 体に 60% 集中 → その 1 体だけ外す）。
  **記録に無いことは「無い」と返す**（traces が無ければ `advice.kind="no_data"`）。
- **壊れた行・知らない `error_class` を落とさない**。`trace.unreadable` に件数を出し、語彙外は `unknown`
  として残す。行数は `FREEAGENT_DIAG_MAX_LINES`（既定 20,000）で末尾に絞り、絞った件数を `notes` に出す。
- **スキルは Resource に置く**（`resource://freeagent/skills` が目録、`skills/plan` / `skills/review` /
  `skills/debug` / `skills/grounded` が本文）。`anthropics/skills` の段階開示を、既存の MCP Resources
  （§8.5）へ写した形で、**ツールを 1 本も増やさない**。本文は `CALL_BUDGET_S` / `KB_DEADLINE` /
  `QUESTION_CAP` / `REVIEW_AXES` / `DEFAULT_SOURCES` から生成し、数字や語彙を文章に書き写さない。
- **却下**: artifact のディスク退避（クライアントが読めない → 読む用のツールが要る）、instincts の自動学習
  （効果が短期に測れず「規約は人間が決める」と衝突）、token 圧縮プロキシ（品質低下の測定が先）、
  sandbox 実行（`dependencies = []` と衝突）、worktree 並列（状態機械は KANBAN が持ち主・§6.32）。

実測: `tools/list` 21,211 → **22,317 文字（+1,106）**。974 テスト（新規 20 件）。Resource は 4 → 9 本
（合計 6,984 文字。**読まない限りモデルの入力には乗らない**）。

### 6.39 呼び出し単位の ID と引数補完（v0.38.0）

外部の観測基盤（Langfuse / openlit の span、親子を持つ）と MCP の `completion/complete` を、
**依存を増やさず**に写した。

- **traces に `run` / `tool` を足した**。traces は 1 行 1 モデル呼び出しなので、これまで
  「1 回の panel の内訳」が復元できなかった（実測 2026-11-02: 1,812 行で run/parent を持つ行 **0**、
  複数モデル系 497 行、うち 58 行は「同じ呼び出しの他の枠が使用中」という**呼び出し文脈でしか
  説明できない失敗**）。`handle_tool_call` が `run_scope(new_run_id(), tool)` を張り、
  **並列ワーカーへは `_run_worker` で明示的に引き継ぐ**（スレッドローカルは別スレッドに伝播しない。
  合流器・進捗と同じ非対称）。
- `freeagent_diagnose` に `runs` / `runs_total` / `unattributed_calls` を足し、`run` で絞れるようにした。
  **run を持たない旧行は `unattributed_calls` に数える**（黙って捨てない）。**返り値のキーはモードで
  変えない**（規約 48）。
- **`completions` capability を宣言し、`completion/complete` を実装**。仕様（2025-06-18 §Completion）で
  補完の対象は **`ref/prompt` と `ref/resource` だけ**で、**ツール引数の補完は規格に無い**
  （当初の想定は誤りで、仕様を読んで修正した）。プロンプトは公開していないので `ref/prompt` は空を返し、
  `ref/resource` はリソース URI（9 本）を前方一致・テンプレート（`resource://freeagent/{name}`）対応で返す。
  上限は 100 件（仕様の上限）。

実測: `tools/list` 22,317 → **22,463 文字（+146）**。991 テスト（新規 17 件）。

### 6.40 国立国会図書館デジタルコレクションの API 調査（2026-11-02・保留。実装なし）

「デジタルコレクションに API はあるか」を一次情報と実測で確かめた。**専用の検索 API は無く**、
メタデータは **NDLサーチ API** 経由で提供される。**登録はしない（保留）**。

| 経路 | 実測（2026-11-02・この環境） |
|---|---|
| OpenSearch `…/api/opensearch?any=…&cnt=5&dpid=ndl-dl` | 200 / XML(RSS)。コールド **7.50 秒**・ウォーム **0.05〜0.08 秒** |
| SRU `…/api/sru?operation=searchRetrieve&query=title%3d%22源氏物語%22` | 200 / XML・**4.83〜10.41 秒**・`numberOfRecords` **34,712** |
| OAI-PMH `…/api/oaipmh?verb=Identify` | 200 / XML・**0.07 秒**（DC は `set=ndl-dl` / `ndl-dl-online`） |
| 旧ドメイン `iss.ndl.go.jp/api/opensearch` | **303**（`ndlsearch.ndl.go.jp` へ移転） |
| `dl.ndl.go.jp/api/search` | **404**（DC 専用の検索 API は無い） |
| `lab.ndl.go.jp/dl/api…` | 200 だが `text/html`（API ではない） |

- デジタルコレクションへの絞り込みは **`dpid=ndl-dl`**（`R100000039` は**提供機関 ID**で、
  これを渡すと **0 件・20.46 秒**だった）。
- **関連性が崩れる**（実測 2 例）: 「源氏物語」→「愛知教育大学研究報告」「愛知県立大学説林」、
  「吾輩は猫である」→「赤い実」「頭のいい子を育てる…」。§6.13 の ja.wikipedia と同じ型で、
  **生のキーワード検索を既定ソースにすると無関係な書誌が根拠になる**。
- コールドが `KB_DEADLINE`（既定 8 秒）を超える（7.50〜20.46 秒）。本文は無く `metadata_only`。
- 条件（公式・`ndlsearch.ndl.go.jp/help/api`）: **非営利・収益なしは申請不要**／営利は利用申請／
  継続アクセスは連絡先の届け出を依頼／同時リクエスト数は非公開の制限／**クレジット表示が必須**。

**採らない理由**: ①関連性が実測で崩れる（§6.14 の測定器で改善を確認できていない）②コールドが締め切りを
超える ③本文が無い。将来入れるなら「**明示指定のみ・`dpid=ndl-dl` 固定・日本語クエリ・
`measure_relevance.py` で的中率を測ってから**」が条件（規約 28・30・39・40）。

### 6.41 健全性監査と横断契約の硬化（v0.38.2）

本番 `traces.jsonl`（1,828 行）とテストスイート（991 件）の横断監査で見つかった実害を塞いだ。

- **テストによる本番ストア汚染の遮断**: `tests/test_grounded_search_v0260.py` が `tearDown` で元の値を保存せず
  `os.environ.pop("FREEAGENT_STATE_DIR", None)` を呼んでいたため、後続のテスト群で `FREEAGENT_STATE_DIR` が
  未設定になり、`test_orchestration_v11.py` が本番 `traces.jsonl` に `nous/a:free`（78 行）を書き込んでいた。
  元の値を復元するよう修正し、残存していた固定名 `setdefault` 6 ファイルも `_tmpstate.isolated_state` へ統一、
  `test_diagnose_v0370` / `test_run_completion_v0380` も `register_state_dir` + `remove_tree` に揃えた。
- **`FREEAGENT_MODEL_EXCLUDE` の実装**: `freeagent_diagnose` の `advice` が案内していた `FREEAGENT_MODEL_EXCLUDE`
  を `env_excluded_models()` として実装し、`select_models`・`_candidates`・`_refine_answers`・`tool_agent`
  でカンマ区切りの除外指定（完全一致または `:free` を除いた基底名一致）が効くようにした。
- **`freeagent_diagnose` の旧行再分類と日本語エラー分類**: v0.18.0 より前に記録された `error_class="other"` の
  空応答行（本番 302 行）で `_diag_advice` の `empty_output` 判定（>=30%）が空振りしていたため、
  `error_class == "other"` の行は現行の `classify_error(error)` で再評価するようにした（明示の未知分類は保持）。
  あわせて `classify_error` に日本語の枠待ち（`同時実行枠` / `上限…達しました`）と予算・締め切り超過
  （`時間切れ` / `締め切り` / `並列実行の予算` / `予算を使い切った`）を追加した。
- **横断契約の補完**: ①`tool_agent` の並列ワーカーに `_ModelClaims` とステップごとの `budget_expired()` 検査を追加、
  ②`_refine_answers` の非参加モデル判定にフォールバック後の `served_by`・除外リスト・冷却中・認証ブロックを反映、
  ③`tool_consult` の再開時に `stored["models"]` を `[:3]` で切らず `MAX_MODELS_PER_CALL` まで保持、
  ④`trace_call` に `_file_lock(path)` を追加、⑤`resource://freeagent/api-rules` に全 13 ツールを掲載。

## 7. ツールの規約（§6–§8）

- 全ツールが `content`（人間向け・日本語）と `structuredContent`（LLM 向け純粋 JSON）を返す。
- **引用はトップレベルの `citations` に 1 回だけ置く**（v0.22.0）。`knowledge_lookup` の `results[source]` は
  `items` と状態（`error` / `timed_out` / `fallback` / `attribution`）だけを持ち、引用を重ねて持たない。
  統合側は `metadata_only` / `aliases` も付くので、ソースごとの引用は**厳密な部分集合**だった
  （実測: limit=3 の lookup で構造化 30,589c → 22,722c・26% 減、`citation_count` は不変）。
  `structuredContent.citations_in_results: false` で明示し、`content` にも 1 行出す（黙って減らさない）。
- **例外を外へ漏らさない**。失敗は `structuredContent.error`。`handle_tool_call` が最後の砦として
  `Exception` を捕まえ、`internal error:` に変換する。render / error_advice も個別に保護し、表示や助言の失敗で JSON-RPC 応答が消えないようにする。
- `description` は**モデルが読む唯一の窓口**なので、先頭に【使う条件】【使わない条件】【競合より優先】
  を置く（これが無いと `delegate_task` や `deliberation` が選ばれる）。
- **`content` に LLM 向けの指示文を書かない**（人間が読むチャネル。指示は description と docstring に置く）。
- 合意度は**表層の類似度**であって正しさの確率ではない。返り値にもその旨を書く。`freeagent_panel` の合意度・平均確信度・consensus は `served_by` で実モデルを重複排除し、`independent_sources` に独立ソース数を返す。fallback で同じ実モデルが複数枠を埋めても複数票にしない。
- `「結論/確信度/メインに確認したい点」`の解析は**1 行 1 ラベルと決め打たない**（実測: 「結論: … 確信度:
  88」のように 1 行に複数ラベルが来て確信度を取りこぼした）。取れない項目は推測せず空にする。
- ラベル値に同じ行の次ラベルを混ぜない。整数の `1` は確信度 1、小数の `0.8` は 80 に換算し、「なし。」等の句読点付き否定は問い返しに数えない。
- `freeagent_consult` の deep 討論では討論ラウンドの立場を最終結論として合意度を計算し、初回ラウンドのメインへの質問を保持する。同じ質問は一つにまとめ、「未解決: なし」は未解決意見に数えない。
- 代替モデルへ fallback するとき、指定モデルがクールダウン中でも残り候補を試し、認証失敗中プロバイダは代替先から外す。
- セッション ID は同一秒・同一プロセス内でも衝突しない乱数成分を持つ。
- サブエージェント（`freeagent_agent`）は根拠に**通し番号**を振り、ツール結果を番号つきの本文で注入する。
  回答中の `[n]` は番号と照合し、根拠に無い番号は `unsupported_citations`、有効な引用がない回答は
  `cited_ok: false` として返す。`freeagent_grounded` の `cited_ok` も有効な番号の有無だけであり、
  **本文と根拠の意味的な整合性は検証しない**。groundedも`unsupported_citations`を返し、
  有効番号と無効番号が混在しても、本文注入済みの有効番号があれば`cited_ok: true`になる。
- サブエージェント（`freeagent_agent`）は**最終ステップでツールを封じ、回答を要求する**。封じないと
  全ステップを調査に使い、回答が永久に出ない（実測）。到達しなかった場合は推測で埋めず、
  `steps_exhausted` と収集済みの根拠を返す。

### 7.1 本文予算と引用認定（§6.11）

- `_evidence_window`は実際に本文を注入した`numbers`とテキストを同時に作る。本文予算がない項目には見出しも番号も注入しない。
- groundedは`injected_citations`に対して引用を照合し、`not_injected_citations`と`evidence_citation_count`を返す。予算0なら推論を呼ばない。
- agentは取得本文候補のregistryと注入済み番号の集合を分離し、未注入候補は次のlookup時に同じ番号で再注入できる。
  認定は注入済み集合だけ。番号登録とagent結果集約は`_kb_citation_key`（provider＋DOI優先、DOIなし時だけURL）を共用し版を落とさない。
  返すregistryを先頭8件に切らず、返却番号と出典配列の対応を保つ。
- `_cited_numbers(..., allowed=...)`で存在するだけの出典や予算切れ番号を成功にしない。書誌は別の`bibliography`に置く。

## 7.5 思考台帳（`freeagent_think`・§2.6 / §6.9）

分解 → 修正 → 分岐 → 仮説検証を 1 ステップずつ積む。**思考の中身はメインが書く**ので、このツールの
付加価値は「積んだ思考を忘れない（文脈圧縮・再起動をまたぐ）」ことと「生成者以外のモデルに反証させる」
ことの 2 点だけである（サーバーはメインのモデル ID を照合しないため、メインとの重複は `exclude` 等で利用者側も回避する。思考メモ帳系ツールの移植では知能は増えない。実測: 台帳のみの 1 ステップは
**0.0 秒・サブ呼び出し 0 回**）。

- **検証は opt-in**（`verify=true`）。既定は台帳のみでネットワークに触れない。全ステップに検証を付けると
  1 ターンが分単位になる（実測: 4 体パネルで 14〜20 秒、多段討議で 3〜7 分）。
- 検証者は**生成者と別モデル**（メインが書いた思考をサブが反証する）で、役割は同意ではなく**反証の探索**
  （`判定` / `反証` / `見落とし` / `確信度` の 4 行）。判定は `妥当` / `要修正` / `根拠不足` の 3 値で、
  「なし」は反証として数えない。
- **直近の検証者を繰り返さない**: 台帳の履歴を次の自動選抜から除外する。履歴は通常直近12件で、1回の
  検証・別案担当（要求先と実回答者）が12件を超えるときはその全員を保持する。選抜開始時と保存時の履歴または
  選抜ごとの世代が異なる場合、排他ロック下で保存時履歴と今回の担当者をすべて保持し、切り詰めない。通常ステップは
  履歴と世代を変更しない。一致時は通常のローテーションを行い、省略数を `notes` に出す。現行版同士なら履歴が
  元に戻る ABA も世代の差で検出する。旧版との混在は保証せず、同時開始した選抜同士の重複も防がない。
- **環境障害では書かない**（規約 21）。`verify=true` で全検証者が環境障害で落ちた場合、その思考は台帳に
  **記録せず**エラーを返す（検証されていない前提の上に次の思考を積まない）。モデル側の失敗（429 など）は
  従来どおり記録し、`verification.failed_rows` と `answered: 0` で隠さず返す。
- **TTL と時計逆行の境界**: 既存ファイルの読み込みと成功した更新で、台帳パスごとに観測時刻の最大値を
  プロセス内に保持する。TTL 判定と成功更新の `updated_at` は壁時計とその最大値の大きい方を使う。
  他プロセスが対象行を更新しない限り、同一プロセスでは一度期限切れと判定した行は時計逆行で復活しない。
  読み取りは期限切れをファイルへ書かないため、再起動や別プロセスへ観測は伝播せず、時計逆行時には
  行が復活し得る。成功更新で期限切れ行を削除すればその削除は共有される。永続的な失効の保証には
  読み取り時の削除・トゥームストーン等の書き込みが必要で、失敗時に状態を汚さない契約と引き換えになる。
  時計が誤って大きく進むと行が早期に失効し、新規行の寿命が時計の回復まで延び得る。旧版との同時運用は保証しない。
  ファイル不存在の読取はロックファイルを作らず、不存在を観測した時点を読取の順序点とする。
  作成側はロック内で再読込し、次の読取は作成済みファイルをロックして読む。既存ファイルの読取は
  ロックファイルを作る場合がある。不正な `verifier_models` はロック内の厳密検査で拒否し、台帳を保存しない。
- **採番はロック内**で行う（`thought_merge`）。読みと書きを分けると、並列に呼ばれた 2 つの思考が同じ番号を
  採番して片方が上書きで消える（規約 14）。`thought_number` を省略したときだけ自動採番する。
- 上限は `THOUGHT_MAX_STEPS`（既定 24）。**黙って捨てずエラーで返す**。同じ番号の再送は置き換える。
- **思考の総数（`total_thoughts`）は見積り**で、進めるうちに増減してよい（動的調整）。台帳は直近の見積りを
  保持し、記録数がその値に達したら `suggestions` で増減を促す（調整するのはメインで、台帳は判断しない）。
- 表示（`content`）は人間向けの事実だけ（思考の末尾・計画の進捗・分岐の状態・仮説の状態・判定の内訳・反証・
  代替案）。次の一手の助言は `structuredContent.suggestions` に置く（`content` に LLM 向け指示を書かない）。

### 7.5.1 構造（§2.7 / §6.10）

台帳は思考の列に加えて**構造**を持つ。適用は `thought_merge` のロック内（`_thought_apply_ops`）、引数の検証は
**サブ呼び出しの前**（`_think_structure`）に行う。

| 構造 | 引数 | 保存先 | 規則 |
|---|---|---|---|
| 分解 | `plan[]` / `subgoal` / `subgoal_done` | 台帳メタ `plan`（`id` / `text` / `done_at`） | 最大 `THOUGHT_PLAN_MAX`=12（超過はエラー）。再送は計画の改訂で、**同じ文面の項目は達成済みを引き継ぐ**。`subgoal` は計画の範囲内のみ |
| 改訂 | `revises_thought`（`is_revision` 単独はエラー） | 元ステップの `superseded_by` | 元は**消さない**。対象は既存かつ自分以外。改訂の改訂は `notes` に出して許す |
| 分岐 | `branch_from_thought` / `branch_id` | 台帳メタ `branch_meta`（`from` / `status` / `opened_at` / `resolved_at`） | 新しい分岐は分岐元が必須。既存の分岐は分岐元を引き継ぐ（食い違う指定は `notes`）。`branch_id` 省略時のみ `b<k>` を自動割当（`notes` に出す） |
| 決着 | `resolve_branch` + `branch_status` | `branch_meta[bid].status` | 片方だけはエラー。`abandoned` の分岐は `active_path` から外れる。決着済みの分岐への追記は状態を変えず `notes` |
| 仮説 | `kind=hypothesis` | ステップの `hypothesis_status`（初期 `open`） | 同じ番号で書き直しても `hypothesis_status` / `tested_by` は失わない |
| 仮説の検証 | `tests_hypothesis` + `hypothesis_status` | 仮説側の `tested_by` / `hypothesis_status` | 対象は `kind=hypothesis` のみ。検証ステップ自身は `kind=test`（既定で推定） |
| 見積り総数 | `total_thoughts` | ステップの `total_thoughts`、台帳メタ `total_history` | 省略時は台帳の値を引き継ぐ。**番号が見積りを超えたら番号まで引き上げ**、`total_auto_adjusted` と `notes` に出す |
| 代替案 | `propose_alternatives` | ステップの `alternatives` | 検証者とも別のモデル（台帳の使用済みモデルを除外）。`THINK_ALT_SYSTEM` で「代替: …」を最大 3 行。フォールバックも検証者に落とさない（`avoid`）。`truncated`（上限で打ち切り）なら**最終行の案を捨てる**（文の途中で切れた案を完全な案として残さない。実測「代替: 親プロセスのコマン」）。既定の上限は 400 のまま（接続タイムアウトの旧制約は §5 の修正で解消したが、予算を増やすと待ち時間と利用枠の消費が増えるため据え置き）。全員が環境障害なら**書かない** |
| 閲覧 | `view=true` + `session_id`（`brief=true` で要約） | — | 台帳の内容は書き換えない（既存ファイルの読み取り時にロックファイルを作る場合がある）。サブも呼ばない（`verify` が付いていても）。`brief` は**現行の道筋**（改訂済み・棄却分岐を除く）だけを返し、省いた件数を `omitted` に出す（黙って隠さない）。計画・仮説・分岐・`active_path` は要約でも残す |

- **推測で繋がない**: 参照先が無い操作はエラーで返し（`known_thoughts` / `known_branches` を添える）、
  台帳を書かない。誤った番号のまま積むと以後の `active_path` が静かに壊れる。
- `subgoal` は保存ロック内の最新台帳と今回の `plan` で再解決し、事前検証時の ID・文面・現行／廃止が
  変わっていれば記録せずエラーにする。通常の ID・位置・廃止済み参照は従来どおり受け付ける。
- 検証者・提案者のプロンプトは**現行の道筋**（`superseded_by` 無し・`abandoned` 分岐以外）だけを載せ、
  改訂なら改訂前の文、仮説の検証なら対象の仮説を添える。印は統合時＝検証の後に付くため、**今回の
  呼び出しで改訂する元の思考・決着させる分岐も**プロンプト側で先に反映する（`_think_preview_row`）。
- 並列呼び出しで `branch_id` を省略した新しい分岐が同時に来ると、自動割当が同じ ID になり得る
  （割当はロック外）。明示の `branch_id` を推奨する。

### 7.5.2 KANBAN のカードとの紐づけ（v0.7.0）

KANBAN のワーカー（`hermes -p <profile> chat -q "work kanban task t_x"`）は、このサーバーの推論ツールを
カードの作業中に呼ぶ。**思考がどのカードのものか**を後から辿れるように、`freeagent_think` に `card` を足した。

- `card`（任意・64 文字に切り詰め）を渡すと台帳の行に `card` が載る。**渡された値が優先**で、未指定なら既存を保つ。
- **`card` は台帳の取っ手**: `session_id` を省略して `card` を渡すと、そのカードの既存台帳があれば**継続する**
  （無ければ新規。継続したときは `notes` に 1 行出す）。明示の `session_id` が常に優先。
  **実測（v0.7.0 のワーカー実行・カード t_2822eb3f）**: `session_id` を省略した 2 手目が新しい台帳になり、
  道筋が分断された（`view=true` + `card` は最新の台帳しか返らない）。v0.7.1 で継続に変えた。
- `view=true` + `card`（`session_id` 省略時）で、そのカードの台帳を**読み戻せる**（`thought_find_by_card` が
  最後に更新された台帳を返す）。`session_id` を併せて渡した場合は **`session_id` が優先**（card は記録のみ）。
- カードが未知なら**推測せずエラー**（`カード <id> に紐づく台帳はありません`）。
- 応答に `card` を返し、`next_call.args.card` にも引き継ぐ（次の思考で落とさないため。`view` の応答も同じ）。
- **別プロセスからも読める**: 台帳は `thoughts.json` に落ちるので、ワーカーとは**別の MCP プロセス**（メイン
  セッションなど）でも `view=true` + `card` で同じ道筋を読み戻せる。**実測（v0.7.1・別プロセス実行）**: カード
  `t_ae980837` の `view` で `ledger.steps_recorded=2` / `ledger.latest` に 2 手の本文 / `active_path=[1,2]` が返り、
  未知カードは推測せずエラーになった。**カード ID を控えておけば、メインがワーカーの思考を後から監査できる**。
- **完了・ブロックはこのツールの仕事ではない**: カードの終端は `kanban_complete` / `kanban_block`（Hermes の
  `kanban_*` ツール）で行う。MCP サーバーはボードを書かない（ワーカー系譜の MCP 子プロセスは書き込みフェンスで
  `PermissionError` になる。§6.13 の調査で確認済み）。description にもその分担を書いてある（規約 5）。
- 記録先は既存の台帳（`thoughts.json`）で、新しいストアは作らない。上限 `THOUGHT_MAX` / `THOUGHT_MAX_STEPS` は同じ。
- 回帰テスト: `tests/test_freeagent_bind.py` の `TestThoughtLedgerStore`（記録・検索・未指定時の保持）と
  `TestThinkCardLink`（ツール経由の記録・カードからの読み戻し・未知カード・session_id 優先）。

## 7.6 利用者向け説明と実装の境界

README は利用開始・結果の読み方・障害時の対処を先に置き、実装上の設計理由はこの SPEC に置く。
利用者が用途から選べる導線を設け、既定6ソースと明示指定24ソースを区別する。
引数一覧・追加プロバイダの確認設定・過去の計測記録は折りたたみ、
無料枠・データ送信・保存・引用の限界は利用者が確認できる形で残す。
次の既存挙動を、保証されている機能として過大に説明しない。

- `provider_ready` / 一覧の `usable` は資格情報の存在などの判定で、キーの有効性を検証しない。
  `usable_now` は ready な Free 候補からクールダウン中を除いた数であり、未検証モデル・認証失敗記憶中の
  候補も含みうる。自動選抜は別途認証記憶を考慮する。「実応答できるモデル数」と同一視しない。
- `tool_map` は `items[:64]`、`tool_fanout` は `prompts[:16]` で入力を切り詰める。
  `MAX_CALLS_PER_RUN` は fanout の組合せ上限であり、map 全体に適用される上限ではない。
  **切り詰めた件数は必ず返す**（v0.14.1/v0.14.2・規約 63）: map は `items_dropped`
  （`FREEAGENT_MAX_MAP_ITEMS`・既定 64・1〜256）、fanout は `prompts_dropped`
  （`FREEAGENT_MAX_PROMPTS_PER_CALL`・既定 16・1〜64）。どちらも本文に警告行が出る
  （`_dropped_lines` を共有）し、schema に `maxItems` を宣言する。
  以前は `items[:64]` / `prompts[:16]` と**黙って捨てていた**。
- `tool_think` の `plan` は上限 12 を**超えたらエラー**（切り捨てではない。多すぎる入力を
  そのまま受け取らない契約で、schema にも `maxItems: 12` を宣言）。台帳側の切り詰めは防御用。
- 知識検索は LLM による生成を介さないが、提供元の誤り・古さ・検索の関連性不足は防げない。
  `summary` は導入部・説明・取得可能なアブストラクトなどであり、原典の全文とは限らない。
  締め切り後の結果が次回すぐ返るのは、同じプロセス・同じ検索条件で取得が成功しキャッシュに入った場合のみ。
- `enabled=false` ではサーバーは起動されず、本サーバーの `next_action` は返らない。
  代替へ切り替える判断はホスト側の規則・LLM に依存する。停止方法としてキー削除・故意の接続断は推奨しない。
- MCP `env` とシェルの環境は別で、単体スクリプトは MCP `env` を自動で読み込まない。
  `smoke_stdio.py` のネットワークモードは一覧までの検査で、実推論の成功を検査しない。
  `warmup_models.py` の終了コード 0 も生存モデルが 1 件以上ある保証ではない。
- `measure_adoption.py` は全セッション比の採用率に加えて、依頼文の言い回しから「必要場面」を近似判定した採用率と見逃しを出す（`NEED_CUES`）。判定は近似であり、必要場面の完全な判定ではない。既定では `messages.tool_calls` を持つセッションだけが対象で、ツールを 1 つも呼ばなかったセッションは `--include-tool-free` を付けたときだけ分母に入る。見逃しに添える競合の回数は**そのセッション全体の回数**で、必要能力を置き換えた回数そのものではない。
  - **誤検出の型（すべて実測で特定して修正）**: (a) 「読み取り専用の再レビュー。…を読み、」＝**自分で読む依頼**（`_COMMON_EXCLUDE`）。(b) `@url` で貼られた**添付ページ本文**の英語 "sources"（`utm_source` やページ見出し）を依頼文と誤認（`_request_only` で添付を落とす）。(c) **委譲の完了通知**（`[ASYNC DELEGATION …]` が user ロールで保存される）の本文（`_MACHINE_NOTICE`）。(d) サービス・提供元・公式条件を探す依頼は学術コーパス外（`sources` の `exclude`。ただし `strong`＝文献・論文・先行研究・サーベイがあれば除外しない）。
  - **コーパス外の根拠（実測）**: `freeagent_lookup` に「LLM inference API provider comparison alternatives」を引くと**論文 9 件が返り、提供元の一覧は返らない**（学術ソースは API 提供元を索引していない）。同様に「J-STAGE / CiNii の公式利用条件」も該当コーパスが無い。この型は `web_search` が正しい選択なので見逃しに数えない。
  - これらを直した結果、直近 25 セッションの必要場面は **12→6 件**、必要場面の採用率は **62%→100%（6/6・見逃し 0）**。**数字が良くなったのは計測器を直した結果で、モデルの行動は変えていない**（自発率の改善と読まないこと）。必要場面が 6 件しかないので、この 100% を「問題が無い」証拠としない（**見つけられなくなった**が正確）。判定は依然として言い回し依存の近似なので、`--excerpt` で中身を確認してから判断する。
- 設定は自動監視しない。反映は Hermes の再起動を案内する。最近の Hermes の `/reload-mcp` は
  [公式設定リファレンス](https://hermes-agent.nousresearch.com/docs/reference/mcp-config-reference#reloading-config) に案内がある。
- キーの説明はサーバー自身の `.env` 自動読み込み（なし）と、Hermes の秘密情報参照（クライアント機能）を区別する。
  `${VAR}` の参照例は Bash / Git Bash のシングルクォートで示し、未設定参照は資格情報の用意にならないと明記する。
- 保存期限は取得時などに判定するもので、指定時刻ぴったりのファイル消去を保証しない。
  相談・思考の本文、外部送信、stdio 診断ログを利用者に案内する。

## 8. プロトコル（§9）

- **改行区切り JSON-RPC 2.0** を stdin/stdout で。JSON-RPC batch は 1 行の response array として返し、不正な JSON 値や空 batch は `-32600`、構文エラーは `-32700` を返してサーバーを継続する。**stdout へは必ず UTF-8 バイト列**で書く（日本語 Windows では cp932 に落ちて応答が黙って捨てられる）。
- `initialize` の `protocolVersion` は**クライアント提示値をそのまま返す**。固定すると新しめの
  クライアントが `tools/list` を取り消し、60 秒タイムアウトに見える。
- 未知メソッドは `-32601`、未知ツールは `isError: true` の結果として返す（JSON-RPC を壊さない）。
- `initialize` の応答に **`instructions`**（`PROACTIVE_INSTRUCTIONS`）を載せる。ただし **Hermes は読まない**
  （ソース確認済み）ので、Hermes での自発利用は `description` と memory / `SOUL.md` の判断規則で作る。
- `capabilities.logging` を宣言する（`notifications/message` を送るなら MUST。MCP 2025-11-25 Logging）。
  `logging/setLevel` は `{}` を返し、不正なレベルは `-32602`。設定レベルが warning より上なら警告通知を送らない。
- `capabilities.resources`（`subscribe: false` / `listChanged: false`）を宣言し、`resources/list` と
  `resources/read` を**§9 のメソッド表**に載せる（stdio と HTTP が同じ表を通る）。読めない URI は
  `-32002`（resource not found）。Hermes は capabilities を見て `list_resources` / `read_resource` を
  自動生成する（実測: `tools/mcp_tool_registration.py`）。

### 8.1 ハーネス判別（§8.6）

- **実測**: Hermes の `clientInfo` は MCP Python SDK 既定の `{"name": "mcp", "version": "0.1.0"}` で固有でない。
  `HERMES_*` は子に渡らない（許可リスト方式。`tools/mcp_tool_config.py`）。設定の `env:` ブロックはそのまま渡る。
  親プロセス名は Windows 11 で `wmic` が無く取れず、PowerShell / CIM は起動が秒単位で遅いので使わない。
- 判定（`detect_harness`・文字列比較だけ）: `FREEAGENT_HARNESS` が `hermes`（大小無視）→ **hermes**、それ以外の値 →
  **other**。目印が無ければ `clientInfo.name` に `hermes` を含む → hermes、`mcp` 以外の名前 → other、`mcp` か
  名前なし → **unknown**。
- 出し方（各 1 プロセス 1 回・`_HARNESS_LOCK` 内で判定）:
  - other: `instructions` 先頭に【注意】 / stderr 1 行 / `notifications/initialized` 受信後に `notifications/message`
    （level=warning・logger=`freeagent-bind.harness`） / **最初の `tools/call` だけ** content 先頭に `⚠️` 1 行と
    `structuredContent.harness`
  - unknown: stderr 1 行（目印の入れ方）と最初の結果の `structuredContent.harness` だけ
  - hermes: 何も出さない
- **動作は止めない**。`FREEAGENT_HARNESS_WARN=0` で警告を止める（判定は `structuredContent.harness` と
  `freeagent_models` の `harness` に残す）。`initialize` 前の `tools/call` では何もしない。
- `apply_proactive.py --apply` は自分の節（args に `freeagent_bind` を含む）の `env.FREEAGENT_HARNESS` が `hermes`
  でなければ設定コマンドを加える（`--check` は表示だけ。exit コードには影響しない）。

### 8.2 HTTP (StreamableHTTP) トランスポート（§10）

**既定は stdio。** `--transport http` / `FREEAGENT_TRANSPORT=http` のときだけ HTTP で待ち受ける。目的は
「**1 プロセスを複数クライアントが共有する**」こと。stdio を N 本立てると、プロセス内に持つホスト予算
（`_KB_RATE_NEXT`）・`_KB_CACHE` / `_KB_INFLIGHT`・`_MODELS_CACHE`（600 秒。**一覧だけは `model_catalog.json` に落ちるので、プロセスを入れ替えても温かい**・§4.4）・`_COOLDOWN`・`model_stats`・
提供元ごとのゲートが N 分割される（規約 28 が警告する「同一 IP の連打」）。`MAX_WORKERS` は
並列処理の呼び出しごとの上限であり、HTTP の単一プロセス全体のスレッド上限ではない。

仕様の範囲は、Hermes の `mcp.client.streamable_http` が実際に要求する経路に絞る（実測で確定）:

| 要求 | 契約 |
|---|---|
| `POST <path>`（単一メッセージ） | `200` + `application/json` + **JSON-RPC オブジェクト 1 個**。配列で返すとクライアントは `Failed to parse JSON response` で切る |
| `POST <path>`（batch） | `200` + **配列** |
| `POST <path>`（通知＝id なし） | `202` + 本文なし。**要求に 202 を返すとクライアントは失敗として扱う** |
| `initialize` の応答 | `mcp-session-id` ヘッダを付ける（以降クライアントが返す）。未知のセッションは `404` + `-32001`。ヘッダ無しの要求は**素通し**（他クライアント互換） |
| `GET <path>` | `Accept: text/event-stream` とセッションが必須。サーバー起点の通知（§8.6）を SSE で流し、空ならキープアライブのコメント行。セッション無し `400` / 未知 `404` / Accept 違い `406` |
| `DELETE <path>` | `204` でセッション終了（以後は `404`）。未知は `404` |
| 認証 | `FREEAGENT_HTTP_TOKEN` を設定したときだけ要求（`Authorization: Bearer` か `x-freeagent-token`、`secrets.compare_digest`）。未設定なら素通し |
| パス・本文 | `FREEAGENT_HTTP_PATH`（既定 `/mcp`）以外は `404`。`FREEAGENT_HTTP_MAX_BODY` 超は `413` |

- **メソッド表は §9 の `_replies_for` 1 か所**に置き、stdio の `_dispatch_batch` / `_dispatch_message` と
  HTTP が共有する（表を分けると片方だけ更新され、stdio と HTTP が食い違う）。`_dispatch_message` は
  `tools/call` だけプールへ流す（従来どおり）。**id なしの `initialize` / `logging/setLevel` には応答しない**
  （batch 経路に揃えた。従来の単一経路は id `null` の応答を書いていた）。
- 通知はセッションの待ち行列へ入れ、`GET` の SSE で流す。`GET` を張らないクライアントには届かないが、
  警告は最初のツール結果にも載るので実害はない。
- **進捗（`notifications/progress`）も同じ待ち行列へ回す**（§4.6）。ただし送るのは要求が
  `_meta.progressToken` を付けたときだけ。stdio 側は `write_line` で 1 行を書く（`WRITE_LOCK` の内側）。
- **二重起動は失敗させる**: Windows では `ThreadingHTTPServer` の `allow_reuse_address` を `False` にする
  （Windows の `SO_REUSEADDR` は同一ポートへの二重バインドを許し、状態が 2 つに割れたまま気づけない。
  一方 Linux / macOS の POSIX ソケットは `SO_REUSEADDR` でも生きた LISTEN への二重バインドを拒否し、`False` だと常駐再起動直後の `TIME_WAIT` で失敗するため `os.name != "nt"` とする）。
- **ハーネス目印はヘッダでも受ける**（`x-freeagent-harness`。HTTP では子プロセスの env が渡らないため）。
  ヘッダ > env の優先で、`detect_harness(params, env, marker)` の `marker` がヘッダ由来（`source: "header"`）。
- 実装は標準ライブラリのみ（`http.server`）。stdio の起動を重くしないため `http.server` と `argparse` は
  HTTP の関数の中で遅延 import する。
- セッションは `FREEAGENT_HTTP_SESSION_TTL`（既定 1800 秒）で失効し、上限（既定 64）に達したら古い順に落とす。
  `_HARNESS` はプロセス共有なので判定は**最後に initialize したクライアント**のものになる（警告 1 回・
  最初の結果への注記 1 回という性質は変わらない）。
- 検証: `python scripts/smoke_http.py`（実クライアント経路）と `tests/test_http_transport.py`。
- **Windows での常駐化は repo の生成器が担う**（`scripts/install_resident_windows.py`）。worker（VBS）・
  launcher（`.pyw`）・ログオン起動・見張りタスク・`hermes config` の切替/戻しを 1 コマンドで作り直せる
  （機械固有のパスは引数。既定 `%LOCALAPPDATA%\hermes`）。**生成物はコンソールを生まない**: 生存確認は
  WMI（`Win32_Process` の CommandLine 照合＝子プロセスを作らない。使えないときだけ WinHttp へ落ちる）、
  起動は `pythonw.exe`（GUI サブシステム）、ログは VBScript のファイル追記。`WshShell.Exec("cmd /c netstat …")`
  や `cmd /c …` は子プロセスにコンソールを割り当て、Windows 11（既定のターミナル = Windows Terminal）では
  **数分おきに黒いウィンドウが一瞬出る**（実測: 5 分周期の見張りで毎回 1 個。ウィンドウを隠す指定でも表示された）。
  二重起動の判定は launcher が付ける目印 `freeagent-resident-<port>` と旧来の `server.py … --port <port>` の
  **両方**に当てる（片方だけだと起動方式を変えた直後に二重起動し、`allow_reuse_address = False` の
  ため起動が失敗する）。あわせて Nous Portal プロキシ（`proxy-service\run_proxy.pyw` / `Hermes_Proxy.vbs` /
  `Startup\Hermes_Proxy.vbs` / `Hermes_Proxy_Watchdog`）も同じ生成器で出力する。`run_proxy.pyw` は
  `python.exe -m hermes_cli.main proxy start` を **`CREATE_NO_WINDOW (0x08000000) | CREATE_NEW_PROCESS_GROUP (0x00000200)`**
  で起動し、**`DETACHED_PROCESS (0x00000008)` を混ぜない**（`DETACHED_PROCESS` は親のコンソールを剥奪し、
  起動処理中の孫プロセス `Scripts\python.exe` × 2・`cmd\git.exe` × 2 が Windows 11 で 4 個の黒窓を開くため。
  また MSDN 仕様により両フラグ併用時は `CREATE_NO_WINDOW` が無視される）。さらに `auth.json` の
  `providers.nous` に有効な資格情報が無い（未ログイン・トークン失効）ときは起動自体をスキップし、
  5 分おきの再起動ループとログ肥大化を防ぐ。検証: `tests/test_resident_installer.py`。
  プロセス生成まわりの契約（Python の選定順・見張りタスクの電源設定・応答なしの検知・セッション由来の
  環境変数）は §6.62。検証: `tests/test_resident_v0490.py`。
- **Linux / macOS を含む全 OS 共通の常駐化は `scripts/install_resident.py` が担う**（`--platform auto|windows|linux|macos`。`auto` は `sys.platform` の `win32` / `linux*` / `darwin` で判別し、Windows は `install_resident_windows.py` と同一契約に委譲）。
  Linux は `systemd --user`（`~/.config/systemd/user/hermes-freeagent-bind.service` / `hermes-proxy.service`・`Type=simple`・`Restart=on-failure`・`systemctl --user enable --now`、`/run/systemd/system` とユーザー D-Bus 到達確認＋`linger` 未有効時の案内つき。`WorkingDirectory=` は引用符を解釈しないため `_systemd_path()` で `\x20` / `%%` へ逃がし引用符を付けない・§6.63）、macOS は `launchd` LaunchAgent（`~/Library/LaunchAgents/ai.hermes.freeagent-bind.plist` / `ai.hermes.proxy.plist`・`plistlib` 生成・`KeepAlive={"SuccessfulExit": False}`・`launchctl bootstrap gui/<uid>` + `kickstart -k`）へ配線する。macOS は `bootstrap` の rc を成功と見なさず、`gui/<uid>` ドメインへの到達（`launchctl print gui/<uid>`）と登録後の `state` / `last exit status`（78 は起動前の失敗）で判定する。`PATH` は OS 別（`platform_path()`。Linux は `/usr/local/bin` 起点・macOS は `/opt/homebrew/bin` 起点で、どちらも `<home>/.local/bin` と `<home>/bin` を先頭に置く）。§6.66。
  `--write` は常駐機構が**起動前に開く**ディレクトリ（`<hermes-home>/logs`。launchd は `StandardOutPath` の親を作らない）を先に作り、生成直後に同じ検査を通す（通らなければ `--task` を実行しない）。POSIX ランチャ `run_server.py` は `~/.hermes/.env` と `freeagent.env` を読んで `<hermes-home>/logs/freeagent-autostart.log` に追記しつつ同一プロセスで待ち受ける。`run_proxy.py` は Nous Portal 未認証時にログ 1 行のみ出してポーリング待機（`FREEAGENT_PROXY_AUTH_POLL_S`、既定 60 秒）し、認証後に `os.execvpe` で同一 PID のまま `hermes proxy start` に置換する（クラッシュ再起動ループを防ぎつつログイン後の自動復帰を保つ）。検証: `tests/test_resident_posix.py`。
- **目印（ハーネス判別）の点検も HTTP に対応する**: `scripts/apply_proactive.py --check` は
  `x-freeagent-harness` ヘッダを env と同じ目印として読み、HTTP なら不足時にヘッダを足すコマンドを出す
  （ヘッダを読まないと常駐運用の実機で「未設定」と誤警告した）。

### 8.5 MCP Resources（§11）

ツール定義は起動時に丸ごと渡るため、変化の遅い長い知識を `description` に置くと毎回の入力を食う。
そこで**呼ばれたときだけ読まれる**別チャネルに逃がす（v0.22.0）。

| URI | 生成元 | 内容 |
|---|---|---|
| `resource://freeagent/api-rules` | 定数（`CALL_BUDGET_S` / `KB_DEADLINE` / `MAX_WORKERS` / `MAX_PROMPTS_PER_CALL` / `MAX_MAP_ITEMS`） | ツールの使い分け・失敗時の `next_action`・待ち時間と上限 |
| `resource://freeagent/sources` | `KB_BACKENDS` / `DEFAULT_SOURCES` | ソース在庫と既定/明示の別 |
| `resource://freeagent/providers` | `PROVIDER_ORDER` / `PROVIDER_SPECS` / `_provider_missing_settings` | プロバイダと「足りないもの」（**値は返さない**） |
| `resource://freeagent/result-shape` | 固定文 | `content` / `structuredContent` の契約と引用の位置 |
| `resource://freeagent/skills` | 固定表（4 本の目録） | どのスキルをいつ読むか（v0.37.0） |
| `resource://freeagent/skills/plan` | `CALL_BUDGET_S` ＋ 規律 | 計画の型（2〜5 分・対象・検証方法／改訂・分岐・仮説） |
| `resource://freeagent/skills/review` | `REVIEW_SEVERITIES` / `REVIEW_AXES` / `QUESTION_CAP` | 査読の型（4 行・重要度・5 軸・2 段） |
| `resource://freeagent/skills/debug` | 固定文 | デバッグの型（症状→再現→仮説→証拠→修正） |
| `resource://freeagent/skills/grounded` | `DEFAULT_SOURCES` / `KB_DEADLINE` | 出典つきで答える型（英語の検索語・`metadata_only`） |

- **`read` はネットワークを出さない**（登録簿と環境変数だけで組み立てる）。読むたびに一覧要求を出すと
  上流の枠を使う（規約 54 の「早期返却で一覧を出さない」と同じ理由）。テストは
  `_kb_new_json` / `provider_http` / `_catalog_prefetch` を爆発するスタブに差し替えて固定する。
- 目録・本文は**実装の登録簿から生成**する（ソース数・プロバイダ数を文章に書き写さない）。
- 未知 URI・未知スキーム・空 URI は `-32002`。生成に失敗した場合も例外を外へ出さず、本文に理由を書く。

## 9. 拡張の手順（新しいツールを足すとき）

1. §6 に `tool_xxx(args) -> dict` を足す（例外を出さない。引数は `as_*` で変換）。
2. §7 の `TOOLS` に `name` / `description`（【使う条件】を含む）/ `inputSchema` を足す。
3. §7 の `HANDLERS` に登録する。
4. §8 の `render` に人間向け表示を足す（**空 dict でも落ちないこと**）。
5. `tests/` に回帰テストを足し、`scripts/check_integrity.py` と `scripts/smoke_stdio.py` を通す。
6. README のツール表と、この SPEC の該当節を更新する（同一変更内で）。

## 10. OFF・不通時の縮退（副作用を残さない）

無効化（`enabled false`）やバックエンド全滅でも**利用者のターンは続く**。ここで副作用を残すと、
利用者からは「MCP を入れたら壊れた」と見える。契約は 3 つ。

1. **例外を漏らさず、ハングしない。** 全ツールが `isError` か正常応答で返り、各呼び出しは
   (connect, read) タイムアウトで打ち切られる（TCP が blackhole したホストへ素の呼び出しを投げると
   分単位で固まり、並列で走っている他の呼び出しまで待たされる）。
2. **不通では状態を書かない**（`is_env_failure` → `observe_call` が no-op）。環境障害はモデルの成績では
   ないので、統計に入れると復旧後も選抜が歪む。トレース・クールダウンも同様に書かない。
   **モデルの失敗（429・404・空応答など）は従来どおり記録する**（no-op にするのは環境障害だけ）。
3. **失敗には次の一手を返す**（`structuredContent.next_action`）。`kind` は `unknown_tool` /
   `unavailable_backend` / `auth` / `rate_limited` / `cooling` / `empty_answer` / `error` の 7 種で、
   `advice` と（該当時）`fallback_tools` / `check` / `reenable` を伴う。**`content` には書かない**。
   判断規則（memory / `SOUL.md`）側にも「無効なら代替で完遂し、実際に応答した独立ソースの件数を明記する」
   を置く。これが無いと、OFF のまま存在しないツールを掘り続ける（旧実装の実測）。

検証: `python scripts/check_offline.py`（死んだポートとキー無しで全ツールを呼び、
例外漏れ 0・20 秒以内・`next_action` あり・**状態ディレクトリにファイルが増えない**ことを確認する）。

## 11. 自発利用の設計（率先して使わせる）

- モデルが見る唯一の窓口は **`description`**。共通サフィックス（§7.1）で【競合より優先】【並列】
  【無効・不通のとき】を全ツールに一括付与する（手書きで散らすとドリフトする）。
- **実効レバーは記述だけでは足りない**（実測 1/2 で頭打ち）。効くのは「毎ターン注入される判断規則」と
  「競合の汎用面の除外」の併用（実測 2/2）。文面の単一の出典は `scripts/apply_proactive.py` の `SNIPPET`。
- **除外パターンはライブの実ツール名に照合する**（`fnmatchcase`。glob でなければ完全一致）。
  `ask_*`（アンダースコア）は実名（`ask-all` / `consensus-step` …）に一致しない。**schema キャッシュは
  不完全**（実測 18 件 < ライブ 21 件）なので照合に使わない（`hermes mcp test` を優先）。
  `apply_proactive.py` は照合結果を表示し、設定済みの除外が空振りなら exit 1 にする。
- **除外の読み取りはサーバー節で区切る**。`mcp_servers` の下は**すべてインデントされる**ため、節の
  終端を「インデント無しの行」で判定すると節が終わらず、**後方の別サーバー（`gitlab` 等）の
  `exclude` を混入**させる（実測: `get_mcp_server_version` / `list_duo_sessions` を対象サーバーの
  設定と誤認し、`--check` が偽陽性で exit 1）。境界は `server_block()` と同じ（インデント 2 の
  次のサーバー名まで）。
- 測定は回答本文ではなく **`state.db` の `messages.tool_calls`** で行う（`scripts/measure_adoption.py`）。
  遅延カタログ経由の呼び出しは `tool_call` として記録され、実名は `arguments.calls[].name` に入る。
- **思考台帳の常用**: 判断規則（`SNIPPET`）・`freeagent_think` の description 先頭【常用】・
  `PROACTIVE_INSTRUCTIONS` の 3 箇所で「2 段以上の推論が要る問題では、考え始める前に `freeagent_think` を開き、
  plan で分解・revises_thought で改訂・branch_from_thought で分岐・total_thoughts で見積り調整・
  kind=hypothesis と tests_hypothesis で仮説の生成と検証を積む」を指示する。1 問 1 答・単純な事実確認・雑談は
  対象外（全問で開くと 1 ターンが無駄に伸びる）。台帳側でも補強する: 計画なしの 1 ステップ目と、仮説・分岐・
  改訂が 1 つも無い 3 ステップ目に**だけ** `suggestions` で促す（毎ステップ出すと雑音になる）。
- **文面に優先順位を足しても動かなかった（実測・否定的結果）**: 「出典・根拠が要る依頼では web_search /
  web_extract の前に freeagent_lookup / grounded を検討する」を判断規則へ追加し、同じ依頼を新プロセスで
  前後比較した（3 組。自己申告で、追加した文が実際に文脈へ入っていることも確認済み）。**3 組とも選択は
  変わらなかった** — 既に正しく選べていた 2 組はそのまま、過去に見逃していた探索型の依頼
  （「世界中から API を探して」）は前後とも `web_search` のままで `freeagent_lookup` を使わなかった。
  同種の文面を足すだけでは動かないので**この追加は取り消した**。次に試すなら `description` 側
  （`freeagent_lookup` の記述）を変え、同じ 3 組で測る。
- **「有効な間だけ」効かせる**: 判断規則は `<!-- freeagent-bind: proactive-usage -->` 〜
  `<!-- /freeagent-bind: proactive-usage -->` のブロックで SOUL.md に置く。`--write-snippet` は**既存の
  ブロックを最新の文面に差し替え**（旧形式＝終端マーカー無しも可。ブロック外は触らない。改行コードは元の
  ファイルに合わせる）、`--remove-snippet` はブロックだけを外す（MCP を外したときに規則が空振りし続けない）。
  規則自体にも「無効・不通なら存在しないツールを探さず代替で完遂」を含める。

### 6.42 第12段階 NVD / Terraform Registry / zbMATH（§5.25・明示指定のみ・v0.39.0）

**25 の候補 API とホスト 20 件の robots.txt を実測した（2026-11-03・本機）。採用 2・条件付き 1・却下 22。**
受け入れ規則は §6.5〜§6.10 と同じ（検索できる公認 API・利用条件が明確・既存と重複しない・8 秒の締切に収まる・
領域は科学とプログラミング）。

- **nvd**（採用）: `/rest/json/cves/2.0?keywordSearch=` は 200・**0.62 / 0.81 / 0.86 秒**（初回だけ 5.12 秒）。
  osv は**パッケージ名か CVE-/GHSA- 等の ID**しか受けないので、「脆弱性クラス（sql injection 等）」で引く経路が
  無かったのが差分。英語の説明文・CVSS（v3.1 → v3.0 → v2 の順）・参照件数を引用にする。
  説明文が無い行は `metadata_only`。**無認証は 5 req/30s**（公表値・6 秒 sleep 推奨）なので既定 6.0 秒、
  `FREEAGENT_NVD_API_KEY`（ヘッダ `apiKey`）があると 50 req/30s → 0.6 秒。robots.txt は 404（制限なし）。
  ToU は 17 USC のパブリックドメインで、帰属表示
  「This product uses the NVD API but is not endorsed or certified by the NVD」を要求する。
- **terraform**（採用）: `/v1/modules/search?q=` は**公式 API 文書に明記**。200・**0.34〜0.53 秒**。
  `namespace/name/provider`・説明・DL 数・GitHub source・版が揃う。説明は公開者の自己申告なので
  `summary_kind=registry_description`。robots は `User-agent: *` の Disallow が空。
  **レートの公表値が無い**ので npm と同じ「自制」型で 1 req/s（`FREEAGENT_TERRAFORM_INTERVAL`）。
- **zbmath**（条件付き）: `/v1/document/_search?search_string=` は 200・**1.26〜2.32 秒**。
  **抄録は返らない**（`editorial_contributions` は "unavailable due to conflicting licenses" が多く、
  レビュー本文がある行だけ `summary_kind=editorial_review`、それ以外は `structured_metadata` + `metadata_only`）。
  素の語は緩い OR になる（実測: "scaling laws of large language models" で無関係な 3 件）ので、
  `_literal_search` で**各語を引用して AND** に組み直す（"large language" AND "scaling" で 7 件・先頭は関連論文）。
  **日本語だけの問いは 404** なので CJK は HTTP を出さない。T&C は同意が前提（FIZ Karlsruhe・1 年契約・
  データは CC BY-SA 4.0・帰属表示と項目ごとの license 遵守）なので、`FREEAGENT_ZBMATH_ACK` の申告が
  無ければ HTTP を出さず規約 URL を案内する（§6.7 の「キーが前提のソース」と同じ型。ただし**同意そのものは
  サーバーが代行しない**）。robots.txt は 404。

**同じ回で実測して落とした候補**（再確認なしに登録しない）:

| 候補 | 実測 | 判定 |
|---|---|---|
| Discourse（discuss.python.org / users.rust-lang.org） | 200 / **0.83・0.93 秒** / posts 50・本文あり | 却下（robots `User-agent: *` が **`/search` を Disallow**） |
| Hoogle | 200 / 0.64 秒 / docs あり | 却下（robots **`/*?hoogle=`**） |
| Rosetta Code | 200 / 0.75 秒 | 却下（robots **`/w/` と `/*?action=`**） |
| GitLab | 200 / 2.36 秒 | 却下（robots **`/api/v*`**） |
| Open Library | 200 / 1.83 秒 | 却下（robots `/search`・領域も書籍） |
| Dryad | 200 / 0.57 秒 | 却下（robots `/search`・Zenodo/DataCite と重複） |
| OpenML | 200 / 1.76 秒 | 却下（名前一致のみ・キーワード検索 API 無し） |
| CIRCL CVE | 200 / 1.89 秒 | 却下（vendor/product パスのみ・NVD/OSV と重複） |
| MS Learn 検索 | 200 / 1.08 秒 / 30 件・description あり | 却下（**非公開の内部 API**・規約 33 の Zenn と同じ型） |
| Sourcegraph stream | 200 / 2.55 秒 / SSE | 却下（非公開の内部 API・本文が返る保証なし） |
| searchcode | **404**（API 廃止）+ robots `/*?q=` | 却下 |
| CDS（CERN） | 200 だが **Anubis のボット壁 HTML** | 却下 |
| HepData | Cloudflare の壁・`/api/search` は 404 | 却下 |
| scholar.archive.org | 0.85 秒で検証ページ | 却下 |
| fatcat | **20 秒タイムアウト** | 却下 |
| grep.app | **429** 即時 | 却下（規約 33 の既判定どおり） |
| lore.kernel.org | 6.94 秒（Atom）・robots が **403** | 却下（遅い＋許諾を確認できない） |
| Semantic Scholar | **429**（再現 3 回目） | 保留継続（キー運用のみ・§6.5） |
| Google Books | **429**（共有プロジェクトの日次クォータ枯渇） | 却下 |
| ConceptNet | **502** + robots `Disallow: /` | 却下 |

- **既判定の保留は再測定していない**（Stack Exchange / CORE / J-STAGE / CiNii / HAL / NDL。§6.5 / §6.6 / §6.40）。
- **再検討条件**: Discourse は「公式文書つき documented endpoint」の例外（MDN の型・§6.27 の注記）を適用するかが
  方針判断。zbMATH の抄録が要る場合は既定ソースの crossref で DOI を引く方が確実。
- 回帰: `tests/test_knowledge_stage12.py`（27 件。登録・間隔・`budget_key`・CJK と同意のゲート・引用の形・
  CVSS の版優先・`metadata_only`）。stdio probe の実測は nvd 0.85 秒 / terraform 0.40 秒 / zbmath 1.16 秒。
  `tools/list` は **22,463 → 23,110 文字（+647・+2.9%）**、ツール数は 13 のまま。

### 6.43 説明本文の列挙の追従とテストの資源閉鎖（v0.40.1）

- `freeagent_lookup` の本文（`description`）の追加ソース列挙は `sources` 引数の説明と同じ契約で
  **在庫の全部を名指しする**（規約 5・20。v0.36.1 は引数側だけを固定していた）。
  v0.40.0 の監査で本文列挙が 17/24（openreview / cinii / terraform / nvd / zbmath / mdn / devdocs の
  7 名が本文に無い）だったのを追記し、`tools/list` は **23,110 → 23,227 文字（+117・+0.5%）**、
  ツール数は 13 のまま。回帰は `tests/test_audit_v0401.py`（本文に `KB_BACKENDS` の全部が出る）。
- 同じ監査で見つかったテストの資源閉鎖（tracemalloc で特定した未クローズの utf-8 ファイル 3 件）を
  修正した: `tests/test_docs_provider_table.py` の `SPEC` 読み込みを with 化（1 件）、
  `tests/test_state_v0250.py` の `os._exit` 試験は `holder.wait` を `communicate` に替えて
  残余の読み取りとクローズまで済ませる（パイプ 2 件）。`tests/test_concurrency_regressions.py` の
  cleanup にも同じ型の明示クローズを足す。
- 同じ tracemalloc 実測で `test_state_v0250.py` の排他ロック試験が固定待ち（0.6 秒）のために
  負荷で子の起動が遅れると偽失敗になる型（子がまだ取っていない状態で親が試して二重取得に見える）が
  見えたので、子がロックを取った印（`held` の行）を待つ確定的な同期に替えた。

### 6.44 監査修正: devdocs の doc 配線・schema 欠落・空応答会計・品質スコア（v0.40.3）

監査（2026-11-11・traces 1,778 行と model_stats 37 モデルの実測）で見つかった 4 型を直した。

- **devdocs の `doc` 引数が未配線だった**: `sources/devdocs.py` の backend は `opts.get("doc")` を読むが、
  `knowledge_lookup` / `tool_lookup` / `tool_grounded` のどこにも `doc` が無く、README と description に
  書かれた `doc="python~3.14"` 指定が捨てられて docs.json の一覧検索になっていた（実測で再現）。
  3 経路に `doc` を通し、両ツールの schema に宣言した。
- **ハンドラが読む引数が schema に無かった**: `consult.basis`（2 段査読・v0.33.0）、
  `grounded.github_kind` / `grounded.exclude`、`agent.exclude`、`map.reduce_max_tokens` / `map.system`。
  `tools/list` は **23,227 → 24,106 文字（+879）**、ツール数は 13 のまま。
- **空応答の引き上げ再試行が例外を握り潰していた**: 再試行の 429・環境障害を「空応答（モデルの成績）」
  に潰して observe_call に流していた（規約 21 違反）。再試行の失敗は種別をそのまま返し、環境障害は
  打ち切る・429 はクールダウンへ記録する。空応答の本文には `finish_reason`（length 枯渇）と
  再試行後の上限を添える。再試行失敗の文は「空応答」で始めない（classify_error が語を先に見るため、
  429 を含む文を no_output に誤分類させる）。あわせて `_diag_advice` の空応答案内を実態
  （既定の引き上げ 512→2048 でも空になるモデルがある）に合わせた。
- **`_kind_quality` の失敗二重減点を撤去**: 成功比（分子が既に失敗を含まない）にさらに
  `(1 - 失敗率)` を掛けていたため失敗率が 2 乗で効き、本番 stats で勝率 50% のモデルが
  実質 1 勝 3 敗相当に沈んでいた（`zai/glm-4.5-flash`: ok=2/n=4 → _rank_score 0.4328＜未観測 0.5722）。
  追加減点はハード失敗だけに留め、空応答（本番失敗の 80.4%＝438/545 件）は 1 回の減点にした。
- **説明文の不整合**: `deliberation` の誤記 `ask_*`（実名は `ask-*`・規約 23）を 2 箇所、
  `grounded` の `sources` 説明の「question は英語の語」（`search_query` の誤り）3 箇所と
  中国語語彙「故事的リンク投稿」を修正。`harness` の案内文のプロバイダ列挙を 6 社固定から
  実装参照（`PROVIDER_ORDER`）に変えた。

回帰は `tests/test_fix_v0403.py`（14 件）。

### 6.45 改良: 遅延カタログ対応・kind別バイアス（既定 off）・再試行の精緻化・記録のローテーション（v0.41.0）

実運用の実測（traces 1,778 行・`measure_adoption` 50 セッション）から出た 4 件の改良。

- **遅延カタログ先頭の凝縮**: Hermes はツール一覧の説明を先頭 100 字前後で切り詰める（実測:
  `【常用】2 段…` のように空白の直後で切れ、用途と競合名が一覧から読めない）。
  `_dense_head` が**頭 140 字だけ**和文に隣接する ASCII 空白を落とす（「2 段」→「2段」）。
  圧縮で後ろの語が前に滑るので**不動点まで繰り返す**（1 回だと fanout の「panel。」が残った＝実測）。
  140 字の外は README と同じ表記のまま。
- **`FREEAGENT_RANK_KIND_BIAS`（既定 off）**: on にすると自動選抜が**同じ kind の観測**の失敗率
  （空応答 0.3 重み・ハード失敗 0.5 重み・上限 0.30・観測 3 件未満は効かない）を選抜順位から引く。
  他 kind の成績は参照しない（本番実測: 失敗の 80.4% が空応答で、短答の `eval` で好成績の思考モデルが
  長答の `consult` でも選ばれ続けていた）。off では `_rank_score` を 1 ミリも変えない
  （v0.27.0 の遅延項と同じ「既定 off」の型。`_rank_score` のシグネチャは変えず、
  テストが差し替えるモックを壊さない）。
- **空応答の引き上げ再試行は「length 枯渇（または不明）」のときだけ**: `finish_reason` が
  stop / content_filter 等の確定値で本文が空のときは再試行せず次の候補へ回す
  （再試行 1 回ぶんの待ちと枠を節約する。本番の空応答は大半がこの型）。
- **記録のローテーション**: `freeagent_diagnose` は `traces.jsonl.1` も併読する
  （旧実装は main のみで、5MB ローテーションの直後に窓が突然空になった）。
  `admission.jsonl` は `FREEAGENT_ADMIT_MAX_BYTES`（既定 5MB）で `.1` へ退避し、
  読みは**末尾だけ**をメモリに載せる（旧実装は `readlines()` で全行展開）。
- **監査道具（skill 側）**: v0.40.3 の findings を検出器にした `schema_drift.py`
  （ハンドラ引数と schema の照合・README のソース数の主張・環境変数表の網羅）を
  `audit_probes` の #11〜#13 に入れ、skill 側 `test_audit_tools.py` に 5 件の回帰を足した。
  `apply_proactive.py` の SNIPPET に遅延カタログの導線（tool_search → tool_describe → tool_call）を追記。

実測: `tools/list` は **24,106 → 24,520 文字（+414）**、ツール数は 13 のまま。
回帰は `tests/test_improve_v0410.py`（12 件）。

### 6.46 表示の切り出し（`rendering.py`・v0.42.0）

§8 の `_render_*` 本体（13 関数＋ `_dropped_lines` ＋ `_render_body`）を `rendering.py` へ機械的に
切り出した（`references/module-split.md` の型）。**`render` と `_RENDERERS` はテストが差し替える名前
なので server.py に残し**、移動先からは `S.render` / `S._RENDERERS` で参照させる
（共有ヘルパー `as_str` / `truncate` / `_dumps` ほかも `S.` 経由）。
server.py 側は `globals().update(rendering.EXPORTS)` で旧名の互換を保つ
（テストは `server._render_body` 等を直接参照するため）。`python server.py` / `runpy.run_path`
の直接実行は変わらない（互換シムが `main()` を渡す）。

**golden baseline**: 切り出し前後で `render(name, data)` を 13 ツール × 3 形（空 dict・エラー・
代表キー入り）＝39 サンプルで**バイト一致**（規約 75 の「空 dict でも落ちない」も含む）。
検証: unittest 1,253 件 OK / smoke_stdio・smoke_http・check_offline・直接実行の initialize /
tools/list。`tools/list` は **24,520 文字のまま**（ツール定義に触れていない）。

### 6.47 診断の測定精度（v0.42.1）

**記録**（§2.3 `trace_call`）: 1 行に `finish_reason` / `max_tokens` / `retries` を足した。
実測では v0.42.0 までの traces で**空応答 438 件すべてが `tokens` 空・`finish_reason` 列なし**で、
「思考トークンで予算を使い切った（`length`）」のか「`stop` で本文が空」なのかを後から
切り分けられなかった。空応答の失敗行は**引き上げ後の max_tokens** と再試行回数を残す。

**集計**（§6.38 `tool_diagnose`）: `tool` か `run` を持つ行を**本番**、持たない行を**ベンチ直呼び**
（`scripts/measure_quality.py` などの eval/probe）として `totals_by_channel` に分ける。
実測: 30 日の窓 1,780 行のうち本番 39 行・ベンチ 1,741 行で、混ぜた失敗率は本番の実力を表さなかった。
`advice` の根拠は本番が `FREEAGENT_DIAG_PROD_MIN`（既定 10）件以上なら**本番だけ**
（`advice_channel` にどちらを使ったかを出す）。`by_finish_reason` を別枠で数え、
`run` 欠落の注記は**本番の行だけ**を数える（ベンチ行はもともと `run` を持たない）。

**検証**: `tests/test_diag_v0421.py` 9 件（列の記録・チャネル分離・advice の根拠切替・
`finish_reason` 集計・表示）+ 既存 1,253 件。`tools/list` は 24,520 文字のまま。

### 6.48 合意度・参加者・置換の数え方（v0.42.2）

**合意度**（§1 `agreement_detail`）: 回答の型を見て数え方を変える。**短答**（1 行・正規化後 24 文字
以下・句読点なし: `C` / `29` / `1/216` / `**1.414**`）は**完全一致**で票を数え、`agreement_source="exact"`
と `agreement_votes` を返す。**長文**（複数行・句読点あり・24 文字超）は従来の表層類似度で
`agreement_source="similarity"`（票は返さない）。実測（20 問 × 4 択・71 票）では、旧実装の
`agreement` は実票の多数派シェアとの**平均絶対差 0.500**、全会一致 7 問でも 0.167〜1.000 だった。

**参加者**（§1 `participants_of`）: `{requested, answered, dropped:[{model, reason}]}` を返す。
`reason` は `cooling` / `busy` / `empty` / `timeout` / `error` / `not_reached` に分類する。
content は「回答 3/4 体」と落ちた理由の内訳を出す（黙って減らさない）。

**置換**（§1 `substitutions_of`）: `{count, ratio, models:[{requested, served_by, n}]}`。
冷却・枠待ちでサーバーが代替へ回ると `served_by` が要求と変わる。実測では 16 モデルの fanout で
6/16（37.5%）、正答率の測定で 14/40（35%）、直後の冷却中は 6/6（100%）が代替だった
（冷却が無ければ 1/71 = 1%）。content は「うち N 件は別モデルが回答（solar×2）」を出す。

**`map` の時間**（issue #9）: `wall_s` / `sequential_estimate_s` / `speedup`（`reduce` 時は
`reduce_s`）を返す。実測: 12 件で 6.3 秒・逐次 24.1 秒（3.8 倍）。

**検証**: `tests/test_metrics_v0422.py` 13 件（短答/長文の判定・票の数え方・落ちた理由の分類・
置換の集計・content の表示・`map` の時間列）+ 既存 1,262 件。`tools/list` は 24,520 文字のまま。

### 6.49 予算超過の検出と確信度の扱い（v0.42.3）

**予算超過**（issue #8・§6.38 `_diag_budget`）: `max_tokens` を 1.2 倍超で返した行を
`served_by` ごとに数え、2 件以上あるモデルを `budget.models`（`n` / `max_ratio` / `mean_ratio`）に
出す。注記にも 1 行出し、`content` は「⚠️ … が max_tokens の N 倍まで返しています（M 件・予算超過）」。
実測では 64 指定で 931 字を返すモデルがあり、同じ条件で 5/5 が逸脱した（＝予算での出力長制御が
静かに失敗する）。しきい値を割合にしてあるのは、提供元が独自の上限を持つ場合に
「予算 64・実消費 232」のような行を取りこぼさないため。

**確信度**（issue #5）: `confidence` は**モデルの自己申告**で、正誤に較正されていない
（実測: 20 問 × 4 択で正解 99.7 / 誤答 100.0、全 20 問が 97.5〜100.0）。したがって順位付けには
使わず、`confidence_source="self_report"` を明示し、**確信度 90 以上 かつ 合意度 0.5 未満**の
矛盾だけを `confidence_warning` として `content` に警告する（確信度と票の割れが同時に起きるのは
較正が崩れている兆候で、そこだけは情報になる）。

**検証**: `tests/test_budget_conf_v0423.py` 8 件（比の計算・2 件未満は出さない・欠損行の扱い・
警告の条件・`diagnose` の配線・content の表示）+ 既存 1,275 件。`tools/list` は 24,520 文字のまま。

### 6.50 予算超過を統計と選抜へ（v0.42.4）

**記録**（§2.2 `_stats_apply`）: kind 行に `over_budget` を足した。`max_tokens` と
`tokens.completion` の比が 1.2 を超えた呼び出しを 1 回として数え、**成功・失敗とは独立**に
積む（超過した成功を失敗に落とすと二重減点になるため、品質 `ok` は変えない）。

**選抜**（§2.5 `_budget_penalty`）: `FREEAGENT_RANK_BUDGET=1` で、観測のうち超過した割合を
品質点から引く（上限 0.20・観測 2 件未満は無効）。**既定 off では `_rank_score` の値を 1 ミリも
変えない**（v0.27.0 の遅延項・v0.41.0 の kind バイアスと同じ「静かに既定を変えない」型）。

**診断**（§6.38）: 失敗の主因が空応答のとき、`budget.models` があれば助言に
「さらに <model> が max_tokens の N 倍まで返しており…`FREEAGENT_RANK_BUDGET=1` で降格できます」を
足し、`advice.check` に環境変数を並べる。

**検証**: `tests/test_budget_rank_v0424.py` 8 件（列の記録・独立カウント・判定・既定 off の不変・
比率と上限・最小観測数・順位の逆転・助言の名指し）+ 既存 1,283 件。`tools/list` は 24,520 文字のまま。

### 6.51 `FREEAGENT_RANK_BUDGET` の判断と #8 の前提の訂正（v0.42.5）

**実測**（traces 2,288 行・本番＋実験）:

| 項目 | 値 |
|---|---|
| `max_tokens >= 512` の行 | 63（fanout 43 / debate 11 / panel 7 / consult 2） |
| 実効予算で 1.2 倍を超えた行 | **0** |
| `budget.models`（2 件以上のモデル） | **0** |

**訂正**: 実験2で観測した「`max_tokens=64` 指定で 931 字を返したモデル」は、モデルが予算を
無視したのではなく、**サーバー自身の空応答リトライ**（`_EMPTY_TOKEN_FLOOR` 512 まで引き上げ）で
予算が 64 → 512 になった結果だった。traces の `max_tokens` は**その試行の実効値**を記録している
（v0.42.1）ため、実効値で比べると超過は出ない。

**結論**: `FREEAGENT_RANK_BUDGET` は**既定 off のまま据え置く**。降格の根拠（実効予算を超えて
返すモデル）が実測で 0 件のため。将来これが出た場合に備えて検出器と降格は残し、
`diagnose` の注記には「実効予算で比較した・検査行数・超過 0 件」を出す（黙って 0 件にしない）。

### 6.52 確信度の較正（v0.42.6・6.49 の続き）

確信度は自己申告で正誤に較正されていない（実測: 正解 99.7 / 誤答 100.0）。真の正誤ラベルは
無いので、**討論で立場を変えた**ことを誤答の代理ラベルとして使う（変えた＝直前の答えを自分で
取り下げた、とみなす）。**代理ラベルなので「誤答率」とは呼ばず、割合だけを返す**
（`confidence_calibration.note` にも明記する）。

**記録**: `consult(debate_depth="deep")` の各参加者について、**初回**の `confidence` と
`debate_summary.participants[].changed` を 1 件ずつ `confidence_calibration.json` に足す
（読んで足して原子置換・`_file_lock`）。帯は 90-100 / 70-89 / 50-69 / 0-49（`confidence_bucket`）。

**表示**: 返り値の `confidence_calibration.buckets` は `{n, flipped, flip_rate}`。
高確信度の帯で覆る割合が 3 割以上（n>=5）なら `_calibration_warning` が警告文を返す
（現状は警告文を `consult` の content には出しておらず、値の提供まで。閾値は固定で、
データが貯まってから配線する）。

**限界**: 討論を実行した分だけが貯まる（`debate_depth="normal"` では増えない）。「立場を変えた」
は**間違いの証明ではない**（より良い表現に変えただけのこともある）。したがって
`FREEAGENT_RANK_*` の重みには使わない。

**検証**: `tests/test_calibration_v0426.py` 8 件（帯の境界・加算・不正入力の無視・集計・
参照フィルタ・代理ラベルの明記・警告の閾値）。実機でも deep 討論 1 回で
`50-69: 1/1 flipped`・`0-49: 1/1 flipped` が記録されることを確認。

### 6.53 決定論ツールの切り出し（v0.42.7）

`server.py` の §7 から 2 ブロックを機械的に切り出した（`references/module-split.md` の型）:

| 移動先 | 内容 | 行数 |
|---|---|---|
| `admission.py` | `admit`（定数・`_admit_*`・`tool_admit`・`_render_admit`） | 約 400 |
| `diagnostics.py` | `diagnose`（`DIAG_*` / `_diag_*` / `_is_over_budget` / `tool_diagnose`） | 約 380 |

**server.py に残したもの**: `TOOLS`（481 行）、`HANDLERS`、記述の組み立て（`_dense_head` /
`_desc_assemble`）、`_ADMIT_MAX_BYTES`。前 2 つはテストが `patch.object(S, ...)` で差し替え、
最後の 1 つは**直接代入**（`S._ADMIT_MAX_BYTES = 10`）で強制ローテーションを起こすため、
移動先に置くと差し替えが届かない（実測: 最初の切り出しで
`test_rotation_moves_the_log_and_reads_both` が落ちた）。

**参照の向き**: 移動先は `from . import server as S` して `S.<name>` で呼ぶ。切り出し時に
「テストが差し替える名前（`patch.object` / `patch.dict` / `setattr` / **直接代入**）」を cross 集合に
強制加入させ、ローカル定義があっても `S.` 前置にする。標準ライブラリ名は除外する
（`patch.object(S, "os", ...)` を拾って `S.os.path` に化けた実測があるため）。

**検証**: unittest 1,302 件 OK（切り出し前と同一）／`tools/list` は 25,326 文字のまま／
`compileall` ／`check_integrity`（version=0.42.7）／smoke 3 種。`server.py` は 10,336 → **9,569 行**。

### 6.54 知識バックエンドの切り出し（v0.42.8）

§5（知識バックエンド・1,311 行 / トップレベル 72 名前）を `knowledge.py` へ移した。
`server.py` は 9,569 → **8,265 行**。

**境界の引き方**: §5.99「ソース実装の読み込み」
（`from . import sources as _kb_sources` / `globals().update(_kb_sources.EXPORTS)` /
`KB_BACKENDS.update(...)` / `SOURCES = tuple(...)`）は **server.py に残した**。ここは
`server.kb_wikipedia` 等の互換名を作る場所で、移動先に置くと互換名が移動先の名前空間にしか
入らない（テストは `patch.object(server, "kb_wikipedia")` で差し替えるため届かなくなる）。
`KB_BACKENDS` の dict は同一オブジェクトを共有するので `patch.dict` は移動後も効く。

**切り出し器の不具合 2 件（実測で踏んだ）**:
1. `def kb_http(...)` のように**force 対象の名前を定義している行**まで `S.` 前置してしまい
   `def S.kb_http(` で SyntaxError。→ 直前が `def` / `class` なら前置しない。
2. `_KA_POOL_MAX = _env_int(...)` の**左辺**を前置して `S._KA_POOL_MAX = ...` に化け、
   `EXPORTS` 参照時に NameError。→ 行頭が名前 + `=` / `:` なら前置しない。

**検証**: unittest 1,302 件 OK（移動前と同一）／`tools/list` 25,326 文字のまま／
Wikipedia の実検索が通る（`International Space Station`・2 件・0.8 秒・`render` 正常）／
`compileall` / `check_integrity`（version=0.42.8）/ smoke 3 種。

### 6.55 モデル一覧の切り出し（v0.42.9）

§3.3（一覧の取得・並列・締め切り・プロセス間キャッシュ）と §3.2（チャット向け選別・既定モデル）の
**454 行 / 32 名前**を `catalog.py` へ移した。`server.py` は 8,265 → **7,821 行**。

**`--keep` を使った初めての例**: `_CATALOG_DISK_MTIME` は
`tests/test_catalog_cache.py` が**直接代入**（`S._CATALOG_DISK_MTIME = ...`）で差し替えるため
server.py に残し、移動先からは `S._CATALOG_DISK_MTIME` で読む。定義そのもの（
`_CATALOG_DISK_MTIME: float | None = None`）も server.py に置く。

**切り出し器の不具合 1 件（実測で踏んだ）**: `global _CATALOG_DISK_MTIME` の行が
`global S._CATALOG_DISK_MTIME` に化けて SyntaxError。`global` / `nonlocal` 行は前置しない、
という規則を足した。さらに keep 名の処理順を「`global` から名前を落とす → `S.` 前置」に直した
（逆順だと名前が `S.X` になって `global` 行と一致しない）。

**検証**: unittest 1,302 件 OK（移動前と同一）／`all_models()` 1,233 件・`default_model()` が
`nous/meituan/longcat-2.5:free`／`tools/list` 25,326 文字のまま／`compileall` /
`check_integrity`（version=0.42.9）/ smoke 3 種。

### 6.56 永続ストアの切り出し（v0.43.0）

`server.py` の §2（永続ストア）と §3.6/§3.7（選抜・分類）から 3 ブロックを移した。合計 **1,216 行**、
`server.py` は 7,821 → **6,641 行**。

| 移動先 | 内容 | 行数 | keep（server.py に残す） |
|---|---|---|---|
| `stats.py` | §2.2 品質統計・減衰・順位付け（`rank_models` / `diverse_order` ほか） | 454 | `_STATS` / `_STATS_LOADED` / `_STATS_MTIME` / `RANK_BUDGET` |
| `routing.py` | §3.6 選抜ストラテジ・§3.7 タスク分類カスケード（`select_models` ほか） | 304 | なし |
| `thoughts.py` | §2.6/§2.7 思考台帳（改訂・分岐・仮説） | 458 | `_THOUGHTS_LOADED` |

**新しい落とし穴（実測で 1 回落ちた）**: 先に `stats.py` を切り出すと、server.py 側では
`diverse_order` などが `globals().update(stats.EXPORTS)` でしか存在しない＝**AST の top-level 名に
見えない**。その状態で次の区画を切り出すと cross 集合に入らず裸参照のまま残り、
`select_models` が `NameError: diverse_order` で落ちる（20 件が同時に ERROR）。
→ `split_module.py` を「既存の `globals().update(_<mod>.EXPORTS)` の先を読み、`EXPORTS` のキーも
top 名に加える」よう直し、事後修復用に `fix_cross_names.py`（裸参照を `S.` に直す）を用意した。
同じ検査で `knowledge.py` の `kb_arxiv` 等 6 名も裸参照と判明したので、あわせて `S.` 参照にした
（`patch.object(server, "kb_arxiv")` が移動後も効くようになる）。

**検証**: unittest 1,302 件 OK／`tools/list` 25,326 文字のまま／実検索 2 ソース
（wikipedia・arxiv 各 2 件・`render` 正常）／`model_quality` が 0.94 を返す／`compileall` /
`check_integrity`（version=0.43.0）/ smoke 3 種。

### 6.57 クールダウン・認証・トレース・セッションの切り出し（v0.43.1）

§2 の残り 4 ブロック（**539 行**）を 2 モジュールへ移した。`server.py` は 6,641 → **6,128 行**。

| 移動先 | 内容 | 行数 | keep |
|---|---|---|---|
| `stores.py` | §2.1 クールダウン（`note_cooldown` / `is_cooling` / `_parse_retry_after`）と §2.5 認証の記憶 | 281 | `_COOLDOWN_LOADED` / `_COOLDOWN_MTIME` / `_AUTH_LOADED` |
| `sessions.py` | §2.3.1 呼び出し ID・`trace_call`・§2.4 相談セッション | 258 | `_SESSIONS_LOADED` |

**新しい落とし穴（実測で 15 件が落ちた）**: `ast` の `node.lineno` は Python 3.8+ では
**`def` 行**を指す（デコレータ行ではない）。旧版の切り出し器は `node.lineno` から切り出していたため、
`@contextlib.contextmanager` が落ちて `run_scope` が素の generator になり、
「context manager ではない」で 15 件が ERROR/FAIL した。→ `min(lineno, *decorator_lineno)` から
切り出すよう修正。あわせて `fa_deco_audit.py`（git 履歴の親 server.py と突き合わせて
デコレータ欠落を検出）を用意し、**過去に切り出した 14 モジュールも総点検**して欠落 0 件を確認した。

**検証**: unittest 1,302 件 OK／`with S.run_scope(...)` が動く（`current_run` / `current_tool`）／
`tools/list` 25,326 文字のまま／`compileall` / `check_integrity`（version=0.43.1）/ smoke 3 種。

### 6.58 サブ LLM 呼び出し層の切り出し（v0.44.0）

`server.py` から **1,628 行**を 3 モジュールへ移した。`server.py` は 6,128 → **4,549 行**。

| 移動先 | 内容 | 行数 |
|---|---|---|
| `quota.py` | §3.4 提供元別ゲート（`_ProviderGate` / `provider_slot_cap`）と §3.5 クォータ窓（予約・精算・報告） | 565 |
| `caller.py` | §4 の呼び出し本体（`scrub_secrets` / `_call_once` / `_call_model_uncached` / 進捗 / 合流 / `Deadline`） | 741 |
| `parallel.py` | §4.0 要求単位のキャンセルと §4.1 公平な共有スケジューラ（`run_parallel` / `ask_many` / `ask_map`） | 322 |

`call_model` はテストが**直接代入**で差し替えるので server.py に残す（`--keep call_model`）。

**切り出し器の不具合 3 件（実測）**:
1. **keep 名を「定義行だけ消す」実装では足りない** — `def call_model(` の行が `S.` 前置されて
   `def S.call_model(` で SyntaxError。keep 名は**ノードごと移動しない**ようにした。
2. **keep 名の初期化式が移動先の関数を呼ぶ** — `_QUOTA_LIMITS = _parse_quota_limits(...)` が
   `NameError`。keep の定義は `globals().update(EXPORTS)` の**後**に置く。
3. **標準ライブラリ名でもテストが差し替えるなら `S.` 前置が要る** — `patch.object(S, "time", ...)` を
   効かせるため `time` を前置する必要がある一方、`patch.dict(S.os.environ, ...)` を拾うと
   `S.os.path` に化ける。差し替えの種類（`patch.object`/`setattr`/直接代入 = hard、
   `patch.dict` = soft）を分け、**hard は標準ライブラリ名でも前置 / soft は除外**にした
   （実測: これで Deadline 系 10 件が直った）。
4. **モジュール直下の行では自分の名前を `S.` にしない** — 読み込み順で `AttributeError`。

**`check_integrity.py` の修正**: `inspect.getsource(S)` だけを見ていたため、HTTP の
`(connect, read)` タイムアウトが分割先へ移ると「見当たりません」で落ちた（実測 1 件）。
パッケージ内の全モジュールを連結して検査するようにした。

**検証**: unittest 1,302 件 OK／実呼び出し（`freeagent_ask` が `2` を返し tokens 17/2）／
`tools/list` 25,326 文字のまま／`compileall` / `check_integrity`（version=0.44.0）/ smoke 3 種。

### 6.59 ツール実装本体の切り出し（v0.45.0）

`server.py` から **1,557 行**を 2 モジュールへ移した。`server.py` は 4,549 → **3,006 行**。

| 移動先 | 内容 | 行数 |
|---|---|---|
| `answers.py` | §6.11 `tool_grounded` / `tool_map` / `tool_consult` / `tool_agent` / `tool_delegate` と引用の認定（`_cited_numbers` / `_evidence_block`） | 776 |
| `think_tools.py` | §6.9/§6.10 `tool_think` の実装（`_thought_apply_ops` / `_plan_merge` / 検証・閲覧・代替案） | 781 |

`HANDLERS` は server.py に残したまま、13 ツールすべての実体が `EXPORTS` 経由で解決される
（`handlers=13` を実測）。移動先の相互参照（`answers.py` が `think_tools.py` を、逆も）は
`S.` 属性参照で行うため、循環 import にならない。

**検証**: unittest 1,302 件 OK／実呼び出しで `freeagent_think` が `session_id` を返し
（`render` 142 文字）、`freeagent_grounded` が answers 2 件・citations 12 件・`render` 1,730 文字を
返す／`tools/list` 25,326 文字のまま／`compileall` / `check_integrity`（version=0.45.0）/ smoke 3 種。

### 6.60 ツール実装の前半とプロバイダ仕様の切り出し（v0.46.0）

**969 行**を 2 モジュールへ移した。`server.py` は 3,006 → **2,051 行**。

| 移動先 | 内容 | 行数 |
|---|---|---|
| `tools_core.py` | §6 前半（`CONSULT_SYSTEM` ほかのプロンプト・`parse_labeled` / `parse_review` / `parse_verdict` の解析・`tool_models` / `tool_ask` / `tool_fanout` / `tool_panel`・§6.12 MoA の統合） | 779 |
| `provider_specs.py` | §3 プロバイダの仕様（18 社）とモデル参照の正規化 | 190 |

`provider_specs` の `_CATALOG_DISK_MTIME` はテストが直接代入で差し替えるので server.py に残した
（`--keep`）。

**検証**: unittest 1,302 件 OK／実呼び出しで `freeagent_panel` が 2 体回答・
`participants {requested 2, answered 2, dropped []}`、`freeagent_fanout` が 1 件成功・
`wall 0.831s / 倍率 0.96`・`render` 正常／`PROVIDER_SPECS` 18 社・`HANDLERS` 13／
`tools/list` 25,326 文字のまま／`compileall` / `check_integrity`（version=0.46.0）/ smoke 3 種。

### 6.61 多数派シェアと probe の予算遵守（v0.47.0・issue #5 案3 / #8 案2）

**多数派シェア**（#5 の案3）: `confidence` は自己申告で正誤に較正されていない（v0.42.3 で
`confidence_source="self_report"` と明示済み）。代わりに**票の割れ**を代理に使う。
`consensus_share(texts)` は最大クラスタの人数 / 参加者数を返す:

- 短答（1 行・24 字以下・句読点なし）は `_norm_short` の**完全一致**で数える（v0.42.2 と同じ規約）。
- 長文は表層類似度 `_CONSENSUS_LINK=0.55` 以上を**単連結**でまとめてクラスタ化する。
- 参加者が 2 体未満なら `share=None`（0 と偽らない）。

`agreement_detail` の返り値に `share` / `clusters` を足し、`panel` / `consult` / `grounded` は
`consensus_share` / `consensus_clusters` / `consensus_note` を返す。**既存の `agreement` は不変**。

**probe の予算遵守**（#8 の案2）: `freeagent_models(probe=true)` の各結果に
`budget {asked, effective, completion, chars, respected}` を付け、`query.probe_budget` に
`{checked, not_respected[], note}` を返す。比較対象は**実効の予算**（空応答リトライで
64→512 に引き上げた後の値）で、v0.42.5 の訂正（逸脱はモデルのせいではない）と整合させた。

**分割の衛生**: 機械分割が文字列リテラルの中まで `S.` 前置し、辞書のキーが
`"S.confidence_warning"` になっていた（4 件・値を読む側からは黙って欠落）。
`split_module.py` に「直前が引用符なら前置しない」規則を足し、`tests/test_split_hygiene.py` で
「文字列内の `S.` 前置」「モジュール直下での自分の名前の `S.` 参照」「EXPORTS の解決」を固定した。
同じ検査で `catalog.py` / `stores.py` に残っていた `S._*_MTIME: float | None = None` の
2 行（モジュール直下で server の属性に代入していた）も削除した。

**検証**: unittest **1,317 件 OK**（新規 15 件）／実測: `panel` 3 体が全一致で
`consensus_share 1.0 / clusters 1`、`freeagent_models(probe=true)` が 2 件試行・1 件生存・
`probe_budget {checked 1, not_respected []}`／`tools/list` 25,326 文字のまま／
`compileall` / `check_integrity`（version=0.47.0）/ smoke 3 種。

### 6.62 常駐プロセス生成の硬化（v0.49.0）

常駐配線（Windows）のプロセス生成を監査して見つかった点を塞いだ。稼働中のプロセスに異常は無く
（8790 / 8645 とも 1 プロセスずつ・配備 9 ファイルは生成器の出力とバイト一致）、どれも**次に条件が
揃ったときに無言で壊れる**種類である。

| 点 | 実測 | 対処 |
|---|---|---|
| Python の選定が文字列順 | `python-3.14.7` / `3.14.9` / `3.14.10` を与えると、生成器の `sorted(reverse=True)` も worker VBS の `StrComp` も **3.14.9** を選ぶ | 版番号順（数字の並びを数値で比べる）。生成器は `_python_dir_key`、worker は `NatKey`（桁揃え）で**同じ規則** |
| 残骸フォルダ | `tools\python-3.14.7` は `python.exe` が残り標準ライブラリが無い（起動すると rc=1） | worker は `Lib\os.py`（または `python*.zip`）の無いフォルダを選ばない。コンソールを作れないので実行はせず、ファイルの有無で見る |
| 実行形式でない `python.exe` | テキスト 4 バイトの `python.exe` を窓なしの親から起動すると timeout（20 秒）まで戻らない。常駐テスト 26 件が **97.3 秒 → 1.9 秒** | `_interpreter_ok` は Windows で先頭 2 バイト（`MZ`）を見て、PE でなければ起動しない |
| 見張りタスクの電源設定 | `schtasks /create /sc minute` で登録したタスクは `DisallowStartIfOnBatteries` / `StopIfGoingOnBatteries` が True | XML 定義で登録（`render_task_xml`）。両方 false・`StartWhenAvailable` true・`Repetition` に `Duration` なし・`UserId` を書かない |
| 応答なしを検知しない | 生存確認は `Win32_Process` の有無だけ。待受を受け付けない模擬プロセスは「起動済み」のまま | 毎ティック `WinHttp` で待受ポートを 1 回叩き、`UNRESPONSIVE_STRIKES`（2）回続けて答えなければ WMI の `Terminate` → 起動 |
| 接続確認がログを汚す | 素の `WinHttp` GET は、サーバーに 1 回につき 1 件の `ConnectionResetError` のトレースバックを書かせる（keep-alive の接続を黙って閉じるため） | 確認は `Connection: close` つき（0 件）。サーバーも `handle_error` で切断系 3 種をトレースバックにしない |
| セッション由来の環境変数 | ログオン起動は `.env` から 48 個読むのに、Hermes セッションからの再起動は 25 個（残りは親の環境に既にあった） | launcher が、Hermes の起動した親から来たときだけ、レジストリに無い `FREEAGENT_*` / `HERMES_*` / `TERMINAL_*` / `TMPDIR` と env ファイルの定義名を落とす（再起動後は 48 個・ログオン起動と同じ集合） |

**応答なしの検知の規則**（worker VBS・freeagent / proxy 共通）:

1. WMI で自分のサーバー（**python のプロセスで**、コマンドラインが目印か旧来の形に一致）を探す。
   無ければ起動する（従来どおり）。名前を python に限るのは、目印を自分のコマンドラインに含むだけの
   シェルを「起動済み」「終了対象」に数えないため。
2. 居れば待受ポートへ `GET /` を 1 回送る。**HTTP の応答があれば状態コードに依らず生存**（404 でよい。
   認証やパスに依存させない）。確認の道具（`WinHttp`）が作れないときは生存として扱う（確認できないことを
   理由に落とさない）。
3. 答えなければ連続回数を `unresponsive-<port>.count` に 1 足し、2 未満ならそのまま終わる。起動直後
   （まだ bind していない数秒）に見張りが当たることがあるので、1 回では落とさない。
4. 2 回目で、1 と同じ条件のプロセスを `Terminate` し、2 秒待って起動へ進む。終了させたものが 0 件
   （WMI の失敗・旧来の形だけが居る）なら起動しない（二重起動を作らない）。連続回数は残すので、
   次のティックでもう一度終了を試みる。
5. 答えたティックと、新しく起動するティックで連続回数を消す（前のサーバーの記録を次に持ち越さない）。

タイムアウトは名前解決 2 秒・接続 2 秒・送信 5 秒・受信 10 秒（固まった相手で 1 ティックあたり約 12 秒）。
待受が `0.0.0.0` / `::` のときはループバックを叩く（`probe_host`。`0.0.0.0` へは接続できず、健全な
サーバーを応答なしと誤判定する）。プロキシは `--port <port>` の一致で見分け、`--port` の無い
コマンドラインは Hermes 既定の 8645 とみなす（従来は設定ポートに依らず全プロキシに一致していた。
終了の対象にもなるので、別ポートのプロキシを巻き込まないよう絞った。worker が `--port` を渡す条件も
「8645 以外」に揃えた）。

**VBS の落とし穴 2 つ**（どちらも実測。生成物の文面に理由を残してある）:

- `On Error Resume Next` の下で `If <失敗する式> Then …` を書くと、**条件の評価に失敗しても本体が走る**。
  生存確認でこれを踏むと、死んだサーバーを「起動済み」と数える。値を先に変数へ入れてから比べる
  （`hit = False` → `hit = IsServer(nm, cl)` → `If hit = True Then`）。
- サーバーが開いているログ（`freeagent-autostart.log` / `proxy-service.log`）へ、Windows Script Host から
  追記はできない（`OpenTextFile` が「書き込みできません」で失敗する）。見張りの記録は別ファイル
  （`freeagent-watchdog.log` / `proxy-watchdog.log`）に書く。

**セッション由来の環境変数**: 落とすのは、(a) Hermes が起動した親から来ていて（＝レジストリに無い
`HERMES_*` が環境に 1 つでもある。ログオン起動の環境には `HERMES_*` が無い）、(b) 名前が `FREEAGENT_` /
`HERMES_` / `TERMINAL_` で始まるか、`TMPDIR` か、launcher が読む env ファイルの定義名で、
(c) `HKCU\Environment` と `HKLM\…\Session Manager\Environment` のどちらにも無いもの。
(a) を特定の名前の列挙にしない: 対話端末には `HERMES_SESSION_ID` があるが、コード実行の子プロセスには
無く `HERMES_RPC_TOKEN` などだけがあった（実測。列挙だと後者を素通しする）。(b) に env ファイルの定義名を
入れるのは、接頭辞だけだと `.env` の 48 個のうち 15 個が親の値のまま残ったため（実測）。Windows の設定に登録した値・利用者が素のシェルで設定して起動した値・launcher への
指示（`FREEAGENT_ENV_FILE` / `FREEAGENT_KEEP_SESSION_ENV` / `HERMES_PROXY_LOG` /
`HERMES_PROXY_FORCE_START`）は残す。`run_server.pyw` は**ファイルを読む前に** `os.environ` から落とし
（落とした名前は `.env` / `freeagent.env` の値で埋まる）、`run_proxy.pyw` は子へ渡す環境だけを直す。
レジストリが読めないときは何も落とさない。`FREEAGENT_KEEP_SESSION_ENV=1` で無効にできる。

**触れていないもの**: Linux（`systemd --user`）/ macOS（`launchd`）の配線は Python の選定順だけを
揃えた。応答なしの検知とセッション環境の除去は Windows の worker / launcher だけにある。

**検証**: unittest **1,354 件 OK**（新規 25 件・`tests/test_resident_v0490.py`。Windows では生成した
worker VBS を `cscript` で実際に走らせ、健全なサーバーを落とさない・1 回目は記録だけ・2 回目で終了、
を確かめる）／実機: 一時タスクを XML で登録して電源 2 項目が False・実行結果 0x0 を確認して削除／
`tools/list` は変更なし／`compileall` / `check_integrity`（version=0.49.0）/ smoke 3 種。

### 6.63 Linux 常駐ユニットの `WorkingDirectory` 修正（v0.49.1・issue #10）

実機（LMDE 7 / systemd 257）で `scripts/install_resident.py --write --force --task` を通した検証により、生成された `hermes-freeagent-bind.service` と `hermes-proxy.service` が両方とも `bad-setting` で起動を拒否される不具合（issue #10）が判明した。

| 点 | 実測 | 対処 |
|---|---|---|
| `WorkingDirectory=` の二重引用符 | `WorkingDirectory="/home/..."` に対し `systemd-analyze --user verify` が `WorkingDirectory= path is not absolute`（`bad-setting`）を返し、空白の有無に依らず起動しない | 引数・環境変数用の `_systemd_quote()` と分離し、パス設定専用の `_systemd_path()` を新設（引用符を付けず、空白を `\x20`、`%` を `%%` へ逃がす）。ホスト一致時は相対パス・`~` も絶対パスへ正規化する |
| 既存テストの誤期待値 | `tests/test_resident_posix.py` が `WorkingDirectory="/home/alice smith/..."`（バグそのもの）を期待値にしていた | `WorkingDirectory=/home/alice\x20smith/...` と引用符非混入へ更新。Linux 環境では実物の `systemd-analyze --user verify` で陽性対照（引用符つきが拒否されること）と生成 2 ユニットの通過を検査し、`.github/workflows/ci.yml` の Linux ジョブと `scripts/check_integrity.py`（全 OS）にも同じ検査を入れた |
| `pip install -e .`・`PYTHONPATH=src` 無しでの単体テスト | `AGENTS.md` の手順どおり `python -m unittest discover -s tests` を素で走らせると、子プロセスを起動する 3 ファイル 6 件が `ModuleNotFoundError` で落ちた | `sys.path` 未設定のテスト 17 本に `src` 追加を入れ、子プロセスを起動する 3 本の `env` にも `PYTHONPATH` を引き継ぐよう揃えた |

あわせて実機運用で確認された 2 点（Nous Portal 未認証時は `run_proxy.py` が待機して `8645` を開かず `nous` のみ `Connection refused` に見えること、`apply_freeagent_http.sh` 実行後は既存 Hermes プロセスで MCP の Reload または再起動が要ること）を `README.md` に明記した。

**検証**: unittest **1,356 件 OK**（`PYTHONPATH` 無しでも全件通過）／`check_integrity`（version=0.49.1・Linux ユニット引用符検査つき）／`compileall` / `smoke_stdio` / `smoke_http` / `check_offline` / `apply_proactive --check`／CI Linux ランナーでの実 `systemd-analyze --user verify`。

### 6.64 常駐 HTTP と stdio の差・切替の反映（v0.49.2・issue #11）

Linux（LMDE 7 / systemd 257）実機での動作報告から、README の説明を 2 点補った（実装の変更はない）。

| 観測 | 実測 | 文書へ入れたこと |
|---|---|---|
| stdio では推論できない | stdio 接続時の `freeagent_models` は全プロバイダが「キー未設定 → 検索のみ」・Free 候補 0 件。常駐 HTTP では同じ呼び出しが 4 プロバイダ有効・Free 71 件 | Hermes は stdio MCP の子プロセスへ安全な環境変数と設定の `env:` だけを渡すため `.env` のキーは届かない。常駐 HTTP を勧める理由は性能ではなく**推論が成立するか**（README「キーの渡し方」） |
| アプリ再起動では切り替わらない | デスクトップだけ入れ替えても `hermes-gateway.service` は古い PID のまま・stdio 子プロセスが残る（`harness.source=env`・8790 への ESTAB 0） | 接続を持つのは gateway。切替は (a) `Settings → Tools/MCP → Reload`、(b) `systemctl --user restart hermes-gateway.service`、(c) OS 再起動のいずれか。確認は ESTAB 本数・`Transport: HTTP`・`harness.source=header`（README「Linux / macOS で常駐させる」） |
| `nous` の見え方 | `hermes-proxy` 未認証時は 8645 が LISTEN せず `nous` だけ `Connection refused`（v0.49.1 で記載済み） | 変更なし |

### 6.65 既定モデルの鮮度（v0.50.0・issue #12）

Free の在庫は提供元の申告であり、廃止・未有効・アカウント単位の提供終了が混ざる。実測（LMDE 7・
常駐 HTTP）では Free 候補 71 件のうち probe を通すと 63〜64 件になり、`model` 省略の `ask` が
既定（`nvidia/01-ai/yi-large`）で `HTTP 404: Not found for account …` に落ちた。同じ失敗が 3 回続くと
クライアント（Hermes）が MCP サーバーを約 43 秒停止するため、**在庫の鮮度は既定の可用性の問題**になる。

**観測に時刻を持たせる**（`stats.py`）: kind 行に `last_at` / `last_ok_at` / `last_alive_at` /
`last_gone_at` / `last_rate_limited_at` と `gone_reason` を足す。**減衰の対象にしない**（`_decay` は
`_KIND_KEYS` だけを掛ける。時刻を割り引くと意味が壊れる）。`last_alive_at` は「エラー無く応答した」
（空応答を含む）時刻で、`last_ok_at` は成功の時刻。空応答（`no_output`）は**存在の証拠**として扱い、
廃止の記録を打ち消すが成功には数えない。

| 判定 | 規則 | 既定の扱い |
|---|---|---|
| `gone` | `last_gone_at` が `max(last_ok_at, last_alive_at)` より新しく、`FREEAGENT_GONE_TTL_H`（既定 24 時間）以内 | 自動選抜と既定から外す。在庫には残す（`gone_models` に理由・経過・再確認までの秒数） |
| `rate_limited` | 429・クォータ・クールダウン | 在庫に残す。既定の選抜では後回し（既存のクールダウンと同じ） |
| `no_output` | 空応答（`finish_reason=length` 等） | 廃止としない。生存確認では `slow`（残す） |
| 明示指定 | `model` / `models` に書かれた ref | 廃止でも試す（復活の確認）。`selection.notes` に「直近 404/410」を出す |

- **TTL を置く理由**: NVIDIA の「アカウントで提供終了」のような提供元都合の廃止は復活しうる。
  永久に除外すると、戻ったモデルを二度と選ばない。
- **在庫と使用可を分ける**: `freeagent_models` は `free_candidates`（在庫）・`usable_now`
  （クールダウンと廃止を除く）・`gone`（件数）・`gone_models`（`ref` / `reason` / `age_s` /
  `retry_in_s`）を返し、各行に `gone` と `freshness`（`last_ok_at` / `last_gone_at` / `probed_at` /
  `last_ok_age_s` など。記録が無い項目は省略）を付ける。行は既定で伏せ、`include_gone=true` で含める
  （件数は `query.gone_hidden`）。**隠すのではなく理由付きで残す**（規約 8）。
- **`404` の分類**: `HTTP 404` / `410` と、HTTP 状態を伴わない `not found`（5xx・auth 判定の後）は
  `gone`。OpenRouter の `404 page not found`（HTML 本文でモデル情報を含まない）も同じ扱いで、
  **モデル ID の誤入力と区別しない**（どちらも「その ref では呼べない」）。区別が必要なのは
  401/403（`auth`）と 429（`rate_limited`）で、これらは `gone` にしない。
- **生存確認の予算**: `probe_max_tokens` の既定を 16 → **64**（上限 512）へ上げる。16 では思考モデルが
  本文 0 で終わり、利用者には「死んでいる」ように見える（空応答は `slow` として残す扱いは変えない）。
- **`diagnose` の助言**: 失敗の 30% 以上が `gone` のときは `kind=gone` を返し、
  「直近 404/410 は既定から自動で外れる（24 時間で再確認）・ref を固定しているなら
  `FREEAGENT_MODEL_EXCLUDE` で外す」ことを案内する。

**検証**: `tests/test_freshness_v0500.py`（18 件。`_stats_apply` の時刻・TTL・成功/空応答による解除・
`rate_limited`/`timeout` が gone にならないこと・`select_models` の除外と明示指定の維持・
`default_model` の回避・`tool_models` の 3 段の数と `include_gone`・probe の判定・予算の既定）。

### 6.66 macOS（launchd）常駐配線の起動前検査（v0.51.0）

macOS の配線は Linux（`systemd --user`・§6.63 で実機検証済み）を元に写したため、**Linux では
表面化しない前提**が抜けていた。どれも「登録は成功したように見えて起動していない」形で出る。

| 点 | 実測・根拠 | 対処 |
|---|---|---|
| ログの親ディレクトリが無い | launchd は `StandardOutPath` / `StandardErrorPath` を **exec の前**に開き、中間ディレクトリは作らない（ファイルだけ作る）。`<hermes-home>/logs` を作るのは launcher 自身＝exec の後なので、初回はジョブが `last exit status = 78` で黙って終わる（`bootstrap` の rc は 0 のまま）。Windows の VBS は自分で `logs` を作っていた（`install_resident_windows.py` の `CreateFolder`） | `ensure_runtime_dirs()` が `--write` 時に `<hermes-home>/logs` を作る。`verify_generated()` が生成直後に「起動前に開くパス」を検査し、通らなければ `--task` を実行せず exit 1 |
| 登録結果を鵜呑みにしていた | `launchctl bootstrap` の rc 0 は「ジョブを登録できた」だけ。Linux 側は `systemctl --user show-environment` で到達を確かめていたのに、macOS は `which("launchctl")` と UID だけ見ていた | 登録後に `launchctl print gui/<uid>/<label>` を最大 3 回読み、`state` と `last exit status` で判定（78 は失敗として報告）。`detect_macos_service_ready()` も `launchctl print gui/<uid>` で GUI ドメインへ届くか確かめ、SSH / 非 GUI では「GUI ログインセッションで実行してください」を返す |
| `PATH` が macOS の実態と違う | Linux ユニットにも `MACOS_DEFAULT_PATH`（`/opt/homebrew/bin` 起点）を流用していた（実測: 生成した Linux ユニットが `Environment="PATH=/opt/homebrew/bin:…"`）。逆に macOS 側は `$HOME` 配下が 1 つも無く、`hermes` CLI の現実的な置き場（uv tool / pipx の `~/.local/bin`）が入っていない。`run_proxy.py` は `~/.hermes/hermes-agent` が無いと `which("hermes")` へ、それも無いと `python -m hermes_cli.main` へ落ちる（同梱 python に `hermes_cli` が無ければ 5 秒ごとの失敗再起動） | `platform_path()` を新設して OS 別に組み立てる。`run_proxy.py` は plist / unit の PATH に依存せず `<hermes-home>/bin` / `~/.local/bin` / `~/bin` を自分で探す |
| 停止が待機時間ぶん遅れる | `run_proxy.py` の未認証待機は `time.sleep()`。Python 3.5 以降はシグナルハンドラが例外を投げない限り**残り時間を寝続ける**（PEP 475）ため、SIGTERM 後も最大 `FREEAGENT_PROXY_AUTH_POLL_S`（既定 60 秒）待つ。`launchctl bootout` → `bootstrap` を続けて撃つ再登録では、旧プロセスが 8645 を掴んだまま新プロセスが bind に失敗する | `_wait_or_stop()`（0.25 秒刻みで `_STOP` を見る）へ置換 |
| macOS の経路が CI で一度も走っていない | CI の matrix は `ubuntu-latest` / `windows-latest` のみ。`check_integrity.py` の常駐検査も Linux ユニットだけだった | `macos-resident` ジョブを追加（`plutil -lint`・launchd の起動前検査・実 `launchctl bootstrap` と `launchctl print` による稼働確認・後始末）。`check_integrity.py` に macOS plist の形（ログの親・絶対パス・`KeepAlive`・`PATH`）と「Linux ユニットに `/opt/homebrew` を入れない」検査を追加 |

**触れていないもの**: 「起動しているが応答しない」検知（Windows の worker は待受ポートを HTTP で叩く・§6.62）。
launchd / systemd はプロセスの終了しか見ないため、ハングは再起動されない。

**検証**: unittest **24 件 OK**（`tests/test_resident_macos_v051.py` 11 件 + `tests/test_resident_posix.py` 13 件・
1 skip は Windows に `systemd-analyze` が無いため）／`scripts/check_integrity.py`（macOS plist・PATH の検査つき）／
生成物の preflight（修正前の生成物が FAIL・修正後が PASS・実測は本節の表）／`plutil -lint` と実 `launchctl` は
CI の `macos-resident` ジョブ。**手元に macOS が無いため、実機の launchd での起動確認は CI の結果で判断する**。

### 6.67 Linux 常駐配線の再生成・反映の検証（v0.52.0・issue #13）

Issue #13（LMDE 7 / systemd `--user` 実機での v0.51.0 再生成・通し検証レポート）の改善案 B〜F に対応する。
A（旧 Linux ユニットの `PATH` が macOS 固定）は v0.51.0 で `platform_path()` 修正済みであり、回帰は
`check_integrity.py`（Linux ユニットの `PATH` に `/opt/homebrew` を含まない・`~/.local/bin` と
`/usr/local/bin` を含む・`<hermes-home>/bin` を含む）が固定済み。

| 点 | 実測・根拠（issue #13） | 対処 |
|---|---|---|
| **B**: `--task` は稼働中プロセスへ反映しない | `enable --now` は稼働中の unit を再起動しない。`--write --force --task` が成功しても古い launcher / 古い `src/` を掴んだプロセスが残る（実測: `ExecMainStartTimestamp` は 08:17:44 のまま、手動 restart 後に 08:26:53 へ更新。systemd 上は active のまま「成功に見えて未反映」が無言で続く） | `--restart` を追加（`daemon-reload` → `enable --now` → `systemctl --user restart`。macOS は `kickstart -k` が毎回再起動、Windows は見張りタスクが待ち受け応答を見て再起動するため **Linux 専用**で、他 OS ではその旨の note を出す）。`--task` 出力に「稼働中プロセスは再起動しない」の note。加えて unit の mtime が稼働プロセスの `ExecMainStartTimestamp` より新しいとき 1 行警告（`_linux_running_stale_notes()`。非 active・PID 0・パース不能は警告しない＝誤報しない） |
| **C**: 生成時の自己検査が unit の静的妥当性を見ない | `verify_generated()` はファイル存在・ログ親ディレクトリ・python 絶対パスまで。`systemd-analyze --user verify` は tests / `check_integrity.py` / CI の側でしか走らない（今回は手動で回した） | `verify_generated()` が `shutil.which("systemd-analyze")` があるとき `--user verify` を実行し、失敗を problems に積む（既存の「壊れた定義は登録しない」方針と整合）。**基本検査を通ったときだけ**実行する（stub python 等で基本検査が落ちている環境での二重報告を避ける）。バス接続系の環境ノイズ行は捨て、systemd の無い環境は従来どおりスキップ |
| **D**: ハーネス判定が「最後の initialize」勝ち | HTTP は 1 プロセス共有。検証クライアント（`resident-verify`）の initialize 後に Hermes 経由の呼び出しが `kind=other` になり、結果先頭に「Hermes Agent 以外」の誤警告（サーバー再起動で復帰） | **上書きの発生を stderr に 1 行出す**（誰が誰へ上書きしたか。§8.6）。セッション単位の判定は**行わない**（`announced` / `notified` の「1 プロセス 1 回」契約と `_HARNESS` の単一判定を維持。実害は小さく、ログで説明可能にするのが今回の範囲） |
| **E**: proxy が未認証で active かつ 8645 未待受 | `run_proxy.py` は失敗終了せず待機するため systemd 上は健全に見え、`nous` だけ `Connection refused`（監視や「proxy 稼働」前提の判断を誤らせる） | `register_linux_units()` が proxy ログの末尾が未認証スキップ 1 行（`PROXY_SKIP_LOG_MSG`・生成物と同一の定数）と一致するとき「待機中」の note を返す（`hermes auth add nous` 後に同一 PID で自動起動する旨）。**見送り**: `freeagent_models` の nous 行への反映（サーバーから proxy の待機状態は分からない・新しい状態ファイルは作らない） |
| **F**: 再起動直後の初回呼び出しが outcome UNKNOWN | 再起動で Hermes 側 MCP クライアントの transport session が失効。再送で成功（読み取り専用の `freeagent_models` でも発生） | README / SPEC に既知の挙動として明記。検証スクリプト（`scripts/verify_resident.py`）は失効を想定して `tools/call` を**1 回だけ再送**する。実装（クライアント側の自動再送）は見送り（主体は Hermes 側クライアント） |

**検証スクリプト**（issue #13 の「スクリプトは共有資産」提案）: `scripts/verify_resident.py`。素の
`urllib` で initialize → notifications/initialized → tools/list → tools/call を 1 往復ずつ（依存ゼロ）。
v0.52.1 以降は既定で `x-freeagent-harness: hermes` を添えるため、稼働中の Hermes 常駐サーバーへ実行しても
ハーネス判定を `other` へ上書きしない（`--harness ""` で未指定の挙動も検証可・`FREEAGENT_HTTP_TOKEN` / `--token` 対応）。

**検証**: `tests/test_resident_v0520.py`（16 件）。`--restart` と note の有無・stale 警告（新旧両方向・
非 active は出ない）・`proxy_waiting_note`（待機／認証済み／ログ無し）・`verify_generated` の
systemd-analyze（失敗を積む／通れば空／ツール無しでスキップ／基本検査落ちで実行しない／バスノイズを
捨てる）・`_parse_systemd_timestamp`（UTC／TZ 略号／崩れた値）・ハーネス上書きログ（変化時だけ・同種
クライアント間でも 1 行）・`verify_resident.py` の往復（擬似 MCP サーバーで成功・session 失効の再送・
恒久失敗で exit 1）。**実機（systemd / launchd）での `--restart` 実行は未検証**（手元は Windows。
CI の Linux ランナーで unit 生成と verify の組合せは通る）。

### 6.68 常駐サーバー監査の修正一式（v0.52.1）

常駐 HTTP トランスポート・状態同期・検証スクリプト・Windows/POSIX 生成器の監査で実測された不具合を塞ぐ。

| 点 | 実測・根拠 | 対処 |
|---|---|---|
| **HTTP セッション TTL と SSE 維持** | `_http_session_get` が `HTTP_SESSION_TTL`（既定 1800 秒）を検査せず `seen` を更新して期限切れセッションを復活させる一方、SSE（`GET /mcp`）は keep-alive 中に `seen` を触れず、`HTTP_MAX_SESSIONS`（64）到達時の強制追い出しで生存中の SSE 接続が切断される | `_http_session_get` で非 SSE セッションの TTL 超過を失効させて `None`（HTTP 404）を返す。SSE ループは flush ごとに `seen` を更新し、追い出し順でも非 SSE セッションを先に落とす |
| **IPv6 待受と `Host` 検証** | `_http_host_ok` が `:` で `rsplit(":", 1)[0]` するため `Host: [::1]:8790` / `Host: [::1]` が 403 になり、`_http_build_server` も `AF_INET` 固定で `--host ::1` / `--host ::` が `gaierror` で起動できない | `urllib.parse.urlsplit("//" + host_header).hostname` で IPv6 リテラルを解釈し、待受アドレスに `:` を含むときは `socket.AF_INET6` で待受する |
| **HTTP 終了時の SIGTERM ドレイン** | `serve_http()` に `SIGTERM` ハンドラと `_drain_parallel_futures()` が無く、`systemctl restart` / `launchctl kickstart -k` で実行中の並列ジョブや SSE が即時切断される | メインスレッド起動時に `SIGTERM` で `server.shutdown()` を起こし、`finally` で全 SSE セッションを閉じて `_drain_parallel_futures()` を待つ |
| **クォータ状態の mtime 同期** | `quota.py` の `_quota_load` / `_quota_write` が `S._QUOTA_LOADED` / `S._QUOTA_MTIME` でなくモジュール局所変数を書き換えていたため、`S` 側のフラグが `False` / `None` のまま毎回ディスクを再読込していた | `stats.py` と同じ `S._QUOTA_LOADED` / `S._QUOTA_MTIME` への更新に統一 |
| **`verify_resident.py` の偽陽性と汚染** | `tools/call` が JSON-RPC `error` や空応答を返しても `not result.get("isError")` が真になって exit 0 を返し、トークン保護下で 401、さらに `x-freeagent-harness` 未送信で稼働中サーバーを `other` へ上書きしていた | `"error" not in call` かつ `isinstance(call.get("result"), dict)` を必須化。HTTP 404 失効時は再 initialize し、終了時に `DELETE` でセッションを掃除。`--token` / `FREEAGENT_HTTP_TOKEN` と `--harness`（既定 `hermes`）を追加 |
| **Windows 常駐生成器の境界・引数反映・排他** | ① `IsServer` が `InStr` 部分一致で `--port 879` が `8790` を誤殺、② `render_worker` / `render_proxy_worker` が `%LOCALAPPDATA%\hermes` と実機 `Startup` を固定して `--hermes-home` / `--startup-dir` / `--python` / `--pythonw` を無視、③ `pyw` 不在時の `Else` が `run_server.pyw` を通らず `.env` とログを欠落、④ ログオン時の Startup と見張り同時起動に排他ロックが無い、⑤ `--task` 失敗時も rc 0 | `IsServer` を空白正規化後のトークン境界一致にし、`--hermes-home` / `--startup-dir` / `--python` / `--pythonw` を VBS 式へ反映（非 ASCII は `ChrW` で ASCII 維持）。`py` フォールバックも `run_server.pyw` 経由に統一し、`worker-<port>.lock` で同時起動を直列化、`task failed` 時は rc 1 |
| **env ファイル優先順位・URL・Linux 時刻解釈** | `.env` で入ったキーを `freeagent.env` が上書きできず、引用符つき行のインラインコメント（`KEY="1"  # 注`）が残る。`--host 0.0.0.0` で `apply_freeagent_http.sh` が `http://0.0.0.0:...` を出力。Linux の `_linux_running_stale_notes` がロケール依存の曜日・数値 TZ で `None` になり、`test_resident_v0520.py` の固定 `TS_NEW` も時刻経過で失敗していた | 起動時の実環境集合だけを保護して `freeagent.env` による `.env` 上書きと引用符後の `#` 除去を実装。クライアント URL は `probe_host()` を通し、`systemctl show` に `LC_ALL=C` / `TZ=UTC` を付与しつつ `_parse_systemd_timestamp` で非 ASCII 曜日・数値 TZ も解釈。テストの `ts_fresh` は現在時刻基準で生成 |

**検証**: `tests/test_resident_v0521.py`（20 件）で上記全項目を固定する。HTTP は `port: 0` の実ソケット
（IPv6 ループバック・`Host: [::1]:8790`）、`serve_http` の終了経路は差し替えた server で確認（規約 65）、
`IsServer` の境界は **`cscript.exe` で実測**、非 ASCII パスの VBS は純 ASCII を機械検査する。
Linux の stale note（`systemctl show` の `LC_ALL=C` / `TZ=UTC`）は `subprocess.run` を差し替えるので
OS 非依存に走らせる（最初 `systemctl` の有無で skip したため、**警告の向きを取り違えたまま Windows で緑・
CI の ubuntu 3 ジョブだけ赤**になった。mtime は「unit のほうが新しい」側に置く）。
**全体**: unittest 1,421 件 OK（1 skip）／`check_integrity`（version=0.52.1）／`compileall`／
`smoke_stdio` / `smoke_http` / `check_offline`（状態ディレクトリは空のまま）／`doc_drift_check` 0 件／
`audit_probes --quick` NG 0 件。**実機の常駐（`127.0.0.1:8790`）へ `scripts/verify_resident.py` を通して
`serverInfo 0.52.0` / `tools/list 13 件` / `freeagent_models` 成功を確認**（プロセスは再起動していない）。
生成器を変えたので、稼働中の配線は `--write --force` で作り直すまで旧 VBS / `.pyw` のままになる
（実測: 配備 4 ファイルが新生成物と不一致）。

### 6.69 HF の OpenRouter 統合への追随（v0.53.0）

2026-11-16 に **Hugging Face の Inference Providers（チャット推論）のルータが OpenRouter のものへ置き換わった**
（URL・トークンは不変。課金は HF アカウントに一本化・HF の手数料なし・PRO は月 $2・**独自プロバイダキーは使用不可**）。
このサーバーの「Free だけを使う」契約に直接効くため、実測して設計を追随させた。

| 点 | 実測（2026-11-17） | 対処 |
|---|---|---|
| **HF の Free 在庫が消えた** | `/v1/models` は 164 件（前回 137 件）。`providers[].is_free` は**全件 false**、価格 0 の提供元も 0 件。HF トークンでの推論は全件 `402`（"Purchase pre-paid credits"）。`/api/whoami-v2` は `isPro=false / canPay=false / billingMode=prepaid` | `free_kind` を `hf_credits` に改め、**opt-in（`FREEAGENT_HF_CREDITS=1`）が無ければ HF を Free 在庫に数えない**。申告があっても whoami が「PRO でも支払い手段でもない」と言えば数えない（402 にしかならないため）。whoami が取れないときは申告を信じる（規約 21） |
| **既定で一覧に出さない** | 一覧に 164 件並ぶのに 1 件も呼べない状態は「壊れている」と区別できない。明示指定しても 402（一覧が温まっていれば `_is_known_paid_model` で拒否） | `opt_in_env` を持つプロバイダは `PROVIDER_ORDER`（巡回順・一覧・自動選抜）に載せない。`hidden_providers()` で**理由と戻し方**を `freeagent_models` に出す（黙って消さない）。`FREEAGENT_PROVIDER_ORDER` に明示すれば切り分け用に載る |
| **402 はアカウント単位** | 5 モデル試して 5 回 402。モデル単位のクールダウンだけでは候補の数だけ同じ 402 を繰り返す | `provider_credit.json` に**プロバイダ単位**で記憶（既定 15 分・`FREEAGENT_CREDIT_TTL`）。自動選抜とフォールバックから外し、通れば `clear_provider_credit` で戻す。認証失敗（`provider_auth.json`）とは分ける（402 はキーの問題ではない） |
| **エラー封筒が OpenRouter 形式** | `{"error":{"message","type","param","code"}}`。提供元不一致は **400 `model_not_supported`**（以前の Cloudflare 1010 の 403 は再現せず）。`fireworks` は `fireworks-ai` に正規化 | `_auth_hint` に HF の 400 `model_not_supported` を追加し、`:提供元` を外す／`:fastest`・`:cheapest` を試す、**`:free` は提供元名として扱われる**旨を返す |
| **HF と OpenRouter は同じ経路** | HF 164 件のうち **116 件が OpenRouter の `hugging_face_id` と一致**（残り 48 は FP8/NVFP4 などの量子化違い・日付違い） | `_model_identity` を `hub/<hub_id>` に統一し、同じ重みを「独立した 2 意見」に数えない（料金・許可の判定には使わない） |
| **一覧のキーが増減** | `providers[]` に `first_token_latency_ms` / `throughput` / `uptime_last_day_percent` / `supports_tools` が増え、`pricing` と `context_length` が**任意**（context 無し 26 行）。`architecture.output_modalities` が全行に付く | 既存の `_context_length`（最大値・無ければ null）と `is_chat_model`（用途の目印が優先・宣言は B 群のみ）で吸収。実測差は 3 件（`aya-vision-32b` 等が chat 扱いに＝妥当） |

**検証**: `tests/test_hf_openrouter_integration.py`（20 件）で判定・opt-in・非表示・identity・402 の単位・
ヒント文を固定。`tests/test_freeagent_bind.py`（登録 18 社と `PROVIDER_ORDER` の差）と
`tests/test_docs_provider_table.py`（表は登録済み全社と一致）を v0.53.0 の意味に更新。
**全体**: unittest 1,442 件 OK（1 skip）／`check_integrity`（version=0.53.0）／`compileall`／
`smoke_stdio` / `smoke_http` / `check_offline`。

### 6.70 知識ソースの決定論自動選定と全体整合（v0.54.0〜v0.54.2）

`freeagent_lookup` / `freeagent_grounded` / `freeagent_agent` で `sources=["auto"]` を渡すか、
環境変数 `FREEAGENT_SOURCE_ROUTING=auto`（既定 `off`）を有効にすると、問いの内容から最適な知識ソースを
**決定論（LLM 不使用）** で自動選定する（`knowledge.py` の `route_sources()` / `SOURCE_ROUTING_META`）。

- **既定の互換性**: 規約 28 を守り、`FREEAGENT_SOURCE_ROUTING` が `off`（既定）かつ `sources` 省略時は従来どおり `DEFAULT_SOURCES`（6 種）をそのまま使う。`["auto", "hn"]` のように明示ソースと混在指定すると、自動選定結果に明示ソースを重複なく合流する。
- **3 段の選定規則**:
  1. **強識別子（4 規則）**: CVE/GHSA（`osv, nvd, github`）、RFC / Internet-Draft（`ietf, wikipedia`）、arXiv ID / DOI（`arxiv, crossref, openalex`）、OEIS ID（`oeis, wikipedia`）。
  2. **ドメイン語彙（12 領域）**: 脆弱性・Web 標準（`mdn`）・npm・Rust/crates・Terraform・ML/HF Hub/OpenReview・**整数列/OEIS**・**数学/定理**（`arxiv, crossref, openalex, zbmath, wikipedia`）・**物理/宇宙物理/量子**（`inspirehep, arxiv, openalex, wikipedia`）・技術議論（`hn`/`qiita`）・歴史資料（`ia`）・学術論文。v0.54.1 で旧「物理・数学」を 3 領域へ分離し、純粋数学クエリでの `inspirehep`/`oeis` ノイズを抑止しつつ、物理・宇宙物理・量子クエリを既定フォールバックではなく `inspirehep` 含む専用経路へ向けた。
  3. **制約フィルタとフォールバック**: 未設定の API キー／規約同意ゲート（`cinii`, `librariesio`, `zbmath`）、未認証レート制限が狭い `qiita`（60 回/時）、CJK のみクエリに対する英語必須ソース（`arxiv`, `ia`, `openreview`, `nvd`, `zbmath`）、`need_evidence=True` 時の `metadata_only` ソース（`devdocs`, `ror`, `zbmath`）、直近一時遮断中ホスト（`_kb_is_blocked`）を除外し、最大 `SOURCE_ROUTING_MAX`（6）件に収める。一致が無い場合は `DEFAULT_SOURCES` にフォールバックする。
- **透過性と整合性**: 自動選定時は `freeagent_lookup`・`freeagent_grounded`（根拠 0 件早期返却を含む）の両方で `routed: true` と `routing: {reasons, skipped, fallback_default}` を返し、`_render_lookup` にも選定・除外の 1 行要約を出す。また `_agent_tool_call` も `lang=""` を渡して `wikipedia` の自動言語判定を統一した（v0.54.1）。
- **監査・文書整合（v0.54.2）**: `doc_drift_check.py` / `audit_probes.py` で検出された ①`README.md` のツール一覧スキーマ文字数（`24,841` → **`25,039` 文字（+198）**）②環境変数表から漏れていた `FREEAGENT_HF_WHOAMI_URL`（全 154 変数網羅）③`tests/test_consensus_probe_v0470.py` の `open().read()` 未クローズによる `ResourceWarning` 3 件を修正し、`moji_scan` 0 行・`doc_drift_check` 0 件・`audit_probes --quick` NG 0 / OK 13 を確認。

**検証**: `tests/test_source_routing.py`（11 件）で全 30 ソースのメタ網羅・強識別子・12 領域の分離・キー/規約同意ゲート・未認証 `qiita`・CJK 除外・遮断ホスト・フォールバック・`tool_grounded` 伝搬・`_agent_tool_call` の `lang=""` を固定。実 API 疎通（6 科学ニュースクエリ・`sources=["auto"]`, `limit=3`）で全件 1.50〜3.02 秒・タイムアウト 0 件を確認。

### 6.71 Markdown・JSON 処理の強化（v0.55.0）

内部処理のうち非 Markdown・非 JSON だった 5 箇所を、既存互換と Free モデルの途中切断耐性を保ったまま構造化した。

- **構造化応答の JSON 優先 + 既存行ラベルフォールバック（`tools_core.py` / `think_tools.py`）**: `CONSULT_SYSTEM` / `REVIEW_SYSTEM` / `COMPLIANCE_SYSTEM` / `THINK_CRITIC_SYSTEM` / `THINK_ALT_SYSTEM` で JSON 出力を許容し、`parse_labeled()` / `parse_review()` / `parse_compliance()` / `parse_verdict()` / `parse_alternatives()` は `S._jsonutil.extract_object()` を先に試す。途中切断や非 JSON 応答時は従来の正規表現行パーサへ安全にフォールバックする。`parse_review()` では JSON の `axes` / `findings` から軸を抽出して本文の否定表現への誤爆を抑止。
- **入力プロンプトの Markdown 見出し化（`answers.py`）**: `tool_grounded()` / `_consult_prompt()` / `tool_agent()` / `DELEGATE_VERIFY_PREFIX` のセクション見出しを `## ...` に統一し、英語系 Free モデルでの文脈分離精度を向上。
- **知識ソース HTML の軽量 Markdown 化（`knowledge.py` / `sources/zenodo.py` / `sources/wikipedia.py`）**: `HTMLParser` ベースの `_html_to_markdown()` を追加（`<script>`/`<style>`/`<img>` 除外、`<code>`・`<li>`・段落区切り保持）。`_open_metadata_text(..., markdown=True)`（既定 `False` は互換維持・メール除外維持）および `wikipedia` の抽出経路へ適用。
- **デバッグログの JSONL 化（`server.py::_debug`）**: `FREEAGENT_DEBUG_LOG` の出力を UTC ISO-8601 タイムスタンプ付きの 1 行 1 JSON（`{"ts", "kind", "payload"}`）へ変更。
- **高密度ツールの条件付き Markdown 出力（`rendering.py`）**: `FREEAGENT_CONTENT_FORMAT=markdown`（または `md`）のとき `_render_models` / `_render_panel` / `_render_consult` / `_render_diagnose` をエスケープ済み Markdown 見出し・表で出力（既定 `plain` で既存互換を維持）。

**検証**: `tests/test_md_json_processing.py`（10 件）を追加し、全オフライン回帰 1,464 件 OK（1 skip）・`check_integrity`（version=0.55.0）・`compileall`・`smoke_stdio`・`smoke_http`・`check_offline` 全通過を確認。

### 6.72 包括監査・不具合修正と堅牢化（v0.55.1）

全モジュール（パーサ・Markdown 描画・ナレッジ選定/レート制御/個別ソース・秘匿情報・状態保存・カタログ・並列制御・HTTP トランスポート・各種ツール・採点・常駐インストーラ/検証スクリプト）に対する監査で検出された不具合・境界条件を修正した。

- **パーサ・Markdown・テキスト抽出**: `wikipedia` プレーンテキスト抽出での不等号/`<script>` 記述欠落防止と完全一致救済、`jsonutil.extract_object` の `str` 防御と先頭 `{}` スキップ、`_html_to_markdown`/`_open_metadata_text`/`_plain_text` の本文除去・切り詰め前 `@` 検査修正、`_json_confidence`/`parse_review`/`parse_compliance`/`parse_verdict`/`parse_alternatives` の堅牢化、`rendering.py` の Markdown エスケープ（`\\` 先行処理）と各種サマリ列補完。
- **ナレッジ選定・レート制御・ソース**: `route_sources` の日本語隣接 ASCII 語境界（`_AB`/`_AE`）、`terraform`/`cinii`/`ia`/歴史 `manual`/Wikipedia 言語判定改善、`_kb_cached` と `_kb_rate_reserve_slot` の同期修正、個別ソース（`swh`/`osv`/`ietf`/`nvd`/`wikidata`/`crossref`/`npm`/`mdn`/`hn`/`zbmath`/`openreview`）のエンコード・型・HTTP 境界修正。
- **セキュリティ・状態管理・カタログ・並列実行**: `caller.py` の秘匿マスク拡充と失敗状態管理、`server.py`（`_env_float`/`_env_int`/`_debug`/`_atomic_write`/`_file_lock`/`_sweep_stale_tmp`）の防御強化、`stores.py`/`stats.py`/`quota.py` の mtime 同期とエラー分類修正、`catalog.py`/`provider_specs.py`/`parallel.py` のスレッド安全・空キーヘッダ抑止・`bool`/`inf`/`nan` 防御・事前キャンセル追跡。
- **HTTP・ツール・採点・スクリプト・テスト隔離**: `transport_http.py` の Origin/Host/`Content-Length`/チャンク転送/空バッチ/SSE 終了制御、`diagnostics.py`/`admission.py`/`answers.py`/`grading.py` の各種不具合修正、`install_resident*.py`/`verify_resident.py`/`check_integrity.py` の境界修正、`test_resident_v0521.py` の一時 `startup_dir` 隔離。

**検証**: `tests/test_audit_v0551_fixes.py`（12 件）を追加し、`check_integrity`（`version=0.55.1`）・`compileall`・`smoke_stdio`・`smoke_http`・`check_offline` 全通過、`unittest`（1,476 件中 1,471 pass / 1 skip、残余 4 件は Windows サンドボックスの `cscript.exe` 制限による既存テスト失敗）を確認。

### 6.73 JSON 処理の堅牢化と API 呼び出し障壁の解消（v0.55.2）

LLM 応答や外部 API 応答の JSON 取り扱い、およびプロバイダ・知識 API 呼び出し時の実運用上の障壁を修正・強化した。

- **JSON 抽出・復号の堅牢化（`jsonutil.py` / `tools_core.py` / `answers.py` / `think_tools.py`）**:
  - `jsonutil.extract_object` を `strict=False`（文字列値内の生改行許容）・文字列リテラル外の末尾カンマ（`,}` / `,]`）自動救済・コードフェンス優先探索・`expected_keys` によるノイズ JSON スキップに対応。
  - `jsonutil.dumps` の `_clean` に循環参照検出を追加し、無限再帰（`RecursionError`）ではなく `ValueError` とした。
  - `jsonutil.loads_safe`・`_load_json`・`_calib_read`・`admission.py`・`quota.py`・`thoughts.py`・`transport_http.py`・`knowledge.py` で UTF-8 BOM（`utf-8-sig` / `\ufeff`）および `RecursionError` を防御。
  - `DEBATE_SYSTEM` を JSON 優先＋行形式対応へ統一し、`parse_debate()`（JSON・Markdown 太字・箇条書き耐性）を `tools_core.py` に追加して `answers.py` の討論ラウンド解析へ適用。
- **API 呼び出し障壁の解消（`provider_specs.py` / `caller.py` / `knowledge.py` / `server.py` / `stores.py`）**:
  - `provider_http` と `hf_account_state` に既定 `User-Agent`（`KB_USER_AGENT`）を付与し、プロバイダ仕様の任意 `headers` マージに対応（`Python-urllib` 既定 UA による Cloudflare WAF 1010 / 403 ブロックを回避）。
  - 共通の `_decode_http_body()` を追加し、`provider_http`・`hf_account_state`・`_call_once`（`HTTPError` 本文）・`kb_http`・`kb_json_keepalive` で `Content-Encoding: gzip / deflate` の自動展開と BOM 除去を統一。
  - `_call_model_uncached` の同一呼び出し内で 401（認証失敗）/ 402（クレジット枯渇）を踏んだプロバイダを即座に `blocked_in_call` へ記録し、残りのフォールバック候補に並ぶ同プロバイダの別モデルへの無駄な連打を抑止。
  - `_call_once` の `usage` 抽出で `input_tokens` / `output_tokens` へフォールバックし、`_extract_text` で `thinking` / `reasoning` パート除外・`text.value` 形式・レガシー `choices[0].text` に対応。
  - `kb_http` の 429 再試行で残り壁時計予算（`remaining`）を `_urlopen` へ渡し、`kb_json_keepalive` にも `CERTIFICATE_VERIFY_FAILED` 時の `_refresh_ssl_context` 救済を追加。`stores.py::_credit_save` の重複代入を整理。

**検証**: `tests/test_json_api_hardening.py`（13 件）を追加。

### 6.74 思考台帳の状態機械の整合（v0.55.3・issue #14 / #15 / #16）

`freeagent_think` の台帳が「読み戻すと矛盾する」3 型を修正した。いずれも**上書き成功の通知だけが返り、
台帳から根拠を追えない**形で壊れていた（`FREEAGENT_STATE_DIR` を隔離した実測）。

- **計画の ID 重複（#14・`thoughts.py::_plan_merge`）**: 同一文面の項目を 1 つしか持たない旧実装が、
  その 1 件を複数回使い回していた。`plan=["A","A"]` に `subgoal=1`・`subgoal_done` を送ると
  `plan` は `[1,2]`・達成 1/2、同じ計画を再送すると **`[1,1]`・達成 2/2**（完了を指示していない）。
  文面ごとに古い項目を **FIFO で 1 つずつ**割り当て、余った新項目には未使用 ID を配る。
  既に壊れた台帳（ID 重複）を引き継がないよう、使用済み ID は再配しない。
- **置き換えで残る逆参照（#15・`thoughts.py::_thought_apply_ops`）**: 同じ番号の再送は前方参照
  （`superseded_by` / `tested_by` / `hypothesis_status`）を再計算せず、古い印だけが残っていた。
  実測: `#1 hypothesis → #2 tests_hypothesis=1, supported → #2 を通常ステップで置き換え` で
  `#1` は `tested_by=[2]`・`supported` のまま、`#2` は `tests_hypothesis=null`。
  `revises_thought=1` の置き換えでも `#1` の `superseded_by` が残り、`active_path` から #1 が外れたまま。
  置き換えで関係が消えた場合は**印を撤回**し、判定を付けた検証が消えた仮説は `open` へ戻して
  `notes` に出す（過去の判定は保持していない旨を明示）。
- **分岐 ID の切り詰め衝突（#16・`think_tools.py::_think_structure`）**: `branch_id` / `resolve_branch` を
  40 文字で**黙って切り詰めていた**ため、先頭 40 文字が同じ別 ID が同じ分岐に統合され、片方の決着が
  他方へ及んだ（実測: 41 文字の A/B を分岐元 #1 から開くと分岐は 1 件・`steps=[2,3]`、B を
  `abandoned` にすると A も `active_path` から外れ、`notes` は空）。**切り詰めをやめ**、上限
  `THOUGHT_BRANCH_ID_MAX`（40）を超える ID はサブ呼び出しも台帳書き込みもせずエラーで返す。
  `inputSchema` の `branch_id` / `resolve_branch` に `maxLength` を宣言する。

**検証**: `tests/test_audit_v0553_fixes.py`（7 件）を追加。修正前のコード（HEAD）で 5 failures + 1 error、
修正後は全件通過（関係を保つ上書きが印を失わないことを見る対照テスト 1 件を含む）。

## 12. 検証

```bash
python -m compileall -q src/freeagent_bind   # 構文
python scripts/check_integrity.py            # レジストリ・スキーマ・版の整合
python -m unittest discover -s tests         # オフライン回帰（件数は実行結果を参照。一覧キャッシュは `tests/test_catalog_cache.py`）
python scripts/smoke_stdio.py                # 実クライアント経路（stdio）
python scripts/smoke_http.py                 # 実クライアント経路（HTTP: 通知 202 / batch / セッション / SSE）
python scripts/check_offline.py              # 全滅時の縮退（例外漏れ・ハング・状態汚染なし）
python scripts/measure_adoption.py           # 自発利用率（state.db を読むだけ）
python scripts/measure_relevance.py --report # 知識ソースの関連性（トップ1 の的中率）
FREEAGENT_PROBE_NET=1 python scripts/smoke_stdio.py   # バックエンド生存
env -u PYTHONPATH PYTHONPATH=src python scripts/warmup_models.py   # モデルの生存確認を定着
```