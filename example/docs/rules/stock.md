# RULE-STOCK-001 | 在庫予約
純粋遷移はFR-001を形式化する。FR-002はこのルールに関連する運用上の義務であり、定理で証明したという意味ではない。
```specbridge
{
  "kind": "rule",
  "id": "RULE-STOCK-001",
  "context": "stock",
  "requirements": ["FR-001", "FR-002"],
  "intent": {
    "at_most_one_effect": true,
    "no_lost_acknowledged": true,
    "nonnegative_stock": true,
    "max_stock": 16
  },
  "model": {
    "delivery": "once",
    "crash_between_ack_and_commit": false,
    "execution": "serial",
    "stock_max": 16
  },
  "refs": {
    "lean": "formal/SpecBridge/Reservation.lean#SpecBridge.reserve_sound",
    "c": "native/reserve.c#reserve",
    "scala": "scala/adapter/src/main/scala/Check.scala#Check"
  }
}
```
