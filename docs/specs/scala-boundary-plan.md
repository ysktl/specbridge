# Scala 実装境界と運用証跡の導入計画（P2 / P4）

状態: 採用（[ADR 0002](../adr/ADR_0002_scala-boundary-evidence.md)）。S1 と S2 の依存取得まで実装済み、S2 の scope manifest と S3 以降は未着手。提案時の基準: SpecBridge main `47d8b8e0b96932a24c3f47674d48dcaa59b87426`。実行結果は [verification.md](verification.md) と [検証計画](scala-boundary-verification.md) の「状態」列を参照。

## 1. 利用者と検証価値

主対象は複数チーム・複数モジュールの Scala 3 システムで、設計契約の責務を管理する開発者とレビュー担当者。Scala のエフェクトでプロセス/ネットワークを制御し、重要な純粋規則は Lean/C 側に置く。運用担当は「なぜこの検査を取り直すか」「何がまだ不明か」を判断できること。小規模な単一ファイルや Scala を使わないプロジェクトには必須にしない。

ユーザーストーリー（仮説）: 在庫の境界契約を管理する担当者が、共有モジュールの変更後に影響するルールと必要な再検証を知りたい。Lean が既に証明済みでも、Scala の復号が誤って拒否を成功に変えたときは差分の原因を出し、承認前に失敗として見えるようにしたい。

## 2. 運用知見の採用判断

| ID | 一般化した知見 | SpecBridge の現状・不足 | 採否 |
|---|---|---|---|
| SC-01 | 純粋ルールと I/O 層をパッケージ名でなくビルドの classpath で分ける | Check.scala が検証・ファイル/プロセス I/O を兼ねている。純粋契約検証を独立に試験したい | P4・優先 |
| SC-02 | 永続化/通信の値は境界で厳密に復号し、未知値を安全そうな既定値にしない | グリッドの prefix/行数/全文比較中心で失敗の分類は未構造化。CLI の `require` と出力マーカーは型付き証拠ではない | P4・優先 |
| SC-03 | ポートと実装を分け、期待する失敗を型にする。再試行の可否は操作契約で判断 | 現行子プロセスの異常終了・時間超過は失敗にはなるが、業務拒否・反例・未評価の種別を構造化していない | P4・優先 |
| SC-04 | 境界値と変異テストで、正常系の一致だけでは欠陥を殺せないことを確認する | 289組は0..16のみ。5件の独立例は価値があるが、壊れた出力、型境界、欠落、共通の誤解まで網羅しない | P4・優先 |
| SC-05 | 複数 sbt プロジェクトの実 classpath 依存を収集し、影響分析へ渡す | `specbridgeDeps` は同一コンパイル単位の Zinc 依存のみ。異なる subproject の依存は [impact-v1](impact-v1.md) に明記された未対応範囲 | P2・優先 |
| SC-06 | ビルド・配布・実動作の証跡を分離し、起動/応答/メモリを同条件で測る。旧版を残し切戻せる状態で切り替える | Python 分析器とローカルの Scala 検証器が主対象。配備サービスの必要性・SLO・資源予算は未決 | 条件付き・後続 |
| SC-07 | 副作用と記録の原子的な境界、確認済み結果と受付の区別 | P3 の配送・ACK・コミットの証跡は存在。Scala 側への DB/Outbox 新設は不要 | 既存 P3 の規約を参照、重複実装しない |

## 3. 提案構成

```text
Markdown requirement / rule / ref
  | independent acceptance fixtures and explicit obligations
Lean theorem + oracle          C pure implementation
  | actual oracle grid          | local executable
  +-----------------------------+
                |
  adapter: Scala/Kyo (I/O, timeout, cancellation, scheduling)
                | dependsOn (one way)
  contract: Scala stdlib only (protocol decoder, typed results, grid validation)
                |
  normalized report -> existing Python verifier / evidence registry (separate)
```

配置（実装済み）:

```text
example/scala/
  build.sbt / project/build.properties   # contract・adapter・集約用 root。pin は従来どおり
  contract/project.scala                 # Scala CLI 用: Scala 版と MUnit（Test のみ）
  contract/src/main/scala/Report.scala   # Outcome, Status, Finding, Report
  contract/src/main/scala/Grid.scala     # プロトコル v1 の厳密な復号と照合
  contract/src/test/scala/GridSuite.scala
  adapter/project.scala                  # Scala CLI 用: Kyo と MUnit（Test のみ）
  adapter/src/main/scala/Check.scala     # NativePort, ProcessNative, KyoApp の入口
  adapter/src/test/scala/CheckSuite.scala
```

ポートと実装が小さいうちは1ファイルにまとめる。分けるのは実装が増えてから。

純粋側はプロトコルの構文・完全性・照合のみ。予約の減算ルールは Lean/C を正本とする。独立した期待値は規範文から別管理し、実装と同じ関数から生成しない。実装側は capability をポートとして引き受ける。テストでは固定の戻り値・失敗を渡す偽ポートと、隔離した実子プロセスの両方を使う。

