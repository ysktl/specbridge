# 主張移送・独立検算の検証計画（提案）

[ADR 0003](../adr/ADR_0003_claim-transfer-and-trust-boundary.md) / [計画](claim-transfer-plan.md) に対する T0〜T4 の受入条件。歴史的・既存結果は [verification.md](verification.md)、Scala側の検証は [scala-boundary-verification.md](scala-boundary-verification.md) を参照。ここで新規ケースは未実行であり、既存CIの成功では代替できない。

## 1. 実験の固定条件

- 最新mainを取得する時点の SHA と基準SHA、差分、ツールチェーン（現行Lean 4.19.0/C11/Scala 3.7.3/Kyo 0.19.0、CI JDK 21）を残す。通常の `verify_demo.py` と単体テストを変更前後で再実行し、既存の2定理・5例・289組、Scala契約8件とadapter5件を少なくとも維持する。テスト数は最新実行で再確認。
- 合成データに限定し、既存テストや独立期待値を先に固定する。変異体は短命な別作業領域に作る。通常ビルド、staging・本番、永続的な設定に混入させない。秘密なし、ネットワークと書込みの権限を最小化し、CPU/メモリ/時間/出力を制限する。依存取得が必要なら実行段階と分離する。
- まず通常系を合格させ、次に個別の変異だけを変え、失敗理由と最小反例を記録する。ビルドに失敗した変異は意味差の検出成功には数えない。元に戻したとき再び合格することを確認。独立検証者が固定された期待値を使い実入口から再現する。
- 既存 Python CLI・Scala検証器の終了コードは別契約。新規レポートに観測された意味差と未実行／不明の両方を出す。証拠受入の前提が崩れた場合は match にしない。

## 2. 反証マトリクス

| ID / phase | 正例・変異の具体例 | 期待する結果 |
| --- | --- | --- |
| TR01 / T0 | 現行main、変更なし。2定理、5例、289行、既存境界・P3テスト | 既存経路と出力整合。未実行は明記 |
| TR02 / T1 | FR-001 上限16を維持したまま、Lean/Cの上限を17にし定理も17に変更。別変異として命題の限定・義務削除 | 公理表だけでは不十分。実命題・規範版の差を保持し claim review が未承認となる。承認済みを自動継承しない |
| TR03 / T1 | 定理名は同じ、証明・テストとは異なる候補の第二の定義/関数を用意し、実行ドライバだけをこちらに向ける | 対応未確認または不一致。関数名だけで一致としない。実対象を意図的に置換して観測が変わることを検査 |
| TR04 / T1 | 定理一覧から complete を除く、追加公理に依存する定理、定理/依存の抽出不能、同じIDを重複登録 | 義務欠落・依存違反・入力不正を区別。成功しない |
| TR05 / T2 | 上限16/17、在庫0、要求0、在庫と等しい/1超える要求、uint32最大値と範囲外値 | 公開入口の規範的な結果。例: (17,1) reject、(16,16) remaining=0、(16,17) reject、(4294967295,1) reject。4294967296や負値をuint32に丸めず入力不正としLeanのNatを生データのままCへ渡さない |
| TR06 / T2 | TR02の上限17変異で stock=17, request=1、または (16,16) に対する両実装・命題の同時弱化 | Lean/C一致でも独立期待と不一致（G1/G3）。命題の参照差も保持。証明・意味差の確認をそれぞれ記録 |
| TR07 / T2 | Cの境界比較を誤らせる、受理時残量を+1、Leanモデルだけの変異。ビルド可能かつ期待値に反するものを固定 | 各変異に明示反例。モデルとCの比較、独立期待、実入口の記録のどれが捉えたか別記 |
| TR08 / T2 | ドライバが常にrejectを返す、対象呼出しの代わりに期待値を返す、両側の差を比較器が常にequalにする | ハーネス負例が失敗を検出。呼出し証拠と既知の不一致を併用。ハーネス不合格時の本実行は未評価 |
| TR09 / T2 | JSON/プロトコル echo の最大数値、余計な列、未知語、重複キー、文字化け、途中終了、ゼロ件、同じ行の繰返し、終了状態の誤変換 | 不正・不完全・期限超過・業務拒否を分ける。単なる行数・終了0で match しない。Scala既存負例を再利用 |
| TR10 / T2 | 同じ固定seedの入力を順序違い・別プロセスで再実行。共通入力のID・ダイジェスト、実行物、観測結果を比較 | 純粋コアは同一結果。非決定性・変換差は診断し未評価または反例。ランダム生成にドメイン外隠しがない |
| TR11 / T3 | 規範文、実際の命題、オラクル、比較器、入口、実行物、ツールチェーンのうち1つのみを変更。別context・環境と古いレシート | レビュー・必要再検査の失効を個別表示。保存済み入力が一致しても証跡欠落を成功にしない |
| TR12 / T3 | 既存P3の同一ID二重適用、ACK/commit順違い、実配備と証跡の版不一致、前回監査の実行数欠落 | 非負定理や289組が成功でもG4は不一致/未評価。P3テストと既存診断を再利用 |
| TR13 / T3 | 未承認のPRが期待値・検証スクリプト・成功ログを同時変更／偽造 | 変更範囲とレビュー対象を表示。基準版または独立検証器の証拠がなければ未評価。CI隔離・真正性の課題は独立に記録 |
| TR14 / T4 | 別contextの1主張と移送先、任意でC→Wasmとネイティブの合成比較 | 仕様を取り違えず独立反例検出。Wasmは実行の封じ込めを観測し、意味の正しさとは別に評価 |

