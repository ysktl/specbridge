# Failure histories v1

宣言したアーキテクチャ値を明示的な状態機械に写し、有限範囲のすべての履歴を幅優先で探索する。設計リントの反例候補は手書きの説明だったが、ここでは探索で見つけた最短の履歴を出す。P3の第1段階で、対象は1ルール・1 context。

```sh
python3 -m specbridge explore-histories example --bounds histories/stock.json                                # 終了 0
python3 -m specbridge explore-histories example --bounds histories/stock.json --config specbridge-drift.json   # 終了 1
```

終了値は 0 = 範囲内に反例なし、1 = 反例あり、2 = 入力不正。0は「証明済み」でも「実装が正しい」でもない。

## 範囲ファイル

```json
{"schema": 1, "kind": "history_bounds", "rule": "RULE-STOCK-001",
 "initial_stock": [1, 2], "messages": [{"id": "A", "quantity": 1}, {"id": "B", "quantity": 1}], "max_faults": 2}
```

- `initial_stock` はルールの `intent.max_stock` 以下の整数。各値から別々に探索する。
- `messages` は1〜3件。業務IDは大文字1文字で重複不可。重複の発生源は再配信とジャーナル再実行だけで、producer側の重複送信は扱わない。
- `max_faults` は0〜3。障害はクラッシュ、ACK消失、リース切れを数える。

## 状態機械

ワーカー数は `execution` が `serial` なら1、`concurrent` なら2。1件のメッセージに対する手順は宣言値だけから決まる。

| 宣言 | 手順への影響 |
| --- | --- |
| `acknowledgement: before_commit` / `after_commit` | `ack` をコミットの前／後に置く。 |
| `dedup: separate` | コミット前に `check_processed`、コミット後に別手順で `record_processed`。 |
| `dedup: atomic_with_stock` | コミットと同じ原子的手順で処理済み判定と記録を行う。 |
| `stock_update: read_write` | `read_stock` で読んだ値から書く（別手順）。`atomic_conditional` は条件付き減算を1手順で行う。 |
| `recovery: replay`（`before_commit` のとき） | ACKと同時に受理ジャーナルへ記録し、コミット後に `journal_done`。クラッシュしたワーカーの未完了分は再実行できる。 |
| `delivery: at_least_once` | ACKされていないメッセージは、クラッシュ・ACK消失・リース切れの後で再配信される。`once` では再配信しない。 |

コミットは永続書き込みとして扱う。クラッシュは揮発状態（読み取り値、手順位置）を失わせる。

## 検査する不変条件

`intent` で真になっているものだけを検査し、それ以外は `not_required` と出す。

| ID | `intent` | 違反とみなす状態 |
| --- | --- | --- |
| `at_most_one_effect` | `at_most_one_effect` | 同じ業務IDの効果が2回以上適用された。 |
| `no_lost_acknowledged` | `no_lost_acknowledged` | ACK済みで効果も拒否もなく、保持するワーカー・再配信・再実行のどれも残っていない。 |
| `no_oversell` | `nonnegative_stock` | 割り当てた数量の合計が初期在庫を超えた。記録上の在庫が非負でも、更新の消失で実在庫は負になる。 |

各不変条件について、範囲内で最短の履歴を1件出す。長さが同じなら `initial_stock` の並び順で先の値を採る。同じ入力なら出力は同一。

## 設計リントとの対応

`ARCH001`〜`ARCH004` は、それぞれ対応する不変条件の違反を主張する。テストでは、アーキテクチャ値の全96通りで「リントが主張する違反の集合」と「探索で見つかる違反の集合」が一致することを確認する。リントの誤警告も見逃しも、この範囲とモデルでは0件。`ARCH004`（単回配送でも、ジャーナル再実行と非原子的な重複記録で効果が二重になる）は、探索で見逃しが見つかって追加したルール。

`SPEC00x` はLeanモデルの宣言と運用の差であり、探索の対象外。

## 限界

- 探索するのは宣言値のモデルで、実装・配備ではない。実装は障害注入、配備は [Runtime snapshot v1](runtime-snapshot-v1.md) で別々に扱う。
- 範囲外（メッセージ4件以上、障害4回以上、ワーカー3台以上）は未評価。
- ネットワーク分断、ストレージ自体の故障、時計、producer側の重複送信はモデルにない。
