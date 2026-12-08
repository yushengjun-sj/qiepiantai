#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
切片台 —— 直播切片文稿剪辑台（macOS 桌面 App）
================================================
界面与交互参考 HotClip（暗色编辑器风）：导入 → 本地转写 → 逐句勾选 → 一键导出成片。
后端保留自研实现：faster-whisper 转写（可取消/缓存/真实进度）+ ffmpeg 两段式切段。

依赖: PyQt6, faster-whisper, ffmpeg（系统安装）
运行: python3 qiepiantai.py
"""
import hashlib
import json
import os
# 限制 OpenBLAS/OpenMP 线程数：避免 macOS 上 numpy linalg 并行栈溢出导致闪退
for _env_k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_env_k, "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")
# 低配电脑/长视频：让 Qt 的 FFmpeg 后端优先用 GPU 硬件解码（videotoolbox），大幅降低 CPU 占用，拖动/播放更跟手
os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", "videotoolbox")
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from bisect import bisect_left, bisect_right
from datetime import datetime

from PyQt6.QtCore import (
    QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, QThread, QTimer,
    QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QColor, QDragEnterEvent, QDropEvent, QFont, QKeyEvent, QLinearGradient,
    QPainter, QPainterPath, QPen, QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListView, QMainWindow,
    QListWidget, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSlider, QSplitter, QStackedWidget, QStyledItemDelegate, QTabWidget, QVBoxLayout, QWidget,
)

APP_VERSION = "3.0.0"
CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".qiepiantai.json")
WORKSPACES_FILE = os.path.join(os.path.expanduser("~"), ".qiepiantai", "workspaces.json")
VIDEO_EXTS = {"mp4", "mov", "mkv", "ts", "flv", "webm", "m4v", "avi", "wmv"}
MODEL_SIZES = {
    "medium（均衡）": "medium",
}
MODEL_BYTES = {"small": 500 * 1048576, "medium": 1600 * 1048576, "large": 3100 * 1048576}

# ---------- HotClip 设计令牌 ----------
INK = "#0a0b0f"; PANEL = "#12141a"; PANEL2 = "#191c24"; LINE = "#262a35"
FG = "#f3f4f8"; MUT = "#8f95a3"
FLAME1 = "#ff4d2e"; FLAME2 = "#ff9a3d"; EMBER = "#ff9a3d"
GREEN1 = "#22c55e"; GREEN2 = "#16a34a"

CHECK_W = 36      # 勾选框命中区
TIME_W = 98       # 时间戳命中区（勾选框右侧起）
TEXT_X = CHECK_W + TIME_W
ROW_MIN_H = 40

QSS = f"""
* {{ font-family: "PingFang SC", -apple-system, "Helvetica Neue", sans-serif; }}
QMainWindow, QWidget {{ background: {INK}; color: {FG}; }}
QToolTip {{ background: {PANEL2}; color: {FG}; border: 1px solid {LINE}; border-radius: 6px; padding: 6px; }}

#topBar {{ background: {PANEL}; border-bottom: 1px solid {LINE}; }}
#appTitle {{ font-size: 15px; font-weight: 700; color: {FG}; }}
#appSub {{ font-size: 10px; color: {MUT}; }}

QPushButton#btnPrimary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {FLAME1}, stop:1 {FLAME2});
    color: white; border: none; border-radius: 8px;
    padding: 8px 18px; font-size: 13px; font-weight: 600;
}}
QPushButton#btnPrimary:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #ff6a4a, stop:1 #ffb060); }}
QPushButton#btnPrimary:pressed {{ background: {FLAME1}; }}
QPushButton#btnPrimary:disabled {{ background: #3a2c26; color: #8a6a5e; }}

QPushButton#btnGreen {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GREEN1}, stop:1 {GREEN2});
    color: white; border: none; border-radius: 8px;
    padding: 9px 20px; font-size: 14px; font-weight: 700;
}}
QPushButton#btnGreen:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #34d97a, stop:1 #1f9d52); }}
QPushButton#btnGreen:disabled {{ background: #24402e; color: #7aa58a; }}

QPushButton#btnGhost {{
    background: {PANEL2}; color: {FG}; border: 1px solid {LINE};
    border-radius: 8px; padding: 7px 14px; font-size: 12px;
}}
QPushButton#btnGhost:hover {{ border-color: {MUT}; background: #20242e; }}
QPushButton#btnGhost:disabled {{ color: #5a5f6b; }}

QPushButton#btnDanger {{ background: {PANEL2}; color: #ff6b5e; border: 1px solid #5a2a24; border-radius: 8px; padding: 7px 14px; font-size: 12px; }}
QPushButton#btnDanger:hover {{ background: #2a1a18; }}

QPushButton#btnWarn {{
    background: #2a2018; color: {FLAME2}; border: 1px solid #4a3520; border-radius: 8px;
    padding: 7px 14px; font-size: 12px; font-weight: bold; }}
QPushButton#btnWarn:hover {{ background: #33271b; }}

QLineEdit#searchBox {{
    background: {PANEL2}; border: 1px solid {LINE}; border-radius: 8px;
    padding: 7px 12px; color: {FG}; font-size: 13px; selection-background-color: {FLAME1};
}}
QLineEdit#searchBox:focus {{ border-color: {FLAME2}; }}
QLineEdit#searchBox::placeholder {{ color: #5a5f6b; }}

QComboBox {{
    background: {PANEL2}; border: 1px solid {LINE}; border-radius: 8px;
    padding: 6px 12px; color: {FG}; font-size: 12px; min-width: 190px;
}}
QComboBox:hover {{ border-color: {MUT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {PANEL2}; color: {FG}; border: 1px solid {LINE};
    selection-background-color: {FLAME1}; selection-color: white; outline: none;
}}

QProgressBar#pbar {{
    background: {PANEL2}; border: none; border-radius: 5px;
    height: 18px; text-align: center; color: {FG};
    font-size: 10px; font-weight: 600;
}}
QProgressBar#pbar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {FLAME1}, stop:1 {FLAME2});
    border-radius: 5px;
}}
QProgressBar#pbarGreen::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {GREEN1}, stop:1 {GREEN2}); }}

QSlider::groove:horizontal {{ background: {PANEL2}; height: 5px; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {FLAME2}; width: 13px; margin: -5px 0; border-radius: 6px;
}}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {FLAME1}, stop:1 {FLAME2}); border-radius: 2px; }}

QListView {{
    background: transparent; border: none; outline: none;
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2c3140; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #3a4154; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

#videoFrame {{ background: #000000; border: 1px solid {LINE}; border-radius: 12px; }}
#timeLabel {{ color: {MUT}; font-family: Menlo, monospace; font-size: 11px; }}
#statusLabel {{ color: {MUT}; font-size: 12px; }}
#statLabel {{ color: {EMBER}; font-size: 13px; font-weight: 600; }}
#hintLabel {{ color: {MUT}; font-size: 12px; }}
#dialogTitle {{ font-size: 17px; font-weight: 700; color: {FG}; }}
QPushButton#providerCard {{
    background: {PANEL2}; color: {MUT}; border: 1px solid {LINE}; border-radius: 8px;
    padding: 9px 6px; font-size: 12px; font-weight: 600;
}}
QPushButton#providerCard:hover {{ border-color: {MUT}; color: {FG}; }}
QPushButton#providerCard:checked {{ background: #2a2018; border-color: {FLAME2}; color: {FG}; }}
QLabel#aiOk {{ color: {GREEN1}; font-size: 12px; }}
QLabel#aiErr {{ color: #ff8f7a; font-size: 12px; }}
QLabel#aiTip {{ background: #2a2018; color: {FLAME2}; border: 1px solid #4a3520; border-radius: 8px; padding: 8px 10px; font-size: 12px; }}
QPlainTextEdit#personaEdit {{
    background: {PANEL2}; border: 1px solid {LINE}; border-radius: 8px;
    padding: 8px 10px; color: {FG}; font-size: 13px; selection-background-color: {FLAME1};
}}
QPlainTextEdit#personaEdit:focus {{ border-color: {FLAME2}; }}
#footer {{ background: {PANEL}; border-top: 1px solid {LINE}; }}

