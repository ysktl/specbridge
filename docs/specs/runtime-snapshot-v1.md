# Runtime snapshot v1

配備済みの構成から取得した事実を、設計宣言（`docs/architecture.md`）・モデル宣言（ルールの `model`）と**別の入力**として渡す契約。`compare-runtime` はこの3者を照合する。設計リント（[Contract v1](contract-v1.md)）とは独立に表示し、どちらの結果も他方を代用しない。

## スナップショット

UTF-8のJSON、1 MiB以下、重複キー禁止。トップレベルは次のキーだけを持つ。

| キー | 内容 |
| --- | --- |
| `schema` | `"specbridge.runtime-snapshot/1"` |
| `environment` | 取得した環境のラベル（例 `staging`）。 |
| `context` | bounded context。ルールの `context` と一致しなければ比較しない。 |
| `component` | 取得対象のワーカー等の名前。 |
| `deployed_revision` | 取得時点で稼働していた配備リビジョン。複数リビジョンへの分割配備はv0.2では正規化しない。 |
| `observed_at` | 取得時刻。RFC 3339、オフセット必須。 |
| `source` | `{kind, ref}`。どのアダプタ・どのエクスポートから作ったか。 |
| `facts` | 事実名 → 事実。 |

各事実は次のどちらか。**未観測を既定値で補完しない**。`value: null` は入力不正。

```json
{"status": "observed", "value": "at_least_once", "basis": "provider_contract",
 "evidence": "https://developers.cloudflare.com/queues/reference/delivery-guarantees/",
 "depends_on": ["queue_consumer"]}
{"status": "unknown", "reason": "設定からは、重複記録と在庫更新が原子的かを判定できない。"}
```

`basis` は出所の種類。

- `config`：対象コンポーネントの配備設定から読み取った事実。
- `provider_contract`：プロバイダーの公開契約。**それだけでは特定の配備の実態を表さない**ので、同じスナップショット内の観測済み `config` 事実を `depends_on` で必ず参照する。参照がなければ入力不正。

v0.2で比較に使う事実は `delivery`（`once` / `at_least_once`）だけ。他の事実は記録・表示するが、判定には使わない。

## 照合対象（runtime target）

リポジトリ内でレビューするファイル。例：[example/runtime/stock-staging.json](../../example/runtime/stock-staging.json)。

```json
{"schema": 1, "kind": "runtime_target", "rule": "RULE-STOCK-001", "environment": "staging",
 "component": "stock-reserve-worker", "max_age_seconds": 86400, "checks": ["delivery"]}
```

`max_age_seconds` は環境ポリシーとしての有効期間。期限切れのスナップショットを一致として再利用しない。

## 判定

```sh
python3 -m specbridge compare-runtime example --target runtime/stock-staging.json \
  --snapshot tests/fixtures/runtime/snapshot-redelivery.json [--revision REV] [--now 2026-12-21T00:00:00Z] [--format json]
```

| 終了値 | 状態 | 条件 |
| --- | --- | --- |
| 0 | `match` | 対象の必須項目がすべて設計・モデル・観測で一致。**観測した項目とリビジョンの範囲だけ**の一致で、本番リリース許可ではない。 |
| 1 | `mismatch` | どれかが食い違う。未評価の項目が同時にあっても1を返し、両方を報告する。 |
| 2 | `invalid_input` | スナップショット・ターゲット・設計文書の構造が不正。 |
| 3 | `unverified` | 必須の事実が未観測、期限切れ、未来時刻、または環境・コンポーネント・context・`--revision` が一致しない。対象外の証跡は比較に流用せず、観測値も出力しない。 |

`delivery` 項目は設計値・モデル値・観測値・出所（`depends_on` 先の設定事実を含む）・ずれ・反例候補・修正案を出す。モデル値はルールの注釈であり、Lean定理が配送履歴を扱うことは検証しない。

観測値が `at_least_once` で、ルールの `intent.at_most_one_effect` が真なら、`effect_once_under_redelivery` を追加する。ACKより先のコミット、重複記録と在庫更新の原子性、再起動後の回復は設定から判定できないので、既定では `unverified`。設計とモデルの注釈を両方書き換えて `delivery` が一致しても、この項目は残る。

### 障害注入の証跡（`--fault-evidence`）

`scripts/inject_faults_cloudflare.py` の出力（[Failure histories v1](failure-histories-v1.md)）を渡すと、この項目だけを証跡で判定する。

```sh
python3 -m specbridge compare-runtime example --target runtime/cloudflare-staging.json \
  --snapshot example/runtime/evidence/cloudflare-staging-d1-snapshot.json \
  --fault-evidence example/histories/evidence/fault-injection-cloudflare-staging.json
```

証跡は次をすべて満たすときだけ使う。どれかが外れれば `unverified` のままにし、理由を `fault_evidence_problems` に出す。

