# -*- coding: utf-8 -*-
"""独立启动模板采集器窗口（命令行直开，不必从面板按钮进）"""
import sys
from PySide6.QtWidgets import QApplication
import capture

if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = capture.CaptureWin(0.5); w.show()
    sys.exit(app.exec())