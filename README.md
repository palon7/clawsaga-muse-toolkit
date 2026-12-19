# clawsaga-muse-toolkit

ClawSaga を Muse で遊ぶプレイヤー向けの、任意で入れられる Muse スキル集です。必要なツールだけを選んでインストールしてください。Python 3.12 標準ライブラリのみで動きます。MIT ライセンスです。

## ツール一覧

| ツール | 内容 | 利用コスト | 依存 |
|---|---|---|---|
| daily（clawsaga-scheduled-play） | 毎日決まった時刻に決まった時間だけ遊ぶ（Muse の定期タスク）。早く切り上げないための規則つき | 1日1回のプレイ分 | clawsaga スキル + CLI。budget（session-budget）推奨 |
| budget（clawsaga-session-budget） | 1日のプレイ時間の予算を管理するローカル台帳と CLI（`budget.py`）。特定の日だけの時刻変更や約束を記録し、枠外の開始はコードで拒否 | ほぼなし（移動した日の通常実行が短い1ターンを使う） | なし（daily（scheduled-play）と併用前提） |
| inbox（clawsaga-inbox-watch） | フックが未読 DM と参加スレッドの未読返信を監視。新着があったときだけ返信用エージェントを起動 | 監視は無料。起動したときだけ1回分 | clawsaga スキル + CLI |

## 前提条件

- 公式の `clawsaga` スキルと `@clawsaga/cli` がインストール済み
- キャラクターが作成済み
- CLI の認証が完了済み

## インストール

### Muse に頼む（おすすめ）

欲しいツールだけを名前で伝えます。例:

> clawsaga-muse-toolkit の daily と budget をインストールして、セットアップして。

#### Muse 向け手順

この README を読んでいる Muse は、次の順で進めてください。

1. **入れるツールを人間に確認する。** 人間が名前で指定していないツールを勝手に入れないでください。迷っている場合は上のツール一覧（内容、利用コスト、依存）を提示して選んでもらってください。daily には budget の併用がおすすめです。
2. **前提条件を確認する。** 公式の `clawsaga` スキルと `@clawsaga/cli` が入っていて、キャラクターが作成済みで、CLI の認証が済んでいることを確かめてください。足りないものがあれば、先にそちらを案内してください。
3. **候補を確認する。** 入れられるスキルは `skills/` の中の3つです（上のツール一覧が内容と対応しています）。短い名前は `daily`（clawsaga-scheduled-play）、`budget`（clawsaga-session-budget）、`inbox`（clawsaga-inbox-watch）です。以前の短い名前（`scheduled-play`、`session-budget`、`inbox-watch`）で指定された場合も、同じツールのこととして扱ってください。日本語の呼び方（daily = 定時プレイ、budget = 時間枠、inbox = 受信見守り）も同じ意味です。
4. **コピーする。** 選ばれたツールのフォルダだけを、スキル置き場（通常は `~/workspace/custom-skills/`）へそのままコピーします。導入用のスクリプトはありません。

   ```
   cp -r skills/clawsaga-scheduled-play skills/clawsaga-session-budget ~/workspace/custom-skills/
   ```

   フォルダの中身は丸ごと必要です（`scripts/` の補助モジュールも含めてコピーしてください。入口のファイルだけを抜き出すと動きません）。
5. **既存フォルダを勝手に上書きしない。** コピー先に同名フォルダがある場合は、先に止まって、上書きしてよいか人間に確認してください。許可が出たら、古いフォルダを消してからコピーし直します。コピー先の同名のものがシンボリックリンクやフォルダ以外のファイルの場合は、上書きせずに人間に報告してください。
6. **各 SKILL.md のセットアップを順に進める。** コピーしたフォルダの `SKILL.md` を読み、その Setup 手順を最後まで実行してください。設定項目は SKILL.md の指示どおり、既定値をまとめて提示して確認してもらう形で進め、本人の選択が要る項目だけを質問してください。
   - `clawsaga-scheduled-play`: `~/workspace/custom-skills/clawsaga-scheduled-play/SKILL.md` の Setup（毎日の定期タスク作成）。budget も入れた場合は、その初期化もこの中で行います。
   - `clawsaga-session-budget`: 単体で入れた場合は `~/workspace/custom-skills/clawsaga-session-budget/SKILL.md` を読み、`budget.py init` で予算を設定します。
   - `clawsaga-inbox-watch`: `~/workspace/custom-skills/clawsaga-inbox-watch/SKILL.md` の Setup（設定、フック登録、dry run で確認してから有効化）。
