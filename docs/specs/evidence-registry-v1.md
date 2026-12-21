# 証跡レジストリ v1

`evidence record` は取得済み証跡と、その取得時に使った入力の指紋を保存するための JSON を出力する。`evidence check` は現在の入力マニフェストを保存済みのレジストリと照合し、ルール・環境・検査の組ごとに再利用の可否と理由を返す。

入力マニフェストの例。

```json
{
  "schema": "specbridge.evidence-inputs/1",
  "entries": [
    {
      "rule": "RULE-STOCK-001",
      "environment": "local",
      "check": "boundary",
      "owner": "stock-team",
      "source": "CI run 123",
      "version": "artifact-123",
      "expires_at": "2030-01-01T00:00:00Z",
      "conditions": {"cases": "289"},
      "toolchain": {"cc": "compiler version"},
      "files": ["formal/lean-toolchain"]
    }
  ]
}
```

`source` は証跡を探せる場所、`version` は取得した証跡の版を記録する。条件とツールチェーンの値は、比較に必要な実測値を文字列で記録する。設定、要求文書、アーキテクチャ、ルール、参照する Lean・C・Scala のファイル全体は自動で対象に含まれる。追加の入力は `files` に指定する。依存一覧を渡すと、参照ソースと追加ファイルから推移的に到達できる入力も対象に含まれる。依存一覧のリビジョンは現在の取得対象と照合する。同一内容の入力は別のリビジョンでも照合できる。

```sh
python3 -m specbridge evidence record example --manifest evidence-inputs.json \
  --dependencies deps.json --revision REV > example/evidence-registry.json
python3 -m specbridge evidence check example --manifest evidence-inputs.json \
  --dependencies deps.json --revision REV --registry evidence-registry.json
```

照合は再利用可能なら終了 0、入力不正なら 2、期限切れ・証跡の欠落・入力やメタデータの差分があれば 3 を返す。`--now` で評価時刻を指定できる。入力ファイルの増減と内容の変更はパス単位、条件やツールチェーンの変更は項目単位で表示する。

レジストリの記録は検査が成功し、対応する証跡を保存した時点で行う。入力一覧と各バージョンの完全性は検査の担当者が確認する。照合結果は登録された入力の一致を表す。証跡本体の妥当性は取得元で確認し、CI の全件検査は継続する。
