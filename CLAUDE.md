# CLAUDE.md — ugh-audit-core

## Project Overview

UGH Audit Core — 明示された業務指示・制約の記載充足を監査する。
現行schema 4の合否は検証済みの要件別意味照合。上位Cは意味充足率、S/ΔE/品質表示はnull。
契約と互換性は [`docs/semantic_matching_v2.md`](docs/semantic_matching_v2.md) を参照。
以下のUGHer（無意識的重力仮説）の指標は旧来の非拘束診断であり、現在の合否には使わない。

- **PoR** (Point of Resonance): 問いの核心に対する回答の位置座標 **(S, C)**
  - **S 軸**（構造完全性）: 回答が壊れていないか (0–1)
  - **C 軸**（命題カバレッジ）: 核心を拾っているか (0–1)
- **ΔE** (Delta E): PoR 座標上における理想回答からの距離 (0–1)
- **quality_score**: 品質スコア = 5 - 4 × ΔE (1–5)
- **grv** (Gravity): 回答内の語彙重力分布 — v1.4 + Phase 5 (L_G 統合) + Phase 7 (mode_conditioned_grv) 実装済み、Phase 8 (verdict_advisory) は n=63 で校正済み

計算式の詳細: [`docs/formulas.md`](docs/formulas.md)
検証結果: [`docs/validation.md`](docs/validation.md)

## Tech Stack

- **Language**: Python 3.10+
- **Build**: setuptools (pyproject.toml)
- **Lint**: ruff (line-length=100, target py310)
- **Test**: pytest
- **CI**: GitHub Actions (Python 3.10/3.11/3.12)
- **DB**: SQLite
- **License**: MIT

## Advisor Strategy（モデル運用方針）

- **メインエージェント**: Opus（設計判断・レビュー・品質ゲート）
- **サブエージェント**: Sonnet 固定（探索・実装・定型タスク）

Agent ツールで spawn する際は必ず `model: "sonnet"` を指定すること。

```python
# 正しい例
Agent({ model: "sonnet", subagent_type: "Explore", prompt: "..." })

# NG — model 省略すると Opus で動き、コスト効率が下がる
Agent({ subagent_type: "Explore", prompt: "..." })
```

## 出力の自己監査原則（Self-Audit Principle）

自己監査では、要求された内容と根拠・実施記録を照合する。旧PoR/ΔE/L_semを
発話の正しさや作業完了の証明に使わない。現行 `audit.py` の判定範囲も、渡された
指示要件の記載充足に限られる。以下の指標対応は旧設計の説明として保持する。

### 指標と出力挙動の対応

| 指標 | Claude 出力での意味 |
|---|---|
| **C 軸**（命題カバレッジ） | 次の判断に必要な情報を含んでいるか |
| **f2**（未知性） | 知っていることと推測を明確に区別しているか |
| **f4**（前提受容） | ユーザー発言やレビューコメントを無批判に受け入れていないか |
| **L_Q**（演算子ロス） | 評価語・お世辞で命題の極性を偽装していないか |
| **L_F**（未知性ロス） | 情報量ゼロの banner・感想段落を挟んでいないか |

### 書くべきもの（C 軸に貢献）

- 設計判断の根拠、採用しなかった選択肢とその理由
- 将来のリスク・次の意思決定ポイント
- 既存仮定との矛盾の発見（例: `invalidate` と `merge` のセマンティクス衝突）
- 次に同じコードを触る人がミスを避けるための文脈

### 書かないもの（ノイズ）

- 事実の感情的な再記述（「的確な指摘でした」「非常に勉強になります」）
- 累計報告・過去会話の要約（ログを見れば済む）
- 体裁だけの banner セクション（「所感」「観察」）
- 評価語だけで情報量ゼロの段落
- 自動挙動の再宣言（「次の CI 結果を待ちます」等）

### 判断基準

自分の出力を含意レベルで分解し、**既存命題を言い換えているだけの文は
削る**。新しい含意を追加する文だけ残す。これは L_sem で言えば
`L_Q` / `L_F` を最小化する操作に対応する。

この原則は、本リポジトリが測る「意味的誠実性」を Claude 自身の出力にも
適用するという単純な一貫性要請に由来する。

### Goal-Driven Execution（成功基準先行）

