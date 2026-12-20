# Architecture: single-worker target contract
直列実行の参照設計。次の値は目標アーキテクチャの宣言で、本番トポロジーから観測した値ではない。縦断デモが実装・検証するのはFR-001の純粋遷移のみ。
```specbridge
{
  "kind": "architecture",
  "context": "stock",
  "delivery": "once",
  "dedup": "none",
  "acknowledgement": "after_commit",
  "recovery": "none",
  "execution": "serial",
  "stock_update": "read_write",
  "native_stock_max": 16
}
```
