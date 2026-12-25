# 交接紀錄

最新狀態放在最前面；之後各段依時間由新到舊。各項目的完整進度以 `02_improve_list.md` 為準。

## 2026-12-25（四）：末班車計算與自動測試完成，等待人工抽查班表（F-03、T-01）

- **分支**：`main`，最新 commit 為 `af1bae3`。`timetable.py`、`tests/test_timetable.py` 與這次的 `docs/` 更新尚未提交。
- **已完成**：新增 `timetable.py`（計算下一班車、末班車與四種狀態）與 `tests/test_timetable.py`，不需要新增套件。
- **驗證**：自動測試 19 項全部通過；與獨立算法對照 900 次，0 次不符；每次查詢平均約 7 毫秒。尚未在 Docker 或 Render 執行。
- **決定**：國定假日的處理方式見 F-03。（agent，2026-12-25）
- **下一步**：
  1. 三鄉各抽三站，與業者公告的班表核對（T-01）。
  2. 使用者決定班表幾天後算過期，再製作「今晚回家」頁面（F-04）。
  3. 核對 TDX 以外的路線與幸福巴士（F-02）。
  4. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-25（三）：班表已整理成 Parquet，下一步 F-03

- **分支**：`main`，最新 commit 為 `da6df6e`。`src/build_timetable.py`、`data/timetable/` 與這次的 `docs/` 更新尚未提交。
- **已完成**：新增 `src/build_timetable.py`，以 `py -3.13 src/build_timetable.py` 執行，不呼叫 TDX，不需要新增套件。
- **驗證**：
  - 6,577 筆時刻與原始檔逐筆比對，0 筆不符，三鄉班次沒有遺漏。
  - 測試缺少圖資、空資料、沒看過的停駛說明，都會停止；後兩項另外確認舊檔不變。跨午夜的分鐘數計算正確。
- **決定**：中間站採用每週表並標示「推估」；頁面附官方即時動態連結（F-03、F-04）。（user，2026-12-25）
- **注意**：`data/raw/town_boundary/` 在執行前已不存在，這次改為唯讀引用另一個課程專案 `gisprog-app` 的同一份圖資。重新執行前，要先把 `TOWN_MOI_1140318` 整組檔案放回該資料夾。
- **下一步**：
  1. 建立 `timetable.py`，計算下一班車與末班車（F-03），並撰寫自動測試（T-01）。
  2. 核對 TDX 以外的路線與幸福巴士（F-02）。
  3. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-25（二）：三鄉路線確認完成，等待決定中間站時刻的採用方式（F-02、F-03）

- **分支**：`main`，以下變更都尚未提交。
- **已完成**：
  - 下載程式移到 `src/download_timetable.py`。（user，2026-12-25）
  - 使用者放入鄉鎮界圖資，已列出三鄉各自的路線（F-02）。
  - 下載範圍原本沒有涵蓋芳苑最北端（北緯 24.03 到 24.048），已擴大並重新下載公路客運資料。多出 6 條路線，都沒有停靠三鄉。
- **注意**：
  - 班表 API 累計呼叫 9 次，使用者同意的上限是 10 次；再下載前要重新徵求同意。
  - `Town_Majia_Sanhe` 是屏東縣瑪家鄉的圖資，本專題用不到。
- **下一步**：
  1. 使用者決定中間站採用哪一份時刻（F-03）。
  2. 核對 TDX 以外的路線與幸福巴士（F-02）。
  3. 整理成 Parquet，存到 `data/timetable/`。
  4. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-25：TDX 班表下載完成，等待決定中間站時刻的採用方式（F-02、F-03）

- **分支**：`main`，以下變更都尚未提交。
- **已完成**：
  - 新增 `src/download_timetable.py`，手動執行，分兩批下載；失敗時停止，不覆蓋舊檔。
  - `.gitignore` 與 `.dockerignore` 排除 `data/raw/`；`.dockerignore` 另外排除下載程式。
- **驗證**：
  - 以假資料測試空資料、格式錯誤、筆數達上限、HTTP 429 四種失敗，舊檔都保留不變。
  - 實際呼叫班表 API 6 次，全部成功，共傳輸約 1 MB。
  - 資料判讀結果見 F-02。
- **決定**：使用者同意新增下載程式並呼叫 TDX，含重試最多 10 次。（user，2026-12-25）
- **注意**：
  - 12/25 是國定假日，當天的每日時刻表不能代表一般平日。
  - `data/raw/` 只在這台電腦。已有檔案時程式不會重新下載，要更新須加 `--refresh`。
