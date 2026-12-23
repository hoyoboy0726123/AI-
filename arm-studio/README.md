# 手臂工作室 1.0

給零基礎使用者的 SO-101 操作介面：插上線、按「連線」、校正一次，就能用手教手臂做動作。
底層是開源的 [LeLab](https://github.com/huggingface/leLab) 和 [LeRobot](https://github.com/huggingface/lerobot) 0.7.0，LeLab 原本的功能全部都在，按上面的「進階功能」就會打開。

圖文使用說明在手冊的 [S-01 到 S-07](https://hoyoboy0726123.github.io/AI-/so101/#s01)。

## 安裝

先裝好 [uv](https://docs.astral.sh/uv/) 和 Git，在這個 repo 的最上層資料夾執行：

```bash
uv tool install --force --reinstall-package arm-studio --reinstall-package lelab --torch-backend auto --with-executables-from huggingface_hub ./arm-studio
```

第一次會下載好幾 GB。有新版本時畫面上方會出現「有新版本」，按了才會更新；手臂在出力、在動作或這台電腦正在訓練時不能更新。更新後桌面圖示和 PWA 都不用重裝。手動更新：先執行 `armstudio --stop` 和 `git pull`，再執行同一行。

### 發布新版本

1. 改 `arm_studio/__init__.py` 的 `__version__`。
2. 在 `arm_studio/release.json` 最上面加同一個版本號，用使用者看得懂的話寫多了什麼。
3. 測試通過後推到 `claude/project-review-sos0lj`。使用者的電腦最慢約 7 小時內會看到提醒，按「檢查更新」馬上就有。

提醒讀的是這個分支上的 `release.json`（網址在 `arm_studio/update.py`）。以後如果換分支，要先在舊分支發一版改好網址的。更新的做法：`update.py` 檢查並準備，`updater.py` 等程式結束後執行 `git pull --ff-only` 和 `uv tool install`，再重新打開。

## 使用

```bash
armstudio --shortcut   # 在桌面放圖示，以後雙擊就能啟動（只要做一次）
armstudio              # 或直接啟動，瀏覽器會自動打開 http://127.0.0.1:8000/studio/
armstudio --stop       # 出現「連接埠已經有程式在用」時，還有更新之前
```

第一次啟動要載入 PyTorch，大約一分鐘，畫面會先顯示「正在啟動」，好了自動進入。

也可以用 Edge 或 Chrome 裝成 App（PWA），釘在工作列。App 只是畫面，控制手臂的程式還是要用桌面圖示或 `armstudio` 啟動。為了安全，只有這台電腦連得到，手機和平板不行。

Windows 的桌面圖示還沒有在真的 Windows 電腦上試過。

1. **連線**：自動掃描 USB、檢查六顆馬達，用電壓分辨執行臂（12V）和主控臂（5V）。連線時手臂不會動。
2. **校正**：只有第一次要做。照 3D 畫面擺好姿勢，再把每個關節推到兩端，六條都變綠就完成。以前用 LeRobot 或 LeLab 校準過的檔案會直接沿用。
3. **教動作**：
   - 「用手教」：手臂放鬆，直接扳動它。
   - 「用主控臂教」：執行臂先慢慢追上主控臂，追上才開始錄。
   - 錄完自動存檔，手臂會自己撐住。
4. **播放**：可以先「預覽」（只有 3D 會動），再選速度和次數播放。

手邊沒有手臂時，按「先用虛擬手臂體驗」。

「訓練 AI」分成錄示範、訓練、讓 AI 操作三步，用的是 LeLab 的錄製、訓練和推論；訓練步數會自動算。

## 安全設計

程式會做這些事，但**不能取代站在旁邊、手放在電源旁的人**：

| 情況 | 程式怎麼做 |
|---|---|
| 開始出力 | 先把目標設成現在的位置，再開扭力，手臂不會跳 |
| 移到動作起點 | 最快每秒 30 度 |
| 手臂被擋住（差超過 20 度、持續 0.5 秒） | 停下來，不再往前頂 |
| 按停止或空白鍵 | 停在原地並撐住，不會突然掉下來 |
| 關掉瀏覽器超過 3 秒 | 停下來 |
| 主控臂斷線 | 執行臂停下來並撐住 |
| 馬達超過 70°C | 停下來，提醒放鬆休息 |
| 偵測到主控臂接 12V | 不連線，要求馬上拔電源 |
| 別的網站想控制手臂 | 拒絕 |

AI 操作和進階功能用的是 LeLab 自己的控制程式，上面的限速、防撞、撐住都不適用，結束時手臂會放鬆掉下來。

### 第一次接上真的手臂

1.0 的測試用的是虛擬手臂，以及講真實 Feetech 協定的模擬馬達，**還沒有在實體手臂上跑過**。第一次請照這個順序：

1. 清空桌面，手放在執行臂的電源旁。按「連線」，確認手臂沒有出力、3D 畫面跟著你的手動。
2. 用手教一個 3 秒、幅度很小的動作。
3. 按「預覽」，確認 3D 的動作是對的。
4. 選「很慢」播放，播到一半按空白鍵，確認它會停。
5. 都正常再用一般速度。

## 檔案放在哪裡

| 內容 | 位置 |
|---|---|
| 錄好的動作 | `~/.cache/huggingface/lerobot/arm_studio/motions/` |
| 記住哪一支是主控臂 | `~/.cache/huggingface/lerobot/arm_studio/settings.json` |
| 校正檔 | 和 LeRobot 相同；重新校正時，舊的會留成 `.json.bak` |

## 開發

```
arm_studio/arms.py       手臂驅動（真的、虛擬的）
arm_studio/detect.py     自動找手臂
arm_studio/session.py    控制核心與所有安全規則
arm_studio/motions.py    動作檔
arm_studio/api.py        /studio-api/… 和即時狀態
arm_studio/interlock.py  和 LeLab 輪流使用手臂
arm_studio/launcher.py   啟動中的畫面、獨立視窗、桌面圖示
arm_studio/server.py     把畫面和 API 加到 LeLab 的伺服器上
ui/                      畫面（React、three.js）
```

`lelab-zh/` 的程式碼完全沒有改，所以 LeLab 官方更新照原本的方法合併就好。

```bash
cd arm-studio
PYTHONPATH=.:../lelab-zh python -m pytest      # 要在裝好 lelab 的環境裡跑
ruff check . && ruff format --check .
cd ui && npm ci && npm test && npm run build
```

改畫面時，一個視窗跑 `armstudio --no-open`，另一個在 `ui/` 跑 `npm run dev`。
