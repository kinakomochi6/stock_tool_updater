# 正解データの作成と採点

企業別の原本、凍結ラベル、実データはリポジトリ外で管理する。
split は同一企業を一行に集約した辞書のリストを受け取る。
issuer は系列を含む固定ID、exposed は過去の開発利用を示す真偽値。不明は true。
gaap, industry, unit, missing, correction は選定前に固定する。
未使用から凍結60社、残りから開発60社を選ぶ。対象不足なら停止。
各区分の実現数を比較し、独立レビューの後に原本・評価群・解析版を固定する。

score は指標別に60社を評価。ラベルには issuer, status, reviewed, yen を指定する。
available は整数円、未採用は予測値 None、ゼロは採用金額として扱う。
原本ID、表位置、連単、期末、単位、合計と再計算の差、二名の確認履歴も別途保存する。
誤採用0かつ取得可能群95%以上を暫定基準とし、自動公開には使わない。

not_found は事前に stratum を決め、sample で345件を抽出する。
outcome は miss（抽出漏れ）、absent、omitted、insufficient、unknown。
estimate の上下は不明を全て外す場合と含める場合の比率で、信頼区間ではない。

## 第2弾の候補再生成（2026-12-27）

リポジトリ直下で以下を実行する。入力と企業別出力はローカル管理し、追加しない。

```sh
printf '["6838"]\n' > briefing/history.json
python3 select_gold_v5.py briefing/population-companies-full.json briefing/history.json briefing/re-notfound-sample.json > briefing/gold.json
```

history は既知の開発利用例のうち異常例のコード配列。今回は test_securities_gain.py の桁数異常例を★企業名で照合した1件。過去全件の履歴はない。
gold_v5.key の固定シード VL-20261226 で同点を解決する。異常例と調査44社を除いて凍結候補60社、残りから異常例必須で開発60社を選ぶ。
各群で取得可能な隔離主因、証券・不動産隔離、フロア推計比±5%の上下を先取りし、市場×BS×不動産の少数選抜層、次いで補助軸の既選択数が少ない順に補充する。
フロア比はブリーフィングの倍率による抽出用概算。欠落は none、実在する partial は保持。会計基準と訂正は検証書類名、欠損は分析分類の有無、単位は保存単位。名称不明も元値を保持する。

実現交差層は開発34、凍結候補38。XBRL解析不可のような希少例は片群のみの場合がある。
issuer は仮のコード。系列ID、開発利用履歴、原本単位・訂正を別途確認し、未確認は exposed=true として上記 split の独立性条件を満たすまで凍結・採点禁止。ラベルは含まない。
