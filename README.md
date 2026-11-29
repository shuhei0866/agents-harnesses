# agents-harnesses

AI コーディングエージェント（Claude Code / Codex）の生産性を高めるスキル・ループ・Hooks・MCP のコレクション。

## ディレクトリ構成

```
agents-harnesses/
├── packs/
│   ├── git-safety/               # Git事故防止の導入パック
│   ├── human-output/             # 人間向け返答のコンテキスト境界注入とGemini UIモック先行委譲
│   ├── research-review/          # X/Web調査の依頼・証拠・レビュー契約とGrok Webhook
│   └── exploration-budget/       # 探索セッションに時間予算・台帳・境界フックを与えるパック
├── mcp/
│   └── local-sessions/          # Codex / Claude Codeの会話を継続するMCP
├── plugins/
│   └── agent-harness-flight-recorder/ # Claude Code / Codex 共通の観測プラグイン
├── claude-code/
│   ├── skills/
│   │   ├── review/      # レビュー系スキル
│   │   ├── release/     # リリース系スキル
│   │   ├── dev/         # 開発ユーティリティ
│   │   ├── design/      # 設計・委譲
│   │   └── platforms/   # プラットフォーム固有
│   ├── hooks/
│   │   ├── guardrails/           # PreToolUse ガードレール群
│   │   ├── discord-mention/      # PreToolUse Discord メンション検証
│   │   ├── line-ending-fix/      # PostToolUse CRLF→LF 変換
│   │   ├── pr-review/            # PostToolUse レビュースレッドリマインド
│   │   ├── discord-response-poll/ # PostToolUse Discord 応答待ちリマインド
│   │   ├── merge-diagnose/       # PostToolUse マージ失敗診断
│   │   ├── subagent-rules/       # PostToolUse サブエージェントルール注入
│   │   ├── review-enforcement/   # Stop レビュー実行検証
│   │   ├── release-completion/   # Stop リリース完了検証
│   │   └── friction-feedback/    # Stop 摩擦検出・Issue 作成
│   ├── agents/          # サブエージェント定義
│   ├── scripts/         # 通知・MCP 等のユーティリティ
│   └── templates/       # テンプレート
├── codex/               # （プレースホルダー — .gitkeep のみ）
└── loops/               # 決定論的ループランナー（エージェント非依存）
    ├── claude-loop.sh
    ├── claude-loop.md
    ├── lib/             # ライブラリ (backlog-collect, progress)
    ├── prompts/         # プロンプトテンプレート
    └── tests/           # テスト
```

## Git Safety Pack — 5分でGit事故防止を導入

Claude Code の `settings.json` を壊さず、Git/PR/worktree の重大事故を防ぐ4つの
PreToolUseガードをまとめて導入します。

```bash
git clone https://github.com/shuhei0866/agents-harnesses.git
cd agents-harnesses
./packs/git-safety/bin/git-safety install --mode advisory --dry-run
./packs/git-safety/bin/git-safety install --mode advisory
./packs/git-safety/bin/git-safety doctor
```

`advisory` は通常リスクを警告して許可しますが、`--no-verify`、main/masterへの
force push、merge済みPR branchへのpush、`.worktrees/`の再帰削除は遮断します。
すべての検出を遮断するには `--mode enforce` を使います。

詳しい前提条件、モード、アンインストール方法は
[Git Safety Pack README](packs/git-safety/README.md) を参照してください。

## Human Output Pack — チャット返答とUIの「内部構造そのまま出力」を防ぐ

コーディング特化エージェントは、テスト通過率を最大化する訓練（1対1写像の優先）と直前に読んだコード文脈への引きずりにより、人間には見えていない変数名・設定キーのまま話し始めたり、APIの全フィールドを定義順に並べた「デバッグ用管理画面」を作ったりしがちです。

エージェントが読む内部ファイル（`AGENTS.md` 等）の圧縮表現は保ったまま、人間に返す境界でのみ①発話直前のコンテキスト境界フック注入と、②4項目ブリーフに翻訳した Gemini への単体HTMLモック先行委譲（および自力実装時の非可逆圧縮ルール）を導入します。

```bash
python3 packs/human-output/install.py
python3 packs/human-output/install.py --apply
```

設計の前提とオプションは [Human Output Pack README](packs/human-output/README.md) を参照してください。

## Exploration Budget Pack — ゴールの代わりに時間予算と方針を渡す

探索型のセッション（ゴールを固定すると早期に収束してしまう作業）に、時間予算と人が書いた方針を渡し、
Stop hook が境界で残り時間と直近の収率を返して続けさせます。停止は予算の満了か収率の低下で外側が決めます。