`contract` は production で Kyo や JSON ライブラリ・adapter の classpath を持たない。MUnit 等を選ぶ場合は Test のみ、実バージョン互換性を別途確認。コンパイルの禁止方向テストは、`verify_demo.py` が一時ディレクトリの contract の写しに adapter と Kyo を import するプローブを置き、両方の import がそれぞれのエラーで失敗することを確認する（通常のビルドには混在させない）。JDK の I/O は標準クラスパスにあるため、ソース規約・否定テスト・レビューも必要。旧 `Check.scala` の検査は新経路がすべて含むため、旧経路は残さず置き換えた（ADR 0002「採用時の見直し」）。

## 4. 境界の契約

### 4.1 値・失敗の分類

- `ReservationOutcome`: `Accepted(remaining)` または `Rejected`（業務契約の有効な結果）。
- 境界の失敗: 子プロセスについては `PortFailure` の `StartFailed`、`TimedOut`、`OutputLimitExceeded`、`NonZeroExit`、`CleanupFailed` を実装した。出力の不正（`MalformedResponse`、`IncompleteGrid` に当たるもの）は行ごとの理由付き `Finding` にし、オラクルの不正は `Invalid` にする。`TransportUnavailable` と `Cancelled` はネットワーク越しのポートや取消を導入するときに追加する。外部 API は別途 typed port を検討し、例外は境界の既知の recoverable な失敗だけを変換する。致命的例外や interrupt を握りつぶさない。
- `Status`: `Match`（必須検査全て・対象版一致）、`Mismatch`（正しく復号できた値が異なる、又は別に定義された義務への具体的な反例）、`Unverified`（実行不能、出力の欠落・不正等）、`Invalid`（入力契約が不正）。`Rejected` は `Mismatch` でも `Unverified` でもない。

既存の Python CLI の exit code は変更しない。Scala 検証器 `Check` の終了コードは match=0, mismatch=1, invalid=2, unverified=3（実装済み。`verify_demo.py` は 0 と完了文の両方を要求する）。子プロセスの終了コードとは別。結果を観測できないだけの場合は mismatch と断定しない。複数の所見がある場合は個別の証跡を全て残す。集約は invalid → mismatch → unverified → match の優先順で非成功を維持し、未評価項目の有無を別フィールドで残す。

### 4.2 プロトコルと資源・再試行

現行 C の行プロトコル（stock request remaining または reject）を v1 とする。全289組を既知の順序で1回ずつ要求。数字は10進非負の正規形、範囲を検査してから型にする。追加列、余計な行、重複キー、欠落、未知語、桁あふれ、負数や不正UTF-8を拒否。行末の扱いは既存 Lean/C 出力を基準に固定し、LF/CRLF の差は契約に明記する（プラットフォーム対応を実測するまでは Linux の既存形式）。有効な拒否行は業務拒否として扱う。0..16 を超える境界テストでは、この固定グリッドを広げたふりをせず、C の新たな明示入力ハーネスと Lean/独立した参照期待を別で設ける。

旧 Check.scala は child の終了後に32 KiBを確認していたため、実行中のファイル増大を抑える上限ではなかった。`ProcessNative` は stdout を実行中に読み、32 KiB を超えた時点で子プロセスを止める。stderr は捨てる。期限と確実な終了確認を持つ。取消は未実装。超過時は終了・証跡破棄を行い、残存プロセスの確認ができなければ未評価とする。コマンド引数は配列、許可された実行ファイル、短命な作業領域、最小環境変数を使用し、シェルや任意の外部リポジトリ実行を認めない。子孫プロセスやOS制限は JVM API のみで完全な隔離とは主張せず、隔離実行環境を前提とする。

既定は自動再試行なし。同じ純粋処理でもプロセスの副作用が不明なら無条件で再試行しない。将来、読み取り専用/冪等が確認できるポートに限り、試行上限・全体期限・待機・記録を追加する。P3 の永続化と ACK の契約は別の証拠として維持。

### 4.3 P2/P4 証跡の連携

新しいレポートは最低限 schema, rule, environment, revision, protocol-version, expected-check-ids, per-check result (id/status/reason), 実行対象とオラクル・独立受入例の digest, build/toolchain digest, start/end, limit/attempt count を持つ想定。期待 ID 集合は実行結果とは別の固定 manifest が指定する。空の集合、重複・余分なID、欠落、対象や観測範囲の不一致、バージョン不明は成功扱いしない。内容照合だけでは出所の真正性を保証しない。標準出力の完成メッセージだけを判定根拠にしない。

既存 [evidence-registry-v1](evidence-registry-v1.md) の conditions / toolchain / files / dependencies に接続する。内容ハッシュから source の真正性を推断せず、実行責任者・対象版・検査条件を別の証跡で確認する。レジストリは現状どおり再利用候補の判定であり、意味の正しさやリリースを保証しない。

## 5. 複数 sbt プロジェクトの実依存

