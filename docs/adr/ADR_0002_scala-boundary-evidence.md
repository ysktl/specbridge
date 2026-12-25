---
id: "0002"
status: Proposed
date: "2026-12-25"
---
# ADR 0002: Scala の実装境界をビルド・型・独立した証跡で守る

## Context

[ADR 0001](ADR_0001_separate-evidence.md) は Lean/C に純粋な規則を、Scala/Kyo にオーケストレーションを置く。現在の [Check.scala](../../example/scala/Check.scala) は C の子プロセスを起動し、Lean の有限グリッドと照合するテスト専用アダプタである。[verify_demo.py](../../scripts/verify_demo.py) は独立した5件の受入例を先に確認する。どちらも実サービスの Scala 運用保証ではない。

現状の [build.sbt](../../example/scala/build.sbt) は同一コンパイル単位の Zinc ソース依存を出力する。複数 subproject を持つ導入先では、モジュールの境界と跨る依存が別途必要になる。規則が証明済みでも、未知の境界値が既定値に置換される、I/O 失敗が業務上の拒否に混同される、依存が記録されず証跡が再利用される、といった実装上の誤りは残り得る。

## Decision (提案)

1. **境界の物理的分離**：単一デモを増改築する前に、sbt の小さな実証用2モジュール（純粋な契約/検証ロジックと、Kyo を使う実行側）を用いる。後者から前者への依存だけを許す。純粋側の本番依存には Scala/JDK の必要部分以外を入れない。ビルド境界だけで純粋性を数学的に保証できるとは主張しない。I/O・可変グローバル状態等の禁止は独立チェックとレビューで補う。
2. **型で失敗を区別**：正常値、契約上の拒否、観測された相違、未評価（タイムアウト・欠落・実行環境不明等）、入力不正を分ける。境界で厳密に復号し、未知コード・不正な数値・欠落を既定の成功/拒否に変換しない。Kyo の具体的な失敗効果 API は現行 pin で検証し、最初は通常の enum / Either による契約を優先する。
3. **依存の観測範囲を明示**：sbt の classpath dependency と集約（aggregate）を混同しない。Zinc の単位内依存と明示的な subproject 依存を保守的に合成し、未観測の範囲を残す。P2 の既存グラフを利用し、CI は全件検査を継続。将来の省略可否は別 ADR。
4. **独立オラクルと負例**：現在の全289組・受入例・公理検査を維持した上で、異常系と境界の変異を追加し、テストそれ自体が欠陥を見逃さないことを確認する。スコアの高低だけでは採否を決めない。
5. **運用の別証跡**：配布物、起動、メモリ、タイムアウト、プロセス終了、復旧は要求に沿って計測する。特定サービスや別プロジェクトの計測値をそのまま目標にしない。クラウド導入や Kyo 更新を今回の前提にしない。

## Scope / Non-goals

対象は P2（変更影響・証跡）と P4（実装境界）の Scala 側縦断スライス。初期は OSS 内の合成データと信頼済みサンプルのみ。既存 Python CLI、Lean/C の正本、Cloudflare staging 証跡は変更しない。業務ロジックを Scala で再実装して同じ設計ミスを増やさない。Kyo 0.19.0 / Scala 3.7.3 / JDK 21 / sbt 2.1.2 の基準を維持する。GraphQL、ZIO、Kafka、Outbox、Scala Native、JVM 配布形態・コンテナ設定の一括導入は対象外。自動マージ、リリースゲート化、未信頼リポジトリのビルド実行、本番障害の注入も対象外。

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