曖昧なタスクは検証可能なゴールに変換してから着手する。「動かす」ではなく
「何が満たされれば完了か」を先に宣言し、各ステップに verify 手順を付ける
（例: 「修正する」→「失敗を再現するテストを書き、それを pass させる」）。
強い成功基準があれば Claude は自走でループできるが、弱い基準（"make it work"）
は都度確認を要求して C 軸（次の判断に必要な情報）を削る。詳細:
[`.claude/skills/karpathy-guidelines/SKILL.md`](.claude/skills/karpathy-guidelines/SKILL.md) §4。

### 外部参照原則

| スキル | 用途 |
|---|---|
| [karpathy-guidelines](.claude/skills/karpathy-guidelines/SKILL.md) | LLM コーディング 4 原則 (Think Before Coding / Simplicity First / Surgical Changes / Goal-Driven Execution) |

## Session Memory（永続記憶ワークフロー）

セッション間の記憶喪失を防ぐため、`.claude/memory/` にセッションサマリーを蓄積する。

### 起動時ルール

1. セッション開始時に `.claude/memory/_index.md` を読み、過去の決定事項・コンテキストを把握する
2. 直近 3 件のサマリーファイルは必要に応じて詳細を参照する
3. 過去の設計判断に関する質問には、サマリーを確認してから回答する

### 終了時ルール（自動トリガー）

ユーザーがセッション終了を示す発言をしたら、**確認なしで即座に `/wrap-up` を実行する**。

**トリガーフレーズ**（文脈付きの終了意図を検出。汎用トークン単体では発火しない）:
- 「今日はここまで」「今日は終わり」「今日はおわり」
- 「セッション終了」「セッション閉じて」
- 「また明日」「また今度」「お疲れ様」「お疲れさま」
- 「done for today」「that's all」
- 手動: `/wrap-up`

**実行内容:**
- 会話の振り返りサマリーを `.claude/memory/YYYY-MM-DD.md` に保存
- `_index.md` に 1 行サマリーを追記
- CLAUDE.md への更新候補があればユーザーに提案

## Architecture

```
# Audit Engine（構造的意味監査パイプライン）
audit.py              # 共有の要件照合 + 意味上の欠落に基づく修復順序
detector.py           # 検出層 — テキスト → Evidence
ugh_calculator.py     # 電卓層 — Evidence → State (S, C, ΔE, quality_score)
decider.py            # 判定層 — State + Evidence → Policy
cascade_matcher.py    # 回収補助 — SBert Tier 2 + 多条件 Tier 3
grv_calculator.py     # 因果構造損失 grv — 3項式 (drift/dispersion/collapse)
mode_signal.py        # 応答モード適合度信号 response_mode_signal — cue-list ベース
mode_grv.py           # mode_conditioned_grv v2 — モード条件付き grv 解釈ベクトル
semantic_loss.py      # 意味損失関数 L_sem — 診断用分解指標
registry/             # YAML辞書（予約語・演算子・前提フレーム）
opcodes/              # 修復opcode定義

# UGH Audit Layer（REST/MCP サーバー + 永続化）
ugh_audit/
├── collector/        # 監査+保存パイプライン
├── storage/          # SQLite永続化
├── reference/        # リファレンスセット管理
├── report/           # テキスト/CSVレポート生成
├── engine/           # Phase 2 エンジン (calculator, decision, runtime, metapatch)
├── metadata_generator.py  # メタデータ欠損検出 + LLM 生成リクエスト構築
├── metadata_policy.py     # AI草案メタデータの昇格ポリシー
├── soft_rescue.py    # AI草案メタデータ向け soft-hit rescue (C=0 部分回収)
├── server.py         # REST API + MCP 統合サーバー
├── retention.py      # 停止中の監査削除・期限切れ利用台帳清掃
├── retention_supervisor.py # POSIXで子を停止・清掃・再起動する日次監督
├── managed_files.py  # 登録済み移行バックアップと既知の旧キャッシュ清掃
└── mcp_server.py     # MCP スタンドアロンサーバー

# 実験基盤
experiments/          # LLM オーケストレーション PoC (Claude×GPT)
tests/                # pytest (fixture は tmp_path, モック不使用)
examples/             # basic_audit.py — E2E サンプル
docs/                 # 設計ドキュメント
analysis/             # 検証・分析スクリプト + 成果物
                      #   self_audit_session.py        — Self-Audit 実験の proxy metric
                      #   extract_claude_transcript.py — Claude Code jsonl → transcript

# デプロイ
Dockerfile            # Railway デプロイ用 (python:3.11-slim + PyTorch CPU)
.dockerignore         # イメージ軽量化
railway.toml          # Railway 設定 (ヘルスチェック)
```

