# Architecture: migration to worker queue (negative fixture)
既存のLean定理と実装をそのままに、配送・ACK・並行性の境界だけを変更した、意図的に問題のある設計。
```specbridge
{
  "kind": "architecture",
  "context": "stock",
  "delivery": "at_least_once",
  "dedup": "none",
  "acknowledgement": "before_commit",
  "recovery": "none",
  "execution": "concurrent",
  "stock_update": "read_write",
  "native_stock_max": 15
}
```