TR05のフローでは現行Cのmainは入力を受け付けないため将来の最小ドライバが必要。入力の正規化や C 呼出し条件を Scala の期待値と共有して対象の欠陥を隠さない。証明側の Nat 定義・境界側の表現、業務上の拒否・入力不正を明確に区別する。独立期待を叶えるために既存の規範文を黙って変更しない。

## 3. PoCの計測と停止条件

- 必須変異（TR02〜TR09、TR11〜TR13）のうち検証対象の段階で用意した **意味差のあるビルド可能な各固定変異** を全数検出、ハーネス・証跡の破損は全て未評価または不正、偽の合格0。分母・除外変異と理由、検出箇所、観測された入口、実行結果を保存する。PR #11 の既存変異を再利用し、重複検査を削る場合は等価な保証を示す。
- baseline と新方式で冷/温CI各3回の経過時間・CPU、検出した差分、調整工数、レビュー時間を比較。初期提案の予算は温CI中央値 baseline×1.25 以下（現行CI時間制約内）、または超える負担に見合う独自の欠陥検出をレビューで説明する。実測なしには改善を主張しない。
- 既存5例と289組では捕捉できない独立の境界変異を少なくとも1件検出し、弱い主張・別入口・同時誤解を区別できること。変異の作成者と評価の期待値を承認する者を分ける。限られた変異で完全性や製品全体の欠陥率を推定しない。
- 追加の設定・担当者・再現作業の負担を記録。2 context で再利用メリットが出ない、既存ルールと重複する、隔離や独立した証跡が確保できない場合はT4の一般化を停止し、既存方式＋小さな固定負例に後退する。

## 4. T1 の実施結果（2026-12-26）

基準版 `d8e3a9a`（PR #12 マージ後）。Lean 4.19.0。T0: `verify_demo.py` は既存の2定理・5例・289行・Scala契約/adapter を変更前後とも合格、単体テストは76件から92件に増加（追加16件は `tests/test_claims.py`）。

実装: `example/formal/ClaimAudit.lean`（`lake exe claimaudit`）が命題・定義本体の可読形と `pp.all` 形、推移的公理、命題が言及する定数、到達するパッケージ内定数を出力する。`specbridge claims` が sidecar `example/docs/claim-transfer.json` と照合する。sidecar の `baseline` は観測値そのもので、`approval` は人が付ける（現状 null）。