- **下一步**：
  1. 使用者決定中間站採用哪一份時刻（F-03）。
  2. 取得鄉鎮界圖資，列出三鄉各自的路線與涵蓋率（F-02）。
  3. 整理成 Parquet，存到 `data/timetable/`。
  4. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-24 上午（六）：TDX 金鑰測試成功，D-01 完成，下一步 F-02

- **分支**：`main`。這次的 `docs/` 更新尚未提交。
- **已完成**：使用者將 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET` 寫入本機 `.env`。
- **驗證**：呼叫 1 次 TDX 登入服務，回傳 HTTP 200 並取得 token，有效 86400 秒。`.env` 已被 `.gitignore` 排除，git 紀錄中沒有金鑰。尚未呼叫任何班表 API。
- **注意**：Python 不會自動讀取 `.env`，F-02 的下載程式要先把內容載入環境變數。Render 不需要設定 TDX 金鑰。
- **下一步**：
  1. 查 TDX 官方說明，列出 F-02 要用的 API、欄位與預計呼叫次數，取得使用者同意後再下載。
  2. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-24 上午（五）：F-01 完成，下一步測試 TDX 金鑰（D-01）

- **分支**：`main`，`191693b` 已 push 並部署到 Render。這次的 `docs/` 更新尚未提交。
- **已完成**：F-01 達成驗收標準，已從改善計畫移除細節段落；LIFF 的後續資訊移到 F-06。
- **驗證**：使用者回報 LIFF SDK 在一般瀏覽器與 LINE 內都初始化成功。一般瀏覽器的分享功能為不可用；LINE 內的分享功能是否可用尚未記錄。
- **下一步**：
  1. 使用者在電腦設定 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET`，同意呼叫次數後測試取得 token（D-01）。
  2. D-01 完成後開始 F-02。
  3. 從 LINE 開啟頁面，將測試框的「分享功能」結果記到 F-06。

## 2026-12-24 上午（四）：LIFF SDK 在本機初始化成功，等待 LINE 內測試（F-01）

- **分支**：`main`，`e3101c7` 與 `a9da80e` 尚未 push。`app.py`、`liff_status.vue` 與這次的 `docs/` 更新尚未提交。
- **程式**：新增 `liff_status.vue`（載入 LIFF SDK、初始化並顯示結果）；`app.py` 加入開發版 LIFF ID 並顯示這個元件。
- **驗證**：本機 Docker 以 Edge 無頭模式開啟，顯示「初始化成功」，SDK 2.32.1，分享功能不可用。主控台只有網址不是 Endpoint URL 的警告，屬本機測試的正常情況。尚未在 LINE 內測試。
- **注意**：
  - Solara 只執行 `.vue` 檔 `module.exports` 裡的程式，常數寫在外面會讀不到。
  - Solara 頁面使用 RequireJS，SDK 不會建立 `window.liff`，要用 `requirejs(["liff"])` 取得。
- **下一步**：
  1. 使用者提交並 push，等 Render 部署完成後從 LINE 開啟，將畫面上的結果記到 F-01。
  2. 使用者在電腦設定 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET`，同意呼叫次數後測試取得 token（D-01）。
  3. D-01 完成後開始 F-02。

## 2026-12-24 上午（三）：空白頁已部署到 Render，手機與 LINE 都可開啟，等待 LIFF SDK 測試（F-01、D-01）

- **分支**：`main`，`76b568f` 已 push，`a9da80e` 尚未 push。之後的 `docs/` 更新尚未提交。
- **已完成**：使用者以 Docker 將空白頁部署到 <https://town-heartbeat.onrender.com/>，並申請好 TDX 與 LINE Developers。
- **驗證**：使用者回報手機瀏覽器與 LINE（MINI App 開發版）都看得到標題；agent 以 Edge 無頭模式開啟網址，約 5 秒後顯示標題與說明文字。LIFF SDK 與 TDX 金鑰都尚未測試。
- **下一步**：
  1. 使用者提供開發版的 LIFF ID，在頁面載入 LIFF SDK，部署後從 LINE 開啟，記錄初始化成功或失敗（F-01）。
  2. 使用者在電腦設定 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET`，同意呼叫次數後測試取得 token（D-01）。
  3. D-01 完成後開始 F-02。

## 2026-12-24 上午（二）：Docker 設定檔完成本機測試，等待部署（F-01）

