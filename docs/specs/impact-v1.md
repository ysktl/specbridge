# 変更影響分析 v1

配備比較と障害履歴探索には個別の実行手段がある。変更後にどのルールの証跡を取り直すべきかは人が探していた。そこで P2 の最初の実装では、既存の宣言からファイルとルールの対応を逆引きする。別の対応表を保守する必要はない。

```sh
python3 -m specbridge impact example native/reserve.c scala/adapter/src/main/scala/Check.scala --format json
```

プロジェクトルートに続けて、ルート相対の POSIX パスを1件以上渡す。対象の設定は --config で指定できる。Git の操作や検証の実行は行わない。

- 設定、要求文書、アーキテクチャ文書の変更は全ルールに波及する。ファイル内のどの行が変わったかは判断しない。
- ルール文書はその中の全ルール、Lean・C・Scala は refs でそのファイルを直接参照する全ルールが対象。パスは ./ と重複区切りを正規化し、シンボリックリンクの別名は追跡しない。
- JSON は schema=1、check=impact。affected はルールID順で、rule、context、関連する requirements、変更理由 reasons（file と role）を返す。要求IDは再確認の候補であり、要求自体が変わったとは限らない。
- 終了 0 は全パスに対応あり。未登録パスがあれば unmapped にまとめ、既知の結果も返して終了 3。現行の宣言が壊れている場合や絶対パス、親ディレクトリ参照は入力不正で終了 2。削除済みでも現行の宣言から参照されていれば入力不正になる。

## 基準版と比較する

```sh
python3 -m specbridge impact example native/old.c native/reserve.c --base ../previous/example
```

改名前後の両パスを渡す。両方のツリーで宣言が有効なことが前提。基準版の設定名は既定で現行と同じで、変更時は `--base-config` で指定する。片側だけで対応が取れたパスも評価済みとする。

ルールIDごとに change を返す。removed は旧版の情報、added は現行の情報、retained は現行の情報と previous（旧 context、要求ID、変更理由）を持つ。旧パスだけが一致した場合は現行の reasons が空になる。ID自体の改名は削除と追加として扱う。全ルールの削除は空の manifest を許さない入力契約に従って終了 2 になる。

## 間接依存をたどる

ビルドで得た依存関係を次の形式でプロジェクト内に保存する。キーが利用側、配列が直接の依存先。各ファイルはその版に実在する必要がある。

```json
{"schema":1,"revision":"abc","dependencies":{"native/reserve.c":["native/shared.h"],"native/shared.h":["native/types.h"]}}
```

`--dependencies deps.json --revision abc` を指定すると、refs から到達する依存先に indirect を付ける。循環があっても同じパスを繰り返し訪問しない。依存一覧自体の変更は全ルールを対象とする。旧版にも必要なら `--base-dependencies` と `--base-revision` を組で渡す。期待する版は呼び出し元が指定し、不一致なら終了 2。Git の実際の版や一覧の完全性は検証しない。

## コンパイラの依存ファイルから一覧を作る

C のビルドでコンパイラが出力する Make 形式の依存ファイル（`cc -MD -MP -MF build.d`）から、上の形式の一覧を作る。コンパイルはプロジェクトルートで実行し、依存ファイルもルート内に置く。

```sh
(cd example && mkdir -p build && cc -std=c11 -MD -MP -MF build/reserve.d -c native/reserve.c -o build/reserve.o)
python3 -m specbridge deps example build/reserve.d --revision abc > example/deps.json
```

- 各規則の最初の前提条件をコンパイル対象、残りを直接の依存先とする。プロジェクト外の絶対パス（システムヘッダ）は除外し、件数だけ数える。プロジェクト内の絶対パスはルート相対に直す。
- コンパイル対象がプロジェクト外、または列挙したファイルが存在しない場合は入力不正で終了 2。
- `--check deps.json` を付けると、登録済みの一覧と比べる。ビルドで観測した辺が一覧にない場合は missing として終了 1。一覧にあるが観測されなかった辺は unobserved として表示し、終了値には影響しない。登録が多い分には影響範囲が広がるだけで、見落としにはならないため。比較対象は依存ファイルに現れたコンパイル対象だけ。登録済み一覧の revision が `--revision` と違えば入力不正。

## Lean と Scala の依存を取得する

Lean では `--lake` に Lake プロジェクトのディレクトリを指定し、プロジェクトルート相対のソースを渡す。各ソースについて `lake env lean --src-deps` で直接 import の解決先を取得する。外部ツールチェーンと Lake がダウンロードしたパッケージは対象外。推移的な影響も調べる場合は、途中のプロジェクト内モジュールも指定する。

```sh
python3 -m specbridge deps example --lake formal --revision abc \
  formal/Oracle.lean formal/SpecBridge/Reservation.lean
```

Scala デモでは `specbridgeDeps` タスクが sbt/Zinc のコンパイル分析から Make 形式の依存ファイルを出す。対象は `contract` と `adapter` の2サブプロジェクト。サブプロジェクト内の辺は Zinc の内部クラス依存から、サブプロジェクト間の辺は外部クラス依存（バイナリ名）を、そのクラスを生成した側の分析でソースに戻して得る。`aggregate` だけの関係、外部 JAR、このビルドに含まれないプロジェクトへの依存は辺にしない。

```sh
(cd example/scala && sbt specbridgeDeps)
python3 -m specbridge deps example scala/target/specbridge.d --revision abc
```

C・Scala の依存ファイルと Lean ソースは同じ `deps` 呼び出しに渡せる。それぞれ同じリビジョンで取得し、`--check` で登録漏れを検出する。

一覧だけを根拠に CI の検査を省略せず、孤立した要求は引き続き設計リントの TRACE001 で確認する。

## CIでの検証と残る制約

`tests/test_impact_scenarios.py` は2つの context と共有ヘッダを持つ例で、全件の設計リントに加えて変更対象ごとの期待ルールを照合する。改名前後の2版、未登録パス、コンパイラの依存出力に対する登録漏れも検査する。これらは固定した検証例であり、実際の PR の依存一覧の完全性を保証するものではない。

PR の CI では、GitHub が検査するマージコミットとその基準版を比較し、`example/` の変更パスをルールの候補に対応づける。改名では旧名と新名を照合する。結果と未登録パス、入力エラーはジョブのサマリーに表示する。CI のこの評価は宣言済みパスを対象とし、ビルドで観測した依存一覧との照合は手動の `deps --check` で行える。

影響分析は担当者を返さず、検査の実行や通知も行わない。利用側は `impact` の終了 2・3、`deps --check` の終了 1・2、依存一覧に含まれないビルド単位や未対応の依存を、部分検査の根拠不足として扱い、全件検査を継続する。現在の CI は常に全件検査を実行する。