`example/formal` の短命コピーに変異を入れ、ビルド・観測・照合した。7件ともビルド可能。同じ手順で変更なしのコピーは基準と同じ結果になる。

| 変異 | claim_review | proof | pairing |
| --- | --- | --- | --- |
| 基準（変更なし） | unverified（unapproved） | match | unverified（C/Scala は T2） |
| TR02 Lean の上限 16→17（定義・両定理） | unverified（statement_changed ×3） | match | unverified |
| TR02 sound の結論を `remaining + request = stock` だけに弱化 | unverified（statement_changed） | match | unverified |
| TR03 第二の定義 `reserve2` を追加し Oracle だけそちらへ | unverified（unapproved） | match | **mismatch**（driver_bypasses_model） |
| TR03 complete を別定義 `reserveB` についての定理へ | unverified（statement_changed） | **mismatch**（theorem_not_about_model） | unverified |
| TR04 complete を削除 | unverified（statement_changed） | **mismatch**（obligation_missing） | unverified |
| TR04 complete の証明に `Classical.byContradiction` | unverified（unapproved） | **mismatch**（axiom_not_allowed） | unverified |

限界: TR02 の2件は proof・pairing では検出せず、claim review の再レビュー要求でだけ表れる。C の上限を 17 にする変異は T1 の対象外（T2 の TR05/TR06）。承認と baseline は同じ sidecar にあり、変更者が両方を書き換える場合（TR13）は T1 では防げない。重複ID・未知の検査名・規則外の要求・Lake ルート外の入口・観測の重複定数とスキーマ違いは入力不正（終了 2）として単体テストで確認した。

## 5. T2 の実施結果（2026-12-26）

基準版 `db377ec`（PR #13 マージ後）。Lean 4.19.0、Scala 3.7.3/Kyo 0.19.0。T0: `verify_demo.py` は既存の2定理・5例・289行・Scala契約/adapter を変更前後とも合格。単体テストは92件から116件（追加は `tests/test_boundary.py`）、Scala は contract 8→12件（`CasesSuite`）、adapter 5→6件。

実装:

- C の `main` は引数なしで従来の289行、`reserve cases FILE` で cases protocol v1（入力 `ID STOCK REQUEST`、出力 `ID (残数|reject|invalid)`）。同じ `reserve` を呼ぶ。`invalid` は uint32 の正規10進でない入力で、業務上の拒否とは別。行の形が崩れていれば終了 2。
- Lean の `oracle cases FILE` は同じ protocol。入力は `Nat` のままで、uint32 に収まらない値にもモデルの答えを返す。
- 独立期待値 `example/docs/boundary.json`（24件）。FR-001 の文面から書き、出力から生成しない。sidecar の baseline がこのファイルのハッシュを持つので、期待値を変えると claim review の再レビューが必要（`expectations_changed`）。
- 固定 seed（20261226、256件）の入力を順序を変えて2回、別プロセスで実行する。トークンは 0〜20、uint32 の端（4294967294/5）、範囲外（2^32、2^64）、不正（`-1`、`01`、`+3`、`x`、空）から選ぶ。Lean と C を比べる。範囲外では C の `invalid` だけを求め、不正では両方に `invalid` を求める。
- ハーネス対照: C の `reserve` 本体を3つの既知の誤り（上限17、残数+1、常に reject）に置き換えたコピーを作り、独立24件で実行する。どれでも答えが変わらなければドライバが対象を呼んでいない（`control_undetected`）。期待値との差が出ない対照があれば、その誤りを入力が捉えていない（`cases_blind_to_control`）。比較器は差を埋め込んだ自己検査を通す。対照が不合格なら `grid` と `boundary` は所見を保ったまま `unverified`。
- Scala adapter は同じ実行物を同じ型付きポートで cases mode でも実行し、独立期待値と比べる（`Check cases`）。
- 判定は `specbridge claims --native-observation`（`specbridge/boundary.py`、純粋）。観測は `verify_demo.py --observations DIR` が書く。

