# SpecBridge v0.3.0.dev0

[English](README.md) · 日本語

## 第一原案

| モジュール | 表現手段 | ツール | 責務 |
| --- | --- | --- | --- |
| 要件 | 直接的な命令 | Markdown | 人間 |
| ドメインルール | 責務のモジュール化<br>依存関係の明確な分離 | Lean4 | 人間 → AI |
| 実行と解釈（エラー） | 交差型でエフェクトを追跡 | Scala3 (Kyo) | AI |

**Large規模の設計文書から、設計の不一致を指摘し、Lean 4の証明とC／Scala 3（Kyo）の証跡を分離して追うためのOSSスターター。** Leanのビルドが通っても、要求の取り違えや、実行環境の想定漏れはなくならない。SpecBridgeはこの差を最初に検査する。自然言語の自動証明器でも、汎用コードジェネレータでもない。

## すぐ試す

Python 3.11以降。設計リントの実行時依存は標準ライブラリのみ。リントは対象プロジェクトのコードを実行しない。

```sh
python3 -m unittest discover -s tests -v

# 意図的に不一致のない参照設計。終了 0 は設計リントのみ。
python3 -m specbridge example

# 同じ要求・Lean・C・Scalaのまま、想定するアーキテクチャだけ変更。終了 1 が期待値。
python3 -m specbridge example --config specbridge-drift.json --format json
```

終了値は 0 = 既知の設計差分なし、1 = 指摘あり、2 = 入力不正／未対応。0は「証明済み」「本番投入可」を意味しない。JSONは `schema: 1`。診断結果には `code`、`rule`、`file`、`line`、`reason`、`witness`、`proposal` があり、報告だけでソースを書き換えない。

| 検出するずれ | 例 |
| --- | --- |
| 配送と重複処理 | 単回配送を前提とした定理と、再配送されるキュー。原子的な業務ID記録がない。 |
| ACK・コミット・回復の順序 | 成功応答後、コミット前のクラッシュがモデル外。ジャーナル再実行で効果が二重になる。 |
| 並行性と更新の原子性 | 直列モデルのまま複数ワーカーへ移行。読み取りと更新が別操作。 |
| 数値境界と要求 | Cの宣言上限またはモデルの上限が、要求範囲より狭い。 |
| トレーサビリティ | 要求IDにルールがつながらない。リンク先のパスが存在しない場合は入力不正。 |

### 変更したファイルから関連ルールを探す

```sh
python3 -m specbridge impact example native/reserve.c
```

在庫予約の `RULE-STOCK-001`、関連する `FR-001` と `FR-002`、参照元の種別が表示される。複数パスと `--format json` に対応。`--base 旧版のルート` で削除・改名を追跡し、`--dependencies deps.json --revision REV` で登録した間接依存もたどる。宣言にないパスは未評価（終了 3）。依存一覧は `deps` で C・Lean・Scala のビルド情報から生成でき、`--check` で登録漏れを検出する（終了 1）。[変更影響分析の仕様](docs/specs/impact-v1.md)に判定範囲をまとめた。

取得済み証跡の再利用条件は `evidence record` で記録し、`evidence check` で照合できる。期限切れや入力・ツールチェーンの変更をルール・環境・検査ごとに確認できる。[証跡レジストリの仕様](docs/specs/evidence-registry-v1.md)

### 配備の事実と照合する（v0.2 プレビュー）

設計文書とLeanの前提を、配備から取得した事実と別々に比べる。設計リントとは別の結果として表示する。

```sh
# 再配信ありの配備（Cloudflare Queuesのエクスポートを正規化したfixture）。終了 1 が期待値。
python3 -m specbridge compare-runtime example --target runtime/stock-staging.json \
  --snapshot tests/fixtures/runtime/snapshot-redelivery.json --now 2026-12-21T00:00:00Z

# 読み取り専用エクスポート → スナップショット（ネットワーク接続なし）
python3 -m specbridge normalize-cloudflare tests/fixtures/runtime/cloudflare-export.json --context stock
```

終了値は 0 = 観測範囲で一致、1 = 不一致、2 = 入力不正、3 = 未評価（事実の欠落・期限切れ・環境やリビジョンの取り違え）。Markdownの設計値だけを配備に合わせても、Leanモデルの宣言に単回配送が残れば不一致のまま。両方を書き換えても「再配信時に効果1回」は未評価として残る。詳細は [Runtime snapshot v1](docs/specs/runtime-snapshot-v1.md)。検証環境（Cloudflare Workers + Queues、`staging`）の読み取り専用エクスポート1件でも確認済み。証跡は [example/runtime/evidence/](example/runtime/evidence/) にあり、記録時刻を `--now` に渡すと再現できる。`--fault-evidence` に同じ配備リビジョンで取った障害注入の証跡を渡すと、「再配信時に効果1回」をその証跡で判定する（検証環境では範囲内で一致）。

