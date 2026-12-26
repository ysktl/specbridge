# Claim transfer v1: 境界期待値と主張レビュー

状態: **T1/T2 の入力契約として確定**（2026-12-26）。[ADR 0003](../adr/ADR_0003_claim-transfer-and-trust-boundary.md) 全体の採用や T3/T4 の完了を意味しない。[計画](claim-transfer-plan.md) の設計例ではなく、本書を現在の `boundary.json` と sidecar `approval` の契約とする。

対象は同梱サンプルの FR-001。FR-002 の耐久性・二重適用、一般の C の完全正当性、証跡の真正性は対象外。レポートは引き続き助言用途とし、既存の CI・終了コード・マージ制御を変更しない。

## 1. 境界期待値

### 1.1 ファイルと根拠

`example/docs/boundary.json` の schema は `specbridge.boundary-cases/1`。トップレベルは `schema`、`rule`、`requirements`、`note`、`cases`、`random`。未知キー・重複キー・未知 schema は受理しない。

- `cases` は空でない配列。各行は文字列4要素 `[ID, stock, request, answer]`。
- ID は `[A-Za-z0-9_-]{1,32}`、ファイル内で一意。入力順と ID を保って各入口へ渡す。
- stock / request は数値ではなく**未正規化のトークン**。不正値や空文字を試験するため、読み込み時に数値へ変換・補正しない。ASCII スペースを含むトークンは受理しない。
- answer は残数の正規10進文字列、`reject`、`invalid` のいずれか。残数は uint32 の範囲。
- `random` は正の整数 `seed` / `count`。固定ケースとは別に入力を生成し、異なる順序・別プロセスで2回実行する。seed 入力の業務結果を独立期待値とは呼ばない。

業務上の受理・拒否・残数は [FR-001](../../example/docs/requirements.md) に由来する。入力表現の不正は **cases protocol v1 の契約**に由来し、FR-001 の自然文だけから導いた条件ではない。期待値を Lean・C・Scala の出力から生成しない。

### 1.2 C / Scala に対する期待値

第4要素は **C の cases 入口と、その実行物を呼ぶ Scala adapter に対する期待値**。次の順に判定する。

| 優先順位 | 条件 | 結果 |
| --- | --- | --- |
| 1 | いずれかのトークンが uint32 の正規10進表現でない | `invalid` |
| 2 | `stock > 16`、`request = 0`、`request > stock` のいずれか | `reject` |
| 3 | 上記以外 | `stock - request` の正規10進文字列 |

正規10進は ASCII の `0` または `[1-9][0-9]*`、uint32 の範囲は `0..4294967295`。負数、先頭ゼロ、`+1`、小数、16進表記、空文字、uint32 超過は `invalid`。丸め・切り捨て・符号変換をしない。

現在の24件はこの規則で維持する。特に `(16,16) → 0`、`(17,1) → reject`、`(4294967295,1) → reject`、`(4294967296,1) → invalid`。

### 1.3 Lean に対する適用

Lean モデルの入力は `Nat` であり uint32 に制限しない。両トークンの分類は固定ケース・seed 入力で共通にする。

| 入力の分類 | C / Scala | Lean |
| --- | --- | --- |
| 両方が uint32 の正規10進 | 固定期待値と比較 | 同じ固定期待値と比較。seed 入力では Lean と C を比較 |
| 両方が正規10進で、少なくとも一方が uint32 超過 | `invalid` | Nat としてモデルを実行。C 用の `invalid` は要求しないが、Lean が `invalid` を返せば不一致 |
| 少なくとも一方が非正規トークン | `invalid` | `invalid` |

非正規トークンの判定を uint32 超過より優先する。例: `("4294967296", "-1")` は両側で `invalid`。

B15〜B17 は C の表現域だけを超える。現在の Lean モデルの答えは `reject` だが、ファイルの `invalid` を Lean に比較しない。C の表現域に合わせて Lean の入力を切り捨てない。

### 1.4 業務結果と実行失敗を分離する

protocol の入力は `ID STOCK REQUEST\n`、出力は `ID ANSWER\n`。空トークンもフィールドとして保持する。三つのフィールドでない入力行などの protocol エラーは終了 2 であり、ケースの `invalid` とは別。

期限超過・途中終了・出力欠落・不正出力・非ゼロ終了を `reject` / `invalid` に丸めない。観測が使えなければ `unverified`。ハーネス対照が合格しない場合、`grid` / `boundary` の所見は残すが判定根拠には採らず `unverified` にする。既知の誤り3件、比較器の自己検査、厳密な出力復号を維持する。

## 2. sidecar と承認

`example/docs/claim-transfer.json` の schema は `specbridge.claim-transfer/1`。プロジェクトの contract-v1 に新しい必須フィールドを追加せず、opt-in の sidecar とする。

### 2.1 承認対象

各 claim の `baseline` は次を記録する。

| 項目 | v1 の内容 |
| --- | --- |
| `lean_version` | 観測に使った Lean バージョン |
| `requirements` | 対象 ID と要求行の文面 |
| `declarations` | モデルの型・定義本体、定理の命題。可読表示と exact 表示の SHA-256 |
| `expectations` | 期待値ファイルの相対パスとファイル全体の SHA-256 |