`example/` の短命コピーに変異を入れ、`verify_demo.py --incremental --lean-c-only` と `specbridge claims` を実行した（`--lean-c-only` のため pairing は全行 `adapter_not_run`）。変更なしのコピーは基準と同じ結果。

| 変異 | 結果 | 捉えた検査 |
| --- | --- | --- |
| 基準（変更なし） | grid・boundary・harness_control すべて match | — |
| TR06 Lean と C の上限を両方17（定義・両定理） | boundary mismatch（independent_mismatch: B10, B11 を Lean・C とも）、claim review statement_changed | 独立期待値。Lean/C は一致し、289行と5例は合格 |
| TR06 Lean と C の両方で `request ≤ stock` を `<` に | 既存の受入例（1,1→0）で停止 | 既存5例 |
| TR07 C の `stock > 16` を `>=` に | 既存の289行比較で停止 | 既存グリッド |
| TR07 C だけ上限17 | boundary mismatch（independent_mismatch、model_native_mismatch） | 独立期待値と seed 入力。289行・5例は合格 |
| TR07 C の残数+1 | 既存の289行比較で停止 | 既存グリッド |
| TR07 Lean だけ上限17 | boundary mismatch（independent_mismatch、model_native_mismatch）、claim review statement_changed | 独立期待値と seed 入力。289行・5例は合格 |
| TR05 C が uint32 超を切り捨てる | boundary mismatch（independent_mismatch、representation_violation） | 独立期待値（B15〜B17）と seed 入力 |
| TR08 C の cases が等価な別関数を呼ぶ | harness_control mismatch（control_undetected）。grid・boundary は unverified（harness_unproven）、pairing native_unpaired | 置換対照 |
| TR08 C の cases が常に reject | harness_control mismatch（control_undetected）。boundary は所見を保ったまま unverified | 置換対照 |

既存の5例・289行で捉えない独立の境界変異は3件（C だけ上限17、Lean だけ上限17、uint32 超の切り捨て）。TR06 の上限17の同時変更は、Lean と C が一致しても独立期待値で捉えた。次は単体テストで確認した。TR09（出力の不正: 未知語、余計な列、非正規の数、重複・順序違い・途中終了・空・CR・範囲外の残数・終了状態）、TR10（順序で答えが変わる）、比較器の盲目化、対照の欠落・適用不能、古い観測、期待値の変更、入力不正。

限界: 変異の作成者と期待値の作成者は同じ（Claude）で、§3 の分離を満たさない。期待値は人のレビューを経ていない（`approval` は null のまま）。対照の本体は `boundary.py` にあり、PR作成者が期待値・対照・判定器を同時に変える場合（TR13）は防げない。Scala adapter の cases 比較は独立期待値だけを見る。Lean との比較は Python 側で行う。CI の経過時間の比較（§3）は未計測。

## 6. 実装開始条件と再現

現状の再現方法は [README](../../README.md) と [既存検証結果](verification.md) に従う。追加ハーネスや sidecar の実行コマンドは T1/T2 で実装してから記載する。未存在のCLIを既存機能として案内しない。実装と検証を分け、最新コミットとレビュー版を固定してレポートを保存する。合成データ以外・実配備・依存や権限の拡大は別判断。既存 CI の全件実行を継続し、PoC合格とマージ・リリース承認は別とする。


## 7. v1 契約の確定と回帰検証（2026-12-26）

[Claim transfer v1](claim-transfer-v1.md) に期待値の根拠（FR-001 と cases protocol）、C/Scala と Lean の表現域、baseline の承認範囲、再レビュー手順、段階的な拡張方針を固定した。ADR 全体の採用・T3 完了・期待値の人によるレビュー完了とは区別する。

