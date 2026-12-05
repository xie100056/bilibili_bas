# BAS 弹幕视频制作工具（视频 → B 站 BAS 弹幕动画）

把视频画面转换成 **B 站高级弹幕（BAS / mode=9 / pool=2）** 播放的完整工具链：
视频 → 抽帧 → potrace 矢量化 → Bad Apple 官方格式 BAS 弹幕 → 批量上传到 B 站。
视频本体可以只保留音乐（画面全黑），画面完全由弹幕呈现。

## 目录结构

```
D:\bas\
├── video_to_bas.py         # 视频 → BMP → potrace SVG → BAS 弹幕（含 GUI 和 --cli）
├── gen_bas_overlap.py      # SVG → Bad Apple 官方格式重叠版 BAS 弹幕（推荐，已上传的版本）
├── bili_bas_send2.py       # 批量上传 BAS 弹幕到 B 站（完整反爬参数：wbi 签名 + 风控指纹）
├── potrace.exe             # potrace 1.16（矢量化，-u 1 像素精度）
├── bili_cookie.txt         # B 站登录凭证（SESSDATA + bili_jct），发送必需，请勿泄露
├── ikun.mp4                # 源视频示例（60fps 4K，可替换成任意视频）
├── preview.html            # 本地预览页（官方引擎修复版，双击打开，加载 bas_engine/bas.fixed.js）
├── bas_engine\             # 官方 BAS 引擎 + duration:undefined 修复版 + 校验脚本
│   ├── bas.js              # 官方原版引擎（2020）
│   ├── bas.fixed.js        # 修复版（preview.html 使用）
│   └── validate_bas.js     # Node 解析校验脚本
├── bas_ikun_v2\            # 已生成的最终弹幕（119 条，0–59s，已上传）
└── COPYING                 # potrace GPL 许可
```

## 一、生成 BAS 弹幕（三步）

### 1. 视频 → SVG（video_to_bas.py）

```powershell
python video_to_bas.py --cli `
  --video ikun.mp4 `
  --fps 10 --max-width 1280 --max-height 720 `
  --threshold 128 --invert-mode auto `
  --segment-duration 0.5 --simplify `
  --workdir video_bas_work
```

- `--fps 10`：动画帧率（10fps = 100ms/帧，B 站长度限制下的平衡点）
- `--invert-mode auto`：自动判断反色（亮背景追踪暗部主体）
- `--segment-duration 0.5`：先按 0.5s 分段（每段 5 帧）
- 产物：`video_bas_work\bmp\`（二值图）+ `video_bas_work\svg\`（矢量路径）
- GUI 模式：直接 `python video_to_bas.py` 打开窗口操作

### 2. SVG → Bad Apple 格式重叠版（gen_bas_overlap.py，**推荐**）

```powershell
python gen_bas_overlap.py --svg-dir video_bas_work\svg --out-dir bas_ikun_v2
```

- 输出 **Bad Apple 官方格式**：`def path` + `x=-9999%` 隐藏 + `set/then set` 移入 +
  `duration` 递增 + `zIndex`（B 站播放器实测最稳的格式）
- 每条 1s 内容（10 帧）、progress 间隔 500ms → **2 倍重叠**，免疫播放器启动延迟
  （这是解决"弹幕间有间隙/音画对不上"的关键：旧格式零重叠 + 空 set 会卡死时间线）
- 单条超 `--max-kb 500` 时自动：高复杂度帧用 potrace `-a 0` 简化 + 丢弃末帧（内容 0.9s，重叠仍成立）
- 空帧输出占位 path（永不移入屏幕），保证时间轴完整

### 3. 校验（可选）

```powershell
node bas_engine\validate_bas.js bas_engine\bas.fixed.js bas_ikun_v2\*.bas
# 全部 PASS（defs=10, sets=10）即格式合法
```

本地预览：双击 `preview.html`，打开任意 `.bas` 文件 → 运行。

## 二、上传到 B 站（bili_bas_send2.py）

```powershell
# 发送全部 119 条（progress 自动 = 文件名序号 × 500ms）
python bili_bas_send2.py --video BV18m8j6gEja --dir bas_ikun_v2 --seg-secs 0.5 --limit 119

# 从第 N 条继续（断点续传）
python bili_bas_send2.py --video BV18m8j6gEja --dir bas_ikun_v2 --seg-secs 0.5 --skip N --limit 剩余条数

# 主动限速规避（每 25 条停 600s，总时长更长但更稳）
python bili_bas_send2.py --video BV18m8j6gEja --dir bas_ikun_v2 --seg-secs 0.5 --pause-every 25 --pause-secs 600
```

前置条件：
- `bili_cookie.txt` 里是**有效的** SESSDATA + bili_jct（`bili_jct` 即发送的 `csrf`）
- 账号需购买"高级弹幕"权限（视频投稿页/设置中开通），且是视频 UP 主
- 目标视频 `BV...` 需存在

## 三、关键限制（踩坑记录）

| 限制 | 实测值 |
|---|---|
| 单条弹幕长度 | **≤ 512KB 安全**（500KB 成功；700KB/1.4MB 报 code 36702 "弹幕长度大于100"，消息是假的） |
| 发送频率 | 连续 ~29 条后触发 **code 36703 限速**，需等 600s；脚本自动重试（最多 3 次） |
| 发送间隔 | 脚本默认 5.5s/条 |
| progress 单位 | 毫秒（BAS 弹幕与普通弹幕相同） |
| 弹幕获取 | BAS 弹幕**只**在 `x/v2/dm/web/view` 的 specialDms（.bin）里，不在 seg.so/XML 里 |
| 删除弹幕 | UP 主可用 `POST x/v2/dm/edit/state`（type=1, oid, dmids, state=1, csrf）批量删除 |
| 长度上限成因 | 不能通过降低 potrace `-O`/`-u` 明显压缩剪影体积；`-a 0`（无角点）可省 ~22% |

## 四、常见问题

- **弹幕之间有间隙 / 音画对不上**：格式必须用 Bad Apple 式（`x` 移入 + 非空 set），
  且内容要长于 progress 间隔（重叠）。`set {} 0ms` 空 set 会卡死播放器时间线。
- **发上去不显示**：确认 cookie 有效、账号有高级弹幕权限、单条 < 512KB、
  进度在视频时长内（progress 超过视频长度会被拒）。
- **重复/叠加画面错乱**：同 progress 多条弹幕会同时播放；重传前先删干净
  （specialDms 清空后 bin 才会重建）。
- **官方 Playground 报错**：2020 版引擎对 path 弹幕有 `duration: undefined` bug，
  用本目录 `bas.fixed.js` 或本地 `preview.html` 预览。

## 五、重新生成其他视频

1. 替换 `ikun.mp4` 为任意视频
2. 重复"一、生成"三步（fps/threshold/invert 按画面调整）
3. `gen_bas_overlap.py` 输出到新目录
4. 上传时指定新视频的 BV 号