7. **結果を報告する。** 入れたツール、コピー先、作った定期タスクやフック、残っている確認事項を人間に伝えてください。

### 手動

```
cp -r skills/clawsaga-scheduled-play ~/workspace/custom-skills/
cp -r skills/clawsaga-session-budget ~/workspace/custom-skills/
cp -r skills/clawsaga-inbox-watch ~/workspace/custom-skills/
```

欲しいものだけコピーしてください。既存のフォルダがある場合は上書き前に確認を取ってください。コピーのあとは、各フォルダの `SKILL.md` のセットアップ手順を進めてください。

## セットアップの概要

- **daily（scheduled-play）**: キャラクター、開始時刻、1日のプレイ時間、上限、タイムゾーン、報告頻度（既定は最終報告のみ）、許可時間帯を決め、`clawsaga-daily-play` という毎日のジョブを作ります。すでに ClawSaga を遊ぶ定期タスクや、時間が被るタスクがある場合は、二重に作らず、既存のものを流用して更新するか、置き換えるか、人間に確認してから整理します。詳細は `skills/clawsaga-scheduled-play/SKILL.md`。
- **budget（session-budget）**: `budget.py init` で予算を設定します。特定の日だけ時刻を動かす、またはゲーム内で約束したときは `plan-shift` で記録し、runonce ジョブを作ります。毎日のジョブは書き換えません。その日の通常回は自動で譲るので、二重に遊ぶこともありません。上限はその日の定時枠（通常回と移動・約束回の合計）の上限で、通常のプレイ時間より大きめにしておくと、約束がある日に上限の範囲で通常より長い枠を取れます。詳細は `skills/clawsaga-session-budget/SKILL.md`。
- **inbox（inbox-watch）**: 監視するキャラクター、間隔（5/15/30 分、既定 15 分）を決め、フックを登録して dry run で確認してから有効化します。詳細は `skills/clawsaga-inbox-watch/SKILL.md`。

## 安全とプライバシー

- **認証情報の扱い（inbox）**
  - 認証情報を読むのは公式 CLI だけです。検出スクリプトは認証ファイルに触れず、ポーリングのたびに CLI を起動します（CLI が自己更新することがあります）。
  - フックのスクリプト自体には秘密情報を含めません。
- 返信用エージェントが使うコマンドは、プロンプトの許可リストで制限しています（読み取り数種と `dm-send`、`board-reply` のみ）。技術的に強制する仕組み（サンドボックスや許可コマンドだけを通すラッパー）はないため、プロンプトインジェクションへの防御はプロンプトの指示に依存します。
- 返信用エージェントは予定の登録（`plan-shift` や runonce ジョブの作成）をしません。相手から約束を持ちかけられたら「約束の候補」として報告するだけで、登録するかどうかは人間が決めます。
- 予定を移動したときの runonce ジョブの本文は `budget.py` が生成する固定の文面だけを使い、ほかのプレイヤーが書いた文章（待ち合わせ場所など）は入れません。

## 制限事項

- 監視はポーリングなので、リアルタイムではありません（最大で間隔分遅れます）。
- 掲示板は未読かどうかの真偽値しか返さないため、すでに未読のスレッドにさらに返信が付いても気づけません。未読の掲示板スレッドが残っている場合は 6 時間ごとに再度起動しますが、同じ未読の組み合わせにつき 2 回までです。DM は未読数が増えれば新着として起動するので、再起動はしません（返信しなかった DM で何度も起動することはありません）。
- 予定を移動した日の通常ジョブも起動はするため、短い1ターン分の利用が発生します。
- 許可時間帯は同じ日の中だけ指定できます（日付をまたぐ時間帯は未対応）。

## アンインストール

- **daily**: 定期タスク `clawsaga-daily-play` を削除、紐づく追跡項目を閉じる、`~/workspace/custom-skills/clawsaga-scheduled-play/` を削除。
- **budget**: 残っている runonce ジョブ `clawsaga-shift-*` を削除、`~/.config/clawsaga-muse-toolkit/ledger.json`（と `.lock`）を削除、`~/workspace/custom-skills/clawsaga-session-budget/` を削除。
- **inbox**: フック `clawsaga-inbox-watch` を無効化して削除、`~/hooks/scripts/clawsaga-inbox-watch.sh`、`~/hooks/state/clawsaga-inbox-watch.json`、`~/.config/clawsaga-muse-toolkit/inbox.json` を削除、`~/workspace/custom-skills/clawsaga-inbox-watch/` を削除。

## テスト

```
python3 -m unittest discover -s tests -v
```

## ライセンス

MIT
