# 第一期本機檢視（phase-1 dashboard）

Tony 在自己電腦上打開、對着自己的 V3 SQLite 看已採納首批機構。首頁是「澳門銀行業總覽（初部）」：覆蓋 KPI、跨機構候選觀察、所選機構的期間觀察，以及 8 + 3 + 4 覆蓋矩陣。覆蓋表、對照狀態和原始標籤在明細頁。這不是 Workbench，不會改對照、不會改 adopted、不會寫入資料庫，也沒有登入。只綁定 `127.0.0.1`，不要對區域網或公開地址開放。

**首頁圖表是 Candidate Explorer，不是正式金融指標。** 圖上金額是已採納報表內、恰好一個現行候選標準項、MOP、`unit_scale` 1 的工作讀數，按 `amount_decimal_places` 顯示；raw minor 仍保留在 point。只有一邊有金額時用那一邊。借貸兩邊都有金額時用工作定義淨額（較大一方減去較小一方），圖上會寫「借貸淨額」，不是兩欄相加，也不是已核實餘額。圖表不排名、不相加、不計算市佔率，也不把 `proposed` mapping 當成已核准指標。`user:總計` 不是總資產。軸上用常見澳門簡稱（例如國際銀行、商業銀行），官方 `canonical_zh` 留在標題和明細。

正式 KPI、跨行排名及行業合計仍然封着：`publication_records` 未有任何已發布報表，亦未有已審批 indicator catalogue 或 entity perimeter。`/indicators` 列出設計文件的 P0／P1 指標及未啟用原因；未有 approved indicator definition 前，不會計算 Total Assets、Customer Deposits、比或 ROA／ROE。

結算日**不是**寫死的一年或三季。程式列出這份資料庫裡、已採納名單實際出現的全部結算日，並畫已有的點。某一日若不是 15 家都已採納（例如只有少數幾家），可以畫那些點，但頁面會寫明這不是 15 家完整比較，也不是完整同比。缺期和未採納報表仍然不是 0。

可用數只計 **adopted**（`statement_status = active` 而且有 adopted extraction）。窗內但未 adopted 的報表只顯示為缺口，不補數。`identity_status` / `metadata_status` 仍是 proposed，不會因此把已 adopted 的報表剔走。同一個機構×結算日如同一 `reporting_scope` 另有未 adopted 的 balance sheet，整個點標成 `competing_statement`，不會靜默使用 adopted 一份。

15 個 `canonical_zh` 分成三組，組與組不相加，組內也不設合計：

- 8 間本地法人商業銀行，各自獨立
- 3 份關聯報表，必須分列，不可當成額外一間銀行
- 4 間外地銀行分行，不可同本地法人加總

「加總後睇澳門銀行整體情況」這個目標仍在，但現在把已採納名單相加並不成立，所以加總位置是封着的，不計算。

每一行都顯示 `mapping_status`：`approved`、`proposed`、`insert-direct`、`unmapped`。`approved` 是 Workbench 標記，不是財務接受，也不等於科目仍然有效。科目的 `item_status`（以及 `merged_into_standard_item_id`）另外顯示；`retired` 或 `merged` 的對照，包括人工 insert，仍然列出，不會被靜默拿掉。`v_unmapped = 0` 只表示幾乎每行都有候選，不是已經可以安全跨行比較。跨行圖表會先檢查完整比較簽章（`currency`、`unit_scale`、`amount_decimal_places`、`reporting_scope`、`statement_type`、`row_type`、借貸方向）；任何一項不一致，整組不畫，逐點列出原因。同一行若同時對到兩個不同標準項，會標 `ambiguous`，即使另有 exact row 也不會用 exact row 掩蓋。同一候選如果在同一份報表出現多行，會列出標籤和 `row_type`，並註明未相加。`unreadable`、`ambiguous`、`dash`、`blank` 會顯示狀態，不會全部寫成空白。實體的 `registry_status` 同 `merged_into_entity_id` 會顯示，merged / excluded / retired 不會當成普通一間銀行，也不會畫入跨行圖。只有一個有效日期時會叫「單期觀察」，不會叫趨勢。

## 安裝