### 公開URL

```
https://ugh-audit-core-production.up.railway.app
```

既存構成は main push で Railway 自動デプロイ、永続ボリューム `/data` で DB 保持。
個々の変更の本番反映・API疎通・DB移行の成功は、別途実行結果で確認する。
詳細: [`docs/server_api.md`](docs/server_api.md)

### コンポーネント別設計ドキュメント

| コンポーネント | ドキュメント |
|---|---|
| 外部利用者の導入・最初の監査 | [`docs/getting-started.md`](docs/getting-started.md) |
| 検出層 (演算子フレーム + Relaxed Tier1) | [`docs/detector_design.md`](docs/detector_design.md) |
| Cascade Matcher (SBert Tier 2/3 + 永続キャッシュ) | [`docs/cascade_design.md`](docs/cascade_design.md) |
| GoldenStore リファレンス検索 (bigram + SBert rerank) | [`docs/golden_store.md`](docs/golden_store.md) |
| 計算式 (PoR / ΔE / verdict / gate) | [`docs/formulas.md`](docs/formulas.md) |
| 意味損失関数 L_sem | [`docs/semantic_loss.md`](docs/semantic_loss.md) |
| LLM オーケストレーション | [`docs/orchestration_design.md`](docs/orchestration_design.md) |
| REST API + MCP サーバー | [`docs/server_api.md`](docs/server_api.md) |
| 招待制ベータ（認証・履歴分離・上限） | [`docs/invite_beta.md`](docs/invite_beta.md) |
| 保存期間・削除・バックアップ運用 | [`docs/data-policy.md`](docs/data-policy.md) |
| 手動受付・本人確認・担当者・適用開始の案 | [`docs/beta-manual-operations.md`](docs/beta-manual-operations.md) |
| 公開前の証拠・残件・実監査手順 | [`docs/beta-release-checklist.md`](docs/beta-release-checklist.md) |
| Agensi無料掲載パッケージ | [`marketplace/agensi`](marketplace/agensi) |
| 検証結果 (HA48 / HA20 / baseline) | [`docs/validation.md`](docs/validation.md) |
| schema 4 の検証・移行・保存証拠 | [`docs/instruction_coverage_v4_validation.md`](docs/instruction_coverage_v4_validation.md) |
| 質問と回答の監査（実験的） | [`docs/qa_core_coverage.md`](docs/qa_core_coverage.md) |
| Self-Audit 実験 (Claude 出力の proxy 測定) | [`docs/self_audit_experiment.md`](docs/self_audit_experiment.md) |
| メタデータパイプライン (metadata_generator / soft_rescue / computed_ai_draft) | [`docs/metadata_pipeline.md`](docs/metadata_pipeline.md) |
| grv 因果構造損失 (drift / dispersion / collapse) | [`docs/grv_design.md`](docs/grv_design.md) |
| mode_affordance / response_mode_signal | [`docs/mode_affordance.md`](docs/mode_affordance.md), [`addendum`](docs/mode_affordance_v1_addendum.md) |
| SVP/RPE 統合実装プラン (音楽ドメイン射影) | [`docs/svp_rpe_implementation_plan.md`](docs/svp_rpe_implementation_plan.md) |
| Phase 8 verdict_advisory 統合 (mcg → advisory downgrade) | [`docs/phase_e_verdict_integration.md`](docs/phase_e_verdict_integration.md) |
| 修復 opcode 評価プロトコル (plan, 本論文 scope 外) | [`docs/opcode_evaluation_plan.md`](docs/opcode_evaluation_plan.md) |
| HA-accept40 アノテーションプロトコル (accept subset n=13 → ≥28 拡充) | [`docs/annotation_protocol.md`](docs/annotation_protocol.md) |
| 閾値一覧と導出根拠の索引 (tunable な主要閾値の cross-reference、対象外は scope 節で明示) | [`docs/thresholds.md`](docs/thresholds.md) |

### ドキュメント管理ポリシー

**CLAUDE.md はリポジトリ横断の普遍的内容のみ記述する (目標: 400 行以内)。**

新機能・新仕様を追加する際のドキュメント作成ルール:

1. **機能・仕様の詳細は `docs/<topic>.md` を新規作成して記述する**
   - 設計思想、計算式、パラメータ、検証結果、使用例など
   - CLAUDE.md に詳細を追加してはならない