- ルール、環境、コンポーネント（Worker名）がスナップショットと一致する。
- 障害注入時に配備したバージョンが、スナップショットの `deployed_revision` と同じ。**別リビジョンの証跡は流用しない。**
- 証跡の範囲（初期在庫・メッセージ・障害数）が、リポジトリの範囲ファイルの現在の内容と同じ。
- 完了時刻が評価時刻より未来でない。
- 検証済みの範囲と、証跡が申告する重複のない障害点から導かれる全計画を、初期在庫ごとに一度ずつ実行した結果がある。実行数、結果一覧、結果別集計、違反・未完了の要約が整合する。網羅性を確認できない証跡は `unverified` のままとする。これは報告内の整合性検査であり、証跡の真正性や申告した障害点自体の網羅性を保証しない。
- 配備に対する証跡である。模擬キューでの障害注入（`fault-injection-reference.json`）は配備の事実にならない。

| 証跡 | 項目の状態 |
| --- | --- |
| `at_most_one_effect` の違反あり | `mismatch`。証跡の最短の配信履歴を反例として出す。 |
| 全計画の結果あり、違反なし、未完了0件 | `match`。障害注入の回数・実装のSHA-256・範囲を出す。範囲外の履歴、isolateの強制終了、キューやストレージ自体の障害は含まない。 |
| 未完了あり | `unverified` |

スナップショット自体が対象外・期限切れなら、証跡は読まない。証跡の構造が不正なら入力不正（終了 2）。

JSON出力は `schema: 1`、`check: runtime_conformance`、`status`、`scope`、`evidence_problems`、`items`、`limits`。同じ入力と `--now` なら出力は同一。

## アダプタ1号：Cloudflare Workers + Queues

1. `scripts/export_cloudflare.py` が読み取り専用APIトークン（`Workers Scripts Read` と `Queues Read` 程度）でキュー一覧とワーカーの配備一覧を取得し、**許可したフィールドだけ**を書き出す。対象ワーカーがconsumerでないキューは名前も書き出さない。資格情報、アカウントID、配備者、注釈、キューのメッセージ本文は要求も出力もしない。
2. `python3 -m specbridge normalize-cloudflare export.json --context stock` がネットワークに接続せずにスナップショットへ正規化する。CIはこのエクスポートだけで再現できる。

正規化の規則：

- 対象ワーカーが `type: worker` のconsumerとして結びついたキューがあれば、`queue_consumer`（`config`）を観測済みにし、`delivery = at_least_once` を[公式の配送契約](https://developers.cloudflare.com/queues/reference/delivery-guarantees/)（`provider_contract`）として記録する。
- consumerがなければ `delivery` は `unknown`。公式契約だけから配備実態を推定しない。
- `acknowledgement`、`dedup`、`recovery` は常に `unknown`。設定の「再試行あり」を耐久性や冪等性の証明として扱わない。
- 最新の配備が1バージョン100%でなければ入力不正。

## 証跡の再取得判断

`compare-runtime` は配備先の `max_age_seconds` をスナップショットの observed_at と障害注入の finished_at に個別に適用する。上限と同じ経過時間は有効。新しいスナップショットを取得しても古い障害注入の有効期間は延びない。

```sh
python3 -m specbridge compare-runtime example --target runtime/cloudflare-staging.json \
  --snapshot example/runtime/evidence/cloudflare-staging-d1-snapshot.json \
  --fault-evidence example/histories/evidence/fault-injection-cloudflare-staging.json \
  --now 2026-12-22T00:08:13Z --refresh-plan --format json
```

この例では障害注入だけが1秒超過する。JSON の refresh に check、acquire、reasons を返す。配送方式の不一致は独立に残るため終了 1。スナップショットが対象外・期限切れ・観測不足なら先に snapshot を再取得し、比較を再実行する。再配信時の効果が未評価なら fault_injection が必要になる。再取得対象がなければ空配列。コマンド自体は外部アクセスや障害注入を行わない。

### 複数環境の一括実行

`refresh-runtime ROOT --manifest PATH` は 1 回の評価時刻で全対象を検査する。ファイルパスはすべて ROOT 相対。manifest には `schema: 1` と空でない `targets` 配列を指定する。対象は環境・コンポーネント・ルールの組で一意にし、必要に応じて `fault_evidence` と配備の `revision` を指定する。

```json
{
  "schema": 1,
  "targets": [
    {
      "target": "runtime/cloudflare-staging.json",
      "snapshot": "runtime/evidence/cloudflare-staging-d1-snapshot.json",
      "fault_evidence": "histories/evidence/fault-injection-cloudflare-staging.json"
    }
  ]
}
```

同梱の `example/runtime/refresh.json` を使い、次のコマンドで取得済みの証跡の期限を検査できる。別環境の対象と証跡を同じ配列に追加できる。

```sh
python3 -m specbridge refresh-runtime example --manifest runtime/refresh.json \
  --now 2026-12-22T00:08:13Z
```

結果の JSON には対象ごとの比較結果、再取得理由、または入力エラーが manifest の順で含まれる。終了値の優先順は 2（入力不正）、1（不一致）、3（未評価）、0（全対象が一致）。`--now` を省略すると現在時刻で評価するため、ソースに変更がなくても期限切れを検出できる。実際の証跡取得は呼び出し側が行う。
