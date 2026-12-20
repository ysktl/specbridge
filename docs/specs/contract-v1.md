# Contract v1

リポジトリ内の `specbridge.json` に、`schema: 1` と `requirements`、`architecture`、`rules` を指定する。ディレクトリ走査を自動で拡げない。ファイルは UTF-8、各1 MiB以下、相対パス。プロジェクト外へ抜けるパスやシンボリックリンクは拒否する。

- 要求は Markdown の見出しに `FR-001` / `NFR-001` を付けるか、GFM表の先頭列にIDを置く。各IDは宣言箇所をひとつにする。
- アーキテクチャ値は `specbridge` フェンス内の厳密なJSON。 `context` ごとに `delivery`、`dedup`、`acknowledgement`、`recovery`、`execution`、`stock_update`、`native_stock_max` が必要。
- ルールは `RULE-<CONTEXT>-<NNN>` で、`requirements[]`、`intent`、`model`、`refs` を持つ。各フィールドの値は [肯定例](../../example/docs/architecture.md)、[差分例](../../example/docs/architecture-drift.md)、[ルール例](../../example/docs/rules/stock.md) に準拠。
- 実行パスとシンボル名は `file#symbol`。シンボルの文法とファイルの実在は機械チェックするが、一般の解決と意味的整合は未実装。
- `intent` は守るべき業務契約、`model` は形式化したと宣言する範囲、アーキテクチャブロックは想定する実行特性。それぞれのOwnerがレビューする。規範となる自然文の書き換えを自動的に意味比較する機能はない。
- ルールIDの `context` は名前だけで解決せず、ルール本体の `context` とアーキテクチャ宣言の一致で解決する。
- v0.1は在庫予約用のrule packを内蔵する。別ドメインへの適用には、固有の義務・失敗シナリオ・型付きルールの追加が必要。書いていない能力を推測して green にしない。

反例候補は機械的に選ばれた説明で、ソルバーによる実行可能性の証明ではない。`ARCH001`〜`ARCH004` の反例候補は [Failure histories v1](failure-histories-v1.md) の有限探索で再現できる。提案は候補ごとに採否をレビューする。