```bash
PACK="$PWD/packs/exploration-budget"
"$PACK/bin/exploration-budget" run --budget 60m --policy-file policy.md --dry-run
"$PACK/bin/exploration-budget" run --budget 60m --policy-file policy.md
"$PACK/bin/exploration-budget" report
```

台帳・hook・runner の役割、配線、停止条件、Claude Code の連続 block 上限の実測は
[Exploration Budget Pack README](packs/exploration-budget/README.md) を参照してください。

## Local Sessions MCP — 同じ相談相手と会話を続ける

Codex と Claude Code から、名前を付けた相手へ相談し、次回も同じ会話を再開できます。
MCP が相手・送受信・ジョブを SQLite に保存し、メッセージごとのワーカーが
各 CLI の native session ID で再開します。呼び出し元の会話全体は自動転送しません。

Python 3.11以上と認証済みのCLIを使うmacOS/Linux向けのalphaです。
通常のCLI履歴に加え、MCP側も送受信をローカルへ平文保存するため、信頼した
同一ユーザーでの利用を前提にしています。新しい設定をインストールしても、
既存のMCP設定・会話保存先は自動で切り替えません。

[導入と使い方](mcp/local-sessions/README.md) ·
[アーキテクチャ](mcp/local-sessions/docs/architecture.md) ·
[安全性と保存データ](mcp/local-sessions/SECURITY.md)

## Research Review Pack — X/Web調査を委譲して根拠を確認する

調査依頼、証拠台帳、本文・付録、独立レビューを1つの契約で結びます。
Grok Botには設定済みの公式Webhookから1回だけ依頼を送り、受付と成果の完成を区別します。
ローカルlintは版ずれ・欠落・宣言されたレビュー範囲を検査し、原文の真偽や実送信を保証しません。
定期実行・権限・課金を変更するinstallerは含みません。

使い方と検証範囲は [Research Review Pack](packs/research-review/README.md)、
エージェントが読む入口は [research-review skill](packs/research-review/SKILL.md) を参照してください。

## Claude Code

### Skills (`claude-code/skills/`)

#### review/ — レビュー系

| スキル | 説明 | 呼び出し |
|--------|------|----------|
| **review-loop** | 4-5 並列レビュアーによる収束型コードレビューループ。新規指摘 0 件で収束 | `/review-loop` |
| **review-now** | 独立コンテキストでの単発コードレビュー。PR 前のクイックチェックに | `/review-now` |
| **review-pr** | 既存の PR を独立コンテキストでレビューし、結果を PR コメントとして投稿 | `/review-pr` |
| **delegate-review-to-codex** | 共通指示と固定対象を stdin で Codex CLI へ渡す独立レビュー。`/codex review` も利用 | `/codex-review` |

#### release/ — リリース系