在專案根目錄：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-workbench.txt
```

介面用現有的 FastAPI / Jinja2，不另加一套前端。

## 啟動

路徑用參數或環境變數，程式裡沒有寫死某一部電腦的檔案位置。

```bash
python -m phase1_dashboard --db /你的路徑/macau_balancete_v3.sqlite
```

或：

```bash
export PHASE1_DASHBOARD_DB=/你的路徑/macau_balancete_v3.sqlite
python -m phase1_dashboard
```

```bash
python -m phase1_dashboard --db data/macau_balancete_v3.sqlite
```

然後打開 <http://127.0.0.1:8010/>。預設埠是 `8010`，避免撞上 Workbench 的 `8000`。`--host` 只接受 `127.0.0.1`（`localhost` 與 `::1` 會改綁到 `127.0.0.1`）。其他地址會直接拒絕。請求的 `Host` 只接受 `127.0.0.1` 或 `localhost`，可以帶一個埠號；其他 `Host` 回 HTTP 400，避免 DNS rebinding 讀到這份沒有登入的本機資料。

資料庫以 `mode=ro` 與 `PRAGMA query_only` 打開。請指向 V3。檔名 `macau_balancete.sqlite`（包括 `archive/database/` 裡的 V5）會被拒絕，不會拿來當分析資料。

## 畫面上有什麼

- **首批**（`/batch`）：這一輪要看的畫面。三組分開選，不混在同一軸，也不相加。上面是已發現結算日和覆蓋／缺期；中間是放款存量、客戶存款結構、工作定義存貸比；下面連到單家單期科目。這些都是工作定義，標題寫明不是金管局／AMCM 官方比率。本輪不做 NPL、官方比率、準備金、現金、股本或營運資金圖。
- **總覽**：覆蓋 KPI、跨機構候選觀察、所選機構期間觀察（單點叫「單期觀察」）、覆蓋矩陣，以及數據治理入口。
- **銀行資料庫**：15 個納入顯示的機構，列出最近可用結算日、可用期數、approved mapping 比例及未 adopted 提醒。
- **指標與口徑**：設計文件的 P0／P1 指標、必要資料、未啟用原因及啟用條件。沒有計算任何數值。
- **覆蓋明細**：三組機構 × 資料庫裡實際出現的結算日。可用格顯示幣別、`unit_scale`、`reporting_scope`、identity / metadata，以及四種 mapping 行數。缺的格子寫「缺口」和原因。稀疏日期會註明不是 15 家完整比較。
- **機構頁**：同一間機構、已發現的各個結算日。只把資產負債表上恰好一個候選標準項的行排在一起。對不齊的行留在原位。不同 `statement_type` 不分開加總。從首批頁可以進到單家單期。
- **跨行對照**：一次只選一個分組、一個結算日、一個候選 `item_key`。沒有合計欄，沒有排名。幣別或 `unit_scale` 不一致時保持原記載，不換成同一單位。
- **多選對比**（`/matrix`）：一個分組之內，機構、候選 `item_key`、結算日都可以多選。每組（機構 × 候選）是一條柱系，每條柱是一個結算日。這是 scratch notebook 分組柱狀圖的 dashboard 版本，但**沒有**照抄 notebook 的 `pivot(aggregate_function="sum")`。同一格有兩行同候選就標缺口，不相加。缺口不是 0。借貸兩邊都有金額時，柱是工作定義淨額（較大一方減去較小一方），並在圖上標「借貸淨額」；其中一邊是明示 0 時，淨額等於另一邊，仍會標明。要同時比較資產與負債，可勾選「貸方 × -1」：貸方金額 × -1、借方不變，簽章不再比較借貸方向，但原始正數、`side` 及 `minor` 保留在逐點追溯表；這只是顯示約定，不是把多行相加。候選上限 6 個、機構 × 候選上限 24 組，超出會要求收窄選取。

## 四條工作規則怎樣出現在畫面上

1. **已採納報表的空白當 0，父項除外。** 已採納報表曾經人手看過，當時沒有填上的零現在按工作規則顯示為 0，圖下會寫明這不是已核實的零。父項空白不當 0。父項是兩種結構之一：`standard_items.parent_standard_item_id` 指向該標準項，或該行的 `row_type` 是 `heading`／`header`。所以工銀分行活期的空白「澳門元」子項（不是父項）可以當 0，讓存款結構和存貸比畫出來；大西洋把澳門元放在父項上，父項若空白仍然不當 0。報表裡根本沒有的行、缺期、未採納報表，都不是 0。`dash`、`unreadable`、`ambiguous` 也不是空白，不當 0。
2. **借貸兩邊都有金額就用淨額。** 圖的軸、柱旁或明細會寫「借貸淨額」。仍然要求已採納資產負債表、單一現行候選、MOP、`unit_scale` 1。不自動換算單位或幣別。
3. **軸上用常見名稱。** 例如澳門國際銀行是「國際銀行」，澳門商業銀行是「商業銀行」，不再用「澳國」「澳商」。滑鼠標題和科目頁保留官方名稱。
4. **首批範圍。** `/batch` 有覆蓋板、三組導航、放款、客戶存款結構、工作定義存貸比，以及連到單家單期科目。大西洋的澳門元可以取父項，不和「澳門元」子項相加。`user:AMCM存款` 不進客戶存款，也不進存貸比分母。未指定結算日時，首批頁用最近一個有已採納資產負債表的日期，而不是日期列表的最後一格。

客戶存款每一個參與合計的分量都要有合法而且相同的 `amount_decimal_places`。缺了或彼此不同就不計合計，也不計算存貸比，不把 raw minor 當成金額。放款和存貸比用有正負的零線；貸方大於借方的放款畫在零線另一側，不會畫成正數柱。任一存款分量是負數時，整份存款標未完成，不畫會漏掉負數的堆疊。兩邊都有金額的淨額在圖和多選對比的提示寫「借貸淨額」。存款分量列出 mapping 狀態和來源標籤。

打開 <http://127.0.0.1:8010/batch> 看這一輪的圖。

- **佔比**：可以切換，但分母尚未決定，畫面寫「未計算」。

草稿警示（`user:總計`、`user:AMCM存款`、`user:股本` / `user:營運資金`、存款父項與大西洋銀行版面）來自 2026-11-22 的對照草稿，不是已凍結的官方對照。畫面上的行數與缺口來自你打開的那個資料庫，不是寫死的覆蓋統計。

## 測試

```bash
python -m unittest tests.test_phase1_dashboard -v
```

測試用臨時的合成 V3 資料庫，不讀、不改 Tony 的操作庫，也不讀 V5。