ファイルのハッシュは既存の `read_file` で読み込んだ UTF-8 テキストに対するもの（改行は Python のテキスト読み込みで LF に正規化）。期待値だけでなく note・seed・件数・空白／整形の変更も再レビュー対象。意味同一性の自動判定はしない。

承認ダイジェストは `baseline` を `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",", ":"))` で直列化した UTF-8 テキストの SHA-256。オブジェクトのキー順・sidecar 自体の整形には依存しない。

### 2.2 approval の形式と意味

`approval` は `null` または次の3キーだけを持つオブジェクト。

| キー | 値 |
| --- | --- |
| `by` | 空白だけではない承認者名の文字列 |
| `on` | 実在する暦日。厳密な `YYYY-MM-DD` 形式 |
| `baseline_sha256` | 小文字16進64文字の baseline ダイジェスト |

不正な形式は入力不正（終了 2）。形式が正しくても、承認者の本人性・権限・独立性を機械的に保証するものではない。

承認は「記録された要求・命題・定義・独立期待値の対応が適切である」という**人の内容レビュー**。テスト成功フラグ、sidecar 全体の承認、マージ／リリース承認ではない。変異を作成する者と期待値を承認する者を分け、分離を満たさない場合はその限界を記録する。エージェントが架空の承認者で埋めない。

### 2.3 claim_review の判定

以下を上から順に適用する。

| 条件 | 判定・所見 |
| --- | --- |
| baseline が `null` | `unverified / no_baseline` |
| Lean バージョンが異なる | `unverified / comparison_unavailable` |
| 要求行・命題／定義・期待値ファイルが記録と異なる | `unverified / requirement_changed`、`statement_changed`、`expectations_changed`。複数の差分を保持 |
| 観測は一致するが approval が `null` | `unverified / unapproved` |
| 承認ダイジェストが baseline と異なる | `unverified / approval_stale` |
| 観測と baseline が一致し、承認ダイジェストも一致 | `match` |

承認を更新しても `proof`・`pairing`・`grid`・`boundary`・`harness_control` の判定は置き換えない。総合結果は不一致を優先し、次いで未評価、一致とする。

### 2.4 更新手順

1. 信頼できる環境で要求・モデル・定理・独立期待値をレビューし、既存の全件検証を実行する。
2. `verify_demo.py --observations DIR` で観測を保存する。
3. `specbridge claims ... --baseline` で候補 baseline とダイジェストを出力する。このコマンドは候補出力の成功で終了 0 になり、検査合格や承認を意味しない。
4. 人が候補と差分・残留前提を確認し baseline を更新する。古い approval は引き継がず、再承認までは `null` とする。
5. 独立した人のレビュー後に `by` / `on` / `baseline_sha256` を付け、再照合する。

今回の仕様確定は期待値の人によるレビュー完了とはみなさず、同梱 sidecar の `approval: null` を維持する。未承認の `claim_review` が `unverified` でも既存デモ CI の合否を変えない。

### 2.5 v1 に残る信頼前提

承認ダイジェストは **baseline のみ**を束縛する。`allowed_axioms`、`required_checks`、rule や入口の設定、検証器／ハーネスのコード、C／Scala の成果物、実行レシート全体は承認対象に含まれない。対応する検査は行うが、それらの変更をすべて承認失効として追跡する機能ではない。

baseline と approval は同じファイルにあり、変更者が両方を書き換える攻撃を防げない。別管理の基準版・レビュー権限・CI 隔離・証拠の真正性は T3 の課題として残す。

## 3. 段階的な拡張

CI を維持しながら、小さな単位で仕様・実装・正例／負例を追加する。未知のものを無条件に許す「拡張性」にはしない。

- **ケース追加**: v1 の4要素形式を維持したまま ID を追加できる。期待値を先に固定し、入力表現・モデルとの差・対照の検出力を確認する。既存24件・seed 入力・負例を削らず、ハッシュと baseline を更新して人が再レビューする。
- **検査追加**: 既存の `required_checks` と検査単位の結果を使う。新しい検査名は実装・仕様・未観測時の `unverified`・正例／負例をそろえてから明示的に登録する。未知の検査名を黙って省略せず、既存 claim の検査集合を自動で拡大しない。
- **入力検証と照合を分離**: approval の形式検査は `validate_approval`、内容の束縛は `review`。入力表現の分類は `input_class`、業務期待値は独立ファイル、実行はハーネス、照合は純粋な判定処理に保つ。新しい業務期待値を実装出力から推定しない。
- **破壊的な意味変更**: 行形式、表現域、承認範囲・ダイジェスト方式などを変える場合は、該当 schema の新バージョンと明示的な移行を設ける。未知の schema / フィールドは引き続き入力不正。旧承認を新しい意味へ自動継承しない。
- **導入順序**: 全単体テスト、設計リント、Lean/C/Scala デモの既存経路を維持する。新しい観点はまず助言として追加し、リリースゲート化・検査省略・自動承認は別判断にする。

主張単位のファイル変更候補は [impact の opt-in 拡張](impact-v1.md)（`--claims`）で確認できる。これは v1 の承認範囲を変更せず、再確認候補だけを返す。

実施記録は [検証計画](claim-transfer-verification.md)。未実装の拡張点を既存機能として案内しない。
