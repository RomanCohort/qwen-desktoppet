# -*- coding: utf-8 -*-
"""Model-chosen animation bridge (strict pose selection).

Watches a tiny JSON file written by the OpenAI bridge. When the model emits
a <occamy_pose>NAME</occamy_pose> control header, the bridge writes
{"seq": N, "pose": "NAME"} here. This module polls the file at 400ms and
calls window.request_link_anim(pose) exactly once per new seq.

Design notes:
- Read-only on the file; never writes or creates it.
- Pose must exist in lib.names() (the whole character asset library), so
  B-group animations placed in turn/ are playable but never randomly picked.
- Bounded poll: one stat + (on change) one small read, no history replay.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger("dsh-pet-standalone")

POSE_FILE_NAME = "model_pose.json"
POLL_MS = 400
MAX_BYTES = 4096


class PoseBridge(QObject):
    def __init__(self, host, config_dir: Path, parent=None):
        super().__init__(parent)
        # host can be PetWindow (legacy) or OverlayShell (overlay topology):
        # both expose lib.names() and request_link_anim(name).
        self.window = host
        self.path = Path(config_dir) / POSE_FILE_NAME
        self._last_seq = None
        self._last_mtime_ns = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        try:
            Path(config_dir).joinpath("pose_bridge.ready").write_text(str(self.path), encoding="utf-8")
        except Exception:
            pass
        log.info("模型选动画桥已启动: %s", self.path)

    def stop(self):
        self._timer.stop()

    def _poll(self):
        try:
            st = self.path.stat()
        except OSError:
            return
        if self._last_mtime_ns == st.st_mtime_ns and self._last_seq is not None:
            return
        if st.st_size > MAX_BYTES:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        self._last_mtime_ns = st.st_mtime_ns
        seq = data.get("seq")
        pose = str(data.get("pose") or "").strip()
        if not isinstance(seq, int) or seq == self._last_seq or not pose:
            return
        self._last_seq = seq
        # 只允许点名 pose 池（不进随机、不触发转向）；其它池由各自触发源负责。
        cats = getattr(self.window, "cats", {}) or {}
        allowed = list(cats.get("pose", []) or [])
        if not allowed:
            allowed = list(self.window.lib.names())  # 兼容没有 cats 的宿主
        if pose in allowed:
            log.info("模型选动画: %s", pose)
            self.window.request_link_anim(pose)
        else:
            log.warning("模型选动画不在 pose 池，跳过: %s", pose)
