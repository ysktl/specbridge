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

## 障害注入（参照ワーカー）

探索はモデルの検査なので、実装は別に確かめる。`scripts/inject_faults.py` は同梱の参照ワーカー [example/service/reserve_worker.py](../../example/service/reserve_worker.py) を実プロセスとして起動し、共有のSQLiteファイルに対して障害を注入する。`verify_demo.py` と同じく同梱サンプル専用で、信頼していないコードには使わない。

```sh
python3 scripts/inject_faults.py                     # 終了 0（全範囲で114通り、約20秒）
python3 scripts/inject_faults.py --worker tests/fixtures/service/reserve_worker_separate.py   # 終了 1
```

- 参照ワーカーは、業務IDの記録と条件付き減算を1トランザクションで行い、コミット後に応答（＝ACK）する。探索で反例のない設計（`at_least_once` / `atomic_with_stock` / `after_commit` / `atomic_conditional`）に対応する。
- ワーカーは `fault-points` で障害点を申告する。`SPECBRIDGE_FAULT=<点>` のとき、その点で `os._exit` する。
- スクリプトはat-least-onceキューを模擬する。ACKされない配信は末尾に戻して再配信する。範囲ファイルと同じ初期在庫・メッセージ・障害数で、各配信に「障害なし／各障害点でのクラッシュ／ACK消失」を割り当てた全計画を実行する。発火しなかった計画は重複として数えない。
- 判定はキューから見た事実（ACK済みの応答）と永続化された在庫で行う。ワーカー自身の記録だけには頼らない。同じ業務IDへの応答が食い違う、受理合計より在庫が多く減る、ACK済みの結果が永続状態にない、を違反とする。
- `dedup: separate` に相当する変異体（記録を別トランザクションで書く）では、在庫減算直後のクラッシュから効果の残留を検出する。ハーネスが既知の誤りを見逃さないことの確認に使う。
- 結果は実装ファイルのSHA-256付きで [example/histories/evidence/](../../example/histories/evidence/) に置く。ワーカーを変更するとテストが失敗し、再実行と証跡の更新を求める。

## 障害注入（検証環境）

`scripts/inject_faults_cloudflare.py` は同じ範囲の障害を、検証環境の実キュー（Cloudflare Queues `specbridge-stock-reservations-staging`）とD1データベース `specbridge-stock-staging` に流す。対象は検証用の consumer Worker `specbridge-stock-reserve-staging` だけで、実行のたびに指定したワーカーをこのWorkerに配備し直す。

```sh
CLOUDFLARE_API_TOKEN=... python3 scripts/inject_faults_cloudflare.py --out evidence.json            # 終了 0（68通り、約2分）
CLOUDFLARE_API_TOKEN=... python3 scripts/inject_faults_cloudflare.py \
    --worker tests/fixtures/service/cloudflare/reserve_worker_separate.js --out mutant.json         # 終了 1
```

- 参照ワーカー [example/service/cloudflare/reserve_worker.js](../../example/service/cloudflare/reserve_worker.js) は、重複記録の挿入と条件付き減算を1つのD1 `batch()`（1つのSQLiteトランザクション）で行い、コミット後にACKする。
- 障害計画は「各メッセージの何回目の配信でどの障害点を起こすか」を割り当てたもの。障害の合計は `max_faults` 以下で、2メッセージ・障害2回以下なら初期在庫ごとに34通りになる。障害を起こした配信は `retry()` で未ACKのまま返し、再配信は実キュー自身が行う。`before_commit` はバッチ末尾の失敗する文でD1にロールバックさせ、`after_commit` はコミット後にACKしない（ACK消失と同じ扱い）。
- 実行ごとに別の在庫行を使うので、全実行のメッセージを一度に送る。配信の順序や並行性はキューに任せる。直列だけを扱う模擬キューと違い、同じ実行の2件が並行に処理されることもある。
- ワーカーは観測用に、配信（実際に発火した障害を含む）とACK済みの結果を予約のトランザクションとは別に記録する。判定規則は模擬キュー版と同じ `judge` を使う。計画した障害がその経路で到達しない点にあった場合（変異体で重複を先に返す場合など）は `unfired` と記録し、短い計画と同じ実行として扱う。計画にない障害が起きた場合や、タイムアウトまでにACKされないメッセージがあった場合は `incomplete`（終了 3）とし、合格には数えない。
- 証跡は配備のバージョンID、ワーカーのSHA-256、実行ごとの結果を含めて [example/histories/evidence/](../../example/histories/evidence/) に置く。トークン、アカウントID、データベースIDは書かない。トークンには Workers Scripts Edit、Queues Edit、D1 Edit が要る。

## 限界

- 探索するのは宣言値のモデルで、実装・配備ではない。模擬キューでの障害注入は同梱の参照ワーカーに対するもの。検証環境での障害注入は実キューとD1に対するものだが、検証環境の1つの配備バージョンでの有限範囲の観測で、本番の証跡ではない。
- 検証環境の証跡は `compare-runtime --fault-evidence` で配備スナップショットと照合できる。同じ配備リビジョンで取った証跡に限る（[Runtime snapshot v1](runtime-snapshot-v1.md)）。
- 検証環境での障害は「未ACKで返す」ことで起こす。isolateの強制終了、D1やキュー自体の障害、キュー側の自発的な再配信の強制は含まない。ACK済みの結果はワーカーがACK直後に書く記録から読む。
- 模擬キューでの障害注入は直列配信のみ。検証環境では並行処理が起こりうるが、競合の組み合わせを網羅したわけではない。
- 範囲外（メッセージ4件以上、障害4回以上、ワーカー3台以上）は未評価。
- ネットワーク分断、ストレージ自体の故障、時計、producer側の重複送信はモデルにない。