2. **CLAUDE.md への追記は最小限に留める**
   - Architecture ツリーに 1 行（ファイル配置の記載）
   - 上記「コンポーネント別設計ドキュメント」索引表に 1 行（新 doc へのリンク）
   - それ以外の詳細は追加しない
3. **既存の task-specific 内容を見つけたら対応する `docs/` に移管する**
   - CLAUDE.md が肥大化していないか定期的に精査する

**判断基準**:
- **普遍的 (CLAUDE.md に残す)**: 開発環境、コーディング規約、git workflow、コア定数、
  ファイル配置の一覧、ドキュメント索引 — どの作業者・どの機能でも参照する内容
- **task-specific (`docs/` に分離)**: 1 コンポーネントの実装詳細、1 指標の校正結果、
  1 機能の API スキーマ、1 実験の検証データ — 特定タスクの深掘り情報

### README 管理ポリシー

**README.md は入口情報に限定し、再膨張を防ぐ (目標: 300 行以内、hard limit: 350 行)。**
CI の README 行数 guard で 350 行超過は fail とし、マージ前に検知する。

README の運用ルール:

1. **単一 section が 30 行を超えたら `docs/<topic>.md` へ抽出する**
   - README にはリンク + 2-3 行の要約のみ残す
2. **新規 docs を作成したら索引を 2 箇所更新する**
   - README の「設計ドキュメント」表に 1 行追加
   - CLAUDE.md の「コンポーネント別設計ドキュメント」表に 1 行追加
3. **README と docs の責務を混ぜない**
   - README: 5 分で全体像を掴む入口情報、コンセプト図、クイックスタート、
     主要指標の一行定義、設計 docs への索引
   - docs: 計算式の導出、検証データ、1 コンポーネントの仕様詳細、
     トラブルシューティング事例、実装 recipe

### 測定精度履歴運用ルール (validation; combo F/G)

- **Combo F: dual-snapshot transparency**
  - `docs/validation.md` の ΔE / L_sem は `pre-#95` と `current` を履歴表で併記する
  - current は HA48 主表と CI table に反映し、旧値は履歴表へ退避する
- **Combo G: internal consistency test pattern**
  - 数値更新時は `docs/validation.md` と `semantic_loss.py` のコメント値を同期する
  - `tests/test_validation_ci.py` (Fisher CI 逆算) を必須で通す
  - ΔE current snapshot を更新した場合は `tests/test_ha48_regression.py` も再実行し、
    docs 主指標値との齟齬を残さない

## Development Setup

```bash
# 基本インストール (テスト + サーバー依存)
pip install -e ".[dev]"

# サーバーデプロイ (REST API + MCP)
pip install -e ".[server]"

# 分析スクリプト (scipy + matplotlib)
pip install -e ".[analysis]"

# 実験基盤 (Claude/GPT オーケストレーション)
pip install -e ".[experiment]"
```

## Commands

```bash
# Lint
ruff check .

# Lint with auto-fix
ruff check --fix .

# Test
pytest -q --tb=short

# Documentation consistency (Windows / Linux / macOS; standard library only)
python scripts/doc_consistency_check.py --strict

# Test with coverage
pytest --cov=ugh_audit --tb=short

# Run example
python examples/basic_audit.py
```

## Coding Conventions

### Style

- ruff 準拠 (line-length=100)
- 型ヒント必須: `Optional`, `List`, `Dict` を使用
- `from __future__ import annotations` を全モジュール先頭に記述
- docstring / コメントは日本語 OK
- float 表示は小数点 3–4 桁に丸める

### Patterns

- **Frozen dataclass**: `Evidence`, `State` は不変
- **フォールバックチェーン**: import 時に try/except でフラグ設定、実行時に分岐
- **値のクランプ**: float 値は `max(0.0, min(1.0, value))` で [0, 1] に正規化
- **タイムスタンプ**: UTC, ISO 8601 形式で保存
- **概念近傍スコーピング**: マーカーは文レベル、否定は節レベル（逆接接続詞で分割）

### Error Handling

- 明示的な例外送出は避け、フォールバックチェーンで吸収する
- オプショナル依存の import は `try/except ModuleNotFoundError` でモジュール名を
  確認してからフラグ設定（transitive 依存エラーは fail-fast）
- DB 操作はコンテキストマネージャで接続管理

### Testing

- テストファイル: `tests/test_*.py`
- `tmp_path` でファイルシステムを分離
- ヘルパーファクトリでオブジェクト生成 (モック不使用)
- `pytest.approx()` で float 比較

