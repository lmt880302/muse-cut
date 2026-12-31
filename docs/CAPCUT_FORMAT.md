# CapCut 草稿格式研究與匯出說明

## 結論先講 未經驗證

Muse Cut 匯出的 `CapCut_Project/draft_content.json` 與
`draft_meta_info.json` 是依公開逆向工程資料產生的 best-effort 草稿
**尚未在 Windows 的 CapCut Desktop 6.0.1 實機驗證**
開發環境是 Linux 沒有 CapCut 無法實測
不保證 CapCut 能開啟 不保證開啟後片段 字幕 時間正確
CapCut 沒有公開的草稿格式規格 格式隨版本改變
因此匯出同時提供 SRT CSV FCP7 XML CMX3600 EDL JSON 作為備援
這些是文件化格式 可匯入 Premiere DaVinci Resolve 等軟體

## 研究來源

以下為 2026-12-31 查閱的公開資料 皆為第三方逆向工程 非官方規格

1. capcut-cli 草稿 schema cheat sheet
   作者稱以 CapCut 6.x-9.x 與 JianYing 5.9.0 本機草稿為 fixture
   https://gist.github.com/renezander030/80823f1d47081c312d2c1f9edd20dc22
2. capcut-cli draft-schema 文件 00-overview
   https://github.com/renezander030/capcut-cli/blob/HEAD/docs/draft-schema/00-overview.md
3. CapCut Projects Are Just JSON
   作者以 Windows CapCut 7.5 9.9 10.0 真實專案觀察
   https://timelinehop.hashnode.dev/capcut-projects-are-just-json-a-look-inside-draft-content-json
4. pyJianYingDraft Python 函式庫 剪映草稿產生器
   https://deepwiki.com/luoluoluo22/jianying-editor-skill/6-pyjianyingdraft-library
   專案本體 github.com/guanyixuan/pyJianYingDraft
5. CapCutAPI / capcut-mcp-back 架構說明 內含 pyJianYingDraft 分層
   https://github.com/migueduque/capcut-mcp-back/blob/HEAD/CLAUDE.md
6. JianYingProDraft 草稿結構參考 tracks segments materials
   https://deepwiki.com/border1px/JianYingProDraft/3.3-tracks-and-segments-reference
7. draft_meta_info.json 欄位參考 draft_materials tm_draft_create 等
   https://deepwiki.com/notinmood/JianyingDraft.PY/3.2-draft-json-structure
8. chukcut 草稿格式研究 CapCut 9.0.0.3858 Windows 38 份真實草稿
   https://github.com/chuk-development/chukcut/blob/HEAD/docs/research/draft-format.md

注意 來源 1 明言 fixture 為歷史本機草稿 未重跑目前 GUI 版本
來源 3 明言無官方描述 更新可能改變任何欄位
JianYing 剪映 6.0 起草稿加密 CapCut 國際版 6.x-9.x 本機草稿為明文 JSON
本專案目標是 CapCut Desktop 6.0.1 國際版 因此寫明文 JSON

## 格式要點 研究結論

### 草稿位置與檔案

