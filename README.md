# 切片台 Qiepiantai — Transcript-based Video Slicing Workbench (macOS)

> **Built with Grok.** A local-first desktop app for turning hours-long livestream recordings into clips: drop in a long video → on-device speech transcription (faster-whisper) → select sentences from the transcript → preview → one-click export (ffmpeg). No media ever leaves the machine.
>
> Built by an independent creator for a real livestream-clipping workflow, and iterated with AI assistance (Grok) from first prototype to a daily-used production tool — including a workbench with AI analysis, highlight ranking and creator daily reports.

## 界面预览

![工作台 AI 分析页面](docs/screenshots/ai-analysis-page.png)
![工作台 AI 分析结果](docs/screenshots/ai-analysis-result.jpg)
![创作者日报](docs/screenshots/creator-daily.jpg)

---

# 切片台（macOS 桌面 App）

直播录播的**文稿切片剪辑台**：拖入几小时的长视频 → 本地语音转写 → 逐句勾选 → 预览成片 → 一键导出。
全程本地处理，素材不上传。

> 界面与交互参考开源项目 [HotClip](https://github.com/xixihhhh/hotclip)（暗色编辑器风），
> 导出采用 HotClip 同款 ffmpeg 管线：逐段重编码（H.264 yuv420p + AAC）+ concat 拼接，播放器兼容性好。

- 界面：PyQt6（暗色编辑器风，剪映式三栏 + 底部时间轴）
- 转写：faster-whisper（CPU + int8 + VAD，模型三档可选）
- 切段/合并：系统 ffmpeg（两段式切法，长视频不卡）

## 一、安装（一键）

```bash
cd 切片台开发
./setup.sh
```

脚本自动完成：检测 Python 3.10+（没有则装 python@3.12）→ 检测/安装 ffmpeg → 在 `~/.qiepiantai/venv` 建虚拟环境装 PyQt6、faster-whisper、imageio-ffmpeg、opencc → 桌面生成「切片台.app」。

> 没有 Homebrew 会先自动安装。也可以手动装好再跑 `./setup.sh`。

## 二、使用流程

1. 把视频拖进窗口（或点「打开视频」），支持 mp4 / mov / mkv / ts / flv / webm 等
2. 选语音模型：**small（快）/ medium（均衡，默认）/ large（准）** → 点「开始转写」
3. 转写结果按句显示：☑️ 勾选框 + 🔵 时间戳 + 文本（**双击文字可改错字**，改完写回缓存）
4. 点时间戳/时间轴色块 → 播放该句；**底部时间轴**：滚轮缩放、拖色块边缘调切点
5. 勾选要保留的段落（支持筛选、全选、空格键、↑↓切句）
6. **预览成片**（低清快速版）→ 满意点「合并导出成片」（视频 + SRT 字幕 + 封面图 + 响度归一）

### 快捷键

| 按键 | 作用 |
| --- | --- |
| `空格` | 播放 / 暂停（焦点在段落上 = 勾选/取消） |
| `↑ / ↓` | 上一句 / 下一句（并预览） |
| `← / →` | 快退 / 快进 1 秒 |
| `Cmd + O` | 打开视频 |
| `Cmd + Q` | 退出 |

### 多视频工作区

顶栏「素材」面板可同时打开多个视频，每个视频独立保存文稿/勾选/筛选/模型；重启 App 自动恢复。

### 导出设置（剪映式）

「导出设置…」：分辨率（原画/1080P/720P）、帧率（30/60）、画质（极高 CRF16 / 高 CRF18 / 标准 CRF22 / 流畅 CRF26）、音频码率、导出路径。

## 三、性能设计（几小时直播录播不卡）

1. **两段式切段**：先把源视频重封装成 `seekbase.ts` 索引文件，再快速定位切段，避免逐段从头读整个文件
2. **导出管线**：逐段重编码成标准 H.264 yuv420p + AAC（30fps 恒定），再 concat 拼接；开头不白屏、拼接不卡顿、任何播放器兼容
3. **段落列表虚拟滚动**：QListView + QAbstractListModel + 自定义委托，3000 段流畅
4. **后台线程**：转写/导出全部 QThread + pyqtSignal 进度，可取消；筛选 300ms 防抖
5. **异常兜底**：ffmpeg 缺失、编码不支持、断网、磁盘不足等全部弹窗提示不闪退；临时目录 finally 清理
6. **转写缓存**：同一视频+模型秒开；坏缓存自动拦截（版本号+路径+合理性校验），可「重新转写」强制重转

## 四、立即试跑（可选）

```bash
./.venv/bin/python qiepiantai.py
```

## 五、验收测试

### 1. 10 秒短视频导出验收

```bash
ffmpeg -y -f lavfi -i testsrc=duration=10:size=640x360:rate=30 \
       -f lavfi -i sine=frequency=440:duration=10 \
       -c:v libx264 -preset ultrafast -c:a aac -shortest test10s.mp4
```
打开 App → 拖入 → 勾选两段 → 导出，合并时长误差 <0.3s。

### 2. 3 小时长视频性能验收

```bash
ffmpeg -y -f lavfi -i testsrc=duration=12:size=640x360:rate=30 \
       -f lavfi -i sine=frequency=440:duration=12 \
       -c:v libx264 -preset ultrafast -c:a aac -shortest base12s.mp4
for i in $(seq 1 900); do echo "file 'base12s.mp4'"; done > list3h.txt
ffmpeg -y -f concat -safe 0 -i list3h.txt -c copy video3h.mp4
```
拖入 → 转写（small）→ 勾选分布在不同位置的段落 → 导出，全程不卡。

## 六、常见问题

| 问题 | 解决 |
| --- | --- |
| 提示未找到 ffmpeg | 终端执行 `brew install ffmpeg`，重开 App |
| 首次转写很慢/卡在下载 | 首次需联网下载语音模型（small≈460MB / medium≈1.5GB / large≈3GB），之后离线可用 |
| 国内网络下载模型失败 | 终端执行 `echo "https://hf-mirror.com" > ~/.qiepiantai/hf_endpoint"`，然后重开 App |
| 双击打不开/闪退 | 运行环境必须在 `~/.qiepiantai/venv`；Apple Silicon 启动器已强制 arm64。跑 `./setup.sh` 重新打包 |
| 转写段落变成几十秒大段 | 这是 initial_prompt 导致的旧问题，已修复；点「重新转写」即可 |

## 七、文件结构

```
切片台开发/
├── qiepiantai.py      # 主程序（单文件）
├── setup.sh           # 一键安装 + 打包 .app（含图标）
├── README.md
├── 切片台开发需求说明.md
└── assets/
    ├── AppIcon.icns   # 应用图标
    ├── AppIcon.png    # 图标 1024px 预览
    └── make_icon.py   # 重新生成图标的脚本
```

> 桌面上的「切片台.app」是已带图标的可测试版本：双击即可运行。

## 八、重新生成图标

```bash
./.venv/bin/python assets/make_icon.py
```