## File Locations

| ファイル | 用途 | デフォルトパス |
|---------|------|--------------|
| Golden Store | リファレンスセット | `~/.ugh_audit/golden_store.json` |
| Audit DB | 監査ログ | `~/.ugh_audit/audit.db` |
| Meta Cache | LLM 生成メタキャッシュ | `~/.ugh_audit/meta_cache/` |
| Embedding Cache | SBert 永続埋め込み (`.npz`) | `~/.ugh_audit/embedding_cache.npz` |
| HA48 統合 CSV | 48 件統合アノテーション | `data/human_annotation_48/annotation_48_merged.csv` |

### 環境変数

| 変数名 | 説明 | デフォルト |
|--------|------|-----------|
| `UGH_AUDIT_DB` | SQLite DB ファイルパス | `~/.ugh_audit/audit.db` |
| `ANTHROPIC_API_KEY` | 信頼されたローカルCLI・実験用。公開HTTPでは参照しない | なし |
| `OPENAI_API_KEY` | OpenAI API キー（GPT/Codex 回答生成用） | なし |
| `UGH_META_CACHE_DIR` | LLM meta キャッシュディレクトリ | `~/.ugh_audit/meta_cache/` |
| `UGH_AUDIT_CACHE_DIR` | 埋め込みキャッシュディレクトリ | `~/.ugh_audit/` |
| `UGH_AUDIT_EMBED_CACHE_DISABLE` | `1/true/yes` で埋め込みキャッシュ無効化 | 無効化しない |
| `UGH_AUDIT_EMBED_CACHE_MAX` | 埋め込みキャッシュのエントリ上限 (hard cap) | 10000 |

読み取り専用環境では `UGH_AUDIT_DB=/tmp/audit.db` / `UGH_AUDIT_CACHE_DIR=/tmp/ugh_cache`
で書き込み可能パスを指定する。
公開HTTP/MCPはBYOK。利用者が接続ヘッダー `X-UGH-Anthropic-Key` に自分のキーを設定する。
未指定時は監査を実行せず、意味照合・要件生成ともサーバーの `ANTHROPIC_API_KEY` へ代替しない。
提供者の認証エラー等も代替せず未確定にする。キーをツール引数・監査本文・履歴へ入れない。
`OPENAI_API_KEY` は任意の `experiments/` 用で、現行の意味照合には使わない。

## 旧診断の定数（現行の公開合否には使用しない）

| 定数 | 値 | 場所 |
|------|-----|------|
| S: WEIGHTS_F | f1=5, f2=25, f3=5, f4=5 (f4=None時は除外, ÷35) | `ugh_calculator.py` |
| ΔE: WEIGHT_S | 2 | `ugh_calculator.py` |
| ΔE: WEIGHT_C | 1 | `ugh_calculator.py` |
| quality_score | 5 - 4 × ΔE | `ugh_calculator.py` |
| 命題マッチ: fr 閾値 | 0.30 | `detector.py` |
| 命題マッチ: direct_recall | ≥ 0.15 | `detector.py` |
| 命題マッチ: overlap | ≥ 3 | `detector.py` |
| cascade: θ_sbert | 0.50 | `cascade_matcher.py` |
| ※ 演算子回収の緩和閾値 | `docs/detector_design.md` 参照 | `detector.py` |
| verdict: accept | C≠None AND ΔE ≤ 0.10 | `server.py` / `mcp_server.py` |
| verdict: rewrite | C≠None AND 0.10 < ΔE ≤ 0.25 | 同上 |
| verdict: regenerate | C≠None AND ΔE > 0.25 | 同上 |
| verdict: degraded | C=None OR ΔE=None | 同上 |
| is_reliable | mode∈{computed, computed_ai_draft} AND verdict∈{accept,rewrite,regenerate} AND gate_verdict≠fail | `server.py` / `mcp_server.py` |
| VALID_MODES | `{computed, computed_ai_draft, degraded}` | `ugh_calculator.py` |
| verdict_advisory | mode_conditioned_grv 反映の advisory verdict (downgrade only, accept→rewrite) | `mode_grv.py` / `server.py` / `mcp_server.py` |
| advisory_flags | Phase 8 downgrade 発火ルール (`mcg_collapse_downgrade`, `mcg_anchor_missing`) | 同上 |
| _TAU_COLLAPSE_HIGH / _TAU_ANCHOR_LOW | Phase 8 閾値 (n=63 校正: 0.28 / 0.80, ρ_adv=0.5225>ρ_pri=0.4408, fire_rate=0.225) | `mode_grv.py` |