- **分支**：`main`，最新 commit 為 `3110de4`。`Dockerfile`、`.dockerignore` 與 `docs/` 兩份文件的更新尚未提交。
- **已完成**：新增 `Dockerfile`（`python:3.13-slim`，連接埠讀取 `PORT`，未設定時為 10000）與 `.dockerignore`（排除 `.env`、金鑰、`.git`、文件與 notebook）。
- **驗證**：本機建置成功，`pip check` 無衝突。以 `PORT=12345`、記憶體上限 512 MB 啟動，回傳 HTTP 200；Edge 無頭模式顯示標題與說明文字；沒有瀏覽器連線時記憶體約 81 MB；容器可正常停止（exit 0）。尚未在 Render 與 LINE 測試。
- **決定**：改用 Docker 部署，取代原本的 Build Command／Start Command。（user，2026-12-24）
- **注意**：`.dockerignore` 沒有排除的檔案都會進入映像檔，之後的 `timetable.py` 與 `data/timetable/` 會自動包含，不必改 `Dockerfile`。
- **下一步**：
  1. 使用者檢查 `git diff`，提交並 push。
  2. 在 Render 建立 Web Service，Language 選 Docker，部署後用手機開啟網址。
  3. 使用者完成 D-01，再將 Render 網址填入 LINE MINI App 測試。

## 2026-12-24 上午：空白頁完成本機測試，等待部署（F-01）

- **分支**：`main`，最新 commit 為 `2cd02c2`，尚未 push，GitHub 遠端沒有這個 commit。D-02 的文件同步（`README.md`、`01_plan.md`、`02_improve_list.md` 與本檔）尚未提交。
- **已完成**：
  - 新增 `app.py`（只有標題的 Solara 頁面）、`requirements.txt`、`.gitignore`。
  - `AGENTS.md` 移除閱讀 `docs/README.md` 的要求（D-03），並改成符合本專題的規則（D-04）。
  - `README.md` 與七天版計畫同步（D-02）；`01_plan.md` 更新兩項待確認事項。
- **驗證**：Python 3.13 全新環境安裝成功，`pip check` 無衝突；App 回傳 HTTP 200，Edge 無頭模式約 3 秒後顯示標題與說明文字。頁面會先出現「Loading app」，自動截圖時要等內容出現。尚未在 Render 與 LINE 測試。
- **決定**：
  - 使用 `solara`、`plotly`、`duckdb` 三個套件。（user，2026-12-24）
  - `solara==1.62.1`、`plotly==5.24.1` 沿用使用者另一個 App 的版本，不用最新版。（agent，2026-12-24）
  - `AGENTS.md` 不是課程規範，可依本專題調整（D-04）。（user，2026-12-24）
  - 班表程式與資料夾命名為 `timetable.py`、`data/timetable/`，目前都還沒建立。（agent，2026-12-24）
- **下一步**：
  1. 使用者檢查並提交 D-02 的文件變更，推上 GitHub。
  2. 依 F-01 的設定部署到 Render，用手機開啟網址。
  3. 使用者完成 D-01，再將 Render 網址填入 LINE MINI App 測試。

## 2026-12-24：規劃完成，尚未開始寫程式（下一步 D-01、F-01）

- **分支**：`main`，最新 commit 為 `27dc572`。新增的 `docs/02_improve_list.md` 與本檔尚未提交。
- **已完成**：
  - 專題計畫改為七天版，架構定為 Solara + Render，見 `01_plan.md`。
  - 根目錄 `README.md` 初版，內容尚未與最新計畫同步（D-02）。
  - 依 `AGENTS.md` 的格式建立改善計畫與本檔。
- **驗證**：目前只有文件，沒有可執行的程式，也沒有跑過測試。TDX 涵蓋率、Render 部署，以及 Solara 與 LINE 的搭配都還沒實測。
- **決定**：
  - 執行時間為七天。（user，2026-12-24）
  - 使用 Solara + Render。（user，2026-12-24）
  - LINE MINI App 以個人名義申請。（user，2026-12-24）
  - 幽靈班次移到後續擴充（F-08）。（agent 提議、user 同意，2026-12-24）
  - 七天版的優先順序與每日安排。（agent，2026-12-24，user 可調整）
- **注意**：
  - `AGENTS.md` 提到的 `history.py`、`tdx.py` 與資料夾在本 repo 都還不存在（D-04）。
  - 開發時不要直接呼叫 TDX，不要寫背景輪詢。
  - 新增套件前要先取得使用者同意；commit 與 push 由使用者執行。
- **下一步**：
  1. 使用者申請 TDX 與 LINE Developers 帳號（D-01）。
  2. 同時進行 F-01：先請使用者同意套件清單，再建立 Solara 空白頁並部署到 Render。
  3. 取得金鑰後，實測三鄉班表涵蓋率（F-02）。第 1 天結束時，依結果決定使用 TDX 或人工整理。
  4. 同步 `README.md` 的功能範圍、資料來源與技術說明（D-02）。
