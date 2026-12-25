# 初期版の検証結果

検証環境：Linux、Lean 4.19.0、C11（GCC、警告をエラーに設定）、JDK 21、Scala 3.7.3、Kyo 0.19.0。

| チェック | 結果 |
| --- | --- |
| CLI単体・統合テスト（v0.1分） | 13件成功。異常な構造値、重複ID、壊れた参照、ファイル境界、受入例との不一致、公理拒否を含む。 |
| Markdown → 設計リント | 基準fixtureでは指摘なし。アーキテクチャ差分fixtureでは設計・モデル・C境界の指摘7件。 |
| Lakeビルドと定理監査 | 定理2件。依存公理はプロジェクトの許可集合 `propext` / `Quot.sound` 内。 |
| 要求の独立した例 | 5件がLeanのモデルと一致。業務担当者の承認を得た仕様ではなく、デモ用の別管理例。 |
| Lean → C → Scala/Kyo | 在庫と要求数が各0〜16の全289組で一致。 |
| 配備スナップショット照合（v0.2） | fixtureで確認。3者一致、再配信による不一致、設計だけの修正、注釈の両方変更、欠落・期限切れ・環境／リビジョン違い、入力不正、決定性、Cloudflareエクスポートの正規化と許可フィールド。CLI全体で28件成功。 |
| 検証環境の実エクスポート | 1件確認（2026-12-20T22:31:54Z 取得、環境 `staging`、Worker `specbridge-stock-reserve-staging`、配備リビジョン `bbffa079-8344-4edf-97f0-fc54642744cc`）。Queue `specbridge-stock-reservations-staging` の consumer であることを設定から観測し、公式契約により `at_least_once`。設計・モデルの `once` と不一致（exit 1）、`effect_once_under_redelivery` は未評価。取得には読み取り専用トークン（Workers Scripts Read + Queues Read）を使用。証跡は [example/runtime/evidence/](../../example/runtime/evidence/)。この Worker はメッセージを ACK するだけの検証用で、在庫処理は実装していない。 |
| 障害履歴の探索（v0.3） | 基準設計は範囲内（初期在庫1・2、メッセージ2件、障害2回以下）で反例なし。差分設計は3つの不変条件すべてに最短反例。アーキテクチャ値の全96通りで設計リント `ARCH001`〜`ARCH004` と探索結果が一致。探索で見つかった見逃しから `ARCH004` を追加。参照ワーカーへの障害注入は全範囲114通りで違反なし、別トランザクションで記録する変異体は違反を検出。CLI全体で44件成功。 |
| 検証環境での障害注入（v0.3） | 2026-12-21に実施。Cloudflare Queues `specbridge-stock-reservations-staging` と D1 `specbridge-stock-staging` に、範囲ファイルと同じ初期在庫・メッセージ・障害数で68通りを流した。参照ワーカー（D1の1バッチで記録と減算、コミット後にACK、配備バージョン `dcc41b93-9eb5-401d-a557-f739cc78ea36`）は68通りすべて違反なし。計画した障害はすべて発火し、配信は合計256回。未完了は0件。別の呼び出しで記録する変異体（`249be48d-b967-4156-91e3-c5b0cf1cfb69`）は22通りで効果の二重適用を検出。証跡は [example/histories/evidence/](../../example/histories/evidence/)。CLI全体で51件成功。 |
| 配備と障害注入の照合（v0.3） | 2026-12-21T01:02:40Z に検証環境を再エクスポート。稼働中の配備リビジョンは `dcc41b93-9eb5-401d-a557-f739cc78ea36` で、障害注入の証跡と同じ。`compare-runtime --fault-evidence` で `effect_once_under_redelivery` が `match`（68通り違反なし）。`delivery` は設計・モデルの `once` と不一致のまま（exit 1）。別リビジョン・模擬キュー・範囲違い・未完了・未来時刻の証跡は `unverified`。証跡は `example/runtime/evidence/cloudflare-staging-d1-*.json`。CLI全体で58件成功。 |
| Scala の実装境界（ADR 0002、S1・S2の一部） | 2026-12-26にローカル（JDK 25 で Scala CLI 1.19.0、sbt 2.1.2）で確認。CI は JDK 21。`contract` は Kyo なしで単独に 8件、`adapter` は偽ポートと実子プロセスで 5件のテストに成功。contract から Kyo と adapter を import するプローブはそれぞれのエラーで失敗し、contract に Kyo を足すとプローブが失敗を報告する。在庫16で残量を+1する C の変異は mismatch（16行、exit 1）、非0終了の実行ファイルは unverified（exit 3）、読めないオラクルは invalid（exit 2）。`specbridgeDeps` は `Check.scala → Grid.scala, Report.scala` の跨モジュール辺を出力し、`impact` は contract の変更を RULE-STOCK-001 の間接依存として返す。CLI全体で77件成功。 |
| 本番の配備・耐久性・ABI適合 | 未検証。 |

再現コマンドは [README](../../README.md) を参照。
