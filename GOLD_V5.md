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