- Windows CapCut 草稿根目錄
  `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft\<專案資料夾>\`
- Windows 時間軸檔案是 `draft_content.json`
  macOS 是 `draft_info.json` 本專案只寫 Windows 版檔名
- `draft_meta_info.json` 是 sidecar 含 draft_id draft_name
  draft_fold_path draft_root_path tm_draft_create tm_draft_modified
  tm_duration 與 draft_materials 素材登記
- 根目錄另有 `root_meta_info.json` 索引 `all_draft_store`
  多份資料指出 CapCut 專案列表可能只認已登記的草稿
  只複製資料夾不一定會出現在列表 這是主要未驗證風險之一
- 新版 9.x 另有 `Timelines/<uuid>/draft_content.json` 多時間軸結構
  6.0.1 是否需要 未驗證 本專案未產生 Timelines 資料夾
- 編輯草稿前必須關閉 CapCut 否則 CapCut 會以記憶體狀態覆寫檔案

### draft_content.json 結構

- 頂層 `id` UUID `name` 專案名 `duration` 時間軸長度 微秒
  `fps` `canvas_config` 含 width height ratio
  `platform.app_source` CapCut 為 `cc` 剪映為 `lv`
  `platform.app_version` 寫入的 App 版本
  另有 `version` `new_version` `last_modified_platform` 等標記
  資料指出缺少這些標記的草稿在新版可能被拒絕開啟
  本專案寫入 version 360000 new_version 110.0.0
  app_version 6.0.1 這些值對 6.0.1 是否正確 未驗證
- `tracks` 是時間軸 陣列順序即 z-order
  每軌 `id` `type` video audio text 等 `name` `attribute` `flag`
  `segments` 片段陣列
- `materials` 是素材資料庫 含 videos audios texts speeds canvases
  sound_channel_mappings transitions 等數十個陣列
  segment 不內含檔名 以 `material_id` 指向 materials 內的素材
  `extra_material_refs` 指向 speed canvas 等伴隨素材
- 每個 segment 兩個時間範圍 單位皆微秒 1 秒 = 1000000
  `source_timerange` 用素材的哪一段 `start` 加 `duration`
  `target_timerange` 放在時間軸哪裡 `start` 加 `duration`
  speed 1.0 時兩者 duration 相同
- `materials.videos[]` 一個來源檔案一筆
  `type` 為 `video` `path` 絕對路徑 `material_name` 檔名
  `duration` 完整來源長度 微秒 `width` `height`
  `local_material_id` 連結 draft_meta_info 的登記項目
  資料指出新版以此欄位解析本機素材 空白可能顯示素材遺失
- 字幕用 `type` 為 `text` 的軌道 每段一個 text 素材
  文字在 `materials.texts[].content` 是 JSON 字串內的 JSON
  解析後含 `text` 與 `styles` styles 的 `range` 是
  UTF-16 little-endian byte offset 中文字每字 2 bytes
  本專案依此計算 range
- video 與 text segment 需要 `clip` 物件 含 alpha flip rotation
  scale transform transform.y 向上為正 1.0 約半個畫面高
  字幕段 transform.y 設 -0.8 靠近畫面下方
  audio segment 的 clip 必須為 null 本專案不產生 audio 軌
  影片段本身含聲音

### draft_meta_info.json 結構

- `draft_id` 須與 draft_content 的 `id` 相同
- `tm_draft_create` `tm_draft_modified` epoch 微秒
  `tm_duration` 時間軸長度 微秒
- `draft_materials` 是 `{type, value}` 群組陣列
  type 0 登記使用者匯入的本機素材 每個檔案一筆
  欄位含 `id` `file_Path` 注意大寫 P `extra_info` 檔名
  `metetype` 原始拼法 `duration` 微秒 `width` `height`
  `import_time` 與 `import_time_ms` 資料指出 -1 與空 md5 可被接受
  本專案以 uuid5 由 media id 與路徑產生登記 id
  並寫入對應 video 素材的 `local_material_id` 保持兩檔一致

## 本專案寫入的欄位

`muse_cut/core/export.py` 的 `build_capcut_draft` 產生

- canvas 取第一個時間軸片段的解析度與 fps 無片段時取第一個素材
  再無則 1920x1080 30fps ratio 以最大公因數約分
- materials.videos 只含時間軸實際用到的素材 去重 依片段順序
  path 為絕對路徑 Windows 路徑原樣保留不經 Linux 路徑處理
- video 軌片段依 clip order 背靠背排列
  source_timerange 為 source_in 與長度 target 為累計位置
  每段附 speed 1.0 canvas sound_channel_mapping 三個伴隨素材
- text 軌為 retime 後的字幕 cue content 為 JSON-in-JSON
  range 為 UTF-16 byte offset
- 所有 id 為 uuid4 大寫 local_material_id 為 uuid5 小寫
- materials 其餘分類寫空陣列 頂層 config platform 等寫預設值

`export_project` 另外寫入 Subtitles 的 timeline 與 original 兩份 SRT
subtitles.csv clips_timeline.csv project.json edit_decisions.json
timeline.xml FCP7 xmeml timeline.edl CMX3600
原始影片只引用絕對路徑 不複製 不修改

## 最小測試專案

`tools/make_capcut_test_project.py` 接受兩個影片路徑
產生 2 段刻意不同的測試匯出

- 片段一 source 2.0 到 7.5 秒 長 5.5 秒
  拍攝日期 2026-01-02 字幕在 source 2.5 到 4.5 秒
- 片段二 source 1.0 到 4.0 秒 長 3.0 秒
  拍攝日期 2026-01-03 字幕在 source 1.5 到 3.0 秒
- 時間軸總長 8.5 秒 字幕 retime 後為 0.5-2.5 與 6.0-7.5 秒
- 檔案存在且有 ffprobe 時讀真實 duration 解析度 fps
  不存在時以 placeholder 寫入給定路徑 並在主控台警告

執行方式 Windows

```
python tools\make_capcut_test_project.py C:\Videos\a.mp4 C:\Videos\b.mp4 --out D:\Export
```

## Windows 手動驗證步驟 CapCut Desktop 6.0.1

在真正驗證前 請勿宣稱相容 驗證時依序執行並記錄結果

1. 確認 CapCut 版本為 6.0.1 記錄完整版本號與 Windows 版本
2. 關閉 CapCut 確認工作管理員無 CapCut 程序
3. 備份整個草稿根目錄
   `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft`
   連同其中的 `root_meta_info.json` 一起備份
4. 先在 CapCut 內手動建一個原生小專案 放入同兩支影片
   存檔後關閉 CapCut 保留此原生專案作為對照
   記錄其 draft_content.json 的 platform.app_version
   version new_version 與資料夾內檔案清單
5. 用 make_capcut_test_project.py 以同兩支影片產生測試匯出
6. 將匯出的 `CapCut_Project` 資料夾複製到草稿根目錄
   改名為 `CapCut_Test_Project`
   README_UNVERIFIED.txt 可留可刪 不影響草稿
7. 開啟 CapCut 檢查專案列表是否出現 CapCut_Test_Project
   若未出現 記錄此現象 這表示需要登記 root_meta_info.json
   不要直接改 root_meta_info 先回報再決定作法
8. 若出現 點開專案 檢查
   - 時間軸總長是否 8.5 秒
   - 兩段順序與入出點 片段一應從原片 2.0 秒開始
     片段二從 1.0 秒開始
   - 畫面解析度與 fps 是否與原片一致
   - 兩句字幕文字 位置 時間 0.5-2.5 與 6.0-7.5 秒
   - 播放有無聲音 有無素材遺失或重新連結提示
9. 若開啟失敗或內容錯誤 記錄錯誤訊息截圖
   並比對步驟 4 原生專案的差異
   優先比對 version new_version app_version
   draft_meta_info 欄位 root_meta_info 登記 Timelines 資料夾
10. 驗證後若要還原 關閉 CapCut 刪測試資料夾
    必要時以步驟 3 備份還原 root_meta_info.json
11. 將結果 包含成功或失敗的確切現象 回報給開發者
    只有實機開啟且內容正確 才可更新本文件的驗證狀態

## 已知風險清單

- root_meta_info.json 未登記 專案可能不出現在列表
- version 與 new_version 值未對 6.0.1 驗證
- 6.0.1 是否需要 Timelines 資料夾或其他 sidecar 未知
- text 素材欄位眾多 字型欄位留空可能導致字幕不顯示或用預設字型
- check_flag 等預設值來自公開範例 對 6.0.1 未驗證
- 素材路徑為絕對路徑 換電腦或搬移檔案即遺失素材

## 真實範例專案實測 2026-12-31

使用者提供剪映桌面版真實範例專案資料夾 以下為結構分析
路徑與個人資訊已去除 範例本身未提交進 repo

### 重要發現 主檔已加密

- `draft_content.json` 與 `draft_meta_info.json` 內容不是明文 JSON
  而是加密後的 base64 樣字串 無法直接解析
  與公開資料一致 剪映 6.0 起草稿主檔加密
  因此範例的 tracks segments materials 內部欄位無法直接讀取
- 但資料夾內 `template.tmp` 是明文 JSON
  為該版本空白草稿骨架 含完整頂層與 materials 分類結構
  本專案以它作為 schema 對照基準
- 公開資料指出 明文產生的草稿仍可被剪映 6 以上與 CapCut 開啟
  加密只發生在 App 自己存檔時 讀取外部明文草稿不受影響
  此點仍需使用者實機驗證

### template.tmp 骨架要點

- 頂層鍵共 27 個 canvas_config color_space config cover
  create_time duration extra_info fps free_render_index_mode_on
  group_container id keyframe_graph_list keyframes
  last_modified_platform materials mutable_config name new_version
  platform relationships render_index_track_mode_on retouch_cover
  source static_cover_image_path time_marks tracks update_time version
- `version` 360000 `new_version` 75.0.0
- `fps` 為浮點數 30.0 `canvas_config.ratio` 為 original
- `source` 為 default `render_index_track_mode_on` 為 false
- `keyframes` 含 adjusts audios effects filters handwrites
  stickers texts videos 八個空陣列
- `materials` 分類共 46 個 含 placeholders
  不含 common_masks hsl_curves placeholder_infos
  video_radius video_shadows video_strokes 等舊分類
- `config` 欄位與本專案原產生值完全一致

### 資料夾內其他檔案

明文 sidecar 檔案

- `draft_settings` INI 格式 General 區段
  cloud_last_modify_platform draft_create_time
  draft_last_edit_time real_edit_seconds real_edit_keys
- `attachment_pc_common.json` AI 包裝與辨識任務空結構
- `draft_agency_config.json` marterials use_converter
  video_resolution 注意 marterials 為原拼法
- `draft_virtual_store.json` draft_materials 與
  draft_virtual_store 三組 type 0 1 2
  type 1 以 child_id 列素材 id
- `key_value.json` 以素材 id 為鍵的旗標物件
- `draft_biz_config.json` 空檔案
- `draft_agency_info.json` 含素材轉換資訊與來源路徑
- `draft_cover.jpg` 封面圖 `draft.extra` 二進位
  `.locked` 鎖檔 `.backup` 備份資料夾

### 依範例修正的產生器差異

1. `new_version` 由 110.0.0 改為範例的 75.0.0
2. 頂層移除範例沒有的鍵 function_assistant_info
   is_drop_frame_timecode lyrics_effects maintrack_adsorb
   smart_ads_info uneven_animation_template_info
3. 頂層補上範例有的 `keyframes` 與 `retouch_cover`
4. `source` 改 default `render_index_track_mode_on` 改 false
5. `canvas_config.ratio` 改 original `fps` 改浮點數
6. `materials` 分類改為範例 46 個完全一致
7. 新增 sidecar 檔案 draft_settings attachment_pc_common.json
   draft_agency_config.json draft_virtual_store.json
   key_value.json draft_biz_config.json
   draft_virtual_store 的 child_id 對應 local_material_id
8. 未偽造 draft.extra draft_cover.jpg .locked 與備份檔
   這些是 App 執行期產物

### 仍未驗證

- 範例主檔加密 tracks segments materials 內部欄位
  無法與真實值逐欄比對 仍依公開逆向資料
- draft_meta_info 加密 其欄位同樣無法比對
- 明文草稿能否被使用者版本剪映或 CapCut 6.0.1 開啟
- root_meta_info 登記需求與專案列表顯示
- platform 欄位 app_source app_version 的正確值
  範例 template.tmp 中 platform 為空值 無法對照

### 使用者驗證步驟 更新版

1. 關閉剪映或 CapCut 備份草稿根目錄
   剪映通常在使用者文件或 AppData 的 JianyingPro Drafts
   CapCut 在 %LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft
   實際位置以 App 設定內的草稿位置為準
2. 將匯出的 CapCut_Project 資料夾整個複製進草稿根目錄
   改名為專案名稱 資料夾內應含 draft_content.json
   draft_meta_info.json draft_settings 等檔案
3. 開啟 App 檢查專案是否出現在列表並能開啟
4. 檢查片段順序 入出點 總長度 字幕文字位置與時間
   播放畫面與聲音有無素材遺失提示
5. 在 App 內存檔後關閉 重新開啟確認內容仍在
   注意存檔後主檔會被加密 這是正常現象
6. 若未出現或開啟失敗 記錄錯誤截圖與 App 完整版本號回報
   並改用 SRT XML EDL CSV 備援匯入
