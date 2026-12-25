---
id: "0002"
status: Accepted
date: "2026-12-26"
---
# ADR 0002: Scala の実装境界をビルド・型・独立した証跡で守る

## Context

[ADR 0001](ADR_0001_separate-evidence.md) は Lean/C に純粋な規則を、Scala/Kyo にオーケストレーションを置く。提案時点の `example/scala/Check.scala` は、C の子プロセスの起動・出力の検査・Lean の有限グリッドとの照合を1ファイルで行うテスト専用アダプタだった。[verify_demo.py](../../scripts/verify_demo.py) は独立した5件の受入例を先に確認する。どちらも実サービスの Scala 運用保証ではない。

当時の `build.sbt` は同一コンパイル単位の Zinc ソース依存だけを出力していた。複数 subproject を持つ導入先では、モジュールの境界と跨る依存が別途必要になる。規則が証明済みでも、未知の境界値が既定値に置換される、I/O 失敗が業務上の拒否に混同される、依存が記録されず証跡が再利用される、といった実装上の誤りは残り得る。

## Decision

1. **境界の物理的分離**：sbt の2モジュール（純粋な契約/検証ロジックの `contract` と、Kyo を使う実行側の `adapter`）に分ける。後者から前者への依存だけを許す。純粋側の本番依存には Scala/JDK の必要部分以外を入れない。ビルド境界だけで純粋性を数学的に保証できるとは主張しない。I/O・可変グローバル状態等の禁止は独立チェックとレビューで補う。
2. **型で失敗を区別**：正常値、契約上の拒否、観測された相違、未評価（タイムアウト・欠落・実行環境不明等）、入力不正を分ける。境界で厳密に復号し、未知コード・不正な数値・欠落を既定の成功/拒否に変換しない。Kyo の具体的な失敗効果 API は現行 pin で検証し、最初は通常の enum / Either による契約を優先する。
3. **依存の観測範囲を明示**：sbt の classpath dependency と集約（aggregate）を混同しない。同じビルド内の subproject 間の辺は、Zinc の外部クラス依存を生成元の分析でソースに戻して得る。ソースに戻せない依存（別ビルド、外部 JAR、生成コード）は辺にせず、未観測の範囲として残す。P2 の既存グラフを利用し、CI は全件検査を継続。将来の省略可否は別 ADR。
4. **独立オラクルと負例**：現在の全289組・受入例・公理検査を維持した上で、異常系と境界の変異を追加し、テストそれ自体が欠陥を見逃さないことを確認する。スコアの高低だけでは採否を決めない。
5. **運用の別証跡**：配布物、起動、メモリ、タイムアウト、プロセス終了、復旧は要求に沿って計測する。特定サービスや別プロジェクトの計測値をそのまま目標にしない。クラウド導入や Kyo 更新を今回の前提にしない。

## Scope / Non-goals

対象は P2（変更影響・証跡）と P4（実装境界）の Scala 側縦断スライス。初期は OSS 内の合成データと信頼済みサンプルのみ。既存 Python CLI、Lean/C の正本、Cloudflare staging 証跡は変更しない。業務ロジックを Scala で再実装して同じ設計ミスを増やさない。Kyo 0.19.0 / Scala 3.7.3 / JDK 21 / sbt 2.1.2 の基準を維持する。GraphQL、ZIO、Kafka、Outbox、Scala Native、JVM 配布形態・コンテナ設定の一括導入は対象外。自動マージ、リリースゲート化、未信頼リポジトリのビルド実行、本番障害の注入も対象外。

## 採用時の見直し（2026-12-26）

PR #10 の提案を受け入れ、実装で次の点を改めた。

- **旧経路を残さず置き換える**：提案は現行 `Check.scala` を対照として残す案だった。旧経路の検査（終了状態・件数・行の接頭辞・全文一致）は新しい `Grid.verify` がすべて含み、同じ `verify_demo.py` の289組と受入例で確認できる。二重運用を避けるため、`Check.scala` を `adapter` に移して書き換えた。
- **跨モジュール依存は保守的な全対全ではなく正確な辺**：sbt 2.1.2 で、`adapter` の Zinc 分析は `contract` のクラスを外部依存（`Grid$` のようなバイナリ名）として記録する。`contract` 側の `productClassName` で元のソースへ戻すと、ソース単位の辺が得られる。全対全の展開はこの方法で戻せない場合の後退策として計画に残す。
- **CI の境界検査は Scala CLI で行う**：CI に sbt の取得を追加せず、各モジュールの `project.scala` に Scala CLI の依存を置く。`contract` を単独でテストすれば Kyo も adapter もクラスパスにない。さらに Kyo と adapter を import するプローブがそれぞれのエラーで失敗することを確認し、`contract` に依存が足された場合を検出する。sbt では `dependsOn` が同じ境界を表し、`specbridgeDeps` は手動で実行する。
- **子プロセスの資源制御を S1 に前倒し**：実行中に標準出力を読み、32 KiB の上限を超えたら子プロセスを止める。期限、空の環境変数、シェルなし、終了確認の失敗を型付きの失敗にした。標準エラーは捨てる。自動再試行はしない。
- **Kyo の使用は入口に限る**：`import kyo.*` は `java.lang.Process` と `System` を隠す。必要な名前だけを import する。

## Alternatives

- パッケージ規約だけ：既存小規模サンプルには簡潔。大規模導入で禁止依存がコンパイルできるため反例を防げない。境界の効果が確認できないなら現行方式を維持。
- 全層を別 subproject にする：細かい隔離は可能だが設定、テスト、依存取得が増える。2モジュールで不足する証拠が出てから分割。
- Kyo を全面採用し純粋側まで効果型にする：境界が曖昧になる。効果型はオーケストレーション側に限定し、純粋な契約をライブラリ非依存にする。
- FFI / Native へ先行移行：別プロセスの現在の検証可能性を失い、ABI・資源管理が増える。測定済みの必要性がないため保留。

## Consequences / Review triggers

修正は互いに独立した小さな PR に分ける。既存 CLI 結果を破壊しない。ビルド複雑性・解析の過大評価・追加CI時間が生じるため [Scala implementation boundary plan](../specs/scala-boundary-plan.md) の完了条件で判断する。モジュール分割の負例が通る、跨る依存や必須結果が欠落しても再利用できる、または既存受入例が後退する場合は採用しない。Kyo・sbt・JDKのバージョン変更時、複数 context の実利用時、配備形態変更時に再評価する。

## References

- [ADR 0001](ADR_0001_separate-evidence.md)
- [変更影響分析 v1](../specs/impact-v1.md)、[証跡レジストリ v1](../specs/evidence-registry-v1.md)
- [sbt 2: Multi project basics](https://www.scala-sbt.org/2.x/docs/en/guide/multi-project-basics.html)
- [Kyo upstream](https://github.com/getkyo/kyo)（最新 README の API を現行 0.19.0 に適用できるとは限らない）
- [Java 21 Process](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Process.html)