QMenuBar {{ background: {PANEL}; color: {FG}; border-bottom: 1px solid {LINE}; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {PANEL2}; }}
QMenu {{ background: {PANEL2}; color: {FG}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {FLAME1}; color: white; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
"""


# ---------------------------------------------------------------- 工具函数
def _fmt_ts(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def fmt_clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


_OPENCC = None


def to_simplified(text):
    """繁体转简体（识别输出兜底），失败原样返回。"""
    global _OPENCC
    if not text:
        return text
    try:
        if _OPENCC is None:
            import opencc
            _OPENCC = opencc.OpenCC("t2s")
        return _OPENCC.convert(text)
    except Exception:
        return text


def cache_segments_plausible(segments, duration):
    """坏缓存拦截：长视频（>2分钟）只有不到 4 句，基本是假数据/残缺缓存。"""
    if not segments:
        return False
    if len(segments) < 4 and duration > 120:
        return False
    return True


def transcript_cache_path(video_path, model_size, language="zh"):
    try:
        st = os.stat(video_path)
        key = f"{os.path.abspath(video_path)}|{st.st_size}|{int(st.st_mtime)}|{model_size}|{language}"
        h = hashlib.md5(key.encode("utf-8")).hexdigest()[:16]
    except Exception:
        h = hashlib.md5(video_path.encode("utf-8")).hexdigest()[:16]
    d = os.path.join(os.path.expanduser("~"), ".qiepiantai", "transcripts")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return os.path.join(d, f"{h}.json")


def merge_picks(picks, gap_tolerance=0.15):
    """合并重叠/紧邻的片段：防止 0.3s 缓冲造成的内容重复。
    picks: [(start, end), ...]，返回合并后的 [(start, end), ...]。"""
    if not picks:
        return []
    ordered = sorted((max(0.0, s), max(0.0, e)) for s, e in picks)
    merged = []
    for s, e in ordered:
        if merged and s <= merged[-1][1] + gap_tolerance:
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def merge_picks_ordered(picks, gap_tolerance=0.15):
    """按原顺序合并重叠/紧邻片段，绝不重排——用户勾选的先后顺序就是成片顺序。
    只合并“时间上顺序合理”的紧邻段（当前段不早于前一段）；
    乱序点击的段落（时间在前但后点击）一律各自成段，避免吞掉内容。"""
    if not picks:
        return []
    merged = []
    for s, e in picks:
        s, e = max(0.0, s), max(0.0, e)
        if (merged and s <= merged[-1][1] + gap_tolerance
                and s >= merged[-1][0] - 1e-9):
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def probe_has_audio(path):
    try:
        import av
        c = av.open(path)
        return any(st.type == "audio" for st in c.streams)
    except Exception:
        return False


def probe_first_video_pts(path):
    """读视频首帧 PTS（秒）。失败返回 0。"""
    try:
        import av
        c = av.open(path)
        v = c.streams.video[0]
        for fr in c.decode(video=0):
            return float(fr.pts) * float(v.time_base) if fr.pts is not None else 0.0
    except Exception:
        return 0.0
    return 0.0


def detect_video_codec(path):
    """返回视频编码名（h264/hevc/...），探测失败返回 None。"""
    ff = find_ffmpeg()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-i", path], capture_output=True, text=True, timeout=30)
        import re
        m = re.search(r"Video: (\w+)", r.stderr or "")
        return m.group(1).lower() if m else None
    except Exception:
        return None


def collect_keyframes(path):
    """收集视频关键帧时间点（秒）。用 ffmpeg showinfo 只让 I 帧通过并解析 pts。"""
    ff = find_ffmpeg()
    if not ff:
        return []
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-i", path,
             "-vf", "select='eq(pict_type,I)',showinfo", "-f", "null", "-"],
            capture_output=True, text=True, timeout=600)
        import re
        out = []
        for m in re.finditer(r"pts_time:([0-9.]+)", r.stderr or ""):
            try:
                out.append(float(m.group(1)))
            except ValueError:
                pass
        return sorted(set(round(t, 3) for t in out))
    except Exception:
        return []


def snap_to_keyframes(picks, keyframes, fps=30.0):
    """极速模式（无损切割，同 LosslessCut）：
    起点向前吸附到最近关键帧——流复制必须从关键帧开始才能解码；
    结束点保持精确、绝不向后吸附到关键帧，避免把下一句/下一段带进来。"""
    frame = 1.0 / fps
    out = []
    for s, e in picks:
        ns = s
        if keyframes:
            before = [k for k in keyframes if k <= s + 0.001]
            ns = before[-1] if before else keyframes[0]
        if ns > e:
            ns = e
        ne = max(ns + frame, e)
        out.append((max(0.0, ns), ne))
    return out


# ---------- 智能衔接（音画分离 + 短叠化，参考剪映/专业剪辑的“剪辑点落在停顿上”） ----------
SMART_HEAD = 0.20      # 说话前最多多留的画面（秒）
SMART_TAIL = 0.20      # 说话后最多多留的画面（秒）
SMART_DISSOLVE = 0.15  # 相邻片段之间最长叠化（秒）
SMART_MIN_GAP = 0.06   # 两段之间至少有多少静默才做叠化，避免把话音叠在一起


def _word_edges(segments):
    """从文稿里收集所有“开口/闭嘴”时刻，用来找每个片段前后的停顿。"""
    starts, ends = [], []
    for seg in segments or []:
        words = seg.get("words") or []
        if words:
            try:
                starts.append(float(words[0][0]))
                ends.append(float(words[-1][1]))
            except (TypeError, ValueError, IndexError):
                continue
        else:
            try:
                starts.append(float(seg["start"]))
                ends.append(float(seg["end"]))
            except (TypeError, ValueError, KeyError):
                continue
    starts.sort()
    ends.sort()
    return starts, ends


def build_smart_pieces(picks, segments, video_duration=0.0, edges=None):
    """把精确的音频区间升级成“画面带缓冲”的成片区间（音画分离）。

    视频在说话前后各多留最多 0.2s 源片里的停顿画面，让剪辑点落在
    人停顿的姿态上，而不是嘴刚张开的瞬间；音频边界保持逐字精确，
    绝不把上一句/下一句的话带进来。

    返回 [(audio_s, audio_e, video_s, video_e, head, tail)]，单位秒。
    只有 1 段时原样返回，不做任何加长。
    """
    n = len(picks)
    if n <= 1:
        return [(float(s), float(e), float(s), float(e), 0.0, 0.0) for s, e in picks]
    if edges is not None:
        starts, ends = edges
    else:
        starts, ends = _word_edges(segments)
    vdur = float(video_duration or 0.0)
    out = []
    for as_, ae in picks:
        as_, ae = float(as_), float(ae)
        head = tail = 0.0
        j = bisect_right(ends, as_) - 1
        prev_end = ends[j] if j >= 0 else None
        k = bisect_left(starts, ae)
        next_start = starts[k] if k < len(starts) else None
        if prev_end is not None:
            head = min(SMART_HEAD, max(0.0, as_ - prev_end))
        elif as_ > 0:
            head = min(SMART_HEAD, as_)
        if next_start is not None:
            tail = min(SMART_TAIL, max(0.0, next_start - ae))
        elif vdur > 0:
            tail = min(SMART_TAIL, max(0.0, vdur - ae))
        vs = max(0.0, as_ - head)
        ve = ae + tail
        if vdur > 0:
            ve = min(vdur, ve)
        if ve - vs < 0.06 or ve <= as_ or ae <= vs:
            vs, ve, head, tail = as_, ae, 0.0, 0.0
        out.append((as_, ae, vs, ve, head, tail))
    return out


def smart_timeline(pieces):
    """pieces → (成片时间轴起点列表, 相邻片段叠化时长列表)

    starts[k] = 第 k 段视频在成片时间轴上的起点；
    overlaps[k] = 第 k 段与 k+1 段之间的叠化时长（0 = 硬切）。
    """
    n = len(pieces)
    starts = [0.0]
    overlaps = []
    for k in range(n - 1):
        _a1, _e1, vs1, ve1, _h1, ht1 = pieces[k]
        _a2, _e2, vs2, ve2, hh2, _t2 = pieces[k + 1]
        dv1 = ve1 - vs1
        dv2 = ve2 - vs2
        combined = ht1 + hh2
        o = 0.0
        if combined >= SMART_MIN_GAP:
            o = min(SMART_DISSOLVE, combined - 0.02, ht1, dv1 * 0.5, dv2 * 0.5)
            o = max(0.0, o)
        overlaps.append(o)
        starts.append(starts[k] + dv1 - o)
    return starts, overlaps


def _smart_chunks(overlaps):
    """把“有叠化”的相邻片段归成一组；组之间是硬切。返回 [(start, end), ...]。"""
    chunks = []
    cur = 0
    for i, o in enumerate(overlaps):
        if o < 0.001:
            chunks.append((cur, i + 1))
            cur = i + 1
    chunks.append((cur, len(overlaps) + 1))
    return chunks


def _unique_path(out_dir, name):
    """若目标文件已存在，自动追加 _2/_3… 防止覆盖上一次导出。"""
    path = os.path.join(out_dir, name)
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(name)
    i = 2
    while True:
        cand = os.path.join(out_dir, f"{base}_{i}{ext}")
        if not os.path.exists(cand):
            return cand
        i += 1


def probe_duration(path):
    """读视频时长（秒）：优先 PyAV（faster-whisper 自带），再退回 ffmpeg。失败返回 0。"""
    try:
        import av
        with av.open(path) as c:
            if c.duration and c.duration > 0:
                return float(c.duration) / 1_000_000
    except Exception:
        pass
    ff = find_ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-i", path], capture_output=True, text=True, timeout=30)
            import re
            m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
            if m:
                h, mi, sec = m.groups()
                return int(h) * 3600 + int(mi) * 60 + float(sec)
        except Exception:
            pass
    return 0


def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    # 内置兜底：imageio-ffmpeg 自带的静态 ffmpeg（setup.sh 会一起装，没装 brew 也能导出）
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe) and os.access(exe, os.X_OK):
            return exe
    except Exception:
        pass
    return None


def _run_ffmpeg_progress(cmd, total_sec, progress_cb, cancel_check=None):
    """运行 ffmpeg 并解析 -progress 输出回报进度；可取消。"""
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            if line.startswith("out_time_ms="):
                try:
                    ms = int(line.split("=", 1)[1].strip())
                    if total_sec > 0:
                        progress_cb(min(100, int(ms / 1_000_000 / total_sec * 100)))
                except ValueError:
                    pass
            if cancel_check and cancel_check():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                return -1, "已取消"
        proc.wait()
        err = (proc.stderr.read() or "")[-1500:]
        return proc.returncode, err
    except Exception as e:
        return -1, f"ffmpeg 运行异常：{e}"


def _run_ffmpeg(cmd, timeout=None, cancel_check=None):
    try:
        if cancel_check is None:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return r.returncode, (r.stderr or "")[-1500:]
        # 可取消模式：轮询 cancel_check，收到取消立即终止 ffmpeg
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while True:
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if cancel_check():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
                    return -1, "已取消"
        _out, err = proc.communicate()
        return proc.returncode, (err or "")[-1500:]
    except subprocess.TimeoutExpired:
        return -1, "ffmpeg 执行超时"
    except FileNotFoundError:
        return -1, "找不到 ffmpeg"


# ---------------------------------------------------------------- 封面生成（导出线程内执行，不卡界面）
def generate_cover(out_path):
    """在成片音量最高点抽一帧，生成同名「_封面.jpg」（避开开头/结尾）。"""
    import numpy as np
    cover_path = os.path.splitext(out_path)[0] + "_封面.jpg"
    best_t = None
    try:
        import av
        c = av.open(out_path)
        a = next((st for st in c.streams if st.type == "audio"), None)
        if a is not None:
            win = 0.5
            energy = {}
            for frame in c.decode(audio=0):
                if frame.pts is None:
                    continue
                t0 = frame.pts * float(a.time_base)
                arr = frame.to_ndarray().astype(np.float32)
                samples = arr.reshape(-1)
                for i in range(0, samples.shape[0] - 1024, 1024):
                    t = t0 + i / float(a.rate)
                    key = int(t / win)
                    chunk = samples[i:i + 4096]
                    energy[key] = energy.get(key, 0.0) + float((chunk * chunk).mean())
            if energy:
                keys = sorted(energy)
                dur = c.duration / 1e6 if c.duration else 0
                usable = [k for k in keys if 1.0 <= k * win <= max(1.0, dur - 1.0)]
                if not usable:
                    usable = keys
                peak = max(usable, key=lambda k: energy[k])
                best_t = peak * win
            c.close()
    except Exception:
        best_t = None
    if best_t is None:
        try:
            import av
            c = av.open(out_path)
            best_t = (c.duration / 1e6 if c.duration else 10) * 0.4
            c.close()
        except Exception:
            best_t = None
    if best_t is None:
        return None
    ff = find_ffmpeg()
    if not ff:
        return None
    r = subprocess.run(
        [ff, "-y", "-ss", f"{max(0.0, best_t):.2f}", "-i", out_path,
         "-vframes", "1", "-q:v", "2", cover_path],
        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(cover_path):
        return None
    return cover_path


_FRAGMENT_PARTICLES = "啊哦呀吧吗呢嘛哈啦诶唉嗯哟咯哇喔呵呗咩的了着"
# 字词之间的“长停顿”阈值：Whisper 逐字时间偶尔有 ~1.5s 的错位，
# 但真正没人说话/纯音乐的空档通常 ≥2s，用 2s 既切得开死段又不会误切。
_SPLIT_WORD_GAP = 2.0


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af"


def _join_words(words):
    """把逐字列表拼回文本：中文连着拼，英文/数字用空格。"""
    if not words:
        return ""
    cjk = sum(1 for w in words for ch in w[2] if _is_cjk(ch))
    total = sum(len(w[2]) for w in words)
    if total > 0 and cjk / total > 0.5:
        return "".join(w[2] for w in words).strip()
    return " ".join(w[2] for w in words).replace("\s+([,.!?;:])", "\1").strip()


def rebuild_segments(segments):
    """把 Whisper 原始段整理成“一句/一档话”的干净段落（只在转写后做一次，不改用户文稿）。

    1. 切死段：段内相邻两个字之间停顿 ≥2s（纯音乐/没人说话的空档）→ 拆成两段；
       每段起点=第一个字开口、终点=最后一个字说完，把空档音乐全部剔除。
    2. 拼碎句：相邻两段没有停顿（<0.35s）且前一段很短（≤4字）且不以语气词结尾
       （啊/哦/吧/…）→ 合并，修掉「老板 / 位居 / 第几位啊」这种被拆碎的句子。
    3. 没有逐字时间戳的旧段原样保留。
    """
    if not segments:
        return segments
    rebuilt = []
    for s in segments:
        words = s.get("words") or []
        if not words:
            rebuilt.append(dict(s))
            continue
        groups = []
        cur = []
        prev_end = None
        for w in words:
            try:
                w0, w1, wt = float(w[0]), float(w[1]), str(w[2] or "")
            except (TypeError, ValueError):
                continue
            if not wt.strip():
                continue
            if prev_end is not None and w0 - prev_end >= _SPLIT_WORD_GAP:
                groups.append(cur)
                cur = []
            cur.append([w0, w1, wt])
            prev_end = w1
        if cur:
            groups.append(cur)
        for g in groups:
            text = _join_words(g)
            if not text:
                continue
            rebuilt.append({
                "start": g[0][0],
                "end": g[-1][1],
                "text": text,
                "words": g,
            })

    # 拼碎句
    out = []
    cur = dict(rebuilt[0])
    for s in rebuilt[1:]:
        try:
            gap = float(s["start"]) - float(cur["end"])
        except (TypeError, ValueError, KeyError):
            gap = 1.0
        txt = (cur.get("text") or "").strip()
        merge = gap < 0.35 and len(txt) <= 4 and txt and txt[-1] not in _FRAGMENT_PARTICLES
        if merge:
            words = list(cur.get("words") or []) + list(s.get("words") or [])
            merged = {
                "start": cur.get("start"),
                "end": s.get("end"),
                "text": txt + (s.get("text") or "").strip(),
                "words": words,
            }
            if words:
                try:
                    merged["start"] = float(words[0][0])
                    merged["end"] = float(words[-1][1])
                except (TypeError, ValueError, IndexError):
                    pass
            cur = merged
        else:
            out.append(cur)
            cur = dict(s)
    out.append(cur)
    return out


# ---------------------------------------------------------------- 转写线程
# 转写引擎：FunASR + Paraformer（hotclip 同源方案）。
# Paraformer 自带标点、句子时间戳精确到毫秒；配合 fsmn-vad + 停顿切句，
# 做到「一句话 = 一段，切点精确到字」，不把上一句尾音/下一句开头带进来。

_ASR_SR = 16000
_ASR_MIN_GAP = 0.35       # 句内停顿 >= 0.35s 就切成两句
_ASR_ENERGY_WIN = 0.025


def _decode_audio_mono(video_path):
    """把视频音轨解成 16k 单声道 float32，返回 (samples, duration)。"""
    import av
    import numpy as np
    container = av.open(video_path)
    ast = next((s for s in container.streams if s.type == "audio"), None)
    if ast is None:
        raise RuntimeError("视频里没有可用的音轨")
    resampler = av.AudioResampler(format="s16", layout="mono", rate=_ASR_SR)
    chunks = []
    container.seek(0)
    for frame in container.decode(ast):
        for rf in resampler.resample(frame):
            chunks.append(rf.to_ndarray().reshape(-1).astype(np.float32) / 32768.0)
    if not chunks:
        raise RuntimeError("解码音轨失败")
    audio = np.concatenate(chunks)
    return audio, len(audio) / _ASR_SR


def _energy_split(audio, min_gap=_ASR_MIN_GAP, win=_ASR_ENERGY_WIN):
    """停顿切句：在语音段内部按 >=min_gap 的静音切成若干小段。"""
    import numpy as np
    sr = _ASR_SR
    n = int(win * sr)
    m = len(audio) // n
    if m < 3:
        return []
    rms = np.sqrt((audio[:m * n].reshape(m, n) ** 2).mean(axis=1))
    peak = float(rms.max())
    lo = float(np.percentile(rms, 25))
    t1 = max(lo * 1.8, peak * 0.02)
    t2 = max(t1, peak * 0.06)
    maybe = rms > t1
    sure = rms > t2
    runs = []
    i = 0
    while i < m:
        if maybe[i]:
            j = i
            while j < m and maybe[j]:
                j += 1
            runs.append([i * win, j * win])
            i = j
        else:
            i += 1
    merged = []
    for s, e in runs:
        if merged and s - merged[-1][1] < min_gap:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    out = []
    for s, e in merged:
        i0 = int(s / win)
        i1 = min(m, int(e / win) + 1)
        if sure[i0:i1].any() and (e - s) >= 0.2:
            out.append([s, e])
    return out


def _write_wav(path, audio):
    import wave
    import numpy as np
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_ASR_SR)
        w.writeframes((np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16).tobytes())


_PUNCT_SPLIT = set("，。！？；、：…,.!?;: ")


def _split_by_punct(text, ts):
    """按标点把一大句拆成多个小句，用逐字时间戳定位每个小句的精确起止。

    返回 [(start_ms, end_ms, text), ...]；逐字对不上（英文/数字等）返回 None。
    没有标点时也返回整句（起止精确到第一个字/最后一个字）。"""
    if not text or not ts:
        return None
    clean = [ch for ch in text if ch not in _PUNCT_SPLIT]
    if len(clean) != len(ts):
        return None
    parts = []
    cur = []
    ti = 0
    for ch in text:
        if ch in _PUNCT_SPLIT:
            if cur:
                parts.append((cur[0][1], cur[-1][2], "".join(c for c, _, _ in cur)))
                cur = []
            continue
        if ti >= len(ts):
            return None
        try:
            t0 = float(ts[ti][0])
            t1 = float(ts[ti][1])
        except Exception:
            return None
        cur.append((ch, t0, t1))
        ti += 1
    if cur:
        parts.append((cur[0][1], cur[-1][2], "".join(c for c, _, _ in cur)))
    return parts or None


class TranscribeThread(QThread):
    progress = pyqtSignal(int, str)
    done = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, video_path, model_size, language="zh", hf_endpoint=None, parent=None):
        super().__init__(parent)
        self.video_path = video_path
        self.model_size = model_size
        self.language = language
        self.hf_endpoint = hf_endpoint or ""

    def run(self):
        try:
            from funasr import AutoModel
        except Exception:
            self.error.emit(
                "缺少精准语音引擎（FunASR/Paraformer，hotclip 同款）。\n"
                "请运行 setup.sh 重新安装后重试。")
            return
        import numpy as np
        try:
            t0 = time.time()
            tmp = os.path.join(os.path.expanduser("~"), ".qiepiantai", "tmp")
            os.makedirs(tmp, exist_ok=True)

            self.progress.emit(3, "正在加载精准语音引擎（首次需下载约 1.2GB 中文模型）…")
            stop_hb = threading.Event()

            def heartbeat():
                while not stop_hb.is_set():
                    time.sleep(3)
                    self.progress.emit(
                        4, f"正在下载/加载语音引擎… 已用 {int(time.time() - t0)} 秒（只需一次，之后秒开）")

            hb = threading.Thread(target=heartbeat, daemon=True)
            hb.start()
            try:
                vad = AutoModel(model="fsmn-vad", device="cpu", disable_update=True)
                asr = AutoModel(model="paraformer-zh", punc_model="ct-punc",
                                device="cpu", disable_update=True)
            finally:
                stop_hb.set()
                hb.join(timeout=1)
            if self.isInterruptionRequested():
                return

            self.progress.emit(6, "正在解码音轨…")
            audio, duration = _decode_audio_mono(self.video_path)
            if self.isInterruptionRequested():
                return

            full_wav = os.path.join(tmp, "asr_full.wav")
            _write_wav(full_wav, audio)
            self.progress.emit(10, "正在检测语音段落…")
            vres = vad.generate(input=full_wav, device="cpu")
            vad_segs = (vres[0].get("value") if vres else None) or []
            if self.isInterruptionRequested():
                return

            slices = []
            for vs, ve in vad_segs:
                vs = float(vs) / 1000.0
                ve = float(ve) / 1000.0
                sub = _energy_split(audio[int(vs * _ASR_SR):int(ve * _ASR_SR)])
                if not sub:
                    sub = [[0.0, ve - vs]]
                for ss, se in sub:
                    slices.append([vs + ss, vs + se])
            if not slices:
                self.error.emit("没有检测到语音。\n请确认视频里有清晰人声。")
                return

            self.progress.emit(15, f"正在逐句识别… 共 {len(slices)} 段语音")
            seg_wavs = []
            for k, (s, e) in enumerate(slices):
                p = os.path.join(tmp, f"asr_seg_{k:05d}.wav")
                _write_wav(p, audio[int(s * _ASR_SR):int(e * _ASR_SR)])
                seg_wavs.append(p)

            result = []
            total_dur = max(duration, 1.0)
            done_dur = 0.0
            B = 16
            last_emit = 0.0
            for i in range(0, len(seg_wavs), B):
                if self.isInterruptionRequested():
                    return
                batch = seg_wavs[i:i + B]
                outs = asr.generate(input=batch, batch_size_s=300,
                                    sentence_timestamp=True, device="cpu")
                for j, out in enumerate(outs):
                    s0, e0 = slices[i + j]
                    done_dur += max(0.0, e0 - s0)
                    raw = str(out.get("text") or "").strip()
                    if not raw:
                        continue
                    parts = _split_by_punct(raw, out.get("timestamp") or [])
                    if not parts:
                        # 逐字对不上（英文/数字等）：退回句级/整段
                        info = out.get("sentence_info") or []
                        if info:
                            for si in info:
                                tx = to_simplified(str(si.get("text") or "").strip())
                                if not tx:
                                    continue
                                try:
                                    st = s0 + float(si["start"]) / 1000.0
                                    en = s0 + float(si["end"]) / 1000.0
                                except (TypeError, ValueError, KeyError):
                                    st, en = s0, e0
                                st = max(s0, min(st, e0))
                                en = max(st + 0.05, min(en, e0))
                                result.append({"start": round(st, 3), "end": round(en, 3),
                                               "text": tx, "precise": True})
                        else:
                            result.append({"start": round(s0, 3), "end": round(e0, 3),
                                           "text": to_simplified(raw), "precise": True})
                    else:
                        for st_ms, en_ms, ptxt in parts:
                            tx = to_simplified(ptxt.strip())
                            if not tx:
                                continue
                            st = max(s0, min(s0 + st_ms / 1000.0, e0))
                            en = max(st + 0.05, min(s0 + en_ms / 1000.0, e0))
                            result.append({"start": round(st, 3), "end": round(en, 3),
                                           "text": tx, "precise": True})
                pct = min(96, 15 + int(done_dur / total_dur * 81))
                now = time.time()
                if now - last_emit >= 0.4:
                    last_emit = now
                    elapsed = now - t0
                    frac = max(0.01, done_dur / total_dur)
                    eta = elapsed / frac * (1 - frac)
                    msg = f"转写中 {pct}% · 已识别 {len(result)} 句 · 已用 {fmt_clock(elapsed)}"
                    if eta > 60:
                        msg += f" · 剩余约 {eta / 60:.0f} 分钟"
                    else:
                        msg += f" · 剩余约 {eta:.0f} 秒"
                    self.progress.emit(pct, msg)

            # 去重：相邻同文且几乎首尾相接的合成一条
            result.sort(key=lambda x: x["start"])
            dedup = []
            for s in result:
                if dedup and dedup[-1]["text"] == s["text"] and s["start"] - dedup[-1]["end"] < 0.8:
                    dedup[-1]["end"] = max(dedup[-1]["end"], s["end"])
                else:
                    dedup.append(s)
            result = dedup

            if not result:
                self.error.emit("没有识别到任何文字。\n请确认视频里有清晰人声。")
                return

            try:
                with open(transcript_cache_path(self.video_path, self.model_size, self.language),
                          "w", encoding="utf-8") as f:
                    json.dump({
                        "version": 5,
                        "video": os.path.abspath(self.video_path),
                        "model": self.model_size,
                        "language": self.language,
                        "engine": "paraformer",
                        "segments": result,
                    }, f, ensure_ascii=False)
            except Exception:
                pass

            # 清理临时音频
            try:
                for p in seg_wavs:
                    if os.path.exists(p):
                        os.remove(p)
                if os.path.exists(full_wav):
                    os.remove(full_wav)
            except Exception:
                pass

            self.progress.emit(100, f"转写完成，共 {len(result)} 段")
            self.done.emit(result)
        except Exception as e:
            msg = str(e)
            if ("download" in msg.lower() or "network" in msg.lower()
                    or "connection" in msg.lower()):
                self.error.emit(
                    "语音模型下载失败（首次需要联网下载一次，约 1.2GB）。\n"
                    "请检查网络后重新转写。\n\n原始错误：" + msg)
            else:
                self.error.emit(f"转写失败：{msg}")

# ---------------------------------------------------------------- 导出线程（两段式切法）
class ExportThread(QThread):
    progress = pyqtSignal(int, str)
    finished_ok = pyqtSignal(str, str)   # 成片路径, 封面路径（无封面为空串）
    error = pyqtSignal(str)

    def __init__(self, video_path, picks, out_dir, fast_mode=False, loudnorm=False,
                 preview=False, fps=30, crf=18, scale=None, ab="192k", cover=False,
                 smart_pieces=None, parent=None):
        super().__init__(parent)
        self.video_path = video_path
        self.picks = picks
        self.out_dir = out_dir
        self.fast_mode = fast_mode
        self.loudnorm = loudnorm
        self.preview = preview
        self.fps = fps
        self.crf = crf
        self.scale = scale
        self.ab = ab
        self.cover = cover
        self.smart_pieces = smart_pieces

    def run(self):
        tempdir = None
        try:
            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                self.error.emit(
                    "未找到 ffmpeg，无法导出。\n"
                    "安装方法：终端执行  brew install ffmpeg\n"
                    "或运行项目里的 setup.sh。"
                )
                return
            if not self.picks:
                self.error.emit("没有要导出的段落。")
                return

            tempdir = tempfile.mkdtemp(prefix="qiepiantai_")
            seekbase = os.path.join(tempdir, "seekbase.ts")
            self.progress.emit(1, "预处理：正在重封装为索引文件…")
            cmd = [
                ffmpeg, "-y", "-i", self.video_path,
                "-map", "0:v:0", "-map", "0:a:0?",
                "-c", "copy", "-f", "mpegts", "-mpegts_copyts", "1", seekbase,
            ]
            code, err = _run_ffmpeg(cmd)
            if code != 0:
                self.error.emit("预处理（重封装）失败。\n常见原因：视频编码不受支持（如部分 H.265 流）、文件损坏、磁盘空间不足。\n\nffmpeg 输出：\n" + err)
                return
            if self.isInterruptionRequested():
                return
            self.progress.emit(5, "预处理完成")

            # 极速模式：LosslessCut 同款——关键帧对齐 + 纯拷贝，无损不重编码
            if self.fast_mode:
                self.progress.emit(6, "极速模式：正在定位关键帧…")
                keyframes = collect_keyframes(seekbase)
                snapped = snap_to_keyframes(self.picks, keyframes)
                codec = detect_video_codec(seekbase)
                tag_args = ["-tag:v", "hvc1"] if codec == "hevc" else []
                parts = []
                n = len(snapped)
                for i, (start, end) in enumerate(snapped):
                    if self.isInterruptionRequested():
                        return
                    out = os.path.join(tempdir, f"p{i:03d}.mp4")
                    duration = max(0.2, end - start)
                    cmd = [
                        ffmpeg, "-y",
                        "-ss", f"{start:.3f}", "-i", seekbase,
                        "-t", f"{duration:.3f}",
                        "-c", "copy",
                        *tag_args,
                        "-avoid_negative_ts", "make_zero",
                        "-movflags", "+faststart",
                        out,
                    ]
                    code, err = _run_ffmpeg(
                        cmd, cancel_check=lambda: self.isInterruptionRequested())
                    if code == -1 and self.isInterruptionRequested():
                        return
                    if code != 0:
                        self.error.emit(f"片段 {i + 1}/{n} 切取失败：\n{err}")
                        return
                    # 拷贝片段内部时间戳从关键帧原始时间开始，必须归零否则拼接错乱
                    first = probe_first_video_pts(out)
                    if first > 0.004:
                        norm = out + ".n.mp4"
                        cmd2 = [
                            ffmpeg, "-y", "-i", out,
                            "-c", "copy", "-output_ts_offset", f"{-first:.9f}",
                            "-movflags", "+faststart", norm,
                        ]
                        code2, err2 = _run_ffmpeg(cmd2)
                        if code2 != 0:
                            self.error.emit(f"片段 {i + 1}/{n} 时间戳修复失败：\n{err2}")
                            return
                        os.replace(norm, out)
                    parts.append(out)
                    self.progress.emit(
                        6 + int((i + 1) / n * 82), f"极速切取片段 {i + 1}/{n}…")
                listfile = os.path.join(tempdir, "list.txt")
                with open(listfile, "w", encoding="utf-8") as f:
                    for p in parts:
                        f.write(f"file '{p}'\n")
                out_name = "切片合集_" + datetime.now().strftime("%m%d_%H%M%S") + ".mp4"
                out_path = _unique_path(self.out_dir, out_name)
                merged_tmp = os.path.join(tempdir, "merged.mp4")
                cmd = [
                    ffmpeg, "-y",
                    "-f", "concat", "-safe", "0", "-i", listfile,
                    "-c", "copy", "-movflags", "+faststart", merged_tmp,
                ]
                code, err = _run_ffmpeg(cmd)
                if code != 0:
                    self.error.emit(f"拼接失败：\n{err}")
                    return
                # 修复播放器首帧白屏：concat demuxer 会给首帧加 ~0.023s 偏移，
                # 且拷贝的音频轨结构会导致 QuickTime 开头白屏。
                # 方案：视频直拷 + 音频重编码（延迟补偿后从 0 开始）+ 整体回移首帧到 0
                first = probe_first_video_pts(merged_tmp)
                delay_ms = int(round(first * 1000))
                audio_args = []
                if probe_has_audio(merged_tmp):
                    audio_args = ["-af", f"adelay={delay_ms}:all=1", "-c:a", "aac", "-b:a", "192k"]
                else:
                    audio_args = ["-an"]
                cmd = [
                    ffmpeg, "-y", "-i", merged_tmp,
                    "-c:v", "copy", *audio_args,
                    "-output_ts_offset", f"{-first:.9f}",
                    "-movflags", "+faststart", out_path,
                ]
                code, err = _run_ffmpeg(cmd)
                if code != 0:
                    self.error.emit(f"拼接失败：\n{err}")
                    return
                cover_path = ""
                if self.cover and not self.preview:
                    self.progress.emit(100, "正在生成封面…")
                    try:
                        cover_path = generate_cover(out_path) or ""
                    except Exception:
                        cover_path = ""
                    self.progress.emit(100, "导出完成（极速·无损）")
                self.finished_ok.emit(out_path, cover_path)
                return

            # 2) 智能衔接（默认，参考剪映/专业剪辑）：
            #    画面在每句话前后多留最多 0.2s 源片里的停顿帧（音画分离），
            #    剪辑点落在人停顿的姿态上；相邻片段之间按可用停顿做短叠化，
            #    避免硬切生硬，同时音频仍是逐字精确，不带入别的句子。
            if self.smart_pieces:
                pieces = list(self.smart_pieces)
                starts, overlaps = smart_timeline(pieces)
                if not pieces:
                    self.error.emit("没有要导出的段落。")
                    return
                total_video = starts[-1] + (pieces[-1][3] - pieces[-1][2])
                n = len(pieces)
                has_audio = probe_has_audio(self.video_path)
                parts = []
                for i, (_as, _ae, vs, ve, _hh, _ht) in enumerate(pieces):
                    if self.isInterruptionRequested():
                        return
                    out = os.path.join(tempdir, f"p{i:03d}.mp4")
                    duration = max(0.2, ve - vs)
                    cmd = [
                        ffmpeg, "-hide_banner", "-y",
                        "-ss", f"{max(0.0, vs):.2f}", "-i", self.video_path,
                        "-t", f"{duration:.2f}",
                        *(["-vf", f"scale={self.scale}"] if self.scale else []),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(self.crf),
                        "-pix_fmt", "yuv420p",
                        "-r", str(self.fps),
                        *(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000"] if self.loudnorm else []),
                        "-c:a", "aac", "-b:a", self.ab,
                        "-movflags", "+faststart",
                        "-nostats", "-progress", "pipe:1",
                        out,
                    ]

                    def _clip_cb(p, idx=i, d=duration, n_=n):
                        tag = "预览" if self.preview else "导出"
                        self.progress.emit(
                            5 + int(((idx + p / 100.0) / n_) * 78),
                            f"{tag}编码片段 {idx + 1}/{n_} {p}%…",
                        )

                    code, err = _run_ffmpeg_progress(
                        cmd, duration, _clip_cb,
                        cancel_check=lambda: self.isInterruptionRequested(),
                    )
                    if code == -1 and self.isInterruptionRequested():
                        return
                    if code != 0:
                        self.error.emit(f"片段 {i + 1}/{n} 编码失败：\n{err}")
                        return
                    parts.append(out)

                if self.isInterruptionRequested():
                    return

                if self.preview:
                    prev_dir = os.path.join(os.path.expanduser("~"), ".qiepiantai")
                    os.makedirs(prev_dir, exist_ok=True)
                    out_path = os.path.join(prev_dir, "preview.mp4")
                else:
                    out_name = "切片合集_" + datetime.now().strftime("%m%d_%H%M%S") + ".mp4"
                    out_path = _unique_path(self.out_dir, out_name)

                if n == 1:
                    # 单段：无需拼接，直接作为成片（画面缓冲只在多段时启用）
                    shutil.copy2(parts[0], out_path)
                    self.progress.emit(100, "预览完成" if self.preview else "导出完成")
                    cover_path = ""
                    if self.cover and not self.preview:
                        self.progress.emit(100, "正在生成封面…")
                        try:
                            cover_path = generate_cover(out_path) or ""
                        except Exception:
                            cover_path = ""
                    self.finished_ok.emit(out_path, cover_path)
                    return

                # 拼接：视频用 xfade 短叠化（有停顿才叠，避免话音叠一起），
                # 音频把每段尾部被叠化覆盖的静默裁掉后按顺序 concat，保持音画同步。
                self.progress.emit(88, "正在做智能衔接拼接…") if not self.preview else self.progress.emit(88, "预览正在做智能衔接拼接…")
                filters = []
                chunks = _smart_chunks(overlaps)
                chunk_labels = []
                for ci, (ca, cb) in enumerate(chunks):
                    if cb - ca == 1:
                        chunk_labels.append(f"{ca}:v")
                        continue
                    prev_label = f"{ca}:v"
                    for k in range(ca + 1, cb):
                        label = f"cv{ci}_{k}"
                        off = starts[k] - starts[ca]
                        filters.append(
                            f"[{prev_label}][{k}:v]xfade=transition=fade:"
                            f"duration={overlaps[k - 1]:.6f}:offset={off:.6f}[{label}]")
                        prev_label = label
                    chunk_labels.append(prev_label)
                if len(chunk_labels) == 1:
                    vout = chunk_labels[0]
                else:
                    filters.append(
                        "".join(f"[{lb}]" for lb in chunk_labels)
                        + f"concat=n={len(chunk_labels)}:v=1:a=0[vout]")
                    vout = "vout"

                if has_audio:
                    for i in range(n):
                        dv = pieces[i][3] - pieces[i][2]
                        trim_to = dv - (overlaps[i] if i < n - 1 else 0.0)
                        filters.append(
                            f"[{i}:a]atrim=0:{trim_to:.6f},asetpts=PTS-STARTPTS[a{i}]")
                    filters.append(
                        "".join(f"[a{i}]" for i in range(n))
                        + f"concat=n={n}:v=0:a=1[aout]")
                    aout = "aout"
                else:
                    aout = None

                cmd = [ffmpeg, "-hide_banner", "-y"]
                for part in parts:
                    cmd += ["-i", part]
                cmd += ["-filter_complex", ";".join(filters)]
                cmd += ["-map", f"[{vout}]"]
                if aout:
                    cmd += ["-map", f"[{aout}]"]
                else:
                    cmd += ["-an"]
                cmd += [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", str(self.crf),
                    "-pix_fmt", "yuv420p", "-r", str(self.fps),
                ]
                if aout:
                    cmd += ["-c:a", "aac", "-b:a", self.ab]
                cmd += ["-t", f"{max(0.2, total_video):.3f}",
                        "-movflags", "+faststart",
                        "-nostats", "-progress", "pipe:1", out_path]

                def _merge_cb(p):
                    tag = "预览" if self.preview else "导出"
                    self.progress.emit(
                        88 + int(p * 0.11), f"{tag}智能衔接拼接 {p}%…")

                code, err = _run_ffmpeg_progress(
                    cmd, total_video, _merge_cb,
                    cancel_check=lambda: self.isInterruptionRequested())
                if code == -1 and self.isInterruptionRequested():
                    return
                if code != 0:
                    self.error.emit(f"智能衔接拼接失败：\n{err}")
                    return
                cover_path = ""
                if self.cover and not self.preview:
                    self.progress.emit(100, "正在生成封面…")
                    try:
                        cover_path = generate_cover(out_path) or ""
                    except Exception:
                        cover_path = ""
                self.progress.emit(100, "预览完成" if self.preview else "导出完成")
                self.finished_ok.emit(out_path, cover_path)
                return

            # 2) 与 HotClip 完全相同的做法（buildCutArgs accurate 模式）：
            #    每段直接 `-ss 起点 -i 源文件 -t 时长` 重编码成独立片段（不加
            #    setpts/seekbase，输入侧 -ss 自动把 PTS 归零），再 concat 流复制拼接。
            picks = self.picks
            n = len(picks)
            total_sec = sum(max(0.0, e - s) for s, e in picks)
            parts = []
            for i, (s, e) in enumerate(picks):
                if self.isInterruptionRequested():
                    return
                out = os.path.join(tempdir, f"p{i:03d}.mp4")
                duration = max(0.2, e - s)
                cmd = [
                    ffmpeg, "-hide_banner", "-y",
                    "-ss", f"{max(0.0, s):.2f}", "-i", self.video_path,
                    "-t", f"{duration:.2f}",
                    *(["-vf", f"scale={self.scale}"] if self.scale else []),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", str(self.crf),
                    "-pix_fmt", "yuv420p",
                    "-r", str(self.fps),
                    *(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000"] if self.loudnorm else []),
                    "-c:a", "aac", "-b:a", self.ab,
                    "-movflags", "+faststart",
                    "-nostats", "-progress", "pipe:1",
                    out,
                ]

                def _clip_cb(p, idx=i, d=duration, n_=n):
                    tag = "预览" if self.preview else "导出"
                    self.progress.emit(
                        5 + int(((idx + p / 100.0) / n_) * 88),
                        f"{tag}编码片段 {idx + 1}/{n_} {p}%…",
                    )

                code, err = _run_ffmpeg_progress(
                    cmd, duration, _clip_cb,
                    cancel_check=lambda: self.isInterruptionRequested(),
                )
                if code == -1 and self.isInterruptionRequested():
                    return
                if code != 0:
                    self.error.emit(f"片段 {i + 1}/{n} 编码失败：\n{err}")
                    return
                parts.append(out)

            # 3) 与 HotClip 相同的 concat 流复制拼接（buildConcatArgs）
            self.progress.emit(94, "正在拼接片段…") if not self.preview else self.progress.emit(94, "预览正在拼接…")
            listfile = os.path.join(tempdir, "list.txt")
            with open(listfile, "w", encoding="utf-8") as f:
                for p in parts:
                    f.write(f"file '{p}'\n")
            if self.preview:
                prev_dir = os.path.join(os.path.expanduser("~"), ".qiepiantai")
                os.makedirs(prev_dir, exist_ok=True)
                out_path = os.path.join(prev_dir, "preview.mp4")
            else:
                out_name = "切片合集_" + datetime.now().strftime("%m%d_%H%M%S") + ".mp4"
                out_path = _unique_path(self.out_dir, out_name)
            cmd = [
                ffmpeg, "-hide_banner", "-y",
                "-f", "concat", "-safe", "0", "-i", listfile,
                "-c", "copy", "-movflags", "+faststart",
                out_path,
            ]
            code, err = _run_ffmpeg(cmd)
            if code != 0:
                self.error.emit(f"拼接失败：\n{err}")
                return
            cover_path = ""
            if self.cover and not self.preview:
                self.progress.emit(100, "正在生成封面…")
                try:
                    cover_path = generate_cover(out_path) or ""
                except Exception:
                    cover_path = ""
            self.progress.emit(100, "预览完成" if self.preview else "导出完成")
            self.finished_ok.emit(out_path, cover_path)
        except Exception as e:
            self.error.emit(f"导出出错：{e}")
        finally:
            if tempdir:
                shutil.rmtree(tempdir, ignore_errors=True)


# ---------------------------------------------------------------- AI 直播总结
SUMMARY_MAX_CHARS = 15000   # 输入文稿上限（采样后，缩短以减轻深度思考模型负担）

def summary_cache_path(video_path):
    try:
        st = os.stat(video_path)
        key = f"{os.path.abspath(video_path)}|{st.st_size}|{int(st.st_mtime)}"
        h = hashlib.md5(key.encode("utf-8")).hexdigest()[:16]
    except Exception:
        h = hashlib.md5(video_path.encode("utf-8")).hexdigest()[:16]
    d = os.path.join(os.path.expanduser("~"), ".qiepiantai", "summaries")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return os.path.join(d, f"{h}.json")


def summary_fingerprint(segments, model, persona=""):
    texts = "|".join((s.get("text") or "").strip() for s in segments)
    return hashlib.md5((texts + "|" + (model or "") + "|" + (persona or "")).encode("utf-8")).hexdigest()


def build_summary_text(segments):
    """把段落拼成带时间戳的文本；过长时按时间等距采样，保证 AI 输入不超限。"""
    items = []
    for seg in segments:
        t = _fmt_ts(float(seg.get("start", 0)))
        txt = (seg.get("text") or "").strip()
        if txt:
            items.append(f"[{t}] {txt}")
    total = sum(len(x) for x in items)
    if total <= SUMMARY_MAX_CHARS:
        return "\n".join(items)
    # 等距采样：step 向上取整，保留开头段落
    import math
    step = math.ceil(total / SUMMARY_MAX_CHARS)
    sampled = items[::step]
    text = "\n".join(sampled)
    if len(text) > SUMMARY_MAX_CHARS:
        text = text[:SUMMARY_MAX_CHARS]
    return text


def _log_ai(kind, msg):
    """AI 请求诊断日志，方便排查“又弹了/返回空/卡住”这类问题。"""
    try:
        p = os.path.expanduser("~/Library/Logs/qiepiantai_ai.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S") + f" [{kind}] {msg}\n")
    except Exception:
        pass


class SummaryThread(QThread):
    done = pyqtSignal(str)
    error = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(self, segments, base, api_key, model, persona="", parent=None):
        super().__init__(parent)
        self.segments = list(segments)
        self.base = (base or "https://api.deepseek.com/v1").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or "deepseek-chat"
        self.persona = (persona or "").strip()[:3000]

    def run(self):
        import urllib.request
        import urllib.error
        try:
            if not self.api_key:
                self.error.emit("还没有配置 AI 接口。\n请先点「AI 总结」旁边的设置，填入 API Key。")
                return
            if not self.segments:
                self.error.emit("没有文稿可总结。请先对视频执行「开始转写」。")
                return
            self.progress.emit("正在整理文稿…")
            text = build_summary_text(self.segments)
            system = (
                "你是一个直播内容总结助手。下面是一场直播的语音转写文稿（带时间戳，已按时间采样）。"
                "请用简体中文总结这场直播：\n"
                "1) 整体主题和背景；\n"
                "2) 主要环节/内容时间线（按时间分组，给出大致时间段）；\n"
                "3) 关键信息、重要事件或结论；\n"
                "4) 是否涉及带货、活动、福利、抽奖等；\n"
                "5) 主播/参与者的状态或氛围。\n"
                "要求：条理清晰，用列表分点，控制在 800 字以内，不要逐句复述。"
            )
            if self.persona:
                system += (
                    "\n\n【你的身份与工作说明（用户配置）】\n" + self.persona +
                    "\n\n【额外要求】结合上面的账号背景，在总结末尾单独输出一节「🎯 流量视角（仅供参考）」："
                    "指出本场哪些内容点可能值得做切片、往哪个方向靠。"
                    "注意：按背景分析时素材里没有的内容不要硬编；流量视角只是建议，不要影响前面的客观总结。"
                )
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": text},
                ],
                "temperature": 0.3,
                "max_tokens": 8000,
                "stream": False,
            }
            req = urllib.request.Request(
                self.base + "/chat/completions",
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.api_key,
                },
                method="POST",
            )
            self.progress.emit("正在请求 AI（深度思考模型可能需要 1~3 分钟）…")
            _t0 = time.time()
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            _t1 = time.time()
            _log_ai("summary_ok", f"model={self.model} base={self.base} 耗时={_t1 - _t0:.1f}s")
            content = (data.get("choices") or [{}])[0].get("message") or {}
            out = (content.get("content") or "").strip()
            if not out:
                finish = ((data.get("choices") or [{}])[0] or {}).get("finish_reason")
                reason = (content.get("reasoning_content") or "").strip()
                if reason and finish == "length":
                    self.error.emit(
                        "AI 思考过程占满了输出上限，没来得及写正式总结（深度思考模型常见）。\n"
                        "已把上限调高、文稿缩短，请点「AI 总结」再试一次。\n"
                        "若仍然失败，建议在设置里换成 deepseek-v4-flash，更快更稳。")
                else:
                    self.error.emit("AI 返回了空内容，请检查模型名是否正确（如 deepseek-chat / deepseek-v4-pro）。")
                _log_ai("summary_empty", f"model={self.model} finish={finish} reason_len={len(reason)}")
                return
            self.done.emit(out)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "ignore")[:300]
            except Exception:
                pass
            _log_ai("summary_http", f"model={self.model} code={e.code} detail={detail}")
            if e.code == 401:
                self.error.emit("AI 接口鉴权失败（401）：API Key 不正确。\n\n" + detail)
            elif e.code == 402:
                self.error.emit("AI 接口余额不足（402），请到服务商充值。\n\n" + detail)
            elif e.code == 404:
                self.error.emit("接口地址或模型名不对（404）。\n请检查「API 地址」和「模型名」设置。\n\n" + detail)
            else:
                self.error.emit(f"AI 接口请求失败（HTTP {e.code}）。\n\n" + detail)
        except urllib.error.URLError as e:
            _log_ai("summary_urlerror", f"model={self.model} reason={e.reason}")
            if "timed out" in str(e.reason).lower() or isinstance(e.reason, TimeoutError):
                self.error.emit("请求超时：模型思考太久或文稿太长（已等待 5 分钟）。\n建议：换更快的模型（如 deepseek-v4-flash / qwen-plus），或稍后再试。")
            else:
                self.error.emit(f"网络连接失败，请检查网络或 API 地址。\n\n{e.reason}")
        except Exception as e:
            _log_ai("summary_exc", f"model={self.model} err={e}")
            self.error.emit(f"总结失败：{e}")


# ---------------------------------------------------------------- 段落列表（虚拟滚动）
class SegmentListModel(QAbstractListModel):
    SEG_ROLE = Qt.ItemDataRole.UserRole
    CHECK_ROLE = Qt.ItemDataRole.UserRole + 1
    ACTIVE_ROLE = Qt.ItemDataRole.UserRole + 2
    ORDER_ROLE = Qt.ItemDataRole.UserRole + 3   # 勾选顺序编号（1 起），未勾选为 None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments = []
        self.visible = []
        self.keyword = ""
        self._height_cache = {}
        self._width = 700
        self.active = -1
        self._visible_index = {}
        self.order_map = {}    # orig -> 1-based 顺序号

    def set_segments(self, segments):
        self.beginResetModel()
        self.segments = list(segments)
        self.visible = list(range(len(self.segments)))
        self.keyword = ""
        self.active = -1
        self._height_cache.clear()
        self._rebuild_index()
        self.order_map = {}
        self.endResetModel()

    def set_order(self, order_list):
        """按勾选顺序给已勾选的段落编号（1 起），并全量刷新列表。"""
        self.order_map = {orig: i + 1 for i, orig in enumerate(order_list)}
        n = self.rowCount()
        if n:
            self.dataChanged.emit(self.index(0), self.index(n - 1),
                                  [self.ORDER_ROLE, self.CHECK_ROLE])

    def clear(self):
        self.set_segments([])

    def set_filter(self, keyword):
        kw = (keyword or "").strip().lower()
        if kw == self.keyword:
            return
        self.keyword = kw
        self.beginResetModel()
        if kw:
            self.visible = [i for i, s in enumerate(self.segments)
                            if kw in (s.get("text") or "").lower()]
        else:
            self.visible = list(range(len(self.segments)))
        self.active = -1
        self._height_cache.clear()
        self._rebuild_index()
        self.endResetModel()

    def _rebuild_index(self):
        self._visible_index = {o: r for r, o in enumerate(self.visible)}

    def row_of(self, orig):
        """原始段落下标 → 当前可见列表行号（找不到返回 -1）。O(1) 查表。"""
        return self._visible_index.get(orig, -1)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def orig_at(self, row):
        return self.visible[row] if 0 <= row < len(self.visible) else -1

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = index.row()
        if not index.isValid() or not (0 <= row < len(self.visible)):
            return None
        orig = self.visible[row]
        seg = self.segments[orig]
        if role == self.SEG_ROLE:
            return orig, seg
        if role == self.CHECK_ROLE:
            return bool(seg.get("_checked", False))
        if role == self.ORDER_ROLE:
            return self.order_map.get(orig)
        if role == self.ACTIVE_ROLE:
            return orig == self.active
        if role == Qt.ItemDataRole.SizeHintRole:
            return QSize(self._width, self._row_height(row))
        return None

    def set_view_width(self, width):
        width = max(120, int(width))
        if width == self._width:
            return
        self._width = width
        self._height_cache.clear()
        n = self.rowCount()
        if n:
            self.dataChanged.emit(self.index(0), self.index(n - 1), [Qt.ItemDataRole.SizeHintRole])
            self.layoutChanged.emit()

    def _row_height(self, row):
        if row in self._height_cache:
            return self._height_cache[row]
        seg = self.segments[self.visible[row]]
        fm = self._text_font_metrics()
        text_w = max(80, self._width - TEXT_X - 18)
        rect = fm.boundingRect(0, 0, text_w, 100000, Qt.TextFlag.TextWordWrap, seg.get("text") or "")
        h = max(ROW_MIN_H, rect.height() + 18)
        self._height_cache[row] = h
        return h

    def _text_font_metrics(self):
        from PyQt6.QtGui import QFontMetrics
        f = QFont("PingFang SC", 13)
        if getattr(self, "_fm", None) is None or self._fm_font != f:
            self._fm = QFontMetrics(f)
            self._fm_font = f
        return self._fm

    def notify_checked(self, row):
        if 0 <= row < self.rowCount():
            self.dataChanged.emit(self.index(row), self.index(row), [self.CHECK_ROLE])

    def notify_all_checked(self):
        n = self.rowCount()
        if n:
            self.dataChanged.emit(self.index(0), self.index(n - 1), [self.CHECK_ROLE])

    def set_active(self, orig):
        if orig == self.active:
            return
        old, new = self.active, orig
        self.active = orig
        for o in (old, new):
            if o < 0:
                continue
            row = self.row_of(o)
            if row < 0:
                continue
            self.dataChanged.emit(self.index(row), self.index(row), [self.ACTIVE_ROLE])


class SegmentDelegate(QStyledItemDelegate):
    # 每行绘制都 new QFont 很费；缓存成一份（专业列表控件都复用字体对象）
    _font_cache = None

    @classmethod
    def _font(cls, key):
        if cls._font_cache is None:
            cls._font_cache = {
                "time": QFont("Menlo", 11),
                "text": QFont("PingFang SC", 13),
                "order": QFont("PingFang SC", 10, QFont.Weight.Bold),
            }
        return cls._font_cache[key]

    def paint(self, painter, option, index):
        data = index.data(SegmentListModel.SEG_ROLE)
        if not data:
            return
        _, seg = data
        checked = bool(index.data(SegmentListModel.CHECK_ROLE))
        active = bool(index.data(SegmentListModel.ACTIVE_ROLE))
        rect = option.rect.adjusted(6, 3, -6, -3)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 卡片背景
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 77, 46, 26))
            painter.drawRoundedRect(rect, 10, 10)
            painter.setBrush(QColor(FLAME1))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 7, 3, rect.height() - 14), 1.5, 1.5)
        elif active:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 154, 61, 22))
            painter.drawRoundedRect(rect, 10, 10)
            painter.setBrush(QColor(EMBER))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 7, 3, rect.height() - 14), 1.5, 1.5)
        elif option.state & QStyleStateHover():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(25, 28, 36))
            painter.drawRoundedRect(rect, 10, 10)

        # 勾选框
        cb_h = 18
        cx = rect.left() + 10
        cy = rect.top() + max(0, (rect.height() - cb_h) // 2)
        cb = QRectF(cx, cy, cb_h, cb_h)
        if checked:
            grad = QLinearGradient(cb.topLeft(), cb.bottomRight())
            grad.setColorAt(0, QColor(FLAME1)); grad.setColorAt(1, QColor(FLAME2))
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(grad)
            painter.drawRoundedRect(cb, 5, 5)
            order = index.data(SegmentListModel.ORDER_ROLE)
            if order:
                # 勾选框里显示组合顺序号：1、2、3…（点击先后）
                painter.setFont(SegmentDelegate._font("order"))
                painter.setPen(QColor("white"))
                painter.drawText(cb, Qt.AlignmentFlag.AlignCenter, str(order))
            else:
                pen = QPen(QColor("white"), 2.2)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
                path = QPainterPath()
                path.moveTo(cb.left() + 4.5, cb.top() + 9.5)
                path.lineTo(cb.left() + 8, cb.top() + 13)
                path.lineTo(cb.left() + 14, cb.top() + 5)
                painter.drawPath(path)
        else:
            painter.setPen(QPen(QColor("#3a4154"), 1.4))
            painter.setBrush(QColor(PANEL2))
            painter.drawRoundedRect(cb, 5, 5)

        # 时间戳
        t_rect = QRectF(rect.left() + CHECK_W, rect.top(), TIME_W, rect.height())
        painter.setFont(SegmentDelegate._font("time"))
        painter.setPen(QColor(EMBER))
        painter.drawText(t_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         _fmt_ts(seg.get("start", 0)))

        # 文本
        txt_rect = QRectF(rect.left() + TEXT_X, rect.top() + 5,
                          rect.width() - TEXT_X - 8, rect.height() - 10)
        painter.setFont(SegmentDelegate._font("text"))
        painter.setPen(QColor(FG if not active else "#ffffff"))
        painter.drawText(txt_rect, Qt.TextFlag.TextWordWrap, seg.get("text", ""))
        painter.restore()

    def sizeHint(self, option, index):
        return index.data(Qt.ItemDataRole.SizeHintRole) or QSize(600, ROW_MIN_H)


def QStyleStateHover():
    from PyQt6.QtWidgets import QStyle
    return QStyle.StateFlag.State_MouseOver


class SegmentListView(QListView):
    toggled = pyqtSignal(int)
    time_clicked = pyqtSignal(int)
    edit_requested = pyqtSignal(int)
    nudge_requested = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setUniformItemSizes(False)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(200)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            idx = self.indexAt(e.pos())
            if idx.isValid():
                x = e.position().x()
                orig, _ = idx.data(SegmentListModel.SEG_ROLE)
                if x < CHECK_W:
                    self.setCurrentIndex(idx)
                    self.toggled.emit(orig)
                    return
                self.setCurrentIndex(idx)
                self.time_clicked.emit(orig)
                return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        idx = self.indexAt(e.pos())
        if idx.isValid():
            orig, _ = idx.data(SegmentListModel.SEG_ROLE)
            if e.position().x() >= CHECK_W:
                self.edit_requested.emit(orig)
                return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() == Qt.Key.Key_Space:
            idx = self.currentIndex()
            if idx.isValid() and not e.isAutoRepeat():
                orig, _ = idx.data(SegmentListModel.SEG_ROLE)
                self.toggled.emit(orig)
            e.accept()
            return
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and not e.isAutoRepeat():
            row = self.currentIndex().row()
            n = self.model().rowCount() if self.model() else 0
            if n > 0:
                if row < 0:
                    row = 0
                else:
                    row = max(0, min(n - 1, row + (1 if e.key() == Qt.Key.Key_Down else -1)))
                idx = self.model().index(row, 0)
                self.setCurrentIndex(idx)
                orig, _ = idx.data(SegmentListModel.SEG_ROLE)
                self.time_clicked.emit(orig)
            e.accept()
            return
        if e.key() == Qt.Key.Key_Left and not e.isAutoRepeat():
            self.nudge_requested.emit(-1.0)
            e.accept()
            return
        if e.key() == Qt.Key.Key_Right and not e.isAutoRepeat():
            self.nudge_requested.emit(1.0)
            e.accept()
            return
        super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        model = self.model()
        if isinstance(model, SegmentListModel):
            model.set_view_width(self.viewport().width())


# ---------------------------------------------------------------- 步骤条
class StepBar(QWidget):
    """HotClip 式三步条：① 导入 → ② 转写 → ③ 导出成片"""
    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self.labels = labels
        self.step = 0          # 当前步骤
        self.done_upto = -1    # 已完成到哪一步
        self.setFixedHeight(30)
        self.setFixedWidth(10 + (len(labels) - 1) * 96 + 88)

    def set_step(self, step, done_upto=None):
        self.step = step
        if done_upto is not None:
            self.done_upto = done_upto
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x = 10
        for i, label in enumerate(self.labels):
            done = i <= self.done_upto
            cur = i == self.step
            # 圆点
            cy = 15
            if done or cur:
                grad = QLinearGradient(x, 0, x + 18, 0)
                grad.setColorAt(0, QColor(FLAME1)); grad.setColorAt(1, QColor(FLAME2))
                p.setBrush(grad)
            else:
                p.setBrush(QColor(PANEL2))
            p.setPen(QPen(QColor(LINE), 1))
            p.drawEllipse(QPointF(x + 9, cy), 9, 9)
            # 圆点内文字/勾
            p.setPen(QColor("white") if (done or cur) else QColor(MUT))
            f = QFont("PingFang SC", 8, QFont.Weight.Bold)
            p.setFont(f)
            if done and not cur:
                p.drawText(QRectF(x, cy - 8, 18, 16), Qt.AlignmentFlag.AlignCenter, "✓")
            else:
                p.drawText(QRectF(x, cy - 8, 18, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))
            # 文字
            p.setFont(QFont("PingFang SC", 11, QFont.Weight.Bold if cur else QFont.Weight.Normal))
            p.setPen(QColor(FG if cur else (EMBER if done else MUT)))
            p.drawText(QRectF(x + 20, cy - 10, 64, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            # 连接线
            if i < len(self.labels) - 1:
                lx = x + 84
                p.setPen(QPen(QColor(FLAME2 if done else LINE), 2))
                p.drawLine(lx, cy, x + 96, cy)
            x += 96
        p.end()


# ---------------------------------------------------------------- 导出设置
class ExportDialog(QDialog):
    """专业导出面板：路径/文件名/分辨率/帧率/画质/音频码率/字幕/响度/封面一次选好。"""

    RESOLUTIONS = ["原分辨率", "1080P", "720P"]
    QUALITIES = [("极高", 16), ("高（推荐）", 18), ("标准", 22), ("流畅", 26)]
    FPS = ["30", "60"]
    AUDIO = ["128k", "192k", "320k"]

    def __init__(self, parent, settings, picked_count, total_sec):
        super().__init__(parent)
        self.setWindowTitle("导出成片")
        self.setMinimumWidth(460)
        self._total_sec = total_sec
        lay = QVBoxLayout(self); lay.setSpacing(10)

        def row(label, widget):
            r = QHBoxLayout(); r.setSpacing(8)
            l = QLabel(label); l.setObjectName("hintLabel"); l.setMinimumWidth(72)
            r.addWidget(l); r.addWidget(widget, 1)
            lay.addLayout(r)
            return widget

        # 路径
        self.edit_dir = QLineEdit(settings.get("out_dir") or os.path.expanduser("~/Desktop"))
        self.edit_dir.setObjectName("searchBox")
        btn_browse = QPushButton("选择…"); btn_browse.setObjectName("btnGhost")
        btn_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_browse.clicked.connect(self._browse)
        r = QHBoxLayout(); l = QLabel("导出到"); l.setObjectName("hintLabel"); l.setMinimumWidth(72)
        r.addWidget(l); r.addWidget(self.edit_dir, 1); r.addWidget(btn_browse)
        lay.addLayout(r)

        # 文件名
        default_name = "切片合集_" + datetime.now().strftime("%m%d_%H%M%S") + ".mp4"
        self.edit_name = QLineEdit(settings.get("file_name") or default_name)
        self.edit_name.setObjectName("searchBox")
        row("文件名", self.edit_name)

        self.combo_res = QComboBox(); self.combo_res.addItems(self.RESOLUTIONS)
        self.combo_res.setCurrentText(settings.get("resolution", "原分辨率"))
        row("分辨率", self.combo_res)

        self.combo_fps = QComboBox(); self.combo_fps.addItems(self.FPS)
        self.combo_fps.setCurrentText(str(settings.get("fps", 30)))
        row("帧率", self.combo_fps)

        self.combo_q = QComboBox()
        for name, _v in self.QUALITIES:
            self.combo_q.addItem(name)
        self.combo_q.setCurrentText(settings.get("quality", "高（推荐）"))
        row("画质", self.combo_q)

        self.combo_ab = QComboBox(); self.combo_ab.addItems(self.AUDIO)
        self.combo_ab.setCurrentText(settings.get("audio_bitrate", "192k"))
        row("音频码率", self.combo_ab)

        # 附加选项
        opt = QHBoxLayout(); opt.setSpacing(14)
        self.chk_fast = QCheckBox("极速模式"); self.chk_fast.setToolTip("关键帧对齐·纯拷贝，秒导出；切点会偏移、画质设置不生效")
        self.chk_srt = QCheckBox("SRT 字幕")
        self.chk_loud = QCheckBox("响度归一")
        self.chk_cover = QCheckBox("封面图")
        self.chk_loud.setChecked(True); self.chk_cover.setChecked(True)
        for c in (self.chk_fast, self.chk_srt, self.chk_loud, self.chk_cover):
            c.setStyleSheet(f"QCheckBox{{color:{MUT};font-size:12px;}}")
            opt.addWidget(c)
        opt.addStretch(1)
        lay.addLayout(opt)

        # 摘要
        self.lbl_sum = QLabel("")
        self.lbl_sum.setObjectName("hintLabel")
        lay.addWidget(self.lbl_sum)
        self._update_summary()
        for combo in (self.combo_res, self.combo_fps, self.combo_q, self.combo_ab):
            combo.currentTextChanged.connect(self._update_summary)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("导出")
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("btnGreen")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.setStyleSheet(QSS)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "选择导出文件夹", self.edit_dir.text())
        if d:
            self.edit_dir.setText(d)

    def _update_summary(self):
        secs = self._total_sec
        mb_per_min = {
            ("原分辨率", "极高"): 8.5, ("原分辨率", "高（推荐）"): 7.0,
            ("原分辨率", "标准"): 4.9, ("原分辨率", "流畅"): 3.5,
            ("1080P", "极高"): 10.0, ("1080P", "高（推荐）"): 8.4,
            ("1080P", "标准"): 6.0, ("1080P", "流畅"): 4.2,
            ("720P", "极高"): 5.0, ("720P", "高（推荐）"): 4.0,
            ("720P", "标准"): 2.8, ("720P", "流畅"): 2.0,
        }
        mb = mb_per_min.get((self.combo_res.currentText(), self.combo_q.currentText()), 7.0) * secs / 60
        fps_txt = self.combo_fps.currentText()
        if fps_txt == "60":
            mb *= 1.5
        self.lbl_sum.setText(
            f"预计成片 {fmt_clock(secs)} · 预计大小约 {mb:.0f} MB（仅供参考）")

    def values(self):
        q = dict(self.QUALITIES)[self.combo_q.currentText()]
        name = self.edit_name.text().strip() or "切片合集.mp4"
        if not name.lower().endswith(".mp4"):
            name += ".mp4"
        return {
            "out_dir": self.edit_dir.text().strip(),
            "file_name": name,
            "resolution": self.combo_res.currentText(),
            "fps": int(self.combo_fps.currentText()),
            "quality": self.combo_q.currentText(),
            "crf": q,
            "audio_bitrate": self.combo_ab.currentText(),
            "fast": self.chk_fast.isChecked(),
            "srt": self.chk_srt.isChecked(),
            "loud": self.chk_loud.isChecked(),
            "cover": self.chk_cover.isChecked(),
        }


# ---------------------------------------------------------------- AI 设置 / 总结弹窗
AI_PRESETS = [
    {"id": "deepseek",    "label": "DeepSeek 官方",  "base": "https://api.deepseek.com/v1",                            "model": "deepseek-chat",            "key_url": "https://platform.deepseek.com/api_keys"},
    {"id": "openai",      "label": "OpenAI",         "base": "https://api.openai.com/v1",                              "model": "gpt-4o-mini",              "key_url": "https://platform.openai.com/api-keys"},
    {"id": "dashscope",   "label": "阿里云百炼",      "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",     "model": "qwen-plus",                "key_url": "https://bailian.console.aliyun.com/"},
    {"id": "zhipu",       "label": "智谱 GLM",       "base": "https://open.bigmodel.cn/api/paas/v4",                   "model": "glm-4-flash",              "key_url": "https://open.bigmodel.cn/usercenter/apikeys"},
    {"id": "moonshot",    "label": "月之暗面 Kimi",   "base": "https://api.moonshot.cn/v1",                             "model": "moonshot-v1-8k",           "key_url": "https://platform.moonshot.cn/console/api-keys"},
    {"id": "siliconflow", "label": "硅基流动",        "base": "https://api.siliconflow.cn/v1",                          "model": "deepseek-ai/DeepSeek-V3",  "key_url": "https://cloud.siliconflow.cn/account/ak"},
    {"id": "openrouter",  "label": "OpenRouter",     "base": "https://openrouter.ai/api/v1",                           "model": "deepseek/deepseek-chat",   "key_url": "https://openrouter.ai/keys"},
    {"id": "ollama",      "label": "Ollama（本地）",  "base": "http://localhost:11434/v1",                              "model": "qwen2.5:7b",               "key_url": ""},
]


def preset_for_base(base):
    """按 API 地址反查供应商预设；没匹配返回 None。

    先精确匹配；再按主机名匹配，兼容省略 /v1、http/https 等常见写法。
    """
    b = (base or "").strip().rstrip("/").lower()
    for p in AI_PRESETS:
        if p["base"].rstrip("/").lower() == b:
            return p
    try:
        from urllib.parse import urlparse
        host = urlparse(b if "://" in b else "https://" + b).hostname or ""
    except Exception:
        host = ""
    if host:
        for p in AI_PRESETS:
            try:
                ph = urlparse(p["base"]).hostname or ""
            except Exception:
                continue
            if ph and (host == ph or host.endswith("." + ph) or ph.endswith("." + host)):
                return p
    return None


class ModelListThread(QThread):
    """拉取 OpenAI 兼容端点的模型清单（GET {base}/models），失败不抛异常。"""

    done = pyqtSignal(list, str)   # (模型 id 列表, 错误信息)
    MODELS_MAX = 400
    TIMEOUT_MS = 12000

    def __init__(self, base, api_key, parent=None):
        super().__init__(parent)
        self.base = (base or "").strip().rstrip("/")
        self.api_key = api_key or ""

    @staticmethod
    def _extract_ids(node, out, depth=0):
        """从各种 /models 响应结构里挖模型 id：data/models/result/items 列表均可。"""
        if depth > 4:
            return
        if isinstance(node, list):
            for r in node:
                if isinstance(r, str):
                    mid = r.strip()
                    if mid and mid not in out:
                        out.append(mid)
                elif isinstance(r, dict):
                    found = False
                    for k in ("id", "model", "name"):
                        v = r.get(k)
                        if isinstance(v, str) and v.strip():
                            mid = v.strip()
                            if mid not in out:
                                out.append(mid)
                            found = True
                            break
                    if not found:
                        ModelListThread._extract_ids(r, out, depth + 1)
                elif isinstance(r, list):
                    ModelListThread._extract_ids(r, out, depth + 1)
        elif isinstance(node, dict):
            for key in ("data", "models", "model", "result", "items", "list"):
                if key in node:
                    ModelListThread._extract_ids(node[key], out, depth + 1)
            if not out:
                for v in node.values():
                    ModelListThread._extract_ids(v, out, depth + 1)

    def run(self):
        import urllib.request
        import urllib.error
        try:
            headers = {"Authorization": "Bearer " + self.api_key} if self.api_key else {}
            req = urllib.request.Request(self.base + "/models", headers=headers)
            with urllib.request.urlopen(req, timeout=self.TIMEOUT_MS / 1000) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            try:
                body = json.loads(raw)
            except Exception:
                self.done.emit([], "接口返回的不是 JSON（可能地址不对或被拦截）。返回内容：" + raw[:160].strip() + "。可手动输入模型名继续。")
                return
            ids = []
            self._extract_ids(body, ids)
            ids.sort(key=str.lower)
            ids = ids[: self.MODELS_MAX]
            if ids:
                self.done.emit(ids, "")
            else:
                self.done.emit([], "接口请求成功（200），但没解析到模型列表。返回内容：" + raw[:160].strip() + "。部分中转不开放 /models，可手动输入模型名继续。")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "ignore")[:200].strip()
            except Exception:
                pass
            if e.code == 401:
                msg = "鉴权失败（401）：API Key 不正确。"
            elif e.code == 404:
                msg = "地址不对（404）：该服务可能不支持 /models 接口，可手动输入模型名继续。"
            else:
                msg = f"请求失败（HTTP {e.code}）。"
            self.done.emit([], msg + (("\n" + detail) if detail else ""))
        except urllib.error.URLError as e:
            if "timed out" in str(e.reason).lower():
                self.done.emit([], "请求超时（12 秒没响应）：请检查地址是否正确、服务是否已启动、网络是否正常。")
            else:
                self.done.emit([], "网络连接失败，请检查地址是否正确、服务是否已启动。\n" + str(e.reason))
        except Exception as e:
            self.done.emit([], f"拉取失败：{e}")


def _cache_dir_stats(path):
    """返回 (文件数, 字节数)。目录不存在返回 0,0。"""
    n = sz = 0
    try:
        for fn in os.listdir(path):
            p = os.path.join(path, fn)
            if os.path.isfile(p):
                n += 1
                try:
                    sz += os.path.getsize(p)
                except Exception:
                    pass
    except Exception:
        pass
    return n, sz


def _fmt_bytes(b):
    if b >= 1048576:
        return f"{b / 1048576:.1f} MB"
    if b >= 1024:
        return f"{b / 1024:.0f} KB"
    return f"{b} B"


def _clear_dir_files(path):
    """清空目录里的普通文件（保留目录本身），返回删除数量。"""
    n = 0
    try:
        for fn in os.listdir(path):
            p = os.path.join(path, fn)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                    n += 1
                except Exception:
                    pass
    except Exception:
        pass
    return n


def _preview_tmp_dirs():
    """系统临时目录里残留的 qiepiantai_* 目录（导出中断时可能留下）。"""
    try:
        tmp = tempfile.gettempdir()
        return [os.path.join(tmp, n) for n in os.listdir(tmp) if n.startswith("qiepiantai_")]
    except Exception:
        return []


def _dir_size(path):
    sz = 0
    try:
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    sz += os.path.getsize(os.path.join(root, fn))
                except Exception:
                    pass
    except Exception:
        pass
    return sz


def _remove_transcript_caches(video_path):
    """删除某个视频的转写缓存文件，返回删除数量（素材删除文件时用）。"""
    base = os.path.join(os.path.expanduser("~"), ".qiepiantai", "transcripts")
    n = 0
    try:
        target = os.path.abspath(video_path)
        for fn in os.listdir(base):
            p = os.path.join(base, fn)
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                if (isinstance(data, dict)
                        and os.path.abspath(data.get("video") or "") == target):
                    os.remove(p)
                    n += 1
            except Exception:
                continue
    except Exception:
        pass
    return n


def clean_app_cache(kind):
    """清理各类缓存。kind: video / summary。返回人类可读结果。"""
    base = os.path.join(os.path.expanduser("~"), ".qiepiantai")
    if kind == "summary":
        d = os.path.join(base, "summaries")
        n = _clear_dir_files(d)
        return f"已清理 {n} 个 AI 总结缓存（下次点总结会自动重新生成）"
    if kind == "video":
        parts = []
        d = os.path.join(base, "transcripts")
        n = _clear_dir_files(d)
        if n:
            parts.append(f"{n} 个转写缓存")
        p = os.path.join(base, "preview.mp4")
        try:
            if os.path.exists(p):
                os.remove(p)
                parts.append("预览成片")
        except Exception:
            pass
        tmp_n = 0
        for td in _preview_tmp_dirs():
            try:
                shutil.rmtree(td, ignore_errors=True)
                tmp_n += 1
            except Exception:
                pass
        if tmp_n:
            parts.append(f"{tmp_n} 个临时目录")
        if not parts:
            return "没有视频缓存需要清理"
        return "已清理：" + "、".join(parts) + "（删除后对应视频需重新转写才能再出文稿）"
    return "未知缓存类型"


class AiSettingsPanel(QWidget):
    """AI 接口设置面板（放在“设置”窗口里）：供应商预设一键切换 + 拉取真实模型列表。"""

    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setMinimumWidth(660)
        self._thread = None
        self._probe_thread = None

        base = (settings.get("base") or "https://api.deepseek.com/v1").strip()
        key = settings.get("key") or ""
        model = (settings.get("model") or "deepseek-chat").strip()
        # 供应商永远按 API 地址自动识别，不信任旧配置里存的名字，避免显示错误
        preset = preset_for_base(base)
        self.provider = preset["id"] if preset else "custom"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        title = QLabel("AI 总结 · 大模型接入设置")
        title.setObjectName("dialogTitle")
        lay.addWidget(title)
        desc = QLabel("选一家服务商（或自定义中转），填 API Key，点「拉取模型」拿到真实可用模型。总结时只发送文稿内容，其余数据留在本机。")
        desc.setObjectName("hintLabel"); desc.setWordWrap(True)
        lay.addWidget(desc)

        # ---- 供应商预设卡片 ----
        lab = QLabel("服务商（点击切换自动填充；不选即为自定义，直接填下面三项）")
        lab.setObjectName("hintLabel")
        lay.addWidget(lab)
        grid = QGridLayout(); grid.setSpacing(8)
        self.preset_btns = {}
        cards = AI_PRESETS
        for i, p in enumerate(cards):
            btn = QPushButton(p["label"])
            btn.setObjectName("providerCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setCheckable(True)
            btn.setChecked(p["id"] == self.provider)
            btn.setMinimumHeight(34)   # 防止窗口较矮时被压缩到文字被裁掉
            btn.clicked.connect(lambda _=False, pid=p["id"]: self._select_preset(pid))
            grid.addWidget(btn, i // 3, i % 3)
            self.preset_btns[p["id"]] = btn
        lay.addLayout(grid)
        self.lbl_provider_now = QLabel(""); self.lbl_provider_now.setObjectName("hintLabel")
        self.lbl_provider_now.setWordWrap(True)
        lay.addWidget(self.lbl_provider_now)

        # ---- API 地址 ----
        base_row = QHBoxLayout(); base_row.setSpacing(8)
        lb = QLabel("API 地址"); lb.setObjectName("hintLabel"); lb.setMinimumWidth(72)
        base_row.addWidget(lb)
        self.edit_base = QLineEdit(base); self.edit_base.setObjectName("searchBox")
        self.edit_base.setPlaceholderText("https://api.deepseek.com/v1 或你的中转地址")
        self.edit_base.textChanged.connect(self._on_base_changed)
        base_row.addWidget(self.edit_base, 1)
        lay.addLayout(base_row)

        # ---- API Key ----
        key_row = QHBoxLayout(); key_row.setSpacing(8)
        lk = QLabel("API Key"); lk.setObjectName("hintLabel"); lk.setMinimumWidth(72)
        key_row.addWidget(lk)
        self.edit_key = QLineEdit(key); self.edit_key.setObjectName("searchBox")
        self.edit_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit_key.setPlaceholderText("sk-…（只在本地保存）")
        key_row.addWidget(self.edit_key, 1)
        self.btn_key = QPushButton("获取 Key ↗"); self.btn_key.setObjectName("btnGhost")
        self.btn_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_key.clicked.connect(self._open_key_url)
        key_row.addWidget(self.btn_key)
        lay.addLayout(key_row)

        # ---- 模型 ----
        model_row = QHBoxLayout(); model_row.setSpacing(8)
        lm = QLabel("模型"); lm.setObjectName("hintLabel"); lm.setMinimumWidth(72)
        model_row.addWidget(lm)
        self.combo_model = QComboBox()
        self.combo_model.setEditable(True)
        self.combo_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo_model.setMinimumWidth(200)
        if self.combo_model.lineEdit() is not None:
            self.combo_model.lineEdit().setPlaceholderText("deepseek-chat / v4pro / 任意模型名")
        self.combo_model.setCurrentText(model)
        model_row.addWidget(self.combo_model, 1)
        self.btn_fetch = QPushButton("拉取模型"); self.btn_fetch.setObjectName("btnGhost")
        self.btn_fetch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fetch.clicked.connect(self._fetch_models)
        model_row.addWidget(self.btn_fetch)
        self.btn_probe = QPushButton("测试连接"); self.btn_probe.setObjectName("btnGhost")
        self.btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_probe.clicked.connect(self._probe_connection)
        model_row.addWidget(self.btn_probe)
        lay.addLayout(model_row)

        # ---- AI 身份与账号背景（可选）----
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine); sep.setStyleSheet(f"color:{LINE};")
        lay.addWidget(sep)
        lab_p = QLabel("AI 身份与账号背景（可选）")
        lab_p.setObjectName("dialogTitle")
        lay.addWidget(lab_p)
        lab_pd = QLabel("给 AI 一份“工作说明”：账号定位、受众、历史什么内容有流量、希望总结时往哪靠。以后随时在这里更新。")
        lab_pd.setObjectName("hintLabel"); lab_pd.setWordWrap(True)
        lay.addWidget(lab_pd)
        self.edit_persona = QPlainTextEdit(settings.get("persona") or "")
        self.edit_persona.setObjectName("personaEdit")
        self.edit_persona.setPlaceholderText(
            "例如：你是「腹黑老吴」的运营助理。老吴主要做XX领域，受众是XX，\n"
            "历史爆款集中在XX类型（如翻车现场、价格揭秘、真实测评）。\n"
            "总结时除了客观概括，请额外指出本场哪些内容点可能出流量、适合做切片。")
        self.edit_persona.setFixedHeight(96)
        lay.addWidget(self.edit_persona)
        lab_pc = QLabel("最多约 3000 字；不填则保持原来的普通总结。")
        lab_pc.setObjectName("hintLabel")
        lay.addWidget(lab_pc)

        # ---- 状态提示 ----
        self.lbl_status = QLabel(""); self.lbl_status.setObjectName("hintLabel")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        # ---- Ollama 提示 ----
        self.lbl_ollama = QLabel(
            "Ollama（本地）不需要 API Key，但请先启动 Ollama 服务；模型名要和本地已拉取的模型一致。")
        self.lbl_ollama.setObjectName("aiTip")
        self.lbl_ollama.setWordWrap(True)
        lay.addWidget(self.lbl_ollama)

        tip = QLabel("支持任意 OpenAI 兼容接口：填中转地址 + Key + 模型名即可。模型列表拉不到也不影响使用，手动输入模型名（如 v4pro）就行。")
        tip.setObjectName("hintLabel"); tip.setWordWrap(True)
        lay.addWidget(tip)

        self._update_hints()

    # ---------- 内部逻辑 ----------
    def _update_hints(self):
        p = preset_for_base(self.edit_base.text())
        self.provider = p["id"] if p else "custom"
        for k, b in self.preset_btns.items():
            b.setChecked(k == self.provider)
        name = p["label"] if p else "自定义中转（未匹配预设）"
        self.lbl_provider_now.setText(
            f"当前供应商：{name}（根据 API 地址自动识别；地址变了会自动切换）")
        is_local = ("localhost" in (self.edit_base.text() or "")) or ("127.0.0.1" in (self.edit_base.text() or ""))
        self.lbl_ollama.setVisible(self.provider == "ollama" or is_local)
        self.btn_key.setVisible(not is_local and self.provider != "ollama")

    def _select_preset(self, pid):
        self.provider = pid
        p = next((x for x in AI_PRESETS if x["id"] == pid), None)
        if p:
            self.edit_base.setText(p["base"])
            self.combo_model.blockSignals(True)
            self.combo_model.clear()
            self.combo_model.setEditText(p["model"])
            self.combo_model.blockSignals(False)
            self.lbl_status.setText(f"已切换到 {p['label']}，点「拉取模型」获取可用模型。")
            self.lbl_status.setObjectName("hintLabel")
            self._polish_status()
        self._update_hints()

    def _on_base_changed(self, text):
        self._update_hints()

    def _open_key_url(self):
        import webbrowser
        p = next((x for x in AI_PRESETS if x["id"] == self.provider), None)
        if p and p.get("key_url"):
            webbrowser.open(p["key_url"])
            self.lbl_status.setText("已在浏览器打开申请页面。")
            self.lbl_status.setObjectName("hintLabel"); self._polish_status()
        else:
            QMessageBox.information(self, "提示", "请到你的服务商控制台申请 API Key。")

    def _fetch_models(self):
        base = self.edit_base.text().strip().rstrip("/")
        if not base:
            self._set_status("请先填写 API 地址。", "aiErr")
            return
        self.btn_fetch.setEnabled(False); self.btn_fetch.setText("拉取中…")
        self._set_status("正在拉取模型列表…（最多等 12 秒）", "hintLabel")
        self._thread = ModelListThread(base, self.edit_key.text().strip(), parent=self)
        self._thread.done.connect(self._on_models)
        self._thread.finished.connect(self._on_thread_finished)
        self._thread.start()

    def _on_models(self, ids, err):
        cur = self.combo_model.currentText().strip()
        self.combo_model.blockSignals(True)
        self.combo_model.clear()
        if ids:
            self.combo_model.addItems(ids)
        elif cur:
            # 保底：至少保留用户当前模型，下拉不为空
            self.combo_model.addItem(cur)
        if cur:
            self.combo_model.setEditText(cur)
        self.combo_model.blockSignals(False)
        if ids:
            self._set_status(f"已获取 {len(ids)} 个模型：下拉选择，或继续手动输入。", "aiOk")
        else:
            self._set_status(err + " 当前模型已保留，可直接保存。", "aiErr")

    def _probe_connection(self):
        base = self.edit_base.text().strip().rstrip("/")
        if not base:
            self._set_status("请先填写 API 地址。", "aiErr")
            return
        self.btn_probe.setEnabled(False); self.btn_probe.setText("测试中…")
        self._set_status("正在测试连接…", "hintLabel")
        self._probe_thread = ModelListThread(base, self.edit_key.text().strip(), parent=self)
        self._probe_thread.done.connect(self._on_probe)
        self._probe_thread.finished.connect(self._on_thread_finished)
        self._probe_thread.start()

    def _on_probe(self, ids, err):
        if ids:
            self._set_status(f"连接正常 ✓，接口返回 {len(ids)} 个模型。", "aiOk")
        else:
            self._set_status(err, "aiErr")

    def _on_thread_finished(self):
        sender = self.sender()
        if sender is self._thread:
            self._thread = None
            self.btn_fetch.setEnabled(True); self.btn_fetch.setText("拉取模型")
        elif sender is self._probe_thread:
            self._probe_thread = None
            self.btn_probe.setEnabled(True); self.btn_probe.setText("测试连接")

    def _set_status(self, text, obj):
        self.lbl_status.setText(text)
        self.lbl_status.setObjectName(obj)
        self._polish_status()

    def _polish_status(self):
        st = self.lbl_status.style()
        st.unpolish(self.lbl_status)
        st.polish(self.lbl_status)

    def values(self):
        return {
            "provider": self.provider,
            "base": self.edit_base.text().strip() or "https://api.deepseek.com/v1",
            "key": self.edit_key.text().strip(),
            "model": self.combo_model.currentText().strip() or "deepseek-chat",
            "persona": self.edit_persona.toPlainText().strip(),
        }


class SettingsDialog(QDialog):
    """统一设置窗口：AI 总结设置 + 通用（视频缓存清理）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(720)
        self.setMinimumHeight(560)
        # 默认开高一点：AI 设置内容多，打开就能看到大部分内容，矮屏幕仍可滚动
        try:
            _scr = QApplication.primaryScreen().availableGeometry()
            self.resize(min(780, _scr.width() - 60), min(780, _scr.height() - 120))
        except Exception:
            self.resize(780, 780)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 10)
        lay.setSpacing(10)

        # AI 设置面板（原“AI 总结设置”弹窗内容）
        ai_settings = (parent.ai_settings
                       if parent is not None and hasattr(parent, "ai_settings") else {})
        self.ai_panel = AiSettingsPanel(self, ai_settings)

        # 通用：视频缓存清理
        general = QWidget()
        gl = QVBoxLayout(general); gl.setContentsMargins(8, 10, 8, 6); gl.setSpacing(10)
        lab_c = QLabel("视频缓存清理")
        lab_c.setObjectName("dialogTitle")
        gl.addWidget(lab_c)
        desc = QLabel("删除转写文稿缓存、预览成片和残留临时文件；删除后对应视频需要重新转写才能再出文稿。")
        desc.setObjectName("hintLabel"); desc.setWordWrap(True)
        gl.addWidget(desc)
        self.lbl_cache = QLabel(""); self.lbl_cache.setObjectName("hintLabel")
        self.lbl_cache.setWordWrap(True)
        gl.addWidget(self.lbl_cache)
        cache_row = QHBoxLayout(); cache_row.setSpacing(8)
        btn_vid_cache = QPushButton("清理视频缓存"); btn_vid_cache.setObjectName("btnGhost")
        btn_vid_cache.setToolTip("删除转写文稿缓存、预览成片和残留临时文件；删除后对应视频需要重新转写才能再出文稿")
        btn_vid_cache.clicked.connect(self._clean_video_cache)
        cache_row.addWidget(btn_vid_cache)
        cache_row.addStretch(1)
        gl.addLayout(cache_row)
        self.lbl_status = QLabel(""); self.lbl_status.setObjectName("hintLabel")
        self.lbl_status.setWordWrap(True)
        gl.addWidget(self.lbl_status)
        gl.addStretch(1)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # AI 设置内容较长，放进滚动区，避免在矮窗口里被压缩导致文字/按钮被裁掉
        ai_scroll = QScrollArea()
        ai_scroll.setWidgetResizable(True)
        ai_scroll.setFrameShape(QFrame.Shape.NoFrame)
        ai_scroll.setWidget(self.ai_panel)
        self.tabs.addTab(general, "通用")
        self.tabs.addTab(ai_scroll, "AI 总结")
        lay.addWidget(self.tabs, 1)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        btns.button(QDialogButtonBox.StandardButton.Ok).setObjectName("btnGreen")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._refresh_cache_stats()

    def _refresh_cache_stats(self):
        base = os.path.join(os.path.expanduser("~"), ".qiepiantai")
        tn, ts = _cache_dir_stats(os.path.join(base, "transcripts"))
        prev_p = os.path.join(base, "preview.mp4")
        try:
            ps = os.path.getsize(prev_p) if os.path.exists(prev_p) else 0
        except Exception:
            ps = 0
        tmp_dirs = _preview_tmp_dirs()
        tmp_sz = sum(_dir_size(t) for t in tmp_dirs)
        self.lbl_cache.setText(
            f"转写缓存 {tn} 个（{_fmt_bytes(ts)}） · 预览文件 {_fmt_bytes(ps)} · 临时文件 {len(tmp_dirs)} 个（{_fmt_bytes(tmp_sz)}）")

    def _clean_video_cache(self):
        base = os.path.join(os.path.expanduser("~"), ".qiepiantai")
        tn, ts = _cache_dir_stats(os.path.join(base, "transcripts"))
        if tn == 0 and not os.path.exists(os.path.join(base, "preview.mp4")) and not _preview_tmp_dirs():
            self.lbl_status.setText("没有视频缓存需要清理。")
            return
        box = QMessageBox(self)
        box.setWindowTitle("清理视频缓存")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(
            f"确定清理视频缓存？\n将删除转写缓存 {tn} 个（{_fmt_bytes(ts)}）、预览成片和残留临时文件。\n"
            "删除后这些视频需要重新转写才能再出文稿。")
        box.setStyleSheet(QSS)
        btn_ok = box.addButton("清理", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is btn_ok:
            self.lbl_status.setText(clean_app_cache("video"))
            self._refresh_cache_stats()


class SummaryDialog(QDialog):
    """展示 AI 总结结果；可复制、可重新生成。"""

    def __init__(self, parent, text, on_regenerate=None):
        super().__init__(parent)
        self.setWindowTitle("直播总结")
        self.setMinimumSize(640, 480)
        lay = QVBoxLayout(self); lay.setSpacing(10)
        tip = QLabel("这是对整场直播文稿的 AI 概括（时间线为大致分组，仅供参考）")
        tip.setObjectName("hintLabel")
        lay.addWidget(tip)
        self.ed = QPlainTextEdit(text)
        self.ed.setReadOnly(True)
        self.ed.setStyleSheet(
            f"QPlainTextEdit{{background:{PANEL2};border:1px solid {LINE};"
            f"border-radius:8px;color:{FG};font-size:13px;padding:10px;}}")
        lay.addWidget(self.ed, 1)
        btns = QHBoxLayout(); btns.addStretch(1)
        self.btn_copy = QPushButton("复制全文"); self.btn_copy.setObjectName("btnGhost")
        self.btn_copy.clicked.connect(self._copy)
        btns.addWidget(self.btn_copy)
        if on_regenerate is not None:
            btn_regen = QPushButton("重新生成"); btn_regen.setObjectName("btnGhost")
            btn_regen.clicked.connect(on_regenerate)
            btns.addWidget(btn_regen)
        btn_close = QPushButton("关闭"); btn_close.setObjectName("btnGreen")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        self.setStyleSheet(QSS)

    def _copy(self):
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.ed.toPlainText())
        self.btn_copy.setText("已复制 ✓")
        QTimer.singleShot(1500, lambda: self.btn_copy.setText("复制全文"))


# ---------------------------------------------------------------- 预览成片弹窗
class PreviewDialog(QDialog):
    """成片预览弹窗：独立播放器播放预览文件，主页播放器保持原视频不受影响。"""

    def __init__(self, parent, path):
        super().__init__(parent)
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PyQt6.QtMultimediaWidgets import QVideoWidget
        self.setWindowTitle("预览成片")
        self.setMinimumSize(760, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.video = QVideoWidget()
        self.video.setStyleSheet("background:#000; border-radius:8px;")
        lay.addWidget(self.video, 1)

        tip = QLabel("低清快速预览（≤540p·30fps），仅供查看内容与顺序；导出才是最终画质")
        tip.setObjectName("hintLabel")
        lay.addWidget(tip)

        ctrl = QHBoxLayout(); ctrl.setSpacing(10)
        self.btn_play = QPushButton("⏸ 暂停"); self.btn_play.setObjectName("btnGhost")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setFixedSize(88, 32)
        self.btn_play.clicked.connect(self._toggle)
        ctrl.addWidget(self.btn_play)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self._on_slider)
        ctrl.addWidget(self.slider, 1)
        self.lbl_time = QLabel("00:00:00 / 00:00:00"); self.lbl_time.setObjectName("timeLabel")
        self._last_time = None
        ctrl.addWidget(self.lbl_time)
        lay.addLayout(ctrl)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self._on_pos)
        self.player.durationChanged.connect(self._on_dur)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.errorOccurred.connect(self._on_error)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()
        self.setStyleSheet(QSS)

    def _toggle(self):
        from PyQt6.QtMultimedia import QMediaPlayer
        st = self.player.playbackState()
        if st == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        # 播完后再点：从头重播
        if (st == QMediaPlayer.PlaybackState.StoppedState
                and self.player.duration() > 0
                and self.player.position() >= self.player.duration() - 80):
            self.player.setPosition(0)
        self.player.play()

    def _on_pos(self, ms):
        if not self.slider.isSliderDown():
            self.slider.setValue(int(ms))
        self._update_time()

    def _on_dur(self, ms):
        self.slider.setRange(0, max(1, int(ms)))
        self._update_time()

    def _on_state(self, state):
        from PyQt6.QtMultimedia import QMediaPlayer
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setText("⏸ 暂停" if playing else "▶ 播放")

    def _on_slider(self, v):
        self.player.setPosition(v)

    def _on_error(self, _error, msg):
        self.lbl_time.setText(f"播放出错：{msg}")

    def _update_time(self):
        pos = self.player.position() if self.player else 0
        dur = self.player.duration() if self.player else 0
        txt = f"{fmt_clock(pos / 1000)} / {fmt_clock(dur / 1000)}"
        if self._last_time != txt:
            self._last_time = txt
            self.lbl_time.setText(txt)

    def closeEvent(self, e):
        try:
            self.player.stop()
        except Exception:
            pass
        super().closeEvent(e)


