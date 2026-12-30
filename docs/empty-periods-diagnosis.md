# 年次系列の空の期（抽出 v9 → v10）

2026-12-30 の監査では 1,361 社中 711 社、計 1,652 期が空。1431 について
Firestore の private_history/E31614 の reports と periods を読み、各期の
periods/{key}/versions/{version} から facts 件数と issues を出力した。
以下は保存済み抽出ログの抜粋。書き込み、EDINET ZIP の再取得は行っていない。

|6月期|選択書類|種別|facts 件数と issues|
|---|---|---|---|
|2021|S100MHVR|120|0　correction = unusable correction for S100MHVR|
|2020|S100JRLD|120|0　S100JRLD = basis/scope change|
|2019|S100H0Y8|120|0　S100H0Y8 = basis/scope change|
|2018|S100FUUI|130|0　correction = incomplete correction: S100FUUI|
|2017|S100BEN5|120|0　S100BEN5 = basis/scope change|

新しい順に 2026〜2022 は S100Z3WK、S100WQNU、S100UGCI、
S100SSX2、S100SSX0。末尾2通は130。監査上は各33項目。

## 型B

v9 の ten_year.annual_series は過年度訂正があると各期を個別抽出し、
最新の Japan GAAP / group と基準または連結区分が違えば、抽出結果を捨てて
最新区分の空行を残した。3件はこの分岐の行と v9 の digest も一致。
元の DEI は空行に残らず、どちらの区分が違ったかまでは断定できない。
v10 は当期書類の区分を保持する。訂正なしの collect でも区分差を検知したら
その直前の比較期から旧期を当期書類で確認する。10年統計は最新と同じ区分に限定する。

2021 は ten_backfill.select の skipCorrection で、120 が記録されても未取得。
訂正の複数候補、親不一致、XBRL なし、期間不整合のどれかは保存ログから特定不能。
2018 は旧検証で失敗した理由の詳細が未保存。これら2期の復旧は未確認。
対応が一意でない訂正や XBRL なしは引き続き保留する。

## 型A

select は一意に対応する120を130の original に残す。_current は提出者を確認し、
事業内容・リスク両方、または一方と貸借対照表の資産タグがある書類は
全文候補として validate_correction と必須項目検査を通す。不完全な全文候補は保留。
部分訂正は元書類の基準・連結区分を不足時に補い、日付・単位・文脈が合う
当期値だけを上書きする。ゼロも有効。EPS 出典も交換し、元と訂正の ID を
provenance に残す。全文採用時は訂正だけから抽出する。

display_json は株価だけの期を含め空行を除外する。publish は表示項目数を
periods[].items に記録し、空行や既存と同じバージョンの書き込みを省く。
reports は日付の連続性確認に使うので残す。既存の履歴文書は削除しない。
全期利用不能なら更新を保留。再現テストは test_empty_periods.py と test_ten_holds.py。