`compare-runtime --refresh-plan` で未評価項目に必要な証跡を表示する。障害注入の終了時刻にも配備先の有効期間を適用する。

### 障害履歴を探索する（v0.3 プレビュー）

アーキテクチャの宣言値を状態機械に写し、再配信・ACK消失・クラッシュ・リース切れ・ジャーナル再実行・並行実行を含む履歴を有限範囲で全探索する。`intent` の不変条件ごとに最短の反例を出す。

```sh
python3 -m specbridge explore-histories example --bounds histories/stock.json                                # 終了 0
python3 -m specbridge explore-histories example --bounds histories/stock.json --config specbridge-drift.json   # 終了 1
```

参照ワーカー（SQLite、1トランザクションで重複記録と減算）には `python3 scripts/inject_faults.py` で同じ範囲の障害（クラッシュ点・ACK消失）を実プロセスに注入する。終了値は 0 = 範囲内に反例なし、1 = 反例あり、2 = 入力不正。検証環境（Cloudflare Queues + D1）では `scripts/inject_faults_cloudflare.py` で同じ範囲の障害を実キューに流し、証跡を [example/histories/evidence/](example/histories/evidence/) に置いている。設計リントの `ARCH001`〜`ARCH004` とは、アーキテクチャ値の全96通りで検出結果が一致することをテストで確認している。詳細は [Failure histories v1](docs/specs/failure-histories-v1.md)。

