# Human Output Pack — コンテキスト非対称の解消と Gemini UI モック先行委譲

Claude Code と Codex が**人間に情報を返す境界（チャットの報告・相談・承認依頼と、人間が触るUI画面）**でのみ内部構造の露出を抑え、読み手の判断順序に揃える軽量パックです（Python 3.11+ 標準ライブラリのみ・常駐プロセスなし・DBなし）。

エージェントが読む内部ファイル（`AGENTS.md`、設定YAML、作業メモ等）の圧縮表現はそのまま維持します。

## 構成要素

1. **`human_context_hook.py`（`UserPromptSubmit` フック）**
   - ツール実行でエージェントだけが読んだファイル名・設定キー・CLIフラグ・内部パスを人間も共有していると錯覚して話し始める「コンテキスト非対称」を防ぎます。
   - 発話ごとに数ミリ秒・約140トークンで「①冒頭2〜3文での結論・根本原因・推奨方針の提示、②未共有の内部記号や頼まれていないコマンド列の抑制と、現実の数値・別処理への副作用の保持、③運用結果の差による選択肢提示と末尾1文の問い、④550〜800字目安への引き締め」を直前注入します。
2. **`gemini_ui_mock.py` ＋ `skills/ui-by-gemini/SKILL.md`（Gemini UI モック先行委譲）**
   - コーディングエージェントがバックエンドの型定義・配列構造をそのままHTMLの箱へ写すのを防ぐため、新規画面やレイアウト変更では先に Gemini（`agy` CLI 優先、不在時は `gemini` CLI）へ4項目ブリーフを渡して**単体で開けるHTMLモック**を作らせます。
   - 一時空ディレクトリ・`stdin` 入力に加え、`agy` では `--mode plan --sandbox` と全ツール名前空間 `deny`、`gemini` CLI では `--approval-mode plan --sandbox -e ""` で隔離実行し、リポジトリ内のファイル読み書きやシェル実行をモック生成側に許しません。

## 導入とアンインストール

```bash
# 1. 変更計画の確認（ユーザー環境は書き換えません）
python3 packs/human-output/install.py

# 2. 導入（バックアップを作成したうえで hooks / 共通指示マーカー / スキルを反映）
python3 packs/human-output/install.py --apply

# 共有UIデザイン指針ファイルをモック生成時に自動添付する場合:
python3 packs/human-output/install.py --apply --guidelines-file /path/to/ui-design.md
# または Git 参照を指定する場合:
python3 packs/human-output/install.py --apply --guidelines-git /path/to/repo:origin/main:docs/ui-design.md

# UI委譲を除き、日本語のコンテキスト境界フックだけを入れる場合:
python3 packs/human-output/install.py --apply --no-ui-delegation

# 3. アンインストール（既存の他フック・共通指示本文を保ったまま追加分のみ除去）
python3 packs/human-output/install.py --uninstall --apply
```

> **Note:** Codex の `config.toml` の信頼ハッシュは自動で書き換えません。導入後、Codex 側では標準の `/hooks` から追加された `human-context-hook` を一度確認・承認してください。

## テスト

```bash
python3 -m unittest discover -s packs/human-output/tests -v
```
