# Muse Cut

AI 影片粗剪工作室 為 VLOG 創作者設計的本機桌面工具
匯入影片 AI 分析 推薦剪輯 人工確認 生成時間軸 匯出 CapCut 專案及字幕
全部本機執行 不上傳雲端 不修改原始影片

## 快速開始 Windows

1. 安裝 Python 3.10 以上 https://www.python.org/downloads/ 勾選 Add to PATH
2. 安裝 FFmpeg PowerShell 輸入 winget install Gyan.FFmpeg
3. 雙擊 start.bat 自動建立環境 安裝依賴 啟動程式
4. 需要字幕辨識時另外安裝 pip install faster-whisper 或 pip install -r requirements-optional.txt
5. 需要 ExifTool 讀拍攝日期時可選裝 winget install OliverBetz.ExifTool 沒有也能用 ffprobe

打包 EXE 雙擊 build_exe.bat 完成後在 dist\MuseCut\MuseCut.exe
FFmpeg 不隨 EXE 打包 使用者電腦仍需安裝 FFmpeg 並加入 PATH

## 兩種模式

匯入素材後 上方模式列選擇剪輯模式 兩種模式共用媒體清單 預覽 時間軸與匯出
模式與挑選結果會存在專案中 下次開啟自動還原

### 模式一 AI 自動粗剪

1. 左側匯入影片或整個資料夾 支援 MP4 MOV M4V MKV AVI 可拖曳搜尋排序
2. 按 AI 自動粗剪全部素材 一鍵批次分析所有影片的場景與靜音 有進度與取消
3. 片段分為保留 移除 待確認 並顯示信心值 摘要列出各類段數與總長
4. 待確認清單點選可跳到該片段預覽 逐段接受或拒絕 可改起訖時間 手動決定不會被 AI 覆蓋
5. 時間軸自動以保留片段建立 待確認片段可勾選是否一併加入
6. 也可只分析勾選的影片 參數 場景門檻與靜音 預設 -35dB 1.5 秒 緩衝 0.2 秒

### 模式二 快速初剪

1. 匯入所有影片後切換到快速初剪 按快速初剪一鍵產生
2. 依拍攝時間順序 從每支影片挑選 3 至 3.5 秒片段組成初剪
3. 長影片會挑好幾段 約每 15 秒一段 避開頭尾各 0.5 秒 片段不重疊
4. 短影片整段使用 不足 3 秒也整段保留
5. 設定可調 片段最短與最長 挑選方式 場景優先或均勻分布 長影片間隔 每支影片最多段數
6. 場景優先會貼齊場景起點挑選 需先跑過 AI 分析取得場景資料 無資料時自動均勻分布
7. 挑選清單可預覽 刪除 上下移排序 重新產生會取代目前挑選與時間軸
8. 下方挑選尺規顯示目前影片膠片條與波形 可拖曳手動加選片段 或播放時按 I O 鍵設入出點
9. 產生後片段在下方時間軸可拖曳排序與修剪 復原重做

字幕預設全部關閉 只勾選需要的影片才執行 faster-whisper 支援繁中英文日文韓文與自動辨識
完成後匯出專案資料夾 含剪映 CapCut 草稿 字幕 CSV JSON XML EDL 兩種模式匯出方式相同

## 匯出內容

Project_Name/
- CapCut_Project/ draft_content.json 與 draft_meta_info.json
- Subtitles/ subtitles_timeline.srt subtitles_original.srt subtitles.csv
- clips_timeline.csv project.json edit_decisions.json timeline.xml timeline.edl

字幕時間軸版已對齊粗剪後時間軸 原始版保留原影片時間

## CapCut 6.0.1 誠實說明

CapCut 專案格式無官方規格 本工具依公開逆向研究產生 draft 檔案
尚未在真實 CapCut Desktop 6.0.1 驗證 不保證可直接開啟
驗證步驟與格式研究見 docs/CAPCUT_FORMAT.md
最小測試專案產生器 tools/make_capcut_test_project.py
若 CapCut 無法開啟 請用 SRT CSV JSON XML EDL 替代匯出手動重建時間軸

## 技術

Python PySide6 FFmpeg ffprobe PySceneDetect faster-whisper 選用 ExifTool 選用 SQLite JSON CSV SRT
模組結構 muse_cut/core 分析與資料 muse_cut/gui 桌面介面
測試 python -m pytest tests -q 合成影片驗證場景靜音字幕時間軸匯出與 GUI

## 限制

- 語音辨識首次使用需下載模型 需要網路與較多記憶體
- 場景偵測在無 PySceneDetect 時用 FFmpeg 備援 純色彩切換可能漏檢
- CapCut 相容性未驗證 見上方說明
- 原始影片只讀取不修改 移動或刪除原檔後專案會標示遺失
