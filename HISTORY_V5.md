# 履歴の影比較

VL5_SEPARATE=1 と --dry-run --codes を組み合わせる。テストセットとBS専用実行は対象外。
金融専用では所有項目のみを比較する。通常の診断で履歴の確認数・合格率・理由の累計も表示する。
[V5-OWNERS] の unknown は未登録キー別の出現件数。失敗により観測まで到達しなかった会社は分母外。
履歴の無配・赤字・短期上場は別途確認する。未登録キーを検出しても診断を継続する。
従来の価格・履歴書込と台帳の appliedAt 更新条件は維持する。正確性は未保証。
切替には実測と承認が必要。work は自動起動しない。

## owners_v5.json の出所と再検証

基準は stock_tool_updater の main 20e4da756e9ad2ff842377163601ea88f3c846da、
firebase_master_test.py の blob 859330297b29e5d0137dd6b14fbcd7313e24a793。
静的な出力契約から作った初版であり、Firestore全件に存在するキーの実測一覧ではない。

|所有者|件数|出所|
|---|---:|---|
|price|13|CURRENT_FINANCIAL_DATA_FIELDS|
|history|12|empty_financial_data の戻り値から price を除いたもの|
|master|3|combined_data 初期化時の ★企業名・★市場区分・★業種|
|edinet|511|DISPLAY_ORDER のユニーク481項目と追加30項目|

追加30項目は BS_VALUE_FIELDS・BS_VALIDATION_FIELDS・RE_SEC_VALUE_FIELDS、
隠し資産の書類IDと抽出版、取得書類、証券の候補と検証状態・理由、
add_firestore_update_timestamps の管理キーの和集合から DISPLAY_ORDER を除いて求める。
所有者の重複と漏れは test_history_v5 で確認する。追加時は本体と契約を同時にレビューし、
限定ドライランで未知項目を確認してから判定する。work の本番接続は実測・承認まで行わない。

PR #25 での初出はコミット `2b46706`。上表は初版のキー集合と本体の定義との対応を示す。
`test_history_v5.py` で集合の一致と所有者間の重複の有無を検証できるが、
初版の作成に使った具体的な操作やコマンドは確認できない。
生成経緯は未記録であり、再生成手順の確立が今後の課題。
