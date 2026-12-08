#!/bin/bash
# ============================================================
#  切片台 一键安装脚本（macOS）
#  用法：./setup.sh
#  功能：检查 Python 3.10+ / 安装 ffmpeg / pip 安装依赖 /
#        在桌面生成「切片台.app」
# ============================================================
set -euo pipefail

APP_VERSION="2.0.0"
APP_NAME="切片台"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MAIN_PY="$SCRIPT_DIR/qiepiantai.py"
ICON="$SCRIPT_DIR/assets/AppIcon.icns"
VENV_DIR="$HOME/.qiepiantai/venv"
APP_DIR="$HOME/Desktop/${APP_NAME}.app"
RES_DIR="$APP_DIR/Contents/Resources"
MACOS_DIR="$APP_DIR/Contents/MacOS"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[切片台]${NC} $*"; }
warn()  { echo -e "${YELLOW}[提示]${NC} $*"; }
die()   { echo -e "${RED}[错误]${NC} $*"; exit 1; }

[ -f "$MAIN_PY" ] || die "找不到 $MAIN_PY，请把 setup.sh 和 qiepiantai.py 放在同一目录再运行。"

# ------------------------------------------------------------
# 1. 找 Python 3.10+
# ------------------------------------------------------------
find_python() {
  local p v
  for p in python3.13 python3.12 python3.11 python3.10 \
           /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$p" >/dev/null 2>&1; then
      v="$("$p" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
      if [[ "$v" =~ ^3\.(1[0-9]|[2-9][0-9])$ ]]; then
        echo "$p"; return 0
      fi
    fi
  done
  return 1
}

PY="$(find_python || true)"
if [ -z "$PY" ]; then
  warn "未找到 Python 3.10+。需要先安装 Homebrew 和 Python。"
  if ! command -v brew >/dev/null 2>&1; then
    echo "即将安装 Homebrew（约需几分钟，来自 https://brew.sh）……"
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    if [ -x /opt/homebrew/bin/brew ]; then
      eval "$(/opt/homebrew/bin/brew shellenv)"
    fi
  fi
  command -v brew >/dev/null 2>&1 || die "Homebrew 安装失败，请手动安装后重试。"
  info "正在用 Homebrew 安装 Python 3.12……"
  brew install python@3.12
  PY="$(find_python || true)"
  [ -n "$PY" ] || die "Python 安装失败，请手动安装 Python 3.10+ 后重试。"
fi
info "使用 Python：$PY（$("$PY" --version)）"

# ------------------------------------------------------------
# 2. 安装 ffmpeg
# ------------------------------------------------------------
if ! command -v ffmpeg >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/ffmpeg ] && [ ! -x /usr/local/bin/ffmpeg ]; then
  warn "未找到 ffmpeg，正在用 Homebrew 安装（依赖较多，可能需要几分钟）……"
  if ! command -v brew >/dev/null 2>&1; then
    if [ -x /opt/homebrew/bin/brew ]; then eval "$(/opt/homebrew/bin/brew shellenv)"; fi
  fi
  command -v brew >/dev/null 2>&1 || die "未找到 Homebrew，无法安装 ffmpeg。请先安装 Homebrew：https://brew.sh"
  brew install ffmpeg
fi
info "ffmpeg 就绪：$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)"

# ------------------------------------------------------------
# 3. 创建虚拟环境并安装依赖
# ------------------------------------------------------------
mkdir -p "$HOME/.qiepiantai"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  info "创建 Python 虚拟环境……"
  "$PY" -m venv "$VENV_DIR"
fi
info "安装依赖 PyQt6 + faster-whisper（首次较慢，请耐心等待）……"
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
# PyQt6 固定到已充分验证的 6.8/6.9 系列，避免 6.10 在个别 macOS 环境的插件问题
"$VENV_DIR/bin/pip" install --quiet "PyQt6>=6.8,<6.10" faster-whisper imageio-ffmpeg opencc-python-reimplemented

# ------------------------------------------------------------
# 4. 生成 .app 包
# ------------------------------------------------------------
rm -rf "$APP_DIR"
mkdir -p "$RES_DIR" "$MACOS_DIR"

cat > "$MACOS_DIR/launcher" <<EOF
#!/bin/bash
# 切片台启动器：把 Homebrew 路径加进 PATH，再用虚拟环境 Python 启动
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
# 国内网络可选：echo "https://hf-mirror.com" > ~/.qiepiantai/hf_endpoint
if [ -f "$HOME/.qiepiantai/hf_endpoint" ]; then
  export HF_ENDPOINT="\$(cat "$HOME/.qiepiantai/hf_endpoint")"
fi
DIR="\$(cd "\$(dirname "\$0")" && pwd)"
# Apple Silicon 上用硬件标志判断（Rosetta 下 uname 会谎报 x86_64）
if [ "\$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then
  exec arch -arm64 "\$HOME/.qiepiantai/venv/bin/python" "\$DIR/../Resources/qiepiantai.py"
else
  exec "\$HOME/.qiepiantai/venv/bin/python" "\$DIR/../Resources/qiepiantai.py"
fi
EOF
chmod +x "$MACOS_DIR/launcher"

cp "$MAIN_PY" "$RES_DIR/qiepiantai.py"
if [ -f "$ICON" ]; then
  cp "$ICON" "$RES_DIR/AppIcon.icns"
else
  warn "未找到 $ICON，将生成不带图标的 App。"
fi

cat > "$APP_DIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key><string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key><string>com.local.qiepiantai</string>
  <key>CFBundleVersion</key><string>${APP_VERSION}</string>
  <key>CFBundleShortVersionString</key><string>${APP_VERSION}</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
</dict>
</plist>
EOF

info "已生成「$APP_DIR」"
info "完成！双击桌面上的「${APP_NAME}.app」即可使用。"
echo ""
echo "首次运行：转写前会自动下载语音模型（约 1 秒到 1 分钟，取决于模型），需要联网一次。"
echo "日常使用：转写和导出全部在本地完成，素材不会上传。"
echo "命令行调试：$VENV_DIR/bin/python $MAIN_PY"
