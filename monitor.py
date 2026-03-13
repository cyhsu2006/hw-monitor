#!/usr/bin/env python3
"""
Hardware Monitor - Desktop System Tray Widget
即時監控 GPU / CPU / RAM 狀態
"""

import subprocess
import sys
import urllib.request
import json
import psutil

try:
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QPixmap, QIcon
    from PyQt6.QtWidgets import (
        QApplication, QSystemTrayIcon, QMenu, QWidget,
        QVBoxLayout, QHBoxLayout, QLabel, QFrame
    )
except ImportError:
    print("Missing: pip3 install PyQt6 --break-system-packages")
    sys.exit(1)

REFRESH_MS = 2000  # 2 秒更新一次


def get_gpu_stats():
    """用 nvidia-smi 取得每張 GPU 狀態。"""
    try:
        out = subprocess.check_output([
            "nvidia-smi",
            "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
            "--format=csv,noheader,nounits"
        ], text=True, timeout=5)
        def safe_float(v, default=0.0):
            try:
                return float(v)
            except (ValueError, TypeError):
                return default

        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            name, util, mem_used, mem_total, temp, power = parts
            gpus.append({
                "name": name.replace("NVIDIA ", ""),
                "util": safe_float(util),
                "mem_used": safe_float(mem_used),
                "mem_total": safe_float(mem_total),
                "temp": safe_float(temp),
                "power": safe_float(power),
            })
        return gpus
    except Exception:
        return []


def get_ollama_status():
    """查詢 Ollama 正在運行的模型。"""
    try:
        req = urllib.request.urlopen("http://localhost:11434/api/ps", timeout=2)
        data = json.loads(req.read())
        models = []
        for m in data.get("models", []):
            name = m.get("name", "")
            vram = m.get("size_vram", 0) / 1024**3
            ram = (m.get("size", 0) - m.get("size_vram", 0)) / 1024**3
            models.append({"name": name, "vram": vram, "ram": ram})
        return models
    except Exception:
        return None  # None = Ollama 未運行


def pct_color(pct):
    if pct >= 90:
        return "#e05252"
    elif pct >= 70:
        return "#e08c32"
    elif pct >= 50:
        return "#d4c022"
    return "#52c05a"


def bar_html(label, pct, suffix=""):
    color = pct_color(pct)
    return (
        f'<span style="color:#aaa">{label}</span> '
        f'<span style="color:{color};font-weight:bold">{pct:.0f}%</span>'
        f'<span style="color:#777"> {suffix}</span>'
    )


class HWMonitorWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Hardware Monitor")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(280)

        self._drag_pos = None
        self._build_ui()
        self._refresh()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(REFRESH_MS)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._frame = QFrame()
        self._frame.setStyleSheet("""
            QFrame {
                background: rgba(20, 22, 30, 220);
                border-radius: 10px;
                border: 1px solid rgba(255,255,255,30);
            }
        """)
        inner = QVBoxLayout(self._frame)
        inner.setContentsMargins(14, 10, 14, 12)
        inner.setSpacing(5)

        # 標題列（含關閉按鈕）
        title_row = QHBoxLayout()
        title = QLabel("⚙ Hardware Monitor")
        title.setStyleSheet("color:#ccc; font-size:17px; font-weight:bold; border:none;")
        close_btn = QLabel("✕")
        close_btn.setStyleSheet(
            "color:#888; font-size:17px; border:none; padding:0 2px;"
        )
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.mousePressEvent = lambda e: QApplication.instance().quit()
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(close_btn)
        inner.addLayout(title_row)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: rgba(255,255,255,30); border:none; background:rgba(255,255,255,30); max-height:1px;")
        inner.addWidget(sep)

        self._labels = {}
        for key in ["cpu", "ram", "gpu0", "gpu0_mem", "gpu0_temp", "gpu1", "gpu1_mem", "gpu1_temp"]:
            lbl = QLabel()
            lbl.setStyleSheet("color:#ddd; font-size:17px; border:none;")
            lbl.setTextFormat(Qt.TextFormat.RichText)
            inner.addWidget(lbl)
            self._labels[key] = lbl

        # 分隔線 + 本地模型區塊
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet("color: rgba(255,255,255,30); border:none; background:rgba(255,255,255,30); max-height:1px;")
        inner.addWidget(sep2)

        model_title = QLabel("🤖 Local Models")
        model_title.setStyleSheet("color:#ccc; font-size:15px; font-weight:bold; border:none;")
        inner.addWidget(model_title)

        self._model_labels = []
        for _ in range(4):  # 最多顯示 4 個模型
            lbl = QLabel()
            lbl.setStyleSheet("color:#ddd; font-size:15px; border:none;")
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.hide()
            inner.addWidget(lbl)
            self._model_labels.append(lbl)

        self._no_model_lbl = QLabel('<span style="color:#555">No model running</span>')
        self._no_model_lbl.setStyleSheet("font-size:15px; border:none;")
        self._no_model_lbl.setTextFormat(Qt.TextFormat.RichText)
        inner.addWidget(self._no_model_lbl)

        outer.addWidget(self._frame)

    def _refresh(self):
        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory()
        ram_pct = ram.percent
        ram_used = ram.used / 1024**3
        ram_total = ram.total / 1024**3

        self._labels["cpu"].setText(bar_html("CPU", cpu))
        self._labels["ram"].setText(
            bar_html("RAM", ram_pct, f"{ram_used:.1f}/{ram_total:.0f} GB")
        )

        gpus = get_gpu_stats()
        for i, g in enumerate(gpus[:2]):
            key = f"gpu{i}"
            self._labels[key].setText(
                bar_html(f"GPU{i}", g["util"], g["name"])
            )
            if g["mem_total"] > 0:
                mem_pct = g["mem_used"] / g["mem_total"] * 100
                mem_suffix = f'{g["mem_used"]/1024:.1f}/{g["mem_total"]/1024:.0f} GB'
            else:
                mem_pct = 0
                mem_suffix = "N/A"
            self._labels[f"{key}_mem"].setText(
                bar_html(f"  VRAM", mem_pct, mem_suffix)
            )
            self._labels[f"{key}_temp"].setText(
                f'<span style="color:#aaa">  Temp</span> '
                f'<span style="color:{pct_color(g["temp"]/100*100)}">{g["temp"]:.0f}°C</span>'
                f'<span style="color:#777">  {g["power"]:.0f}W</span>'
            )

        if not gpus:
            for key in ["gpu0", "gpu0_mem", "gpu0_temp", "gpu1", "gpu1_mem", "gpu1_temp"]:
                self._labels[key].setText('<span style="color:#555">GPU N/A</span>')

        # 更新本地模型狀態
        models = get_ollama_status()
        for lbl in self._model_labels:
            lbl.hide()
        if models is None:
            self._no_model_lbl.setText('<span style="color:#555">Ollama offline</span>')
            self._no_model_lbl.show()
        elif not models:
            self._no_model_lbl.setText('<span style="color:#555">No model running</span>')
            self._no_model_lbl.show()
        else:
            self._no_model_lbl.hide()
            for i, m in enumerate(models[:4]):
                short_name = m["name"].split(":")[0].replace("qwen", "Qwen").replace("llama", "Llama")
                tag = m["name"].split(":")[-1] if ":" in m["name"] else ""
                mem_parts = []
                if m["vram"] > 0:
                    mem_parts.append(f'VRAM {m["vram"]:.1f}G')
                if m["ram"] > 0:
                    mem_parts.append(f'RAM {m["ram"]:.1f}G')
                mem_str = "  ".join(mem_parts) if mem_parts else ""
                self._model_labels[i].setText(
                    f'<span style="color:#7ec8e3">▶ {short_name}</span>'
                    f'<span style="color:#666"> {tag}</span>'
                    f'<span style="color:#888">  {mem_str}</span>'
                )
                self._model_labels[i].show()
        self.adjustSize()

        self._update_tray_icon(cpu, gpus)

    def _update_tray_icon(self, cpu, gpus):
        if not hasattr(self, "_tray"):
            return
        gpu_util = max((g["util"] for g in gpus), default=0)
        pct = max(cpu, gpu_util)
        pix = QPixmap(64, 64)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(30, 32, 40, 210)))
        p.drawEllipse(2, 2, 60, 60)
        pen = QPen(QColor(pct_color(pct)))
        pen.setWidth(7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(8, 8, 48, 48, 90 * 16, int(-360 * pct / 100 * 16))
        p.setPen(QPen(QColor(230, 230, 230)))
        p.setFont(QFont("sans-serif", 11, QFont.Weight.Bold))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, f"{pct:.0f}%")
        p.end()
        self._tray.setIcon(QIcon(pix))
        self._tray.setToolTip(f"CPU {cpu:.0f}%  GPU {gpu_util:.0f}%")

    def set_tray(self, tray):
        self._tray = tray

    # 拖曳移動視窗
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag_pos and e.buttons() == Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, e):
        self._drag_pos = None


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    widget = HWMonitorWidget()

    # System tray
    tray = QSystemTrayIcon()
    widget.set_tray(tray)

    menu = QMenu()
    show_action = menu.addAction("顯示/隱藏")
    show_action.triggered.connect(lambda: widget.hide() if widget.isVisible() else widget.show())
    menu.addSeparator()
    quit_action = menu.addAction("結束")
    quit_action.triggered.connect(app.quit)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: (widget.hide() if widget.isVisible() else widget.show())
        if reason == QSystemTrayIcon.ActivationReason.Trigger else None
    )
    tray.show()

    # 初始位置：右下角
    screen = app.primaryScreen().availableGeometry()
    widget.show()
    widget.adjustSize()
    widget.move(screen.right() - widget.width() - 20, screen.bottom() - widget.height() - 20)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