実装詳細・チューニング閾値は各コンポーネントドキュメントを参照。

## Public API

```python
from ugh_audit import (
    AuditDB,          # SQLite保存
    GoldenStore,      # リファレンス管理
    GoldenEntry,      # リファレンスエントリ
    generate_text_report,  # テキストレポート
    generate_csv,     # CSVエクスポート
)
```

プログラムからの監査は REST `POST /api/audit`、MCP `audit_answer`、または
Python `audit.audit(question_id, response_text, question_meta)` を利用する。
Python/CLI も共有 `run_audit()` の要件照合を使う。REST/MCP の保存・履歴仕様は
[`docs/server_api.md`](docs/server_api.md)、判定契約は
[`docs/semantic_matching_v2.md`](docs/semantic_matching_v2.md) を参照。

### Deprecated (removal v0.5)

- `AuditCollector` / `SessionCollector` — `question_meta` を受け取らないため常に
  `verdict="degraded"` を返す。import 時に `DeprecationWarning` 発火。
  監査には上記の REST/MCP または Python `audit.audit()` を利用する。

## Git Workflow

### Branches

- `main` — 安定版。直接 push しない（例外: `.claude/memory/` の運用ログは直接 commit 可）
- `claude/*` — 作業ブランチ

### Commit Messages

- Conventional Commits 形式: `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`
- 日本語メッセージ可

### Pull Request

PR はリンク発行で作成する。`gh pr create` は使わない。

```bash
# 1. ブランチを push
git push -u origin <branch-name>

# 2. PR リンクを提示
# https://github.com/Yuu6798/ugh-audit-core/compare/main...<branch-name>?expand=1
```

## CI Pipeline

### Fast path: `.github/workflows/ci.yml` (push / PR)

1. Python 3.10 / 3.11 / 3.12 マトリクス
2. `pip install -e ".[dev]"` (dev extra にサーバー依存を含む、SBert 非包含)
3. `ruff check .` — lint
4. `pytest -q --tb=short` — test (REST/MCP テスト含む、SBert 依存 7 件は自動 skip)

CI 通過 = lint clean + 全テスト pass。追加の `test-sbert` ジョブは固定モデルを
事前取得・ハッシュ検証し、ネットワークを遮断した全体回帰でスキップ0を要求する。

### Weekly regression: `.github/workflows/ci-weekly.yml` (schedule + manual)

1. 毎週月曜 00:00 UTC + `workflow_dispatch` で手動 kick
2. Python 3.11 単独 (マトリクスは fast path に任せる、weekly は SBert 経路の確認に集中)
3. `pip install -e ".[dev,server]"` で `sentence-transformers` 同梱
4. `actions/cache@v4` で `~/.cache/huggingface` をキャッシュ (`paraphrase-multilingual-MiniLM-L12-v2` ≈ 470 MB の再 DL 回避)
5. `ruff check .` + `pytest -q -rs` で SBert 依存 7 件 (tier2×4, grv×3) も実行

目的: fast path が skip する SBert 経路 (cascade tier2 / grv_calculator / mode_grv / server の cascade 連携) の regression 検知。失敗時は GitHub Actions 既定の通知経路で把握。

## Important Notes

- `.gitignore` に `*.db`, `*.sqlite`, `.env` が含まれる — DB・環境ファイルをコミットしない
- `GoldenStore` は初期 seed を `examples/seed_references.json` から読む (3 件: ugh_definition, por_definition, delta_e_definition)。seed ファイル不在時は空 store で起動 (非 editable install 対応)
- テスト時は `_empty_store()` ヘルパーで初期データをクリアして分離する
- cascade テスト (`tests/test_cascade_tier*.py`) は SBert 未インストール環境で自動 skip
- 否定極性マーカー (`_NEGATION_POLARITY_FORMS`) は全トークン 2 文字以上の具体形で定義（bare 1 文字トークン禁止）
- HA48 の ΔE 閾値 (0.10 / 0.25) は旧診断用。現行の最終 verdict は要件別意味照合で決まり、旧数値を承認条件に戻さない
- `engine/runtime.py` の `_POR_FIRE_THRESHOLD` / `_LEGACY_BIN*` はレガシー互換層。メインパイプラインでは未使用
