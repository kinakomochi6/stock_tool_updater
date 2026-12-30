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

## TASK19B　run 52750340729 の9期

EDINET の公開PDF（各リンクの2ページ「訂正事項」）と旧ログを照合した。
この環境には EDINET_API_KEY と対象 ZIP がなく、訂正 XBRL の全要素・文脈の
直接照合と実データでの再抽出は未実施。本番への書き込みは行っていない。

### 全文候補の buy 単独欠落

|訂正書類と期末|PDFの訂正対象|財務CFの照合先|
|---|---|---|
|3123 [S100XH3Z](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100XH3Z.pdf) 2021-03、[S100XH3N](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100XH3N.pdf) 2022-03|リース注記、後者は収益認識等も含む|[2022年3月期決算短信の前期・当期](https://www.saibo.co.jp/pdf/top/3123_20220516.pdf)|
|3123 [S100XH32](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100XH32.pdf) 2023-03、[S100XGYL](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100XGYL.pdf) 2024-03|リース・収益認識等の注記|[2024年3月期有報の前期・当期](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100TU5H.pdf)|
|1431 [S100FUUI](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100FUUI.pdf) 2018-06|表紙、ガバナンス、株式事務|[訂正後の有報のCF計算書](https://financialfilings.com/filings/lib-work-coltd/annual-report/2019/7711672/)|
|1383 [S100C75F](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100C75F.pdf) 2017-10|招集通知・決議通知の添付|[決算短信 PDF 16ページ](https://www2.jpx.co.jp/disc/13830/140120171211433536.pdf#page=16)|

いずれも財務CFと配当支払行があり、自己株式取得の独立行は確認できなかった。
3123 の2024年3月期は株主資本等変動計算書に自己株式取得 95,120 千円がある。
したがって補完値は取得取引がなかった証明にはならない。変動計算書の金額は転用しない。
旧検証は生の facts だけで必須項目を判定していた。buy だけが欠ける場合に限り
effective_values で既存の不在補完が成立するかを確認する。補完値は facts に保存しない。
nil・空欄・単位違い、別文脈や拡張要素の当期取得CF候補、他の必須項目の不足、抽出エラーは引き続き保留する。

### 旧ログで partial correction requires review となった3期

- 1379 [S100EFQS](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100EFQS.pdf)（2017-03）と
  [S100EFT4](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100EFT4.pdf)（2018-03）は連結セグメント情報の注記。セグメント値を全社値に転用しない。
- 1383 [S100C6TH](https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100C6TH.pdf)（2016-10）は連結経営指標と1株当たり情報。当期の1株当たり純資産額は 1,115.14 円から 954.54 円へ訂正。元の値を無条件に採用できない。

旧メッセージの発生元は validate_correction の全文検査と _current の基準・区分不一致の2か所。
PDFには XBRL の DEI、contextRef、unitRef がなく、3件のどちらの分岐かは未確定。
新ログでは全文候補の失敗項目と資産の文脈・件数、部分訂正と元の基準・区分、
日付の実値と期待値、項目別の単位エラーを区別する。元報告が一意で部分訂正の
DEI が欠落または空欄の場合のみ不足分を継承する。空欄は再現用の仮説であり、
3件の実測値ではない。明示的な不一致や全文候補の検証失敗は保留を維持する。

## TASK19C　run 52761615220 の資産2件

1379 S100EFQS（2017-03-31）、S100EFT4（2018-03-31）、1383 S100C6TH
（2016-10-31）はいずれも Japan GAAP/group で、全文検査の assets だけが失敗。
この環境には EDINET_API_KEY と対象 ZIP がなく、実 XBRL の次元・金額・
名前空間 URI は未確認。上記 TASK19B の公開 PDF 調査で分かる訂正対象だけでは、
1379 の2件をセグメント値、1383 の2件を連結・単体の組と判断できない。

旧 validate_correction が数えたのは名前空間に /jppfs/ を含むローカル名
Assets、unitRef=JPY、contextRef=CurrentYearInstant の要素各2件。
文脈の日付は各期末に一致した。別 ID の単体・セグメント文脈や CurrentAssets
などの小計はこの件数に入らない。同じ ID が一意に定義されていれば次元も共通で、
同一文脈への重複記載が考えられる。金額の一致、nil、名前空間の違いは旧ログから
判別できない。次元の選別だけで実測3期が解消するとは限らない。

抽出版11では全文訂正の検証で、同じ期末時点の資産合計（IFRS は AssetsIFRS）
について参照先の explicitMember と typedMember を調べる。定義が一意で次元なしの
候補が1件かつ有限値の場合だけ資産検査を通す。0件・複数件は同額でも保留する。
失敗時は次元なし件数と候補の要素名、文脈 ID、定義ごとの次元とメンバー、値を記録する。
定義が1つで次元なしなら [[]] と表示する。次回ドライランで3期の候補を確認する。
この検査の金額を指標に転用せず、総資産の抽出元は従来どおり経営指標のままとする。

## TASK19D　同額の重複と単体期の文脈（抽出版12）

ドライラン 52770787502 の「訂正期欠測」ログで、次の4期は資産検査だけが失敗した。

| 銘柄 | 書類 | 期末 | 区分 | 対応する文脈の Assets（円） | 記載数 |
|---|---|---|---|---:|---:|
| 1379 | S100EFT4 | 2018-03-31 | 連結 | 100,556,000,000 | 2 |
| 1379 | S100EFQS | 2017-03-31 | 連結 | 94,738,000,000 | 2 |
| 1383 | S100C6TH | 2016-10-31 | 連結 | 3,727,160,000 | 2 |
| 1431 | S100FUUI | 2018-06-30 | 単体 | 2,872,793,000 | 1 |

連結3期では次元なしの CurrentYearInstant に同じ合計が2回記載され、
抽出版11は要素数で保留した。セグメント別の値や単体の値はこの2件に含まれない。
1431 は CurrentYearInstant の定義もあるが、資産は
CurrentYearInstant_NonConsolidatedMember にしかない。抽出版11が単体の次元まで
除外したため、抽出版10で取得できた期が再び欠測になった。

抽出版12では訂正書類自身の区分に従い、連結は期末の次元なし文脈、
単体は単体専用の期末文脈を使う。単体専用の文脈が定義されていない単体書類では
従来どおり次元なし文脈を使う。対象の Assets（IFRS は AssetsIFRS）の有限値を
数値として重複排除し、1種類の場合だけ通す。0種類と複数種類は保留し、
ログの assets(JPY) には種類数を出す。検証額は指標に転用せず、総資産は経営指標から取得する。
