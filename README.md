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

## 工作流程

1. 左側匯入影片或整個資料夾 支援 MP4 MOV M4V MKV AVI 可拖曳搜尋排序
2. 右側 AI 分析 設定場景門檻與靜音參數 預設 -35dB 1.5 秒 緩衝 0.2 秒 按開始分析
3. 片段分為保留 移除 待確認 逐段接受或拒絕 可改起訖時間 手動決定不會被 AI 覆蓋
4. 字幕預設全部關閉 只勾選需要的影片才執行 faster-whisper 支援繁中英文日文韓文與自動辨識
5. 依保留片段建立時間軸 拖曳排序與修剪 復原重做 來源與時間軸時間碼分開顯示
6. 匯出專案資料夾 含 CapCut 專案 字幕 CSV JSON XML EDL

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
