# Traceability

| 要求 | ルール | 設計・実装 | 検証の限界 |
| --- | --- | --- | --- |
| FR-001 | RULE-STOCK-001 | Lean reserve / C reserve / Scala Check | Lean定理は純粋遷移。差分検証は0〜16の全289入力組。 |
| FR-002 | RULE-STOCK-001 | 配送、ACK、回復、原子的更新 | 設計リントのみ。耐久性・重複処理の本番証跡なし。リリース用の証明済みに扱わない。 |