# ---------------------------------------------------------------- 拖放区
class DropZone(QFrame):
    fileDropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = False
        self.setMinimumHeight(320)

    def _is_video(self, path):
        return path.lower().rsplit(".", 1)[-1] in VIDEO_EXTS

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            for u in e.mimeData().urls():
                if u.isLocalFile() and self._is_video(u.toLocalFile()):
                    self._hover = True
                    self.update()
                    e.acceptProposedAction()
                    return

    def dragLeaveEvent(self, e):
        self._hover = False
        self.update()

    def dropEvent(self, e: QDropEvent):
        self._hover = False
        self.update()
        for u in e.mimeData().urls():
            if u.isLocalFile() and self._is_video(u.toLocalFile()):
                self.fileDropped.emit(u.toLocalFile())
                e.acceptProposedAction()
                return

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.fileDropped.emit("")   # 空 = 让主窗口弹文件选择
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        # 底色
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 5 if not self._hover else 9))
        p.drawRoundedRect(r, 16, 16)
        # 虚线框
        pen = QPen(QColor(FLAME2 if self._hover else QColor(MUT).darker(140)), 1.6)
        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(14, 14, -14, -14), 12, 12)

        cx = self.width() / 2
        # 图标（简单的胶片+播放三角）
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(FLAME1 if self._hover else QColor(FLAME1).darker(130)))
        tri = QPolygonF([QPointF(cx - 16, self.height() / 2 - 58),
                         QPointF(cx - 16, self.height() / 2 - 22),
                         QPointF(cx + 22, self.height() / 2 - 40)])
        p.drawPolygon(tri)

        p.setFont(QFont("PingFang SC", 20, QFont.Weight.Bold))
        p.setPen(QColor(FG))
        p.drawText(QRectF(0, self.height() / 2 - 10, self.width(), 34),
                   Qt.AlignmentFlag.AlignCenter, "把视频拖进来，或点击选择")

        p.setFont(QFont("PingFang SC", 12))
        p.setPen(QColor(MUT))
        p.drawText(QRectF(0, self.height() / 2 + 32, self.width(), 24),
                   Qt.AlignmentFlag.AlignCenter,
                   "支持 MP4 · MOV · MKV · TS · FLV · WEBM · M4V · AVI · WMV")
        p.setPen(QColor(MUT).darker(120))
        p.setFont(QFont("PingFang SC", 11))
        p.drawText(QRectF(0, self.height() / 2 + 62, self.width(), 22),
                   Qt.AlignmentFlag.AlignCenter,
                   "全程本地处理，素材不上传")
        p.end()