最小 PoC は `contract` と `adapter` の2プロジェクト。sbt の `dependsOn` が classpath を決め、`aggregate` はタスクの起動に関わるだけである（[sbt 2公式](https://www.scala-sbt.org/2.x/docs/en/guide/multi-project-basics.html)）。実際に観測する抽出方法（sbt 2.1.2 の task/lookup）はスパイクで確認する。設定ファイルの文字列検査だけを観測として扱わない。

- 既存 `specbridgeDeps` のプロジェクト内 Zinc 関係（導入版では変更なし）に加え、対象構成 Compile の実 classpath project edges、その project/source inventory、source root、生成コード、build definition、外部依存の解決版・digest を記録する。Test scope は分ける。未対応の構成（生成コード/外部ビルド等）は scope に明示。
- 同じビルド内の跨モジュールのソース対応は Zinc から得られる（実装済み）。下流の分析は上流のクラスを外部依存としてバイナリ名（例: `specbridge.contract.Grid$`）で記録する。上流の分析の `productClassName` を逆引きしてソースクラス名に戻し、`definesClass` でソースに対応づける。
- 正確な跨モジュールのソース対応が得られない時（別ビルド、生成コード等）は、依存側モジュールの対象ソース全てから依存先モジュールの対象ソース全てへの保守的な辺を既存 schema 1 ファイルグラフへ展開。依存先の変更を間接依存として検出する。個別の型参照より広くなるが、集約だけの辺は加えない。大規模化して辺数が予算を超えたら全件へ戻し、切り捨てない。
- 別の scope manifest（提案）で revision、対象プロジェクト/構成・期待ソースと観測済みソース、project edges、未対応/失敗を明示。登録済みグラフとの照合前に inventory を照合する。現行 `deps --check` は出力された辺だけを比較するため、ソースやタスクごとの欠落を「match」と誤解しない。
- ビルド定義・ビルドプラグイン・解決依存・生成規則の変更、ソース inventory の不一致、依存解決不能は全件検査。外部 JAR はルート内ソース辺に偽装せず入力 fingerprint として扱う。マニフェストの新スキーマは別 PR で定義。比較対象と版を明示し、影響分析は advisory のままにする。

## 6. 指標と運用の判断

まずローカル/CIで現行経路と提案経路を同じ入力・同じ pin・同じ runner で各3回。cold/warm wall time・ピークRSS・生成物サイズ・テスト結果の完全性・診断の識別率を測る。CI demo は現在20分 timeout。暫定採用上限は全件CIがその制限内、かつ warm の中央値が基準の1.25倍以内、または追加時間に見合う必須欠陥検出をレビューで承認。測定がなければ性能改善とは言わない。クラウド価格・本番性能はこのローカル測定から推定しない。

サーバを配備する必要が実際に生じたら、同一の配布物で健康確認、起動時間、メモリ上限、失敗時の縮退、rollback可能性を測る。コンテナのCPU/RAM・JVM最適化・スケジューリングはその時点のワークロード、SLO、使用量と最新公式仕様で比較。先にクラウド資源や移行を確定しない。

## 7. 実装順（未着手）

| PR | 内容 | 完了条件 |
|---|---|---|
| S0 | 基準の CI、ビルド pin、現行検証ログ・依存観測の scope を保存。提案の採否と受入例を独立レビュー | 完了（PR #10 のレビューと採用）。V01 |
| S1 | 2モジュール、純粋プロトコル/結果型、偽ポート＋独立負例。期限・出力上限付きの子プロセスも前倒しで実装。Lean/C は維持 | 完了。V02–V05、V09 の一部 |
| S2 | sbt 横断依存の観測・scope 完全性および既存の deps / impact 接続（advisory） | 依存の取得と impact への接続は完了（V06）。scope manifest と V07–V08 は未着手 |
| S3 | 取消、構造化レポート（JSON）と期待 ID manifest、計測 | V09 の残り、V10–V12 |
| S4 | 対象を拡張する必要がある場合のみ変異ツール/配備PoC、採用可否再評価 | V13–V14。副作用のない検証、独立判断。不要なら延期 |

実装開始時は各 PR に要求/検査ID、最小変更、独立した負例、CI 成果物、未確認点を含める。Freehand/Codex 等を使うなら対象コミット・手順・停止条件を固定して実装と別レビューを分離し、実行結果を生成者自身の説明だけで採用しない。継続失敗時は最大3回の修正後に止めて原因/最小再現を残す。既存の検証を弱める修正や本番への配備は別承認。

## References
- [ADR 0002](../adr/ADR_0002_scala-boundary-evidence.md)
- [仕様・変更影響分析](impact-v1.md)、[証跡レジストリ](evidence-registry-v1.md)、[障害履歴](failure-histories-v1.md)
- [Java 21 ProcessBuilder](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ProcessBuilder.html) / [Process](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Process.html)
- [Stryker4s 公式](https://stryker-mutator.io/stryker4s/quickstart/)（互換性確認は導入時）