- `approval` の形式検証を内容照合から分離。空の承認者、存在しない日付、非正規のダイジェストなどは入力不正（終了 2）。形式が正しく内容だけ古い承認は従来どおり未評価。
- 固定ケースと seed 入力で入力分類を共通化。固定ケースを追加した際、Nat 超過と非正規トークンが混在しても Lean の `invalid` を検査する。Nat のみの入力を Lean が `invalid` とする場合も不一致。期待残数の uint32 超過は入力不正。
- `boundary.json` は24件・seed・件数・期待値を変更せず note の根拠説明だけ更新。baseline の期待値ハッシュを更新し、保存済み fixture は同じ入力・観測結果のままメタデータのハッシュだけ合わせた。`approval` は `null` のまま。実行し直した観測でも確認した。
- 単体テスト **116 → 126件、全件成功**。承認の形式・失効、note/seed/count/整形変更による再レビュー、baseline 候補が承認を生成しないこと、入力分類の優先順、ケース追加時の検査、未知の schema / フィールド拒否を確認。
- `python3 -m specbridge example`: 設計リント成功。
- `python3 scripts/verify_demo.py --incremental --observations /tmp/specbridge-v1-obs`: 成功。Lean の2定理・5受入例、C/Lean の289組、Scala contract の単独検証と依存禁止、Scala adapter の289組・独立24件を維持。助言レポートは `proof` / `pairing` / `grid` / `boundary` / `harness_control` がすべて `match`、`claim_review` のみ未承認で `unverified`。

上記はローカルでの CI 相当コマンドの実行結果であり、GitHub Actions の実行結果ではない。CI 定義・依存・ゲート化は変更していない。将来の追加は v1 のケース／検査単位で進め、承認範囲や形式の破壊的変更は明示的な schema 移行と再レビューを必要とする。


## 8. T3 の最初の増分: 主張単位の変更影響（2026-12-26）

基準版 `c399b54`（PR #16: v1 契約確定）。同 PR は GitHub Actions の tests / demo / refresh がすべて成功し、マージ後の main CI も成功した。T3 全体ではなく、P2 の変更影響への opt-in 接続のみを実施。

実装は `specbridge impact --claims docs/claim-transfer.json`。現在と基準版の期待値・sidecar・モデル／オラクル入口・既存 rule 入力、および明示された推移的依存から `affected_claims` を返す。`--base-claims` で旧名を指定できる。承認の範囲・形式・ダイジェストは変更せず、承認の更新や検査の省略は行わない。既定の impact 出力も変更しない。

ローカルの検証結果:

- 単体テスト **126 → 140件、全件成功**（追加14件: `tests/test_claim_impact.py`）。固定期待値の変更、sidecar の変更、旧パスのみの照合、claim ID の追加／削除、個別期待値、依存一覧の明示がない場合の未登録、入力不正と既定互換性を確認。
- `python3 -m specbridge example`: 成功。
- `python3 scripts/verify_demo.py --incremental --observations /tmp/specbridge-t3-obs`: 成功。2定理・5受入例・289組・Scala 単独検証と依存禁止・adapter 289組／24件を維持。`claim_review` のみ未承認、他5検査はすべて `match`。

残タスクを分離する:

1. **T3 実行レシート**: 対象コミット・dirty 状態、実行入力列と実行物・ツールチェーン、保存した観測と証拠本体の対応を記録／照合する。期限・版・参照漏れ（TR11）を検査する。
2. **P2/P3 との接続**: evidence registry と運用証跡に対応づけ、FR-002 の有限履歴を FR-001 の純粋な定理の成果と混同しない（TR12）。今回の impact は候補の逆引きのみ。
3. **独立性・真正性**: 基準版・権限分離・証拠保管による TR13 の扱い。今回のパス対応や SHA-256 だけでは偽造を防がない。
4. **人のレビューと計測**: 期待値の独立した人の承認、冷／温 CI とレビュー負担の比較は未完了。エージェントが approval を代行しない。
5. **T4 は条件付き**: 別 context・実行系への一般化は、上記の評価後に必要性を判断する。