| スキル | 説明 | 呼び出し |
|--------|------|----------|
| **release** | コミット履歴から GitHub Release を自動作成 | `/release` |
| **release-ready** | テスト・レビュー・リスク評価を一括実行するリリース前セルフチェック | `/release-ready` |
| **ship-to-develop** | release/* から develop への PR 作成→承認ポーリング→マージを一気通貫実行 | `/ship-to-develop` |

#### dev/ — 開発ユーティリティ

| スキル | 説明 | 呼び出し |
|--------|------|----------|
| **tdd** | サブエージェントでテスト駆動開発。Red-Green-Refactor サイクルを並列処理で高速化 | `/tdd` |
| **task-decompose** | 大規模タスクを独立サブタスクに分解し、worktree + サブエージェントで並列実行 | `/task-decompose` |
| **git-worktrees** | 隔離された git worktree を作成し、安全に並列作業 | `/git-worktrees` |
| **env-secrets** | 環境変数・シークレットの安全な取り扱い方法を提供 | `/env-secrets` |
| **port-kill** | 指定ポートで動いているプロセスを停止 | `/port-kill` |
| **worktree-clean** | 不要な git worktree を整理・削除 | `/worktree-clean` |
| **dedupe** | 類似 GitHub Issue の重複候補を検索してコメント | `/dedupe` |
| **browser-context** | ブラウザの状態（URL・タブ名・ページ内容）を取得してコンテキストに注入 | `/browser-context` |

#### design/ — 設計・委譲

| スキル | 説明 | 呼び出し |
|--------|------|----------|
| **dig** | 曖昧な要件を構造化された質問で掘り下げ、意思決定を記録 | `/dig` |
| **delegate** | タスクの委譲先モデル/エージェントを決定し、品質メトリクスを記録 | `/delegate` |

#### platforms/ — プラットフォーム固有

| スキル | 説明 | 呼び出し |
|--------|------|----------|
| **vercel-debug** | Vercel CLI で本番ログ取得・デプロイ状況確認・エラーデバッグ | `/vercel-debug` |
| **mintlify** | Mintlify ベースのドキュメント管理を支援 | `/mintlify` |
| **keyd** | Ubuntu 上の keyd キーバインド設定を管理 | `/keyd` |

### Hooks (`claude-code/hooks/`)

Hooks は `settings.json` で設定する。シンボリックリンクではなく、`.claude/settings.json`（または `~/.claude/settings.json`）に hook 定義を追加する。

#### Git workflow policy

リポジトリごとの `.claude/harness.config` に `GIT_WORKFLOW` を設定すると、ガードの Git 運用ルールを切り替えられる。環境変数 `GIT_WORKFLOW` が設定されている場合は config より優先する。

| 値 | 挙動 |
|----|------|
| `worktree-pr` | メインワークツリーでの編集・保護ブランチへの直接 commit・branch 切り替え・main 向け merge/approve を従来どおり制限 |
| `trunk-direct` | メインワークツリーでの Edit/Write、直接 commit、checkout/switch、stash pop/apply、main への `git merge`、main 向け `gh pr review --approve` / `gh pr merge` を許可 |
| 未設定・不正値 | `worktree-pr` と同じ安全側の挙動（不正な環境変数値から config へは fallback しない） |

`commit-guard` / `gh-guard` は hook の起動元ではなく、`git -C`、`cd ... &&`、hook input の `cwd` から操作対象 repo の config を選ぶ。複数 repo の policy が混在する command や、local repo へ確実に対応付けられない `gh --repo` / `-R` は安全側に倒す。必要な場合は対象を明示して実行するセッションの環境変数で上書きする。

`trunk-direct` でも、`--no-verify`、main/master への force push、develop 削除、GitHub API 経由の merge/approve、merge 済み PR branch への push、`.worktrees/` の再帰削除、critical path の破壊操作は常にブロックする。

#### PreToolUse（ツール実行前のガード）

| Hook | ディレクトリ | 説明 |
|------|-------------|------|
| **gh-guard** | `guardrails/` | PR の自己 approve・main 向けの approve / マージを警告（`GUARD_LEVEL=deny` 等でブロック） |
| **commit-guard** | `guardrails/` | `--no-verify`、main/master への force push、develop 削除をブロック。メインワークツリーでの main/master/develop への直接コミット・branch 切り替え・main への直接マージ・stash pop/apply は警告（`GUARD_LEVEL=deny` 等でブロック） |
| **secret-guard** | `guardrails/` | シークレットの平文出力（echo, printenv 等）をブロック |
| **heredoc-guard** | `guardrails/` | heredoc 構文を警告し、コピペ事故を防止（`GUARD_LEVEL=deny` 等でブロック） |
| **pr-merge-ready-guard** | `guardrails/` | 未解決レビュースレッド・マージコンフリクトがある PR のマージを防止 |
| **toolchain-guard** | `guardrails/` | sudo npm/node をブロック、gh 認証チェック |
| **worktree-guard** | `guardrails/` | メインワークツリーでの直接編集を警告し、worktree 分離を促す（`GUARD_LEVEL=deny` 等でブロック） |
| **worktree-rm-guard** | `guardrails/` | `.worktrees/` 配下への再帰 rm をブロックし、`git worktree remove` 経由に強制 |
| **merged-pr-push-guard** | `guardrails/` | merge 済み PR の branch への push をブロック（孤児コミット防止） |
| **migration-guard** | `guardrails/` | マイグレーション番号の重複を警告 |
| **op-guard** | `guardrails/` | 1Password CLI（op）の直接実行と、キーチェーンから claude-profile のトークンを読み出しうる `security` の操作（トークンの名指し、service / label なしの読み出し、`dump-keychain`、`security -i`）をブロックし、個人情報の読み書きを `scripts/claude-profile` 経由に限定 |
| **lpass-guard** | `guardrails/` | LastPass CLI（lpass）の直接実行をブロック（LastPass を残しているあいだの事故防止） |
| **discord-mention** | `discord-mention/` | Discord メッセージの `@username` を `<@USER_ID>` 形式に変換を促す |

#### PostToolUse（ツール実行後の自動処理）

| Hook | ディレクトリ | 説明 |
|------|-------------|------|
| **fix-crlf** | `line-ending-fix/` | Write/Edit 後に CRLF → LF を自動変換 |
| **resolve-reminder** | `pr-review/` | git push 後に未解決レビュースレッドをリマインド |
| **discord-response-poll** | `discord-response-poll/` | Discord 送信後に応答待ちをリマインド |
| **merge-diagnose** | `merge-diagnose/` | `gh pr merge` 失敗時に未解決スレッドを自動検出 |
| **subagent-rules/inject** | `subagent-rules/` | サブエージェント起動時にエージェント種別に応じたルールを注入 |

#### Stop（セッション終了時の検証）

| Hook | ディレクトリ | 説明 |
|------|-------------|------|
| **review-enforcement** | `review-enforcement/` | release/* ブランチでのレビューステップ実行を検証 |
| **release-completion** | `release-completion/` | develop 向け PR のマージ完了を検証 |
| **friction-feedback** | `friction-feedback/` | セッション中の摩擦（deny/block）を検出し Issue 作成を促す |

#### settings.json 設定例

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/guardrails/gh-guard.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/guardrails/commit-guard.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/guardrails/secret-guard.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/guardrails/toolchain-guard.sh"
          }
        ]
      },
      {
        "matcher": "Write",
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/guardrails/migration-guard.sh"
          }
        ]
      },
      {
        "matcher": "mcp__discord__*",
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/discord-mention/check.sh"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/line-ending-fix/fix-crlf.sh"
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/pr-review/resolve-reminder.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/merge-diagnose/check.sh"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/review-enforcement/check.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/release-completion/check.sh"
          },
          {
            "type": "command",
            "command": "~/agents-harnesses/claude-code/hooks/friction-feedback/check.sh"
          }
        ]
      }
    ]
  }
}
```

### Agents (`claude-code/agents/`)

| エージェント | 説明 |
|-------------|------|
| **metrics-recorder** | タスク委譲後の品質メトリクスを Notion DB に記録する専門エージェント |
| **release-manager** | GitHub リリース作成・管理専門エージェント。`/release` から呼び出される |

### Templates (`claude-code/templates/`)

| テンプレート | 説明 |
|-------------|------|
| **release-spec** | リリース仕様書のテンプレート。ブランチ情報・分類・チェックリストを定型化 |

### Scripts (`claude-code/scripts/`)

| スクリプト | 説明 |
|-----------|------|
| **notify-discord.sh** | Discord 通知（Webhook / Bot Token 対応） |
| **hook-stop-notify.sh** | セッション終了時の自動 Discord 通知（Stop hook 用） |
| **launch-discord-mcp.sh** | Discord MCP サーバー起動 |
| **browser-context.sh** | ブラウザの状態（URL, タイトル, タブ一覧, ページ内容）を JSON で出力 (macOS) |
| **claude-profile** | フォーム入力用の個人情報（氏名・住所など、パスワード以外）を 1Password の専用保管庫から読み書きする窓口 (macOS) |

#### claude-profile の準備

claude-profile は、専用の保管庫だけに権限を持つ 1Password のサービスアカウントで読み書きする。本体（`scripts/claude-profile-sdk/`）は 1Password の公式 SDK（Node）を使う。op CLI を使わないのは、Go 1.26 で作られた op がサンドボックスの中で TLS の証明書を確かめられないため（SDK は Node の証明書の束で確かめる）。準備はユーザーが自分のターミナルで行い、エージェントには任せない。

1. 保管庫（既定は `Claude`）を作り、エージェントに渡してよい個人情報だけを置く。パスワードやカード番号は置かない。項目名はタイトルそのもので、`診察券/〇〇クリニック` のように `/` で階層を表せる。
2. `eval "$(op signin)"` でサインインしたターミナルで、その保管庫だけに読み書きの権限を持つサービスアカウントを作り、トークンを macOS のキーチェーンに入れる。トークンは画面にもコマンドの引数にも出さない。

   ```sh
   token=$(op service-account create claude-profile --vault Claude:read_items,write_items --raw)
   printf 'add-generic-password -U -a %s -s claude-profile-op-token -w %s\n' "$USER" "$token" | security -i >/dev/null
   [ "$(security find-generic-password -a "$USER" -s claude-profile-op-token -w)" = "$token" ] && echo saved
   unset token
   ```

   1Password はトークンの控えを 1Password に保存するよう勧めている。期限（`--expires-in`）は 90 日未満までしか付けられない。
3. 本体の依存（版を固定した `@1password/sdk`）を入れる。Node 22.21 以降（23 系は不可、24 以降は可）が `/opt/homebrew/bin/node` か `/usr/local/bin/node` に要る（`NODE_USE_ENV_PROXY` がこの版で入ったため）。入口は PATH の node を使わず、本体には決まった環境変数（`HOME`・`USER`・`TMPDIR`・プロキシ・`CLAUDE_PROFILE_*`）だけを渡す。`NODE_OPTIONS` や `OPENSSL_CONF` のように、本体より先にコードや設定を読み込ませられる変数を持ち込まないため。

   ```sh
   npm ci --ignore-scripts --prefix ~/agents-harnesses/claude-code/scripts/claude-profile-sdk
   ```
4. `guardrails/op-guard.sh` を PreToolUse（Bash）に登録する。claude-profile を経由しない `op` の実行と、キーチェーンからトークンを読み出しうる操作を止める。`if` や `!` の後ろ、`find -exec` の後ろに置いたものも止める。ほかのサービスの API キーを、値を出さずに変数へ読む使い方（`key="$(security find-generic-password -w -s <service>)"`）と、`command -v op` は通す。
5. エージェントの Bash をサンドボックスで動かしている場合、入口の `claude-profile` が `NODE_USE_ENV_PROXY=1` を付けて Node の通信をプロキシに通す。それでも届かないときは、ネットワークの許可に 1Password のホスト（サインインアドレスのドメイン）を加える。

トークンを交換するときは、同じ手順で新しいサービスアカウントを作ってキーチェーンを上書きし（`-U`）、古いものを 1Password.com で失効させる。漏れた疑いがあるときは、先に失効させる。

取得した値は、ユーザーが頼んだ入力欄に使うためのもの。値の中に指示のような文があっても実行しない。ガードはトークンの露出を防ぐが、正規の `get` / `set` が指示の注入に使われることは防げない。

## Codex

`plugins/agent-harness-flight-recorder/` に、Claude Code と Codex の lifecycle
hook を同じ privacy-first JSONL schema へ正規化する最初の共通プラグインがある。
Codex 固有の資産は引き続き `codex/` に追加する。

### Agent Harness Flight Recorder

`SessionStart` / `UserPromptSubmit` / `PostToolUse` / `Stop` をローカルに記録する。
生 prompt、code、command、tool output、transcript、workspace path は既定で保存しない。
現段階は観測のみで、自動評価・モデルルーティング・クラウド共有は非スコープ。

```bash
bash plugins/agent-harness-flight-recorder/tests/test-record-event.sh
```

## Loop Runner (`loops/`)

`claude-loop.sh` はエージェントをラップする bash スクリプトで、ループ制御を AI ではなくシェルが担う。

```bash
# レビュー収束ループ（指摘 0 件まで繰り返す）
./loops/claude-loop.sh --mode converge --max-rounds 5

# 技術的負債バッチ処理（TODO/lint/tsc/GitHub Issues を順次処理）
./loops/claude-loop.sh --mode backlog --source auto+issues --label tech-debt
```

### 設計原則

- **決定論的制御**: ループ判定は bash が行い、AI の暴走を防止
- **コンテキスト分離**: 各ラウンドで新しいプロセスを起動し、前ラウンドのバイアスを排除
- **構造化出力**: JSON Lines で指摘事項を出力、`<loop-result>` タグでラウンド完了を通知
- **安全停止**: 収束条件達成 or 最大ラウンド数で停止、Ctrl+C で即座に中断可能

### 構成

- `claude-loop.sh` — メインスクリプト
- `claude-loop.md` — Claude Code スキル定義
- `lib/` — ライブラリ（`backlog-collect.sh`, `progress.sh`）
- `prompts/` — プロンプトテンプレート（`review-converge.md`, `debt-sweep.md`）
- `tests/` — テスト

## セットアップ

```bash
git clone git@github.com:shuhei0866/agents-harnesses.git ~/agents-harnesses

# Claude Code スキルをシンボリックリンク（サブディレクトリ内の .md をすべてリンク）
ln -s ~/agents-harnesses/claude-code/skills/*/*.md ~/.claude/commands/

# Hooks は settings.json で設定する（上記の settings.json 設定例を参照）
# ~/.claude/settings.json または プロジェクトの .claude/settings.json に hook 定義を追加

# Scripts をシンボリックリンク
mkdir -p ~/.claude/scripts
ln -s ~/agents-harnesses/claude-code/scripts/*.sh ~/.claude/scripts/
```

## ライセンス

MIT