複数環境の証跡の期限は `refresh-runtime ROOT --manifest PATH` で一括検査できる。入力形式は [配備スナップショット](docs/specs/runtime-snapshot-v1.md#複数環境の一括実行) を参照。

### Lean → C → Scala/Kyo を縦断する

Linuxでの実行を想定。Lean 4のバージョンは `example/formal/lean-toolchain`。C11コンパイラ、JDK 21、Scala CLIが必要。依存バージョンは `example/scala/*/project.scala` と `example/scala/build.sbt` で固定。

```sh
python3 scripts/verify_demo.py
# Scala CLIをjarで取得した場合
python3 scripts/verify_demo.py --scala-cli-jar /path/to/scala-cli.jar
# Scala/Kyoを実行しない明示的な縮退モード
python3 scripts/verify_demo.py --lean-c-only
```

1. 独立したLakeプロジェクトで定理2件をビルド。指定定理の推移的公理を監査し `sorryAx` や独自公理を認めない。
2. **Leanから生成していない受入例5件**を実行可能モデルと照合する。
3. Leanをオラクルとして実行し、在庫・要求数それぞれ0〜16の全289組のC出力を比較する。
4. Scala の `contract` モジュール（プロトコルの復号と結果型。Kyo なし）を単独でテストし、そこから Kyo や adapter を import するとコンパイルできないことを確認する。
5. Kyo の `adapter` が同じCバイナリを期限・出力上限付きの別プロセスで起動し、全行をLeanと比較する。続けて独立の24件で実行し、期待値と比較する。使えない出力は未評価（終了 3）で、業務上の拒否や一致にはしない。

最後に主張移送の助言レポート（[ADR 0003](docs/adr/ADR_0003_claim-transfer-and-trust-boundary.md) T1/T2）も出力する。スクリプトの終了コードは変えない。T2 として、C と Lean の入口を明示入力でも実行する。入力は、FR-001 から書き Lean・C から生成していない `example/docs/boundary.json` の24件と、固定 seed の256件（順序を変えて2回）。さらに C 入口の本体を既知の誤りに置き換えた3つのコピーも実行する。`--observations DIR` で実行記録を残せば、レポートを単独で出せる：

```sh
python3 scripts/verify_demo.py --observations /tmp/specbridge-obs
python3 -m specbridge claims example --observation /tmp/specbridge-obs/lean-observation.json \
  --native-observation /tmp/specbridge-obs/native-observation.json   # 承認されるまで終了 3
```

`claimaudit`（`lake exe claimaudit SpecBridge.Reservation Oracle`）は Lean が実際に展開した命題・定義本体・推移的公理と、命題が言及し実行ドライバが到達するパッケージ内定数を出力する。`specbridge claims` はそれを `example/docs/claim-transfer.json` と照合する。命題・モデル定義・要求行・期待値ファイルが変われば再レビューが必要で、以前の承認は継承しない。定理の欠落、許可外の公理、別定義についての定理、モデルを呼ばないオラクルは `mismatch`。

期待値と人の承認の確定仕様・更新手順・段階的な拡張方針は [Claim transfer v1](docs/specs/claim-transfer-v1.md) を参照。承認は baseline の内容レビューに限り、検証ポリシー全体やリリースの承認ではない。 主張単位の再確認候補は `specbridge impact example --claims docs/claim-transfer.json -- docs/boundary.json` で確認できる（[変更影響](docs/specs/impact-v1.md)）。

`--native-observation` を渡すと入口も判定する。`boundary` は各入口の答えを独立期待値と比べ、seed 入力では Lean と C を比べる。uint32 の正規10進でない値は C では `invalid` であるべきで、拒否ではない。入力が `Nat` の Lean はこの表現に縛らない。`harness_control` は2点を確かめる。既知の誤りの `reserve` 本体で C の答えが変わること（ドライバが呼んでいる証拠）と、各誤りを期待値が捉えること。ハーネスが不合格なら `grid` と `boundary` は所見を残したまま `unverified` になる。使えない出力は `unverified` で、拒否にはしない。入口の観測がなければこれらは `unverified`。

これは有限領域での実行照合。一般のCの完全正当性、FFIの安全性、分散ワーカーの耐久性は証明していない。デモは意図的に、証明可能な純粋な計算コアと、別途運用証拠が必要な境界を分けている。

## docs-template との対応

- [docs-template Large](https://github.com/ysktl/docs-template/tree/main/large) の `requirements.md` で FR/NFR IDと受入条件を管理。既存テンプレートの表の先頭列、またはIDで始まる見出しを読み取る。
- `architecture.md` の宣言、`docs/rules/` のルール、`traceability.md` の証跡を別管理。実装詳細は `docs/specs/`、設計判断は `docs/adr/` に置く。
- 添付アイデア書の通り、`formal/` を独立したLakeプロジェクトとし、Stable IDからLean定理・C関数・Scala入口へつなぐ。CLIが現時点で検証するのは参照先の**ファイルの実在**まで。一般のシンボル照会は未実装で、デモの定理2件だけ別監査する。
- `example/` は取り込み可能な最小例であり、Largeテンプレート一式を置き換えるものではない。

[設計と本番化の計画](docs/architecture.md) · [入力契約と診断](docs/specs/contract-v1.md) · [配備スナップショット](docs/specs/runtime-snapshot-v1.md) · [障害履歴](docs/specs/failure-histories-v1.md) · [ADR](docs/adr/ADR_0001_separate-evidence.md)

## 非目標と導入上の注意

- 漏れのない意味理解や、Markdownからの自動コード生成を保証しない。設計リントは、**構造化して宣言済みの事実**と組み込みルールに限定する。検出範囲外は未評価。
- 実行中のデプロイメントは、読み取り専用エクスポートを正規化したスナップショット経由でのみ扱う（アダプタはCloudflare Workers + Queuesの1方式、比較項目は配送方式のみ）。変更影響の候補は計算できるが、これに基づく検査の省略、担当者への通知、強制レビュー、SARIFは未実装。
- `scripts/verify_demo.py` はこの同梱サンプル専用。信頼していないリポジトリのLeanマクロ、ビルド設定、C、Scalaは実行しない。大型プロジェクトのPR CIでは設計リントとビルドを分ける。
- [Unlicense](LICENSE)。このプレビューは別リポジトリとして始められる。既存の docs-template は変更しない。

### CI と証跡の定期検査

PR と main への push で全単体テスト・設計リントとデモを別ジョブで実行する。デモは `python3 scripts/verify_demo.py --incremental` で Lean ツールチェーン、Lake のビルド結果と Coursier の依存キャッシュを利用する。公理監査・受入例・289 組の比較は毎回行う。ローカルでクリーンビルドする場合はオプションを外す。

Actions の変更時は `gh actions-lock` でロックファイルを更新し、`gh actions-lock --verify` で検証する。

Runtime evidence は毎日 09:17 JST、手動実行時、PR で [manifest](example/runtime/refresh.json) にある保存済み証跡を現在時刻で評価する。各対象の状態と再取得理由はジョブ概要、詳細は成果物 `runtime-refresh` の `refresh.json` に残る。サンプルには既知の配送不一致があるため、不一致・未評価も報告対象とし、入力不正や実行エラーはジョブを失敗させる。実環境への接続や障害注入は行わない。