# ---------------------------------------------------------------- 时间轴（剪映式底部时间线）
class TimelineWidget(QWidget):
    """底部时间轴：滚轮缩放、点块跳转、拖色块边缘调切点（剪映式）。"""
    seek_requested = pyqtSignal(float)          # 秒
    block_clicked = pyqtSignal(int)             # 原始段落下标
    segment_changed = pyqtSignal(int, float, float)  # 原始下标, 新start, 新end
    drag_finished = pyqtSignal()                # 拖动切点松手（用于一次性落盘）

    RULER_H = 28
    TRACK_H = 52
    PAD = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments = []
        self.checked = set()
        self.duration = 0.0
        self.position = 0.0
        self.view_lo = 0.0
        self.view_hi = 0.0
        self._drag = None      # (orig, "start"/"end")
        self.setFixedHeight(100)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("时间轴：滚轮=缩放 · 双击=还原全貌 · 拖色块边缘=调整切点 · 点击=跳转")

    def set_data(self, segments, checked, duration):
        self.segments = segments
        self._starts = [s["start"] for s in segments]
        self.checked = set(checked)
        self.duration = max(0.1, float(duration))
        self.view_lo = 0.0
        self.view_hi = self.duration
        self.update()

    def refresh(self):
        """数据变化但保持当前缩放视野。"""
        self.update()

    def set_checks(self, checked):
        """只更新勾选集合（勾选/取消时调用），不重建数据、不重置缩放视野。"""
        self.checked = set(checked)
        self.update()

    def set_position(self, sec):
        sec = max(0.0, float(sec))
        w = max(1, self.width() - self.PAD * 2)
        span = max(0.001, self.view_hi - self.view_lo)
        # 播放头没移动满 1 像素就不重画：几千段的长视频缩略视图省掉大量无谓重绘
        if abs(sec - self.position) * w / span >= 1.0:
            self.position = sec
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x0 = self.PAD
        x1 = self.width() - self.PAD

        # 底（亮色面板带边框）
        p.setPen(QPen(QColor(58, 65, 84), 1))
        p.setBrush(QColor(28, 32, 41))
        p.drawRoundedRect(QRectF(x0, self.PAD, x1 - x0, self.RULER_H + self.TRACK_H), 8, 8)

        # 刻度
        steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400]
        step = next((s for s in steps if self.duration / s <= 14), 14400)
        p.setFont(QFont("Menlo", 9))
        t = 0.0
        while t <= self.duration:
            x = self._x(t)
            p.setPen(QPen(QColor("#7a8499"), 1.2))
            p.drawLine(int(x), self.PAD + self.RULER_H - 7, int(x), self.PAD + self.RULER_H)
            p.setPen(QColor("#b7c0d0"))
            p.drawText(QRectF(x - 30, self.PAD - 2, 60, 13),
                       Qt.AlignmentFlag.AlignHCenter, fmt_clock(t))
            t += step

        # 片段块（勾选=火焰色，未勾选=灰蓝）
        # 性能：先按像素列聚合，再逐段连续填充；几千段也只画视口宽度那么多笔
        y = self.PAD + self.RULER_H + 2
        track_h = self.TRACK_H - 4
        pix_w = max(1, int(x1 - x0))
        col_any = bytearray(pix_w)
        col_checked = bytearray(pix_w)
        from bisect import bisect_left
        starts = getattr(self, "_starts", None)
        i0 = bisect_left(starts, self.view_lo) if starts else 0
        for i in range(i0, len(self.segments)):
            seg = self.segments[i]
            a = self._x(seg["start"])
            if a >= x1:
                break
            b = self._x(seg["end"])
            if b <= x0:
                continue
            ia = max(0, int(a - x0))
            ib = min(pix_w - 1, max(ia, int(b - x0)))
            checked = i in self.checked
            for c in range(ia, ib + 1):
                col_any[c] = 1
                if checked:
                    col_checked[c] = 1
        grad = QLinearGradient(0, y, 0, y + track_h)
        grad.setColorAt(0, QColor(FLAME1)); grad.setColorAt(1, QColor(FLAME2))
        gray = QColor(90, 100, 122, 200)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        c = 0
        while c < pix_w:
            if not col_any[c]:
                c += 1
                continue
            ck = col_checked[c]
            s = c
            while c < pix_w and col_any[c] and col_checked[c] == ck:
                c += 1
            p.fillRect(QRectF(x0 + s, y, c - s, track_h), grad if ck else gray)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 播放头
        px = int(self._x(self.position))
        p.setPen(QPen(QColor("#ff5a35"), 2))
        p.drawLine(px, self.PAD, px, self.PAD + self.RULER_H + self.TRACK_H)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ff5a35"))
        tri = QPolygonF([QPointF(px - 5, self.PAD + self.RULER_H - 10),
                         QPointF(px + 5, self.PAD + self.RULER_H - 10),
                         QPointF(px, self.PAD + self.RULER_H + 2)])
        p.drawPolygon(tri)
        p.end()

    def _x(self, sec):
        w = max(1, self.width() - self.PAD * 2)
        span = max(0.001, self.view_hi - self.view_lo)
        return self.PAD + (sec - self.view_lo) / span * w

    def _time_at(self, x):
        w = max(1, self.width() - self.PAD * 2)
        span = max(0.001, self.view_hi - self.view_lo)
        return self.view_lo + (x - self.PAD) / w * span

    def wheelEvent(self, e):
        """以鼠标位置为中心缩放。"""
        if not self.segments or self.duration <= 0:
            return
        anchor = self._time_at(e.position().x())
        factor = 0.8 if e.angleDelta().y() > 0 else 1.25
        half = max(1.0, (self.view_hi - self.view_lo) / 2.0 * factor)
        lo = anchor - half
        hi = anchor + half
        if hi - lo > self.duration:
            lo, hi = 0.0, self.duration
        else:
            if lo < 0:
                lo, hi = 0.0, hi - lo
            if hi > self.duration:
                hi, lo = self.duration, self.duration - (hi - lo)
        self.view_lo, self.view_hi = lo, hi
        self.update()
        e.accept()

    def mouseDoubleClickEvent(self, e):
        self.view_lo, self.view_hi = 0.0, self.duration
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        t = self._time_at(e.position().x())
        x = e.position().x()
        # 命中色块边缘 → 进入拖切点
        for i, seg in enumerate(self.segments):
            sx, ex = self._x(seg["start"]), self._x(seg["end"])
            if abs(x - sx) <= 5:
                self._drag = (i, "start")
                self.update()
                return
            if abs(x - ex) <= 5:
                self._drag = (i, "end")
                self.update()
                return
        # 命中色块内部 → 跳该段
        for i, seg in enumerate(self.segments):
            if seg["start"] <= t <= seg["end"]:
                self.block_clicked.emit(i)
                return
        self.seek_requested.emit(max(0.0, t))

    def mouseMoveEvent(self, e):
        if not self._drag:
            return
        i, edge = self._drag
        seg = self.segments[i]
        t = self._time_at(e.position().x())
        t = max(0.0, min(self.duration, t))
        # 不与相邻段交叉，且保留最短 0.5s
        prev_end = self.segments[i - 1]["end"] if i > 0 else 0.0
        next_start = self.segments[i + 1]["start"] if i < len(self.segments) - 1 else self.duration
        if edge == "start":
            new_s = min(max(t, prev_end), seg["end"] - 0.5)
            if abs(new_s - seg["start"]) >= 0.05:
                seg["start"] = round(new_s, 2)
                self.segment_changed.emit(i, seg["start"], seg["end"])
        else:
            new_e = max(min(t, next_start), seg["start"] + 0.5)
            if abs(new_e - seg["end"]) >= 0.05:
                seg["end"] = round(new_e, 2)
                self.segment_changed.emit(i, seg["start"], seg["end"])
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = None
            self.update()
            self.drag_finished.emit()
        super().mouseReleaseEvent(e)


