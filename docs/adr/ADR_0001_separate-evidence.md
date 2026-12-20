---
id: "0001"
status: Proposed
date: "2026-12-21"
---
# ADR 0001: 要求・証明・実装・運用の証跡を分ける

## Context

`sorry=0` は、選んだ命題とその証明に関する事実であって、要求妥当性や本番で前提が成立していることを含まない。

## Decision

Stable ID と明示的な境界宣言で4つの証拠群を連結し、設計リントをLeanより前に置く。純粋コアのみをLeanとCで実装し、Scala/Kyoにオーケストレーションを置く。初期アダプタは別プロセスとする。

## Scope and Non-goals

初期版は在庫予約の1 context。自然文からの自動証明、一般の実装の検証、本番利用可否の判定、外部への公開はこのADRの対象外。

## Consequences

証拠の欠落や異なる抽象化を区別できる。構造化契約の保守と独立した受入例が必要。別プロセスはABIの境界を狭める一方、低レイテンシ用途の前提にはしない。

## Alternatives Considered

- 1つのAIに Markdown→Lean→C→Scala を一括生成させる：同じ解釈ミスが全工程に伝播しやすい。
- 最初に汎用DSLを作る：ドメインごとの義務や障害特性を把握する前に抽象化を固定する。

## References

- [docs-template / Large traceability](https://github.com/ysktl/docs-template/blob/main/large/traceability.md)
- [Lean 4 proof validation](https://lean-lang.org/doc/reference/latest/ValidatingProofs/)