# ---------------------------------------------------------------- 主窗口
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"切片台 v{APP_VERSION}")
        self.resize(1280, 760)
        self.setMinimumSize(980, 600)
        self.setAcceptDrops(True)

        self.video_path = None
        self.video_duration = 0
        self.segments = []
        self.checked = set()
        self.check_order = []     # 勾选顺序（用户点击先后），用于自定义拼接顺序
        self.slices = []          # 切片队列：每条 {"pieces": [[段索引...], ...], "title": str}
        self._current_slice = -1  # 当前选中的切片（-1 = 无，退回全部勾选模式）
        self.last_dir = None
        self.out_dir = os.path.expanduser("~/Desktop")
        self.model_name = "medium（均衡）"
        self.hf_endpoint = ""
        self.t_thread = None
        self.e_thread = None
        self.s_thread = None
        self._summary_busy = False
        self.ai_settings = {"base": "https://api.deepseek.com/v1", "key": "", "model": "deepseek-chat"}
        self._busy = False
        self._cancelled = False
        self._starts = []
        self._word_edges_cache = None   # 预计算的逐字边界，勾选/预览时复用，避免重复排序
        self._preview_path = None
        self._no_autoscroll_until = 0.0
        self.workspaces = []
        self._current_ws = -1
        self._trans_ws = -1
        self.export_settings = {
            "resolution": "原分辨率", "fps": 30,
            "quality": "高（推荐）", "crf": 18, "audio_bitrate": "192k",
            "out_dir": "",
        }
        self._player_is_preview = False
        self.preview_dlg = None
        self._undo_stack = []
        self._redo_stack = []
        self._persist_timer = None
        self.act_undo = None
        self.act_redo = None
        self._pending_seek_ms = None
        self._pending_play = False
        self._seek_retries = 0

        self._load_config()
        self._build_ui()
        self._setup_player()
        self._build_menu()
        self._restore_open_videos()
        self._update_counts()
        # 工作台高能榜联动：检测跳转指令（打开视频并跳到对应片段）
        self._last_jump_check = 0.0
        self._jump_timer = QTimer(self)
        self._jump_timer.timeout.connect(self._poll_slicer_jump)
        self._jump_timer.start(1500)

    # ---------- 配置 ----------
    def _load_config(self):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
        self.last_dir = cfg.get("last_dir") or os.path.expanduser("~/Desktop")
        self.out_dir = cfg.get("out_dir") or os.path.expanduser("~/Desktop")
        self.model_name = cfg.get("model", "medium（均衡）")
        self.hf_endpoint = cfg.get("hf_endpoint") or ""
        ai = cfg.get("ai") or {}
        _base = ai.get("base") or "https://api.deepseek.com/v1"
        _preset = preset_for_base(_base)
        self.ai_settings = {
            "provider": _preset["id"] if _preset else "custom",
            "base": _base,
            "key": ai.get("key") or "",
            "model": ai.get("model") or "deepseek-chat",
            "persona": ai.get("persona") or "",
        }
        # 用户主动关闭（删除）过的素材：启动恢复时不再自动弹回来
        self._removed_videos = set(
            os.path.abspath(x) for x in (cfg.get("removed_videos") or []) if isinstance(x, str))
        es = cfg.get("export_settings") or {}
        if es.get("resolution") in ExportDialog.RESOLUTIONS:
            self.export_settings["resolution"] = es["resolution"]
        if es.get("fps") in (30, 60):
            self.export_settings["fps"] = es["fps"]
        if es.get("quality") in [n for n, _v in ExportDialog.QUALITIES]:
            self.export_settings["quality"] = es["quality"]
            self.export_settings["crf"] = dict(ExportDialog.QUALITIES)[es["quality"]]
        if es.get("audio_bitrate") in ExportDialog.AUDIO:
            self.export_settings["audio_bitrate"] = es["audio_bitrate"]

    def _restore_open_videos(self):
        """启动时恢复上次打开的视频（各自带缓存文稿）。"""
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
        removed = set(self._removed_videos or ())
        # 顺手清掉已不存在的记录，避免配置越攒越多
        if removed:
            self._removed_videos = {x for x in removed if os.path.isfile(x)}
            removed = self._removed_videos
        paths = cfg.get("open_videos") or []
        opened = set()
        for p in paths:
            ap = os.path.abspath(p)
            if os.path.isfile(ap) and ap not in removed:
                opened.add(ap)
        # 兜底1：扫描转写缓存，自动恢复有文稿的视频（防止配置丢失后回到首页）
        # 用户主动关闭过的素材除外，不再自动弹回来
        try:
            td = os.path.dirname(transcript_cache_path("/nonexistent", "medium"))
            if os.path.isdir(td):
                for fn in os.listdir(td):
                    try:
                        with open(os.path.join(td, fn), encoding="utf-8") as f:
                            data = json.load(f)
                        if not isinstance(data, dict) or data.get("version") not in (3, 4, 5):
                            continue
                        vp = data.get("video") or ""
                        if vp and os.path.isfile(vp) and os.path.abspath(vp) not in removed:
                            opened.add(os.path.abspath(vp))
                    except Exception:
                        continue
        except Exception:
            pass
        # 兜底2：从自动保存的工程文件（workspaces.json）恢复素材，
        # 即使转写缓存被清空、配置列表丢失，文稿也不会不见
        try:
            with open(WORKSPACES_FILE, encoding="utf-8") as f:
                wsdata = json.load(f)
            if isinstance(wsdata, dict):
                for vp in wsdata:
                    ap = os.path.abspath(vp)
                    if (ap not in opened and os.path.isfile(ap)
                            and ap not in removed):
                        opened.add(ap)
        except Exception:
            pass
        first = None
        for p in sorted(opened):
            ws = {
                "path": os.path.abspath(p),
                "segments": [],
                "checked": set(),
                "check_order": [],
                "starts": [],
                "model_name": self.model_name,
                "filter": "",
                "slices": [],
            }
            self._load_ws_cache(ws)
            self.workspaces.append(ws)
            if first is None:
                first = len(self.workspaces) - 1
        if first is not None:
            self._restore_ws(first)
        self._update_media_list()
        # 若配置文件里没有素材列表但实际恢复到了素材，写回配置，避免每次启动都走兜底
        try:
            if self.workspaces and not (cfg.get("open_videos") or []):
                self._save_open_videos()
        except Exception:
            pass

    def _save_config(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump({"last_dir": self.last_dir, "out_dir": self.out_dir,
                           "model": self.model_name, "hf_endpoint": self.hf_endpoint,
                           "ai": self.ai_settings,
                           "open_videos": [ws["path"] for ws in self.workspaces],
                           "export_settings": self.export_settings},
                          f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------- UI ----------
    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶栏
        top = QWidget(); top.setObjectName("topBar")
        tl = QHBoxLayout(top); tl.setContentsMargins(18, 0, 18, 0); tl.setSpacing(14)
        title_col = QVBoxLayout(); title_col.setSpacing(0)
        t1 = QLabel("切片台"); t1.setObjectName("appTitle")
        t2 = QLabel("直播切片 · 文稿剪辑"); t2.setObjectName("appSub")
        title_col.addWidget(t1); title_col.addWidget(t2)
        tl.addLayout(title_col)
        self.step_bar = StepBar(["导入", "转写", "导出成片"])
        tl.addWidget(self.step_bar)
        tl.addStretch(1)
        self.btn_dir = QPushButton("导出目录"); self.btn_dir.setObjectName("btnGhost")
        self.btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dir.clicked.connect(self._choose_out_dir)
        tl.addWidget(self.btn_dir)
        self.btn_settings = QPushButton("设置"); self.btn_settings.setObjectName("btnGhost")
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.setToolTip("打开设置：清理视频缓存等")
        self.btn_settings.clicked.connect(self._open_settings)
        tl.addWidget(self.btn_settings)
        root.addWidget(top)

        # 主内容（Stacked：拖放页 / 工作页）
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # 页1：拖放
        self.drop_page = QWidget()
        dl = QVBoxLayout(self.drop_page); dl.setContentsMargins(60, 40, 60, 40)
        self.drop_zone = DropZone()
        self.drop_zone.fileDropped.connect(self._on_drop_or_click)
        dl.addWidget(self.drop_zone)
        self.stack.addWidget(self.drop_page)

        # 页2：工作区
        self.work_page = QWidget()
        wl = QVBoxLayout(self.work_page); wl.setContentsMargins(16, 14, 16, 14); wl.setSpacing(12)

        # 进度条 + 状态
        prog_row = QHBoxLayout(); prog_row.setSpacing(10)
        self.pbar = QProgressBar(); self.pbar.setObjectName("pbar")
        self.pbar.setRange(0, 100); self.pbar.setValue(0)
        self.pbar.setFixedHeight(18)
        self.pbar.setTextVisible(True)
        self.pbar.setFormat("%p%")
        prog_row.addWidget(self.pbar, 1)
        self.lbl_status = QLabel("就绪"); self.lbl_status.setObjectName("statusLabel")
        self.lbl_status.setMinimumWidth(320)
        prog_row.addWidget(self.lbl_status)
        wl.addLayout(prog_row)

        self.split = QSplitter(Qt.Orientation.Horizontal); self.split.setHandleWidth(12)
        self.split.setChildrenCollapsible(False)
        split = self.split

        # 素材面板（剪映式左侧素材库，可收起）
        media = QWidget(); ml = QVBoxLayout(media); ml.setContentsMargins(0, 0, 0, 0); ml.setSpacing(8)
        mhead = QHBoxLayout(); mhead.setSpacing(4)
        mt = QLabel("素材"); mt.setObjectName("hintLabel")
        mhead.addWidget(mt)
        mhead.addStretch(1)
        self.btn_media_collapse = QPushButton("◀ 收起"); self.btn_media_collapse.setObjectName("btnGhost")
        self.btn_media_collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_media_collapse.setFixedHeight(24)
        self.btn_media_collapse.clicked.connect(self._collapse_media)
        mhead.addWidget(self.btn_media_collapse)
        ml.addLayout(mhead)
        self.media_list = QListWidget()
        self.media_list.setStyleSheet(
            f"QListWidget{{background:{PANEL2};border:1px solid {LINE};border-radius:8px;"
            f"color:{FG};font-size:12px;outline:none;padding:4px;}}"
            f"QListWidget::item{{padding:6px 8px;border-radius:6px;}}"
            f"QListWidget::item:selected{{background:{FLAME1};color:white;}}")
        self.media_list.setToolTip("已打开的视频：单击切换 · 右键关闭")
        self.media_list.itemClicked.connect(self._on_media_clicked)
        self.media_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.media_list.customContextMenuRequested.connect(self._media_context_menu)
        ml.addWidget(self.media_list, 1)
        btn_media_open = QPushButton("打开视频…"); btn_media_open.setObjectName("btnGhost")
        btn_media_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_media_open.clicked.connect(self._open_video)
        ml.addWidget(btn_media_open)
        media.setMinimumWidth(0)
        media.setMaximumWidth(200)
        split.addWidget(media)
        self.media_tab = QPushButton("▶")
        self.media_tab.setFixedWidth(22)
        self.media_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.media_tab.setToolTip("展开素材列表")
        self.media_tab.setStyleSheet(
            f"QPushButton{{background:{PANEL2};border:1px solid {LINE};border-radius:6px;"
            f"color:{FLAME2};font-size:12px;}}")
        self.media_tab.setVisible(False)
        self.media_tab.clicked.connect(self._expand_media)
        split.addWidget(self.media_tab)

        # 中：预览
        left = QWidget(); ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0); ll.setSpacing(8)
        self.video_frame = QWidget(); self.video_frame.setObjectName("videoFrame")
        vfl = QVBoxLayout(self.video_frame); vfl.setContentsMargins(0, 0, 0, 0)
        self.video_widget = QWidget()
        vfl.addWidget(self.video_widget)
        self.video_frame.setMinimumHeight(200)
        ll.addWidget(self.video_frame, 1)
        # 控制条
        ctrl = QHBoxLayout(); ctrl.setSpacing(8)
        self.btn_play = QPushButton("▶"); self.btn_play.setObjectName("btnGhost")
        self.btn_play.setFixedSize(38, 32); self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._toggle_play)
        ctrl.addWidget(self.btn_play)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(lambda v: self.player.setPosition(v) if self.player else None)
        self.seek.sliderReleased.connect(self._seek_to_slider)
        ctrl.addWidget(self.seek, 1)
        self.lbl_time = QLabel("00:00:00 / 00:00:00"); self.lbl_time.setObjectName("timeLabel")
        ctrl.addWidget(self.lbl_time)
        ll.addLayout(ctrl)

        # 时间轴（剪映式：视频正下方，醒目）
        tl_panel = QWidget()
        tl_l = QVBoxLayout(tl_panel); tl_l.setContentsMargins(0, 0, 0, 0); tl_l.setSpacing(3)
        tl_title = QLabel("时间轴 · 滚轮缩放 · 双击还原 · 拖色块边缘调切点")
        tl_title.setObjectName("hintLabel")
        tl_l.addWidget(tl_title)
        self.timeline = TimelineWidget()
        self.timeline.seek_requested.connect(self._timeline_seek)
        self.timeline.block_clicked.connect(self._jump_to_seg)
        self.timeline.segment_changed.connect(self._on_segment_changed)
        self.timeline.drag_finished.connect(self._on_timeline_drag_finished)
        tl_l.addWidget(self.timeline, 1)
        tl_panel.setFixedHeight(150)
        ll.addWidget(tl_panel)
        split.addWidget(left)

        # 右：文稿
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(10)
        head = QHBoxLayout(); head.setSpacing(8)
        self.combo_model = QComboBox()
        self.combo_model.addItems(list(MODEL_SIZES.keys()))
        if self.model_name in MODEL_SIZES:
            self.combo_model.setCurrentText(self.model_name)
        else:
            self.combo_model.setCurrentIndex(0)
        self.combo_model.setToolTip("语音识别模型：越大越准、越慢")
        self.combo_model.currentTextChanged.connect(lambda t: setattr(self, "model_name", t))
        head.addWidget(self.combo_model)
        if len(MODEL_SIZES) <= 1:
            # 只保留一个均衡模型时，下拉框没有选择意义，隐藏减少干扰
            self.combo_model.setVisible(False)
        self.btn_summary = QPushButton("AI 总结"); self.btn_summary.setObjectName("btnGhost")
        self.btn_summary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_summary.setToolTip("把整场直播文稿提炼成概况，快速了解这场直播讲了什么")
        self.btn_summary.clicked.connect(self._summary_current)
        head.addWidget(self.btn_summary)
        self.btn_ai_set = QPushButton("模型: …"); self.btn_ai_set.setObjectName("btnGhost")
        self.btn_ai_set.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_set.setToolTip("当前 AI 模型 · 点击打开接入设置")
        self.btn_ai_set.clicked.connect(self._open_ai_settings)
        head.addWidget(self.btn_ai_set)
        self._refresh_ai_model_btn()
        self.btn_retrans = QPushButton("重新转写"); self.btn_retrans.setObjectName("btnGhost")
        self.btn_retrans.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_retrans.setToolTip("忽略缓存，强制重新识别当前视频")
        self.btn_retrans.clicked.connect(self._retranscribe)
        head.addWidget(self.btn_retrans)
        self.btn_trans = QPushButton("开始转写"); self.btn_trans.setObjectName("btnPrimary")
        self.btn_trans.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_trans.clicked.connect(self._start_transcribe)
        head.addWidget(self.btn_trans)
        self.btn_cancel = QPushButton("取消"); self.btn_cancel.setObjectName("btnDanger")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_current)
        head.addWidget(self.btn_cancel)
        head.addStretch(1)
        rl.addLayout(head)

        # 筛选行
        filt = QHBoxLayout(); filt.setSpacing(8)
        self.edit_filter = QLineEdit(); self.edit_filter.setObjectName("searchBox")
        self.edit_filter.setPlaceholderText("🔍 筛选内容，如“逼单”“价格”")
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.textChanged.connect(self._on_filter_changed)
        filt.addWidget(self.edit_filter, 1)
        self.lbl_count = QLabel("共 0 段"); self.lbl_count.setObjectName("hintLabel")
        filt.addWidget(self.lbl_count)
        self.btn_clear = QPushButton("清除勾选"); self.btn_clear.setObjectName("btnGhost")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.setEnabled(False); self.btn_clear.clicked.connect(self._clear_checks)
        filt.addWidget(self.btn_clear)
        self.btn_all = QPushButton("全选"); self.btn_all.setObjectName("btnGhost")
        self.btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all.setEnabled(False); self.btn_all.clicked.connect(self._check_all)
        filt.addWidget(self.btn_all)
        rl.addLayout(filt)

        # 段落列表
        self.model = SegmentListModel(self)
        self.list_view = SegmentListView()
        self.delegate = SegmentDelegate(self.list_view)
        self.list_view.setModel(self.model)
        self.list_view.setItemDelegate(self.delegate)
        self.list_view.toggled.connect(self._toggle_orig)
        self.list_view.time_clicked.connect(self._jump_to_seg)
        self.list_view.edit_requested.connect(self._edit_segment)
        self.list_view.nudge_requested.connect(self._nudge)
        self.list_view.setToolTip("单击=预览该句 · 点勾选框=选中 · 双击文字=修改 · ↑↓切句 · ←→跳秒")
        rl.addWidget(self.list_view, 1)

        # 切片队列：一条切片可由多个段落按时间序拼接（相邻自动合并，非相邻各自成段）
        slice_panel = QWidget()
        sl_lay = QVBoxLayout(slice_panel); sl_lay.setContentsMargins(0, 0, 0, 0); sl_lay.setSpacing(4)
        sl_head = QHBoxLayout(); sl_head.setSpacing(8)
        sl_title = QLabel("切片队列"); sl_title.setStyleSheet(f"color:{FG}; font-size:13px; font-weight:700;")
        sl_head.addWidget(sl_title)
        self.lbl_slice_count = QLabel("0 条"); self.lbl_slice_count.setObjectName("hintLabel")
        sl_head.addWidget(self.lbl_slice_count)
        sl_head.addStretch(1)
        self.btn_add_slice = QPushButton("加入切片"); self.btn_add_slice.setObjectName("btnGhost")
        self.btn_add_slice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_slice.setToolTip("把当前勾选的段落拼成一条切片（按你勾选的先后顺序拼接；相邻勾选自动合并成一段，不挨着的各自成段·跳剪）")
        self.btn_add_slice.clicked.connect(self._add_slice_from_checked)
        sl_head.addWidget(self.btn_add_slice)
        self.btn_del_slice = QPushButton("删除当前"); self.btn_del_slice.setObjectName("btnGhost")
        self.btn_del_slice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_del_slice.clicked.connect(self._remove_current_slice)
        sl_head.addWidget(self.btn_del_slice)
        self.btn_clear_slices = QPushButton("清空"); self.btn_clear_slices.setObjectName("btnGhost")
        self.btn_clear_slices.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_slices.clicked.connect(self._clear_slices)
        sl_head.addWidget(self.btn_clear_slices)
        sl_lay.addLayout(sl_head)
        self.slice_list = QListWidget()
        self.slice_list.setFixedHeight(88)
        self.slice_list.setStyleSheet(
            f"QListWidget{{background:{PANEL2};border:1px solid {LINE};border-radius:8px;"
            f"color:{FG};font-size:12px;padding:4px;}}"
            f"QListWidget::item{{padding:4px 8px;border-radius:6px;}}"
            f"QListWidget::item:selected{{background:{FLAME1};color:white;}}")
        self.slice_list.currentRowChanged.connect(self._on_slice_selected)
        sl_lay.addWidget(self.slice_list)
        rl.addWidget(slice_panel)

        split.addWidget(right)
        split.setSizes([172, 0, 480, 560])
        wl.addWidget(split, 1)

        self.stack.addWidget(self.work_page)

        # 底部导出条
        footer = QWidget(); footer.setObjectName("footer")
        fl = QHBoxLayout(footer); fl.setContentsMargins(18, 10, 18, 10); fl.setSpacing(12)
        self.lbl_pick = QLabel("已选 0 段 · 共 0 段 · 预计成片 --")
        self.lbl_pick.setObjectName("statLabel")
        fl.addWidget(self.lbl_pick)
        fl.addStretch(1)
        # 勾选项保留为内部状态（导出对话框里选择）
        self.chk_fast = QCheckBox("极速模式")
        self.chk_srt = QCheckBox("SRT 字幕")
        self.chk_loud = QCheckBox("响度归一"); self.chk_loud.setChecked(True)
        self.chk_cover = QCheckBox("封面图"); self.chk_cover.setChecked(True)

        self.lbl_out = QLabel(""); self.lbl_out.setObjectName("hintLabel")
        fl.addWidget(self.lbl_out)
        self.btn_preview = QPushButton("预览成片"); self.btn_preview.setObjectName("btnGhost")
        self.btn_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview.setEnabled(False)
        self.btn_preview.setToolTip("低清快速预览（≤540p·30fps），只看内容与顺序；导出才用真实画质设置")
        self.btn_preview.clicked.connect(self._preview_export)
        fl.addWidget(self.btn_preview)
        self.btn_export = QPushButton("合并导出成片"); self.btn_export.setObjectName("btnGreen")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self._export)
        fl.addWidget(self.btn_export)
        root.addWidget(footer)
        self.setCentralWidget(central)
        self._update_out_label()

    def _setup_player(self):
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PyQt6.QtMultimediaWidgets import QVideoWidget
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.video_widget = QVideoWidget()
            self.video_widget.setMinimumHeight(180)
            self.player.setVideoOutput(self.video_widget)
            vfl = self.video_frame.layout()
            old = vfl.itemAt(0).widget()
            if old:
                vfl.removeWidget(old)
            vfl.addWidget(self.video_widget)
            self.player.positionChanged.connect(self._on_position)
            self.player.durationChanged.connect(self._on_duration)
            self.player.durationChanged.connect(self._on_player_duration)
            self.player.playbackStateChanged.connect(self._on_playback_state)
            self.player.mediaStatusChanged.connect(self._on_media_status)  # 加载完成才真正跳转
        except Exception:
            self.player = None
            self.audio = None

    def _build_menu(self):
        m = self.menuBar()
        f = m.addMenu("文件")
        a = QAction("打开视频…", self); a.setShortcut("Cmd+O"); a.triggered.connect(self._open_video)
        f.addAction(a)
        a2 = QAction("设置导出目录…", self); a2.triggered.connect(self._choose_out_dir)
        f.addAction(a2)
        f.addSeparator()
        a3 = QAction("退出", self); a3.setShortcut("Cmd+Q"); a3.triggered.connect(self.close)
        f.addAction(a3)
        s = m.addMenu("设置")
        a_set = QAction("清理缓存…", self); a_set.triggered.connect(self._open_settings)
        s.addAction(a_set)
        e = m.addMenu("编辑")
        self.act_undo = QAction("撤销", self); self.act_undo.setShortcut("Cmd+Z")
        self.act_undo.triggered.connect(self._undo); self.act_undo.setEnabled(False)
        e.addAction(self.act_undo)
        self.act_redo = QAction("重做", self); self.act_redo.setShortcut("Cmd+Shift+Z")
        self.act_redo.triggered.connect(self._redo); self.act_redo.setEnabled(False)
        e.addAction(self.act_redo)
        e.addSeparator()
        aa = QAction("全选段落", self); aa.setShortcut("Cmd+A")
        aa.triggered.connect(self._menu_check_all)
        e.addAction(aa)
        ac = QAction("清除勾选", self); ac.setShortcut("Cmd+Shift+A")
        ac.triggered.connect(self._menu_clear_checks)
        e.addAction(ac)
        o = m.addMenu("操作")
        at = QAction("开始转写", self); at.setShortcut("Cmd+T")
        at.triggered.connect(self._start_transcribe)
        o.addAction(at)
        ar = QAction("重新转写", self); ar.setShortcut("Cmd+R")
        ar.triggered.connect(self._retranscribe)
        o.addAction(ar)
        ap = QAction("预览成片", self); ap.setShortcut("Cmd+P")
        ap.triggered.connect(self._preview_export)
        o.addAction(ap)
        ae = QAction("合并导出成片", self); ae.setShortcut("Cmd+E")
        ae.triggered.connect(self._export)
        o.addAction(ae)
        h = m.addMenu("帮助")
        ah = QAction("怎么用", self); ah.triggered.connect(self._show_help)
        h.addAction(ah)
        self._update_undo_actions()

    # ---------- 撤销/重做 ----------
    def _text_focus(self):
        fw = QApplication.focusWidget()
        return isinstance(fw, (QLineEdit, QPlainTextEdit))

    def _push_undo(self, item, clear_redo=True):
        self._undo_stack.append(item)
        if clear_redo:
            self._redo_stack.clear()
        if len(self._undo_stack) > 300:
            self._undo_stack.pop(0)
        self._update_undo_actions()

    def _update_undo_actions(self):
        if self.act_undo is not None:
            self.act_undo.setEnabled(bool(self._undo_stack))
        if self.act_redo is not None:
            self.act_redo.setEnabled(bool(self._redo_stack))

    def _undo(self):
        if self._text_focus() or not self._undo_stack:
            return
        item = self._undo_stack.pop()
        self._redo_stack.append(item)
        self._apply_undo_item(item, redo=False)
        self._update_undo_actions()

    def _redo(self):
        if self._text_focus() or not self._redo_stack:
            return
        item = self._redo_stack.pop()
        self._undo_stack.append(item)
        self._apply_undo_item(item, redo=True)
        self._update_undo_actions()

    def _apply_undo_item(self, item, redo):
        t = item.get("type")
        if t == "toggle":
            self._set_toggle(item["orig"])
        elif t == "check_all":
            self.checked = set(item["target"]) if redo else set(item["prev"])
            self.check_order = list(item["target"] if redo else item["prev"])
            self._sync_checked_flags()
            self.model.set_order(self.check_order)
            self._update_counts(); self._refresh_timeline_checks()
        elif t == "clear":
            self.checked = set() if redo else set(item["prev"])
            self.check_order = list(item["prev"]) if redo else []
            self._sync_checked_flags()
            self.model.set_order(self.check_order)
            self._update_counts(); self._refresh_timeline_checks()
        elif t == "edit_text":
            self._apply_text(item["orig"], item["new"] if redo else item["old"])
        elif t == "move":
            self._apply_move(item["orig"],
                             item["new_start"] if redo else item["old_start"],
                             item["new_end"] if redo else item["old_end"])
            self._persist_segments_cache()
        self._schedule_persist()

    def _menu_check_all(self):
        if self._text_focus():
            return
        self._check_all()

    def _menu_clear_checks(self):
        if self._text_focus():
            return
        self._clear_checks()

    # ---------- 事件 ----------
    def dragEnterEvent(self, e: QDragEnterEvent):
        if self._busy:
            return
        if e.mimeData().hasUrls():
            for u in e.mimeData().urls():
                if u.isLocalFile() and u.toLocalFile().lower().rsplit(".", 1)[-1] in VIDEO_EXTS:
                    e.acceptProposedAction()
                    return

    def dropEvent(self, e: QDropEvent):
        for u in e.mimeData().urls():
            if u.isLocalFile() and u.toLocalFile().lower().rsplit(".", 1)[-1] in VIDEO_EXTS:
                self._load_video(u.toLocalFile())
                e.acceptProposedAction()
                return

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            fw = QApplication.focusWidget()
            if isinstance(fw, SegmentListView):
                e.accept()
            elif self.player is not None:
                self._toggle_play()
                e.accept()
                return
        super().keyPressEvent(e)

    # ---------- 视频 ----------
    def _on_drop_or_click(self, path):
        if path:
            self._load_video(path)
        else:
            self._open_video()

    def _open_video(self):
        if self._busy:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "打开视频", self.last_dir or os.path.expanduser("~/Desktop"),
            "视频文件 (*.mp4 *.mov *.mkv *.ts *.flv *.webm *.m4v *.avi *.wmv);;所有文件 (*)")
        if path:
            self._load_video(path)

    def _poll_slicer_jump(self):
        """工作台高能榜联动：检测跳转指令，打开视频并跳到对应时间。"""
        try:
            jp = os.path.join(os.path.expanduser("~"), ".qiepiantai", "slicer", "jump.json")
            try:
                mt = os.path.getmtime(jp)
            except Exception:
                return
            if mt <= self._last_jump_check:
                return
            with open(jp, encoding="utf-8") as f:
                j = json.load(f)
            self._last_jump_check = mt
            video = (j.get("video") or "").strip()
            if not video or not os.path.isfile(video):
                self.lbl_status.setText("切片台联动：录屏文件不存在，无法跳转")
                try:
                    os.remove(jp)
                except Exception:
                    pass
                return
            try:
                start = float(j.get("start") or 0)
                end = float(j.get("end") or 0)
            except Exception:
                start = end = 0.0
            wall = j.get("wall") or ""
            self._load_video(video)
            try:
                # 把窗口提到最前面，用户马上能看见跳转
                self.showNormal()
                self.raise_()
                self.activateWindow()
            except Exception:
                pass
            self._pending_seek_ms = int(start * 1000)
            self._pending_play = True
            self._seek_retries = 0
            QTimer.singleShot(250, self._play_after_seek)
            if end > start:
                self.lbl_status.setText(f"🎯 已定位：{wall}（视频内 {fmt_clock(start)} ~ {fmt_clock(end)}）")
            else:
                self.lbl_status.setText(f"🎯 已定位：{wall}（视频内 {fmt_clock(start)}）")
            self.setWindowTitle(f"切片台 v{APP_VERSION} · 已定位 {fmt_clock(start)}")
            try:
                os.remove(jp)
            except Exception:
                pass
        except Exception:
            pass

    def _load_video(self, path):
        # 已打开过 → 直接切换过去
        for i, ws in enumerate(self.workspaces):
            if os.path.abspath(ws["path"]) == os.path.abspath(path):
                if i != self._current_ws:
                    self._restore_ws(i)
                return
        self.last_dir = os.path.dirname(path)
        if hasattr(self, "_removed_videos"):
            self._removed_videos.discard(os.path.abspath(path))
        self._snapshot_current()
        ws = {
            "path": os.path.abspath(path),
            "segments": [],
            "checked": set(),
            "check_order": [],
            "starts": [],
            "model_name": self.combo_model.currentText(),
            "filter": "",
        }
        self.workspaces.append(ws)
        self._current_ws = len(self.workspaces) - 1
        self._load_ws_cache(ws)
        self._restore_ws(self._current_ws)
        self._update_media_list()
        self._save_open_videos()

    def _on_media_clicked(self, item):
        row = self.media_list.row(item)
        if 0 <= row < len(self.workspaces):
            self._restore_ws(row)

    def _media_context_menu(self, pos):
        item = self.media_list.itemAt(pos)
        if item is None or self._busy:
            return
        row = self.media_list.row(item)
        menu = QMenu(self)
        act_close = menu.addAction(f"关闭此素材：{os.path.basename(self.workspaces[row]['path'])}")
        act_delete = menu.addAction("删除文件…（从磁盘永久删除）")
        act_open = menu.addAction("打开新素材…")
        chosen = menu.exec(self.media_list.mapToGlobal(pos))
        if chosen is act_close:
            self._close_workspace(row)
        elif chosen is act_delete:
            self._delete_workspace_file(row)
        elif chosen is act_open:
            self._open_video()

    def _close_workspace(self, row):
        """关闭一个素材：移除工作区；若是当前素材则切到下一个或回首页。"""
        if not (0 <= row < len(self.workspaces)) or self._busy:
            return
        was_current = (row == self._current_ws)
        closed_path = os.path.abspath(self.workspaces[row]["path"])
        self.workspaces.pop(row)
        self._removed_videos.add(closed_path)
        if was_current:
            self._current_ws = -1
            self.video_path = None
            self.segments = []
            self.checked.clear()
            self.check_order.clear()
            self._starts = []
            self._word_edges_cache = None
            self.model.set_segments([])
            self.edit_filter.setText("")
            self._update_counts()
            if self.workspaces:
                self._restore_ws(0)
            else:
                self.stack.setCurrentWidget(self.drop_page)
                self.step_bar.set_step(0, done_upto=-1)
                if self.player is not None:
                    try:
                        self.player.stop()
                        self.player.setSource(QUrl())
                    except Exception:
                        pass
        else:
            if self._current_ws > row:
                self._current_ws -= 1
        self._update_media_list()
        self._save_open_videos()
        self._persist_workspaces()
        self.lbl_status.setText("素材已关闭")

    def _delete_workspace_file(self, row):
        """从磁盘永久删除素材文件（含转写缓存），并从素材列表移除。"""
        if not (0 <= row < len(self.workspaces)) or self._busy:
            return
        path = self.workspaces[row]["path"]
        box = QMessageBox(self)
        box.setWindowTitle("删除素材文件")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(
            f"确定从磁盘永久删除这个文件？\n\n{path}\n\n"
            "删除后无法恢复，对应的转写缓存也会一并删除。")
        box.setStyleSheet(QSS)
        btn_ok = box.addButton("删除文件", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not btn_ok:
            return
        cache_n = _remove_transcript_caches(path)
        self._close_workspace(row)
        try:
            os.remove(path)
            self._removed_videos.discard(os.path.abspath(path))
            self._save_open_videos()
            self.lbl_status.setText(f"已删除文件：{os.path.basename(path)}（含 {cache_n} 个转写缓存）")
        except Exception as e:
            self.lbl_status.setText(f"文件删除失败（素材已从列表关闭）：{e}")

    def _collapse_media(self):
        self.split.widget(0).hide()
        self.media_tab.show()
        self.split.setSizes([22, 560, 620])

    def _expand_media(self):
        self.split.widget(0).show()
        self.media_tab.hide()
        self.split.setSizes([172, 520, 540])

    def _update_media_list(self):
        self.media_list.clear()
        for ws in self.workspaces:
            self.media_list.addItem(os.path.basename(ws["path"]))
        if 0 <= self._current_ws < len(self.workspaces):
            self.media_list.setCurrentRow(self._current_ws)

    def _update_timeline(self):
        dur = self.video_duration
        if dur <= 0 and self.segments:
            dur = max(seg["end"] for seg in self.segments)
        self.timeline.set_data(self.segments, self.checked, dur)

    def _rebuild_word_edges(self):
        """文稿/切点变化后重建逐字边界缓存（勾选计数、预览时长估算都要用）。"""
        try:
            self._word_edges_cache = _word_edges(self.segments)
        except Exception:
            self._word_edges_cache = None

    def _refresh_timeline_checks(self):
        """勾选变化时只刷新时间轴勾选色块，保持当前缩放视野。"""
        if hasattr(self, "timeline"):
            self.timeline.set_checks(self.checked)

    def _timeline_seek(self, sec):
        if self.player is None:
            return
        self._no_autoscroll_until = time.time() + 4.0
        try:
            if self._player_is_preview:
                self._player_is_preview = False
                self.player.stop()
                self.player.setSource(QUrl.fromLocalFile(self.video_path))
                self._pending_seek_ms = int(sec * 1000)
                self._pending_play = True
                return
            self.player.setPosition(int(sec * 1000))
            self.player.play()
        except Exception as e:
            self.lbl_status.setText(f"跳转失败：{e}")

    def _nudge(self, delta):
        """方向键 ←→ 快退/快进 delta 秒。"""
        if self.player is None:
            return
        self._no_autoscroll_until = time.time() + 4.0
        try:
            cur = self.player.position() / 1000.0
            target = max(0.0, cur + delta)
            if self._player_is_preview:
                self._player_is_preview = False
                self.player.stop()
                self.player.setSource(QUrl.fromLocalFile(self.video_path))
                self._pending_seek_ms = int(target * 1000)
                self._pending_play = True
                return
            self.player.setPosition(int(target * 1000))
        except Exception as e:
            self.lbl_status.setText(f"跳转失败：{e}")

    def _on_segment_changed(self, orig, start, end):
        """时间轴上拖色块边缘调整切点：写回数据、刷新列表/统计/预览状态。"""
        if not (0 <= orig < len(self.segments)):
            return
        old_start = self.segments[orig]["start"]
        old_end = self.segments[orig]["end"]
        self._apply_move(orig, start, end)
        # 拖动会连续触发多次，合并成一条撤销记录
        if (self._undo_stack and self._undo_stack[-1].get("type") == "move"
                and self._undo_stack[-1].get("orig") == orig
                and time.time() - self._undo_stack[-1].get("_t", 0) < 1.0):
            self._undo_stack[-1]["new_start"] = start
            self._undo_stack[-1]["new_end"] = end
            self._update_undo_actions()
        else:
            self._push_undo({"type": "move", "orig": orig,
                             "old_start": old_start, "old_end": old_end,
                             "new_start": start, "new_end": end, "_t": time.time()})
        self.lbl_status.setText(
            f"已调整第 {orig + 1} 段切点：{_fmt_ts(start)} - {_fmt_ts(end)}（Cmd+Z 可撤销）")

    def _apply_move(self, orig, start, end):
        """写入切点并刷新界面；同步写回缓存与自动保存。"""
        if not (0 <= orig < len(self.segments)):
            return
        self.segments[orig]["start"] = start
        self.segments[orig]["end"] = end
        self._starts = [x["start"] for x in self.segments]
        self._rebuild_word_edges()
        row = self.model.row_of(orig)
        if row >= 0:
            self.model._height_cache.clear()
            self.model.dataChanged.emit(self.model.index(row), self.model.index(row))
        self.timeline.refresh()
        self._update_counts()
        # 内容变了，之前的预览作废
        self._preview_path = None

    def _on_timeline_drag_finished(self):
        """切点拖动结束：一次性写回缓存与自动保存，避免拖动过程高频写盘。"""
        self._persist_segments_cache()
        self._persist_workspaces()

    def _snapshot_current(self):
        if not (0 <= self._current_ws < len(self.workspaces)):
            return
        ws = self.workspaces[self._current_ws]
        ws["segments"] = self.segments
        ws["checked"] = set(self.checked)
        ws["check_order"] = list(self.check_order)
        ws["starts"] = self._starts
        ws["model_name"] = self.combo_model.currentText()
        ws["filter"] = self.edit_filter.text()
        ws["slices"] = self.slices
        self._persist_workspaces()

    def _schedule_persist(self):
        """防抖保存：频繁操作（勾选/拖动）合并成一次写盘，避免卡顿。"""
        if self._persist_timer is None:
            self._persist_timer = QTimer(self)
            self._persist_timer.setSingleShot(True)
            self._persist_timer.setInterval(400)
            self._persist_timer.timeout.connect(self._persist_workspaces)
        self._persist_timer.start()

    def _persist_workspaces(self):
        """自动保存各素材的编辑状态（文稿/勾选/切点/筛选），崩溃或重启后恢复。"""
        # 先把当前界面状态同步进内存工作区，避免保存到旧勾选
        if 0 <= self._current_ws < len(self.workspaces):
            ws = self.workspaces[self._current_ws]
            ws["segments"] = self.segments
            ws["checked"] = set(self.checked)
            ws["check_order"] = list(self.check_order)
            ws["starts"] = self._starts
            ws["model_name"] = self.combo_model.currentText()
            ws["filter"] = self.edit_filter.text()
            ws["slices"] = self.slices
        try:
            data = {}
            try:
                with open(WORKSPACES_FILE, encoding="utf-8") as f:
                    old = json.load(f)
                if isinstance(old, dict):
                    data = old
            except Exception:
                pass
            for ws in self.workspaces:
                segs = ws.get("segments") or []
                if not segs:
                    continue
                data[os.path.abspath(ws["path"])] = {
                    "version": 2,
                    "segments": segs,
                    "checked": sorted(ws.get("checked") or []),
                    "check_order": list(ws.get("check_order") or []),
                    "filter": ws.get("filter", "") or "",
                    "model": ws.get("model_name", "medium（均衡）"),
                    "slices": ws.get("slices") or [],
                }
            os.makedirs(os.path.dirname(WORKSPACES_FILE), exist_ok=True)
            with open(WORKSPACES_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def _load_ws_state(self, ws):
        """优先恢复自动保存的编辑状态（含勾选/改过的字/切点/筛选词）。"""
        try:
            with open(WORKSPACES_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        rec = data.get(os.path.abspath(ws["path"]))
        if not isinstance(rec, dict):
            return False
        segs = rec.get("segments") or []
        if not isinstance(segs, list) or not segs:
            return False
        prev = -1.0
        for seg in segs:
            if not isinstance(seg, dict) or not seg.get("text"):
                return False
            if not isinstance(seg.get("start"), (int, float)) or seg["start"] < prev:
                return False
            prev = seg["start"]
        if not cache_segments_plausible(segs, probe_duration(ws["path"])):
            return False
        ws["segments"] = [{**seg, "text": to_simplified(seg.get("text") or "")} for seg in segs]
        ws["starts"] = [x["start"] for x in ws["segments"]]
        n = len(ws["segments"])
        ws["checked"] = set(i for i in (rec.get("checked") or [])
                            if isinstance(i, int) and 0 <= i < n)
        ws["check_order"] = [i for i in (rec.get("check_order") or [])
                             if isinstance(i, int) and 0 <= i < n]
        ws["filter"] = rec.get("filter") or ""
        ws["model_name"] = rec.get("model") or ws.get("model_name", "medium（均衡）")
        slices = []
        for sl in (rec.get("slices") or []):
            if not isinstance(sl, dict):
                continue
            pieces = []
            ok = True
            for g in (sl.get("pieces") or []):
                if not isinstance(g, list):
                    ok = False
                    break
                gg = [int(x) for x in g if isinstance(x, int) and 0 <= x < n]
                if not gg:
                    ok = False
                    break
                pieces.append(gg)
            if ok and pieces:
                sl_new = {"pieces": pieces, "title": str(sl.get("title") or "")}
                ranges = []
                for r in (sl.get("ranges") or []):
                    try:
                        rs, re_ = float(r[0]), float(r[1])
                    except Exception:
                        rs = re_ = None
                    if rs is not None and re_ is not None and re_ > rs:
                        ranges.append([rs, re_])
                    else:
                        ranges.append(None)
                if ranges:
                    sl_new["ranges"] = ranges
                slices.append(sl_new)
        ws["slices"] = slices
        return True

    def _load_ws_cache(self, ws):
        """启动/新开视频时，先恢复自动保存状态，否则用合法转写缓存（秒回）。"""
        if self._load_ws_state(ws):
            return
        candidates = [transcript_cache_path(ws["path"], "medium"),
                      transcript_cache_path(ws["path"], "small")]
        cache = next((c for c in candidates if os.path.exists(c)), None)
        if not cache:
            return
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or data.get("version") not in (3, 4, 5):
                return
            if data.get("video") != os.path.abspath(ws["path"]):
                return
            segs = data.get("segments") or []
            if not segs:
                return
            prev = -1.0
            for seg in segs:
                if not isinstance(seg, dict) or not seg.get("text"):
                    return
                if not isinstance(seg.get("start"), (int, float)) or seg["start"] < prev:
                    return
                prev = seg["start"]
            if not cache_segments_plausible(segs, probe_duration(ws["path"])):
                return
            ws["segments"] = [{**seg, "text": to_simplified(seg.get("text") or "")} for seg in segs]
            ws["starts"] = [s["start"] for s in ws["segments"]]
            ws["checked"] = set()
            ws["check_order"] = []
            ws["slices"] = []
        except Exception:
            return

    def _restore_ws(self, idx):
        """把工作区 idx 恢复成当前界面。"""
        self._snapshot_current()
        ws = self.workspaces[idx]
        self._current_ws = idx
        self.video_path = ws["path"]
        self.video_duration = probe_duration(ws["path"])
        self.segments = ws["segments"]
        self.checked = set(ws["checked"])
        n = len(self.segments)
        self.check_order = [i for i in (ws.get("check_order") or [])
                            if isinstance(i, int) and 0 <= i < n]
        if not self.check_order:
            self.check_order = [i for i in sorted(self.checked)]
        self._starts = ws["starts"]
        self._rebuild_word_edges()
        self.slices = list(ws.get("slices") or [])
        self._current_slice = len(self.slices) - 1 if self.slices else -1
        self._refresh_slice_list()
        self.model.set_segments(ws["segments"])
        self.model.set_order(self.check_order)
        self.edit_filter.setText(ws.get("filter", ""))
        self._apply_filter()
        mname = ws.get("model_name", "")
        if mname in MODEL_SIZES:
            self.combo_model.setCurrentText(mname)
        self.pbar.setValue(0)
        dur_txt = f"（时长 {fmt_clock(self.video_duration)}）" if self.video_duration > 0 else ""
        self.lbl_status.setText(f"已加载：{os.path.basename(ws['path'])} {dur_txt}")
        if ws.get("segments") and not any(self._word_bounds(s) for s in ws["segments"][:5]):
            self.lbl_status.setText(self.lbl_status.text() + " · 旧版文稿无逐字边界，建议重新转写")
        self.stack.setCurrentWidget(self.work_page)
        self.step_bar.set_step(1, done_upto=1 if self.segments else 0)
        self._player_is_preview = False
        self._pending_seek_ms = None
        self._pending_play = False
        self._preview_path = None
        if self.player is not None:
            try:
                self.player.stop()
                self.player.setSource(QUrl.fromLocalFile(ws["path"]))
            except Exception as e:
                self.lbl_status.setText(f"预览加载失败：{e}")
        self._update_media_list()
        self._update_timeline()
        self._update_counts()
        self._refresh_old_hint()

    def _save_open_videos(self):
        try:
            cfg = {}
            try:
                with open(CONFIG_FILE, encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                pass
            cfg["open_videos"] = [ws["path"] for ws in self.workspaces]
            cfg["removed_videos"] = sorted(self._removed_videos or ())
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------- 转写 ----------
    def _try_cache(self, model_key, model_id):
        """有转写缓存则直接加载，返回 True。只认带版本号的合法缓存，防止坏数据。"""
        candidates = [transcript_cache_path(self.video_path, model_id),
                      transcript_cache_path(self.video_path, "small")]
        cache = next((c for c in candidates if os.path.exists(c)), None)
        if not cache:
            return False
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or data.get("version") not in (3, 4, 5):
                return False
            if data.get("video") != os.path.abspath(self.video_path):
                return False
            cached = data.get("segments") or []
            if not cached:
                return False
            # 基本合法性：每段有 start/end/text，且按时间大致递增
            prev = -1.0
            for seg in cached:
                if not isinstance(seg, dict):
                    return False
                st = seg.get("start")
                if not isinstance(st, (int, float)) or not seg.get("text"):
                    return False
                if st < prev:
                    return False
                prev = st
            # 合理性：长视频只有几段 → 判为坏缓存，强制重新转写
            if not cache_segments_plausible(cached, probe_duration(self.video_path)):
                return False
            cached = [{**seg, "text": to_simplified(seg.get("text") or "")} for seg in cached]
            self._on_segments_done(cached, cached=True)
            self.pbar.setValue(100)
            msg = f"已从缓存加载（{model_key}），共 {len(cached)} 段"
            if not any(self._word_bounds(s) for s in cached[:5]):
                msg += " · 旧版文稿无逐字边界，衔接可能不准，建议重新转写"
            self.lbl_status.setText(msg)
            self._refresh_old_hint()
            return True
        except Exception:
            return False

    def _retranscribe(self):
        """强制重新转写：清掉当前视频 medium/small 缓存再转。"""
        if not self.video_path or self._busy:
            return
        removed = 0
        for model_id in ("medium", "small"):
            try:
                c = transcript_cache_path(self.video_path, model_id)
                if os.path.exists(c):
                    os.remove(c)
                    removed += 1
            except Exception:
                pass
        if removed:
            self.lbl_status.setText(f"已清除 {removed} 条缓存，开始重新转写…")
        else:
            self.lbl_status.setText("没有缓存，直接转写…")
        # 文稿变了，旧 AI 总结作废
        self._clear_summary_cache()
        # 删除自动保存的旧状态，防止重新转写后旧文稿复活
        try:
            with open(WORKSPACES_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.pop(os.path.abspath(self.video_path), None)
                with open(WORKSPACES_FILE, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass
        self._start_transcribe()

    def _start_transcribe(self):
        if not self.video_path:
            QMessageBox.information(self, "提示", "请先打开一个视频文件")
            return
        if self._busy:
            return
        model_key = self.combo_model.currentText()
        model_id = MODEL_SIZES.get(model_key, "medium")
        self._cancelled = False
        self._trans_ws = self._current_ws

        # 先查缓存：同一视频+模型秒开
        if self._try_cache(model_key, model_id):
            return


        self._set_busy(True)
        self.pbar.setValue(0)
        self.lbl_status.setText("准备中…")
        self.step_bar.set_step(2, done_upto=0)
        self.t_thread = TranscribeThread(
            self.video_path, model_id, hf_endpoint=self.hf_endpoint, parent=None)
        self.t_thread.progress.connect(self._on_progress)
        self.t_thread.done.connect(self._on_segments_done)
        self.t_thread.error.connect(self._on_thread_error)
        self.t_thread.finished.connect(lambda: self._set_busy(False))
        self.t_thread.start()

    def _on_segments_done(self, segments, cached=False):
        # 结果写回发起转写的工作区
        if 0 <= self._trans_ws < len(self.workspaces):
            ws = self.workspaces[self._trans_ws]
            ws["segments"] = segments
            ws["checked"] = set()
            ws["check_order"] = []
            ws["starts"] = [s["start"] for s in segments]
            ws["slices"] = []   # 文稿重写，旧切片索引失效
        # 如果该工作区就是当前页，刷新界面
        if self._trans_ws == self._current_ws:
            self.segments = segments
            self.checked.clear()
            self.check_order.clear()
            self._starts = [s["start"] for s in segments]
            self._rebuild_word_edges()
            self.slices = []
            self._current_slice = -1
            self._refresh_slice_list()
            self.model.set_segments(segments)
            self._update_filter_label()
            self._update_counts()
            self._update_timeline()
            self.step_bar.set_step(3, done_upto=1)
        self.pbar.setValue(100)
        self._refresh_old_hint()
        self._persist_workspaces()
        if not cached:
            self.lbl_status.setText(f"转写完成，共 {len(segments)} 段")

    # ---------- AI 总结 ----------
    def _load_summary_cache(self):
        try:
            with open(summary_cache_path(self.video_path), encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return None
            if data.get("fingerprint") != summary_fingerprint(
                    self.segments, self.ai_settings.get("model", ""),
                    self.ai_settings.get("persona", "")):
                return None
            return data.get("summary") or None
        except Exception:
            return None

    def _save_summary_cache(self, summary):
        try:
            data = {
                "video": os.path.abspath(self.video_path),
                "model": self.ai_settings.get("model", ""),
                "fingerprint": summary_fingerprint(
                    self.segments, self.ai_settings.get("model", ""),
                    self.ai_settings.get("persona", "")),
                "summary": summary,
            }
            with open(summary_cache_path(self.video_path), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def _clear_summary_cache(self):
        try:
            p = summary_cache_path(self.video_path)
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

    def _open_settings(self, ai_tab=False):
        dlg = SettingsDialog(self)
        if ai_tab:
            dlg.tabs.setCurrentWidget(dlg.ai_panel)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.ai_settings = dlg.ai_panel.values()
            self._save_config()
            self._refresh_ai_model_btn()
            self.lbl_status.setText("AI 设置已保存")

    def _open_ai_settings(self):
        self._open_settings(ai_tab=True)

    def _refresh_ai_model_btn(self):
        m = self.ai_settings.get("model") or "deepseek-chat"
        short = m if len(m) <= 16 else m[:13] + "…"
        self.btn_ai_set.setText("模型: " + short)
        self.btn_ai_set.setToolTip("当前 AI 模型：" + m + "\n点击打开接入设置")

    def _summary_current(self):
        if self.s_thread is not None and self.s_thread.isRunning():
            return
        if not self.video_path or not self.segments:
            QMessageBox.information(self, "提示", "还没有文稿。请先打开视频并点「开始转写」。")
            return
        if self.t_thread is not None and self.t_thread.isRunning():
            QMessageBox.information(self, "提示", "转写进行中，请等转写完成后再总结。")
            return
        cached = self._load_summary_cache()
        if cached:
            self.lbl_status.setText("已加载 AI 总结缓存")
            self._show_summary(cached)
            return
        self._start_summary()

    def _force_regenerate_summary(self):
        self._clear_summary_cache()
        self._start_summary()

    def _regenerate_from(self, dlg):
        try:
            dlg.accept()
        except Exception:
            pass
        self._force_regenerate_summary()

    def _show_summary(self, text):
        dlg = SummaryDialog(self, text, on_regenerate=lambda: self._regenerate_from(dlg))
        dlg.exec()

    def _start_summary(self):
        if self.s_thread is not None and self.s_thread.isRunning():
            return
        if not (self.ai_settings.get("key") or ""):
            box = QMessageBox(self)
            box.setWindowTitle("需要配置 AI 接口")
            box.setText("AI 总结需要调用大模型接口（默认 DeepSeek，可换中转/自定义模型）。\n请先配置 API 地址 / Key / 模型名。")
            box.setStyleSheet(QSS)
            btn_go = box.addButton("去设置", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not btn_go:
                return
            self._open_ai_settings()
            if not (self.ai_settings.get("key") or ""):
                return
        self._summary_busy = True
        self.btn_summary.setEnabled(False)
        self.lbl_status.setText("正在整理文稿…")
        self.s_thread = SummaryThread(
            self.segments,
            self.ai_settings.get("base", ""),
            self.ai_settings.get("key", ""),
            self.ai_settings.get("model", "deepseek-chat"),
            persona=self.ai_settings.get("persona", ""),
            parent=None,
        )
        self.s_thread.progress.connect(lambda m: self.lbl_status.setText(m))
        self.s_thread.done.connect(self._on_summary_done)
        self.s_thread.error.connect(self._on_summary_error)
        self.s_thread.finished.connect(self._on_summary_finished)
        self.s_thread.start()

    def _on_summary_finished(self):
        self._summary_busy = False
        self.btn_summary.setEnabled(bool(self.segments))

    def _on_summary_done(self, summary):
        self._save_summary_cache(summary)
        self.lbl_status.setText("AI 总结完成")
        self._show_summary(summary)

    def _on_summary_error(self, msg):
        self.lbl_status.setText("AI 总结失败")
        box = QMessageBox(self)
        box.setWindowTitle("总结失败")
        box.setText(msg)
        box.setStyleSheet(QSS)
        box.exec()

    # ---------- 勾选 ----------
    def _edit_segment(self, orig):
        """双击段落文字就地改错字；改完同步进 SRT/导出和转写缓存。"""
        if not (0 <= orig < len(self.segments)):
            return
        seg = self.segments[orig]
        dlg = QDialog(self)
        dlg.setWindowTitle("修改转写文字")
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)
        info = QLabel(
            f"时间：{_fmt_ts(seg['start'])} · 修改后字幕/导出都会用新文字")
        info.setObjectName("hintLabel")
        lay.addWidget(info)
        ed = QPlainTextEdit(seg.get("text") or "")
        ed.setPlainText(seg.get("text") or "")
        lay.addWidget(ed)
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        dlg.setStyleSheet(QSS)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_text = ed.toPlainText().strip()
        if not new_text or new_text == seg.get("text"):
            return
        old_text = seg.get("text")
        self._apply_text(orig, new_text)
        self._push_undo({"type": "edit_text", "orig": orig, "old": old_text, "new": new_text})
        self.lbl_status.setText(f"已修改第 {orig + 1} 段文字（Cmd+Z 可撤销）")

    def _apply_text(self, orig, text):
        """写入段落文字并刷新界面；同步写回缓存与自动保存。"""
        if not (0 <= orig < len(self.segments)):
            return
        self.segments[orig]["text"] = text
        self.model._height_cache.clear()
        row = self.model.row_of(orig)
        if row >= 0:
            self.model.dataChanged.emit(
                self.model.index(row), self.model.index(row))
        self._persist_segments_cache()
        self._schedule_persist()

    def _persist_segments_cache(self):
        """把当前文稿写回转写缓存（改字/调切点后保持持久）。"""
        try:
            model_id = MODEL_SIZES.get(self.combo_model.currentText(), "medium")
            with open(transcript_cache_path(self.video_path, model_id),
                      "w", encoding="utf-8") as f:
                json.dump({
                    "version": 4,
                    "video": os.path.abspath(self.video_path),
                    "model": model_id,
                    "language": "zh",
                    "segments": self.segments,
                }, f, ensure_ascii=False)
        except Exception:
            pass

    def _exit_slice_mode(self):
        """回到勾选模式：预览/导出跟随勾选（编号顺序），不再用旧切片。"""
        if self._current_slice >= 0:
            self._current_slice = -1
            self.slice_list.blockSignals(True)
            self.slice_list.setCurrentRow(-1)
            self.slice_list.blockSignals(False)

    def _set_toggle(self, orig):
        if orig in self.checked:
            self.checked.discard(orig)
            if orig in self.check_order:
                self.check_order.remove(orig)
            self.segments[orig]["_checked"] = False
        else:
            self.checked.add(orig)
            if orig not in self.check_order:
                self.check_order.append(orig)
            self.segments[orig]["_checked"] = True
        # 勾选即回到勾选模式，避免旧切片抢走预览
        self._exit_slice_mode()
        self.model.set_order(self.check_order)
        self._update_counts()
        self._refresh_timeline_checks()

    def _sync_checked_flags(self):
        for i, seg in enumerate(self.segments):
            seg["_checked"] = i in self.checked

    def _toggle_orig(self, orig):
        self._set_toggle(orig)
        self._push_undo({"type": "toggle", "orig": orig})
        self._schedule_persist()

    def _check_all(self):
        prev = set(self.checked)
        target = list(self.model.visible)
        self.checked = set(target)
        self.check_order = list(target)
        self._sync_checked_flags()
        self._exit_slice_mode()
        self.model.set_order(self.check_order)
        self._update_counts()
        self._refresh_timeline_checks()
        self._push_undo({"type": "check_all", "prev": prev, "target": target})
        self._schedule_persist()

    def _clear_checks(self):
        prev = set(self.checked)
        self.checked.clear()
        self.check_order.clear()
        self._sync_checked_flags()
        self._exit_slice_mode()
        self.model.set_order(self.check_order)
        self._update_counts()
        self._refresh_timeline_checks()
        self._push_undo({"type": "clear", "prev": prev})
        self._schedule_persist()

    # ---------- 筛选 ----------
    def _on_filter_changed(self, _text):
        if not hasattr(self, "_filter_timer"):
            self._filter_timer = QTimer(self)
            self._filter_timer.setSingleShot(True)
            self._filter_timer.setInterval(300)
            self._filter_timer.timeout.connect(self._apply_filter)
        self._filter_timer.start()

    def _apply_filter(self):
        self.model.set_filter(self.edit_filter.text())
        self._update_filter_label()
        self._update_counts()

    def _update_filter_label(self):
        kw = self.edit_filter.text().strip()
        total = len(self.segments)
        if kw:
            self.lbl_count.setText(f"匹配 {self.model.rowCount()} / 共 {total} 段")
        else:
            self.lbl_count.setText(f"共 {total} 段")

    # ---------- 切片队列 ----------
    def _word_bounds(self, seg):
        """段的逐字边界 (第一个字开始, 最后一个字结束)；没有逐字时间戳返回 None。"""
        words = seg.get("words") or []
        if not words:
            return None
        try:
            fs = float(words[0][0])
            le = float(words[-1][1])
        except (TypeError, ValueError, IndexError):
            return None
        if le <= fs:
            return None
        return (fs, le)

    def _has_word_bounds(self):
        """当前文稿是否带逐字/精确边界（旧版转写没有）。"""
        return any(self._word_bounds(s) or s.get("precise")
                   for s in (self.segments or [])[:8])

    def _refresh_old_hint(self):
        """旧版文稿（无逐字时间戳）时把「重新转写」按钮点亮提醒。"""
        if not hasattr(self, "btn_retrans"):
            return
        if self.segments and not self._has_word_bounds():
            self.btn_retrans.setText("重新转写（旧稿切点不准）")
            self.btn_retrans.setObjectName("btnWarn")
            self.btn_retrans.setToolTip("当前文稿是旧版转写，没有逐字时间戳。点此重新转写，切点才会精确吸附到字词边界")
        else:
            self.btn_retrans.setText("重新转写")
            self.btn_retrans.setObjectName("btnGhost")
            self.btn_retrans.setToolTip("忽略缓存，强制重新识别当前视频")
        st = self.btn_retrans.style()
        st.unpolish(self.btn_retrans)
        st.polish(self.btn_retrans)

    def _bounded_pick(self, i):
        """单个段索引 → 导出区间。

        有逐字时间戳时：起点=本段第一个字的开始，终点=本段最后一个字的结束，
        再用相邻段的字边界卡死，绝不把上一句尾巴/下一句开头剪进来；
        没有逐字时间戳（旧版缓存）才退回旧的 0.3 秒缓冲。"""
        seg = self.segments[i]
        wb = self._word_bounds(seg)
        if seg.get("precise"):
            s, e = float(seg["start"]), float(seg["end"])
        elif wb:
            s, e = wb
        else:
            s = max(0.0, seg["start"] - 0.3)
            e = seg["end"] + 0.3
        if i > 0:
            prev = self.segments[i - 1]
            pwb = self._word_bounds(prev)
            prev_end = pwb[1] if pwb else (
                float(prev["end"]) if prev.get("precise") else prev["end"])
            if s < prev_end:
                s = prev_end
        if i + 1 < len(self.segments):
            nxt = self.segments[i + 1]
            nwb = self._word_bounds(nxt)
            next_start = nwb[0] if nwb else (
                float(nxt["start"]) if nxt.get("precise") else nxt["start"])
            if e > next_start:
                e = next_start
        return (s, e) if e > s else (seg["start"], seg["end"])

    def _slice_picks(self, sl):
        """把一条切片的段落组转成导出区间（组内合并，组间保持独立拼接）。

        0.3 秒缓冲只用于防裁剪毛边，但硬边界是相邻句子的边界：
        段尾绝不越过下一句开头，段首绝不越过上一句结尾，避免带入多余的话。
        """
        picks = []
        ranges = sl.get("ranges") or []
        for gi, g in enumerate(sl.get("pieces") or []):
            if not g:
                continue
            # 手动微调过的起止时间优先（ranges[gi] = [s, e]）
            if gi < len(ranges) and ranges[gi] and len(ranges[gi]) == 2:
                try:
                    rs, re_ = float(ranges[gi][0]), float(ranges[gi][1])
                except (TypeError, ValueError):
                    rs = re_ = None
                if rs is not None and re_ is not None and re_ > rs:
                    picks.append((rs, re_))
                    continue
            s, e = self._bounded_pick(g[0])
            # 组内多句：尾边界看组最后一句
            if len(g) > 1:
                _s, e = self._bounded_pick(g[-1])
            picks.append((s, e))
        return picks

    def _slice_duration(self, sl):
        return sum(max(0.0, e - s) for s, e in self._slice_picks(sl))

    def _current_pickable(self):
        """当前有没有可预览/导出的内容（当前切片优先，否则看勾选）。"""
        if self.slices and 0 <= self._current_slice < len(self.slices):
            return bool(self._slice_picks(self.slices[self._current_slice]))
        return bool(self.checked)

    def _add_slice_from_checked(self):
        if not self.video_path or not self.segments:
            QMessageBox.information(self, "提示", "请先打开视频并完成转写。")
            return
        if not self.checked:
            QMessageBox.information(
                self, "提示",
                "请先在文稿里勾选段落，再点「加入切片」。\n"
                "勾选多段会按你点击的先后顺序拼接：相邻勾选合并成一段，不挨着的各自成段（跳剪）。\n"
                "生成后可用「调整顺序」再微调片段先后。")
            return
        # 按用户勾选顺序拼接（可自由组合跨时间段片段），相邻勾选自动合并成一段
        order = [i for i in self.check_order if i in self.checked]
        if not order:
            order = [i for i in range(len(self.segments)) if i in self.checked]
        groups = []
        cur = []
        for i in order:
            if cur and i != cur[-1] + 1:
                groups.append(cur)
                cur = []
            cur.append(i)
        if cur:
            groups.append(cur)
        if not groups:
            return
        sl = {
            "pieces": groups,
            "title": (self.segments[groups[0][0]].get("text") or "").strip()[:18],
        }
        self.slices.append(sl)
        self._current_slice = len(self.slices) - 1
        # 清空勾选，方便继续选下一组
        self.checked.clear()
        self.check_order.clear()
        self._sync_checked_flags()
        self.model.set_order(self.check_order)
        self._refresh_slice_list()
        self._refresh_timeline_checks()
        self._schedule_persist()
        self.lbl_status.setText(f"已生成切片 {len(self.slices)}（{len(groups)} 段拼接）")

    def _remove_current_slice(self):
        if not (0 <= self._current_slice < len(self.slices)):
            return
        del self.slices[self._current_slice]
        if self._current_slice >= len(self.slices):
            self._current_slice = len(self.slices) - 1
        self._refresh_slice_list()
        self._schedule_persist()
        self.lbl_status.setText("已删除当前切片")

    def _clear_slices(self):
        if not self.slices:
            return
        self.slices.clear()
        self._current_slice = -1
        self._refresh_slice_list()
        self._schedule_persist()
        self.lbl_status.setText("已清空切片队列")

    def _refresh_slice_list(self):
        self.slice_list.blockSignals(True)
        self.slice_list.clear()
        for i, sl in enumerate(self.slices):
            dur = self._slice_duration(sl)
            n_segs = sum(len(g) for g in sl.get("pieces") or [])
            self.slice_list.addItem(
                f"切片{i + 1} · {len(sl.get('pieces') or [])} 段({n_segs}句) · {fmt_clock(dur)} · {sl.get('title') or ''}")
        if 0 <= self._current_slice < len(self.slices):
            self.slice_list.setCurrentRow(self._current_slice)
        self.slice_list.blockSignals(False)
        self.lbl_slice_count.setText(f"{len(self.slices)} 条")
        self._update_counts()

    def _on_slice_selected(self, row):
        self._current_slice = row
        self._update_counts()

    # ---------- 计数 ----------
    def _update_counts(self):
        total = len(self.segments)
        if self.slices and 0 <= self._current_slice < len(self.slices):
            sl = self.slices[self._current_slice]
            picks = self._slice_picks(sl)
            secs = self._smart_duration(picks)
            n_segs = sum(len(g) for g in sl.get("pieces") or [])
            self.lbl_pick.setText(
                f"切片 {self._current_slice + 1} · {len(sl.get('pieces') or [])} 段({n_segs}句) · 预计 {fmt_clock(secs)} · 共 {total} 段")
            self.btn_export.setEnabled(bool(picks) and not self._busy)
            self.btn_preview.setEnabled(bool(picks) and not self._busy)
        else:
            picked = len(self.checked)
            secs = self._smart_duration(
                [self._bounded_pick(i) for i in self._checked_order()])
            secs_txt = fmt_clock(secs) if picked else "--"
            self.lbl_pick.setText(f"已选 {picked} 段 · 共 {total} 段 · 预计成片 {secs_txt}")
            self.btn_export.setEnabled(picked > 0 and not self._busy)
            self.btn_preview.setEnabled(picked > 0 and not self._busy)
        self.btn_all.setEnabled(total > 0 and not self._busy)
        self.btn_clear.setEnabled(total > 0 and not self._busy)
        self.btn_summary.setEnabled(total > 0 and not self._summary_busy)
        self.btn_add_slice.setEnabled(total > 0 and not self._busy)
        self.btn_del_slice.setEnabled(bool(self.slices) and not self._busy)
        self.btn_clear_slices.setEnabled(bool(self.slices) and not self._busy)

    # ---------- 预览 ----------
    def _toggle_play(self):
        if self.player is None:
            return
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _on_media_status(self, status):
        from PyQt6.QtMultimedia import QMediaPlayer
        # 媒体加载完成/缓冲完成 → 此时 setPosition 才真正有效
        if status in (QMediaPlayer.MediaStatus.LoadedMedia,
                      QMediaPlayer.MediaStatus.BufferedMedia):
            self._apply_pending_seek()

    def _apply_pending_seek(self):
        """媒体就绪后真正执行跳转（修复：之前只写状态、seek 永远不生效）。"""
        if self.player is None or self._pending_seek_ms is None:
            return False
        target = self._pending_seek_ms
        try:
            self.player.setPosition(target)
        except Exception:
            return False
        print(f"[qiepiantai] seek -> {target / 1000.0:.1f}s", flush=True)
        self._pending_seek_ms = None
        if self._pending_play:
            self._pending_play = False
            try:
                self.player.play()
            except Exception:
                pass
        self._seek_retries = 0
        return True

    def _on_playback_state(self, state):
        from PyQt6.QtMultimedia import QMediaPlayer
        self.btn_play.setText("⏸" if state == QMediaPlayer.PlaybackState.PlayingState else "▶")

    def _on_duration(self, ms):
        self.seek.setRange(0, int(ms))
        self._update_time_label()

    def _on_player_duration(self, ms):
        # 播放器探测到的时长补进 video_duration（比如 PyAV/ffmpeg 都失败时）
        if ms > 0 and self.video_duration <= 0:
            self.video_duration = ms / 1000.0
            self.lbl_status.setText(f"已加载：{os.path.basename(self.video_path)}（时长 {fmt_clock(self.video_duration)}）")

    def _on_position(self, ms):
        if not self.seek.isSliderDown():
            v = int(ms)
            if v != self.seek.value():
                self.seek.setValue(v)
        self._update_time_label()
        self._update_active_segment(ms)
        if hasattr(self, "timeline"):
            self.timeline.set_position(ms / 1000.0)

    def _seek_to_slider(self):
        if self.player is not None:
            self.player.setPosition(self.seek.value())

    def _update_time_label(self):
        pos = self.player.position() if self.player else 0
        dur = self.player.duration() if self.player else 0
        txt = f"{fmt_clock(pos / 1000)} / {fmt_clock(dur / 1000)}"
        # 每秒最多变 1 次文本；播放中 positionChanged 每帧都来，别每帧都重建/刷新控件
        if getattr(self, "_last_time_label", None) != txt:
            self._last_time_label = txt
            self.lbl_time.setText(txt)

    def _update_active_segment(self, ms):
        if not self.segments:
            return
        sec = ms / 1000.0
        i = bisect_right(self._starts, sec) - 1
        orig = i if 0 <= i < len(self.segments) else -1
        # 只高亮当前句，不做任何自动滚动（用户手动浏览不受打扰）
        self.model.set_active(orig)

    PREVIEW_PREROLL = 1.0   # 点击段落后往前多滚 1 秒，抵消起播延迟

    def _jump_to_seg(self, orig):
        if self.player is None or not (0 <= orig < len(self.segments)):
            return
        seg = self.segments[orig]
        target = max(0.0, seg["start"] - self.PREVIEW_PREROLL)
        try:
            # 如果播放器还在播预览文件，先切回源视频，等加载完成再跳转
            if self._player_is_preview:
                self._player_is_preview = False
                self.player.stop()
                self.player.setSource(QUrl.fromLocalFile(self.video_path))
                self._pending_seek_ms = int(target * 1000)
                self._pending_play = True
                self._seek_retries = 0
                return
            # 先 seek，等播放位置真正到位再播放，避免字幕高亮比画面快几秒
            self.player.setPosition(int(target * 1000))
            self._pending_seek_ms = int(target * 1000)
            self._pending_play = True
            self._seek_retries = 0
            QTimer.singleShot(150, self._play_after_seek)
        except Exception as e:
            self.lbl_status.setText(f"预览失败：{e}")

    def _play_after_seek(self):
        """seek 到位后再播放：媒体有时长就立刻跳转，防止大文件加载慢时从 0 开始播。"""
        if self._pending_seek_ms is None or self.player is None:
            return
        # 媒体已就绪（有时长）→ 直接跳转
        if self.player.duration() > 0:
            self._apply_pending_seek()
            return
        # 还没加载完（大文件可能几秒~十几秒）→ 继续等，最多 30 秒
        self._seek_retries += 1
        if self._seek_retries >= 200:
            self._apply_pending_seek()
            return
        QTimer.singleShot(150, self._play_after_seek)

    # ---------- 导出 ----------
    def _scale_arg(self, res):
        return {"1080P": "-2:1080", "720P": "-2:720"}.get(res)

    def _export_thread_args(self, preview=False):
        if preview:
            # 预览：低清快速档（≤540p、30fps、快速压缩、不响度归一），只看内容与顺序
            return {
                "fast_mode": False,
                "loudnorm": False,
                "preview": True,
                "fps": 30,
                "crf": 26,
                "scale": "-2:min(540\\,ih)",
                "ab": "128k",
            }
        es = self.export_settings
        return {
            "fast_mode": False,
            "loudnorm": self.chk_loud.isChecked(),
            "preview": False,
            "fps": es["fps"],
            "crf": es["crf"],
            "scale": self._scale_arg(es["resolution"]),
            "ab": es["audio_bitrate"],
        }

    def _checked_order(self):
        """勾选模式下按用户点击先后返回段落索引（兜底：按时间序）。"""
        order = [i for i in self.check_order if i in self.checked]
        if not order:
            order = [i for i in range(len(self.segments)) if i in self.checked]
        return order

    def _build_picks(self):
        if self.slices and 0 <= self._current_slice < len(self.slices):
            # 切片模式：组内一段，组间跳剪（不合并，保持用户选定的拼接顺序）
            return self._slice_picks(self.slices[self._current_slice])
        # 每一句独立成段，严格按编号（点击顺序）拼接，不自动合并
        return [self._bounded_pick(i) for i in self._checked_order()]

    def _smart_pieces(self, picks):
        """精确音频区间 → 带画面停顿缓冲的成片区间（音画分离）。"""
        try:
            return build_smart_pieces(picks, self.segments, self.video_duration,
                                      edges=self._word_edges_cache)
        except Exception:
            return [(float(s), float(e), float(s), float(e), 0.0, 0.0)
                    for s, e in picks]

    def _smart_duration(self, picks):
        """智能衔接后的预计成片时长（多段含停顿缓冲与叠化，单段=精确时长）。"""
        try:
            pieces = build_smart_pieces(picks, self.segments, self.video_duration,
                                        edges=self._word_edges_cache)
            if not pieces:
                return 0.0
            starts, _ = smart_timeline(pieces)
            return starts[-1] + (pieces[-1][3] - pieces[-1][2])
        except Exception:
            return sum(max(0.0, e - s) for s, e in picks)

    def _preview_export(self):
        if not self.video_path or not self._current_pickable() or self._busy:
            return
        picks = self._build_picks()
        smart = self._smart_pieces(picks)
        self._cancelled = False
        self._set_busy(True)
        self.pbar.setValue(0)
        self.lbl_status.setText("正在生成预览…")
        self.e_thread = ExportThread(
            self.video_path, picks, self.out_dir,
            parent=None, smart_pieces=smart,
            **self._export_thread_args(preview=True))
        self.e_thread.progress.connect(self._on_progress)
        self.e_thread.finished_ok.connect(self._on_previewed)
        self.e_thread.error.connect(self._on_thread_error)
        self.e_thread.finished.connect(lambda: self._set_busy(False))
        self.e_thread.start()

    def _on_previewed(self, path, _cover_path=""):
        self._preview_path = path
        self.lbl_status.setText("预览已生成，已弹出预览窗口（低清快速版，导出才是最终画质）")
        self._player_is_preview = False
        self._pending_seek_ms = None
        self._pending_play = False
        if self.preview_dlg is not None:
            try:
                self.preview_dlg.close()
                self.preview_dlg.deleteLater()
            except Exception:
                pass
        # 打开预览窗口时自动暂停主页播放器，避免两个窗口同时出声
        if self.player is not None and self.player.isPlaying():
            try:
                self.player.pause()
            except Exception:
                pass
        try:
            self.preview_dlg = PreviewDialog(self, path)
            self.preview_dlg.show()
            self.preview_dlg.raise_()
            self.preview_dlg.activateWindow()
        except Exception as e:
            self.lbl_status.setText(f"预览窗口打开失败：{e}")

    def _export(self):
        if not self.video_path or not self._current_pickable() or self._busy:
            return
        picks = self._build_picks()
        smart = self._smart_pieces(picks)
        total_sec = self._smart_duration(picks)
        dlg_settings = dict(self.export_settings)
        if self.slices and 0 <= self._current_slice < len(self.slices):
            sl = self.slices[self._current_slice]
            n_parts = len(sl.get("pieces") or [])
            dlg_settings["file_name"] = (
                f"切片{self._current_slice + 1}_" + datetime.now().strftime("%m%d_%H%M%S") + ".mp4")
        else:
            n_parts = len(self.checked)
        dlg = ExportDialog(self, dlg_settings, n_parts, total_sec)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        if vals.get("out_dir") and os.path.isdir(vals["out_dir"]):
            self.out_dir = vals["out_dir"]
            self._update_out_label()
        self.export_settings.update({
            "resolution": vals["resolution"], "fps": vals["fps"],
            "quality": vals["quality"], "crf": vals["crf"],
            "audio_bitrate": vals["audio_bitrate"],
            "file_name": vals["file_name"], "out_dir": self.out_dir,
        })
        self.chk_fast.setChecked(vals["fast"])
        self.chk_srt.setChecked(vals["srt"])
        self.chk_loud.setChecked(vals["loud"])
        self.chk_cover.setChecked(vals["cover"])
        self._save_config()

        self._cancelled = False
        self._set_busy(True)
        self.pbar.setValue(0)
        self.lbl_status.setText("导出准备中…")
        self.e_thread = ExportThread(
            self.video_path, picks, self.out_dir,
            fast_mode=self.chk_fast.isChecked(),
            loudnorm=self.chk_loud.isChecked(),
            fps=self.export_settings["fps"], crf=self.export_settings["crf"],
            scale=self._scale_arg(self.export_settings["resolution"]),
            ab=self.export_settings["audio_bitrate"],
            cover=self.chk_cover.isChecked(),
            smart_pieces=smart if not self.chk_fast.isChecked() else None,
            parent=None)
        self.e_thread.progress.connect(self._on_progress)
        self.e_thread.finished_ok.connect(self._on_exported)
        self.e_thread.error.connect(self._on_thread_error)
        self.e_thread.finished.connect(lambda: self._set_busy(False))
        self.e_thread.start()

    def _slice_srt_subs(self, sl):
        """切片模式字幕：按智能衔接后的导出时间轴重映射每句。"""
        subs = []
        picks = self._slice_picks(sl)
        if not picks:
            return subs
        pieces = self._smart_pieces(picks)
        starts, _ = smart_timeline(pieces)
        groups = sl.get("pieces") or []
        for k, g in enumerate(groups):
            if not g or k >= len(pieces):
                continue
            _as, ae, _vs, _ve, hh, _ht = pieces[k]
            base = starts[k] + hh
            g_start = self.segments[g[0]]["start"]
            g_end = self.segments[g[-1]]["end"]
            span = min(g_end - g_start, ae - _as)
            for i in g:
                seg = self.segments[i]
                out_s = base + max(0.0, seg["start"] - g_start)
                out_e = base + min(span, seg["end"] - g_start)
                out_s = max(base, out_s)
                out_e = min(base + span, out_e)
                if out_e <= out_s:
                    continue
                text = (seg.get("text") or "").strip()
                if text:
                    subs.append((out_s, out_e, text))
        return subs

    def _write_srt(self, out_path):
        """把段落字幕按导出时间轴重映射，写到成片同目录 .srt。"""
        def _ts(t):
            ms = int(round(t * 1000))
            h, rem = divmod(ms, 3600000)
            m, rem = divmod(rem, 60000)
            s, ms2 = divmod(rem, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms2:03d}"

        if self.slices and 0 <= self._current_slice < len(self.slices):
            subs = self._slice_srt_subs(self.slices[self._current_slice])
            try:
                with open(out_path + ".srt", "w", encoding="utf-8") as f:
                    for k, (os_, oe, txt) in enumerate(subs, 1):
                        f.write(f"{k}\n{_ts(os_)} --> {_ts(oe)}\n{txt}\n\n")
            except Exception:
                pass
            return

        # 带缓冲的原始区间 + 导出片段（与导出逻辑一致：每句独立、顺序=点击顺序）
        raw = []
        for i in self._checked_order():
            rs, re_ = self._bounded_pick(i)
            raw.append((i, rs, re_))
        picks = [(s, e) for _, s, e in raw]
        pieces = self._smart_pieces(picks)
        starts, _ = smart_timeline(pieces)

        subs = []
        for i, rs, re_ in raw:
            # 找到包含该段的合并片段
            idx = next((k for k, (ps, pe) in enumerate(picks) if ps <= rs < pe), None)
            if idx is None or idx >= len(pieces):
                continue
            seg = self.segments[i]
            as_, ae, _vs, _ve, hh, _ht = pieces[idx]
            off = starts[idx] + hh + max(0.0, rs - as_)
            span = min(re_ - rs, ae - as_)
            out_s = off + max(0.0, seg["start"] - rs)
            out_e = off + min(span, seg["end"] - rs)
            out_s = max(off, out_s)
            out_e = min(off + span, out_e)
            if out_e <= out_s:
                continue
            text = (seg.get("text") or "").strip()
            if not text:
                continue
            subs.append((out_s, out_e, text))

        subs.sort()
        srt_path = os.path.splitext(out_path)[0] + ".srt"
        with open(srt_path, "w", encoding="utf-8") as f:
            for n, (a, b, t) in enumerate(subs, 1):
                f.write(f"{n}\n{_ts(a)} --> {_ts(b)}\n{t}\n\n")
        return srt_path

    def _on_exported(self, out_path, cover_path=""):
        self.pbar.setValue(100)
        self.lbl_status.setText("导出完成")
        self.step_bar.set_step(3, done_upto=2)
        srt_path = None
        if self.chk_srt.isChecked():
            try:
                srt_path = self._write_srt(out_path)
            except Exception as e:
                srt_path = None
                self.lbl_status.setText(f"SRT 导出失败：{e}")
        box = QMessageBox(self)
        box.setWindowTitle("导出成功")
        text = f"已生成：\n{out_path}"
        if srt_path:
            text += f"\n\n字幕文件：\n{srt_path}"
        if cover_path:
            text += f"\n\n封面图：\n{cover_path}"
        box.setText(text)
        box.setStyleSheet(QSS)
        open_btn = box.addButton("在访达中显示", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == open_btn:
            try:
                subprocess.Popen(["open", "-R", out_path])
            except Exception:
                pass

    # ---------- 通用 ----------
    def _set_busy(self, busy):
        self._busy = busy
        self._cancelled = False
        self.btn_trans.setEnabled(not busy)
        self.btn_dir.setEnabled(not busy)
        self.combo_model.setEnabled(not busy)
        self.btn_cancel.setEnabled(busy)
        self._update_counts()

    def _cancel_current(self):
        if self._busy:
            self._cancelled = True
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("正在取消…（ffmpeg 立即终止；转写会在当前句结束后停止）")
            for t in (self.t_thread, self.e_thread, self.s_thread):
                if t is not None and t.isRunning():
                    t.requestInterruption()

    def _on_progress(self, p, msg):
        if self._cancelled:
            return
        self.pbar.setValue(p)
        self.lbl_status.setText(msg)

    def _on_thread_error(self, msg):
        self.lbl_status.setText("出错了")
        self.pbar.setValue(0)
        box = QMessageBox(self)
        box.setWindowTitle("出错了")
        box.setText(msg)
        box.setStyleSheet(QSS)
        box.exec()

    def _choose_out_dir(self):
        d = QFileDialog.getExistingDirectory(
            self, "选择导出文件夹", self.out_dir or os.path.expanduser("~/Desktop"))
        if d:
            self.out_dir = d
            self._update_out_label()
            self._save_config()

    def _update_out_label(self):
        self.lbl_out.setText(f"导出到：{self.out_dir}")

    def _show_help(self):
        QMessageBox.information(
            self, "怎么用",
            "1. 把直播录播拖进窗口，或点「打开视频」\n"
            "2. 点「开始转写」（内置均衡识别模型，全程本地处理）\n"
            "3. 点击任一段即可从该处预览播放；点勾选框选中\n"
            "4. 勾选要保留的段落（支持筛选、全选、空格键）\n"
            "5. 点「AI 总结」→ 快速了解整场直播讲了什么（需配置 AI 接口）\n"
            "6. 点「合并导出成片」→ 自动拼成一条视频导出\n\n"
            "快捷键：空格 = 播放/暂停；焦点在段落上按空格 = 勾选/取消\n"
            "提示：全程本地处理，素材不上传；转写结果自动缓存，重复打开秒进。",
        )

    def closeEvent(self, e):
        self._snapshot_current()
        self._save_open_videos()
        self._save_config()
        self._persist_workspaces()
        if self.preview_dlg is not None:
            try:
                self.preview_dlg.close()
            except Exception:
                pass
        for t in (self.t_thread, self.e_thread):
            if t is not None and t.isRunning():
                t.requestInterruption()
                if not t.wait(3000):
                    try:
                        t.terminate()
                        t.wait(500)
                    except Exception:
                        pass
        e.accept()


def _slicer_single_instance():
    """单实例保护：已有切片台在运行就直接退出（高能榜跳转由那个实例接收）"""
    lock = os.path.join(os.path.expanduser("~"), ".qiepiantai", "slicer", "instance.pid")
    try:
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        if os.path.exists(lock):
            try:
                pid = int(open(lock, encoding="utf-8").read().strip() or "0")
                if pid > 0:
                    os.kill(pid, 0)
                    return False
            except (ProcessLookupError, PermissionError, ValueError, OSError):
                pass
        with open(lock, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except Exception:
        return True


def main():
    if not _slicer_single_instance():
        print("切片台已在运行，本进程退出", flush=True)
        return
    app = QApplication(sys.argv)
    app.setApplicationName("切片台")
    app.setApplicationDisplayName("切片台")
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    win = MainWindow()
    # 窗口适配屏幕并居中，防止底部时间轴/导出栏被屏幕或 Dock 挡住
    try:
        scr = QApplication.primaryScreen().availableGeometry()
        win.resize(min(1280, scr.width()), min(760, scr.height() - 40))
        win.move(scr.x() + max(0, (scr.width() - win.width()) // 2),
                 scr.y() + max(0, (scr.height() - win.height()) // 2))
    except Exception:
        pass
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
