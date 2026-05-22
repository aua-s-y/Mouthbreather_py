from __future__ import annotations

import argparse
import json
import math
import os
import queue
import statistics
import sys
import tempfile
import threading
import time
import types
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

try:
    import winsound
except ImportError:  # pragma: no cover - Windows-only in normal use.
    winsound = None

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:  # pragma: no cover - Tkinter ships with normal Windows Python.
    tk = None
    ttk = None
    messagebox = None

cv2 = None
FaceMesh = None


APP_NAME = "口呼吸检测器"
APP_ID = "Mouthbreather Detector"
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "Mouthbreather"
CONFIG_PATH = CONFIG_DIR / "config.json"

UPPER_INNER_LIP = 13
LOWER_INNER_LIP = 14
LEFT_MOUTH_CORNER = 78
RIGHT_MOUTH_CORNER = 308
DEFAULT_THRESHOLD = 0.10
SELF_TEST_LOG = Path(tempfile.gettempdir()) / "MouthbreatherDetector-selftest.log"


@dataclass
class DetectorConfig:
    camera_index: int = 0
    width: int = 640
    height: int = 480
    target_fps: float = 10.0
    calibration_seconds: float = 5.0
    mouth_margin: float = 0.055
    threshold_override: Optional[float] = None
    alert_after: float = 2.0
    cooldown: float = 30.0
    sound_enabled: bool = True
    preview: bool = True


@dataclass
class DetectorState:
    status_text: str = "正在启动"
    ratio: Optional[float] = None
    baseline: Optional[float] = None
    threshold: float = DEFAULT_THRESHOLD
    open_seconds: float = 0.0
    cooldown_left: float = 0.0
    last_alert_text: str = "--"
    calibration_left: float = 0.0
    face_found: bool = False
    fps: float = 0.0
    error_text: str = ""


def load_config() -> DetectorConfig:
    if not CONFIG_PATH.exists():
        return DetectorConfig()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DetectorConfig()

    defaults = asdict(DetectorConfig())
    defaults.update({key: value for key, value in data.items() if key in defaults})
    return DetectorConfig(**defaults)


def save_config(config: DetectorConfig) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(asdict(config), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def self_test_log(message: str) -> None:
    try:
        SELF_TEST_LOG.parent.mkdir(parents=True, exist_ok=True)
        with SELF_TEST_LOG.open("a", encoding="utf-8") as handle:
            handle.write(time.strftime("%H:%M:%S") + " " + message + "\n")
    except OSError:
        pass


def load_runtime_dependencies(log_steps: bool = False) -> list[str]:
    global cv2, FaceMesh
    missing = []

    if cv2 is None:
        if log_steps:
            self_test_log("开始导入 OpenCV")
        try:
            import cv2 as cv2_module

            cv2 = cv2_module
            if log_steps:
                self_test_log(f"OpenCV 导入成功：{cv2.__version__}")
        except ImportError as exc:
            missing.append("opencv-contrib-python")
            if log_steps:
                self_test_log(f"OpenCV 导入失败：{exc!r}")

    if FaceMesh is None:
        if log_steps:
            self_test_log("开始导入 MediaPipe FaceMesh")
        try:
            install_mediapipe_optional_stubs()
            from mediapipe.python.solutions.face_mesh import FaceMesh as FaceMeshClass

            FaceMesh = FaceMeshClass
            if log_steps:
                self_test_log("MediaPipe FaceMesh 导入成功")
        except ImportError as exc:
            missing.append("mediapipe")
            if log_steps:
                self_test_log(f"MediaPipe FaceMesh 导入失败：{exc!r}")

    return missing


def install_mediapipe_optional_stubs() -> None:
    if "matplotlib" in sys.modules:
        return
    matplotlib_stub = types.ModuleType("matplotlib")
    pyplot_stub = types.ModuleType("matplotlib.pyplot")
    matplotlib_stub.pyplot = pyplot_stub
    sys.modules["matplotlib"] = matplotlib_stub
    sys.modules["matplotlib.pyplot"] = pyplot_stub


def fail_fast_if_missing_dependencies() -> bool:
    missing = load_runtime_dependencies()
    if tk is None:
        missing.append("tkinter")

    if not missing:
        return False

    message = "缺少依赖：" + "、".join(missing) + "\n请先运行 build.ps1 或安装 requirements.txt。"
    if messagebox is not None:
        try:
            messagebox.showerror(APP_NAME, message)
        except Exception:
            pass
    print(message, file=sys.stderr)
    return True


def format_float(value: Optional[float], digits: int = 3) -> str:
    if value is None:
        return "--"
    return f"{value:.{digits}f}"


def distance(point_a: tuple[int, int], point_b: tuple[int, int]) -> float:
    return math.hypot(point_a[0] - point_b[0], point_a[1] - point_b[1])


class WindowsNotifier:
    def __init__(self, sound_enabled: bool) -> None:
        self.sound_enabled = sound_enabled
        self._notification_class = None
        self._notification_audio = None
        try:
            from winotify import Notification, audio

            self._notification_class = Notification
            self._notification_audio = audio
        except Exception:
            self._notification_class = None
            self._notification_audio = None

    def set_sound_enabled(self, enabled: bool) -> None:
        self.sound_enabled = enabled

    def alert(self, ratio: Optional[float], threshold: float) -> None:
        body = "检测到你可能正在口呼吸，请闭嘴并尝试用鼻呼吸。"
        if ratio is not None:
            body += f"\n当前开合比例 {ratio:.3f}，阈值 {threshold:.3f}。"

        toast_ok = False
        if self._notification_class is not None:
            try:
                toast = self._notification_class(
                    app_id=APP_ID,
                    title="口呼吸提醒",
                    msg=body,
                    duration="long",
                )
                if self.sound_enabled and self._notification_audio is not None:
                    toast.set_audio(self._notification_audio.Default, loop=False)
                toast.show()
                toast_ok = True
            except Exception:
                toast_ok = False

        if not toast_ok and winsound is not None:
            try:
                if self.sound_enabled:
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                else:
                    winsound.MessageBeep()
            except Exception:
                pass


class MouthBreatherDetector:
    def __init__(self, config: DetectorConfig, notifier: WindowsNotifier) -> None:
        self.config = config
        self.notifier = notifier
        self.state = DetectorState(calibration_left=config.calibration_seconds)
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._frame_queue: queue.Queue[bytes] = queue.Queue(maxsize=1)
        self._thread: Optional[threading.Thread] = None
        self._calibration_samples: list[float] = []
        self._calibration_started = time.monotonic()
        self._mouth_open_started: Optional[float] = None
        self._last_alert_at = 0.0
        self._fps_started = time.monotonic()
        self._fps_frames = 0

    @property
    def frame_queue(self) -> queue.Queue[bytes]:
        return self._frame_queue

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="MouthBreatherDetector", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def get_state(self) -> DetectorState:
        with self._state_lock:
            return DetectorState(**asdict(self.state))

    def reset_calibration(self) -> None:
        with self._state_lock:
            self.config.threshold_override = None
            self.state.baseline = None
            self.state.threshold = DEFAULT_THRESHOLD
            self.state.status_text = "正在重新校准：请闭嘴并看向摄像头"
            self.state.calibration_left = self.config.calibration_seconds
            self.state.open_seconds = 0.0
            self.state.cooldown_left = 0.0
        self._calibration_samples.clear()
        self._calibration_started = time.monotonic()
        self._mouth_open_started = None

    def adjust_threshold(self, delta: float) -> float:
        with self._state_lock:
            current = self.state.threshold or DEFAULT_THRESHOLD
            updated = max(0.015, min(0.5, current + delta))
            self.config.threshold_override = updated
            self.state.threshold = updated
            self.state.status_text = f"已手动调整阈值：{updated:.3f}"
            return updated

    def toggle_sound(self) -> bool:
        with self._state_lock:
            self.config.sound_enabled = not self.config.sound_enabled
            enabled = self.config.sound_enabled
        self.notifier.set_sound_enabled(enabled)
        return enabled

    def set_timing(self, alert_after: float, cooldown: float) -> None:
        with self._state_lock:
            self.config.alert_after = max(0.2, min(30.0, alert_after))
            self.config.cooldown = max(1.0, min(3600.0, cooldown))

    def set_current_ratio_as_baseline(self) -> bool:
        with self._state_lock:
            if self.state.ratio is None:
                self.state.status_text = "未检测到人脸，无法设置闭嘴基线"
                return False
            self.state.baseline = self.state.ratio
            self.config.threshold_override = None
            self.state.threshold = self._effective_threshold_locked()
            self.state.status_text = f"已更新闭嘴基线：{self.state.baseline:.3f}"
            self.state.open_seconds = 0.0
            self._mouth_open_started = None
            return True

    def run(self) -> None:
        if cv2 is None or FaceMesh is None:
            self._set_error("缺少 OpenCV 或 MediaPipe，无法开始检测")
            return

        cv2.setNumThreads(1)
        capture = cv2.VideoCapture(self.config.camera_index, cv2.CAP_DSHOW)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.height)
        capture.set(cv2.CAP_PROP_FPS, self.config.target_fps)

        if not capture.isOpened():
            self._set_error(f"摄像头打开失败：索引 {self.config.camera_index}")
            while not self._stop_event.is_set():
                time.sleep(0.25)
            return

        face_mesh = FaceMesh(
            static_image_mode=False,
            max_num_faces=1,
            refine_landmarks=False,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )

        target_interval = 1.0 / max(1.0, self.config.target_fps)
        try:
            while not self._stop_event.is_set():
                loop_started = time.monotonic()
                ok, frame = capture.read()
                if not ok or frame is None:
                    self._set_error("读取摄像头画面失败")
                    time.sleep(0.25)
                    continue

                frame = cv2.flip(frame, 1)
                ratio, face_landmarks = self._process_landmarks(frame, face_mesh)
                self._update_detection_state(ratio)
                self._draw_overlay(frame, ratio, face_landmarks)
                if self.config.preview:
                    self._publish_preview(frame)

                self._update_fps()
                elapsed = time.monotonic() - loop_started
                if elapsed < target_interval:
                    time.sleep(target_interval - elapsed)
        finally:
            face_mesh.close()
            capture.release()

    def _process_landmarks(self, frame, face_mesh) -> tuple[Optional[float], object]:
        height, width = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        results = face_mesh.process(rgb)
        rgb.flags.writeable = True

        if not results.multi_face_landmarks:
            return None, None

        landmarks = results.multi_face_landmarks[0]
        points = self._landmark_points(landmarks, width, height)
        mouth_width = distance(points[LEFT_MOUTH_CORNER], points[RIGHT_MOUTH_CORNER])
        if mouth_width <= 1.0:
            return None, landmarks

        lip_gap = distance(points[UPPER_INNER_LIP], points[LOWER_INNER_LIP])
        return lip_gap / mouth_width, landmarks

    def _landmark_points(self, landmarks, width: int, height: int) -> dict[int, tuple[int, int]]:
        result = {}
        for index in (UPPER_INNER_LIP, LOWER_INNER_LIP, LEFT_MOUTH_CORNER, RIGHT_MOUTH_CORNER):
            point = landmarks.landmark[index]
            x = int(max(0, min(width - 1, point.x * width)))
            y = int(max(0, min(height - 1, point.y * height)))
            result[index] = (x, y)
        return result

    def _update_detection_state(self, ratio: Optional[float]) -> None:
        now = time.monotonic()
        with self._state_lock:
            threshold = self._effective_threshold_locked()
            self.state.ratio = ratio
            self.state.threshold = threshold
            self.state.face_found = ratio is not None
            self.state.error_text = ""

            if self.state.baseline is None:
                self._update_calibration_locked(now, ratio)
                return

            cooldown_left = max(0.0, self.config.cooldown - (now - self._last_alert_at))
            self.state.cooldown_left = cooldown_left
            self.state.calibration_left = 0.0

            if ratio is None:
                self._mouth_open_started = None
                self.state.open_seconds = 0.0
                self.state.status_text = "未检测到人脸"
                return

            if ratio > threshold:
                if self._mouth_open_started is None:
                    self._mouth_open_started = now
                open_seconds = now - self._mouth_open_started
                self.state.open_seconds = open_seconds

                if open_seconds >= self.config.alert_after:
                    if now - self._last_alert_at >= self.config.cooldown:
                        self._last_alert_at = now
                        self.state.last_alert_text = time.strftime("%H:%M:%S")
                        self.state.status_text = "疑似口呼吸，已提醒"
                        self.notifier.alert(ratio, threshold)
                    else:
                        self.state.status_text = "疑似口呼吸，提醒冷却中"
                else:
                    self.state.status_text = "疑似口呼吸"
                return

            self._mouth_open_started = None
            self.state.open_seconds = 0.0
            self.state.status_text = "闭嘴 / 鼻呼吸"

    def _update_calibration_locked(self, now: float, ratio: Optional[float]) -> None:
        elapsed = now - self._calibration_started
        left = max(0.0, self.config.calibration_seconds - elapsed)
        self.state.calibration_left = left
        self.state.status_text = "正在校准：请闭嘴并看向摄像头"
        self.state.open_seconds = 0.0
        self.state.cooldown_left = 0.0

        if ratio is not None:
            self._calibration_samples.append(ratio)
        elif elapsed >= self.config.calibration_seconds:
            self._calibration_started = now
            self._calibration_samples.clear()
            self.state.calibration_left = self.config.calibration_seconds
            self.state.status_text = "校准需要检测到人脸，请正对摄像头"
            return

        if elapsed < self.config.calibration_seconds:
            return

        if len(self._calibration_samples) < max(3, int(self.config.target_fps)):
            self._calibration_started = now
            self._calibration_samples.clear()
            self.state.calibration_left = self.config.calibration_seconds
            self.state.status_text = "有效样本太少，正在重新校准"
            return

        baseline = statistics.median(self._calibration_samples)
        self.state.baseline = baseline
        self.state.threshold = self._effective_threshold_locked()
        self.state.status_text = "校准完成"
        self.state.calibration_left = 0.0
        self._mouth_open_started = None

    def _effective_threshold_locked(self) -> float:
        if self.config.threshold_override is not None:
            return self.config.threshold_override
        if self.state.baseline is None:
            return DEFAULT_THRESHOLD
        return max(0.015, min(0.5, self.state.baseline + self.config.mouth_margin))

    def _set_error(self, message: str) -> None:
        with self._state_lock:
            self.state.error_text = message
            self.state.status_text = message
            self.state.face_found = False

    def _draw_overlay(self, frame, ratio: Optional[float], landmarks) -> None:
        if cv2 is None or landmarks is None:
            return

        height, width = frame.shape[:2]
        points = self._landmark_points(landmarks, width, height)
        threshold = self.get_state().threshold
        mouth_color = (0, 80, 255) if ratio is not None and ratio > threshold else (70, 180, 70)

        cv2.line(frame, points[LEFT_MOUTH_CORNER], points[RIGHT_MOUTH_CORNER], (255, 180, 50), 2)
        cv2.line(frame, points[UPPER_INNER_LIP], points[LOWER_INNER_LIP], mouth_color, 2)
        for index, point in points.items():
            color = mouth_color if index in (UPPER_INNER_LIP, LOWER_INNER_LIP) else (255, 180, 50)
            cv2.circle(frame, point, 4, color, -1)

    def _publish_preview(self, frame) -> None:
        if cv2 is None:
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        header = f"P6 {width} {height} 255\n".encode("ascii")
        ppm_data = header + rgb.tobytes()
        try:
            if self._frame_queue.full():
                self._frame_queue.get_nowait()
            self._frame_queue.put_nowait(ppm_data)
        except queue.Full:
            pass

    def _update_fps(self) -> None:
        now = time.monotonic()
        self._fps_frames += 1
        elapsed = now - self._fps_started
        if elapsed < 1.0:
            return
        with self._state_lock:
            self.state.fps = self._fps_frames / elapsed
        self._fps_started = now
        self._fps_frames = 0


class DetectorApp:
    def __init__(self, root, detector: MouthBreatherDetector, config: DetectorConfig) -> None:
        self.root = root
        self.detector = detector
        self.config = config
        self.photo = None

        root.title(APP_NAME)
        root.geometry("1000x720")
        root.minsize(920, 660)
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.status_var = tk.StringVar(value="正在启动")
        self.ratio_var = tk.StringVar(value="--")
        self.baseline_var = tk.StringVar(value="--")
        self.threshold_var = tk.StringVar(value="--")
        self.open_time_var = tk.StringVar(value="--")
        self.cooldown_var = tk.StringVar(value="--")
        self.last_alert_var = tk.StringVar(value="--")
        self.calibration_var = tk.StringVar(value="--")
        self.fps_var = tk.StringVar(value="--")
        self.sound_var = tk.StringVar(value="提示音：开")
        self.alert_after_var = tk.StringVar(value=f"{self.config.alert_after:.1f}")
        self.cooldown_setting_var = tk.StringVar(value=f"{self.config.cooldown:.0f}")
        self.settings_hint_var = tk.StringVar(value="")

        self._build_ui()
        self.root.bind("<q>", lambda _event: self.close())
        self.root.bind("<c>", lambda _event: self.recalibrate())
        self.root.bind("<s>", lambda _event: self.toggle_sound())
        self.root.bind("<plus>", lambda _event: self.raise_threshold())
        self.root.bind("<minus>", lambda _event: self.lower_threshold())
        self.root.bind("<KP_Add>", lambda _event: self.raise_threshold())
        self.root.bind("<KP_Subtract>", lambda _event: self.lower_threshold())
        self.poll()

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Status.TLabel", font=("Microsoft YaHei UI", 18, "bold"))
        style.configure("Metric.TLabel", font=("Microsoft YaHei UI", 11))
        style.configure("TButton", font=("Microsoft YaHei UI", 10))

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        preview_frame = ttk.Frame(main)
        preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.preview_label = ttk.Label(
            preview_frame,
            text="正在打开摄像头...",
            anchor=tk.CENTER,
            background="#101418",
            foreground="#d7dde5",
        )
        self.preview_label.pack(fill=tk.BOTH, expand=True)

        panel = ttk.Frame(main, padding=(14, 0, 0, 0), width=280)
        panel.pack(side=tk.RIGHT, fill=tk.Y)
        panel.pack_propagate(False)

        ttk.Label(panel, text=APP_NAME, font=("Microsoft YaHei UI", 20, "bold")).pack(anchor=tk.W)
        ttk.Label(panel, textvariable=self.status_var, style="Status.TLabel", wraplength=260).pack(
            anchor=tk.W, pady=(12, 18)
        )

        self._metric(panel, "嘴唇开合比例", self.ratio_var)
        self._metric(panel, "闭嘴基线", self.baseline_var)
        self._metric(panel, "当前阈值", self.threshold_var)
        self._metric(panel, "持续张嘴时间", self.open_time_var)
        self._metric(panel, "提醒冷却", self.cooldown_var)
        self._metric(panel, "上次提醒", self.last_alert_var)
        self._metric(panel, "校准倒计时", self.calibration_var)
        self._metric(panel, "处理帧率", self.fps_var)

        buttons = ttk.Frame(panel)
        buttons.pack(fill=tk.X, pady=(22, 0))

        ttk.Button(buttons, text="重新校准", command=self.recalibrate).pack(fill=tk.X, pady=4)
        ttk.Button(buttons, text="用当前值设为闭嘴基线", command=self.set_current_baseline).pack(fill=tk.X, pady=4)
        ttk.Button(buttons, textvariable=self.sound_var, command=self.toggle_sound).pack(fill=tk.X, pady=4)
        ttk.Button(buttons, text="测试弹窗提醒", command=self.test_notification).pack(fill=tk.X, pady=4)

        settings = ttk.LabelFrame(panel, text="提醒设置", padding=8)
        settings.pack(fill=tk.X, pady=(14, 0))
        self._setting_row(settings, "检测开口时间(秒)", self.alert_after_var, 0.2, 30.0, 0.1)
        self._setting_row(settings, "提醒间隔(秒)", self.cooldown_setting_var, 1.0, 3600.0, 1.0)
        ttk.Button(settings, text="应用设置", command=self.apply_timing_settings).pack(fill=tk.X, pady=(8, 2))
        ttk.Label(settings, textvariable=self.settings_hint_var, foreground="#56606c", wraplength=230).pack(
            anchor=tk.W, pady=(4, 0)
        )

        threshold_buttons = ttk.Frame(buttons)
        threshold_buttons.pack(fill=tk.X, pady=4)
        ttk.Button(threshold_buttons, text="降低阈值", command=self.lower_threshold).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4)
        )
        ttk.Button(threshold_buttons, text="提高阈值", command=self.raise_threshold).pack(
            side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0)
        )

        ttk.Button(buttons, text="退出", command=self.close).pack(fill=tk.X, pady=(16, 4))
        ttk.Label(
            panel,
            text="快捷键：C 重新校准，S 开关提示音，+/- 调阈值，Q 退出",
            wraplength=260,
            foreground="#56606c",
        ).pack(anchor=tk.W, pady=(14, 0))

    def _metric(self, parent, label: str, variable: tk.StringVar) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=3)
        ttk.Label(row, text=label, style="Metric.TLabel").pack(side=tk.LEFT)
        ttk.Label(row, textvariable=variable, style="Metric.TLabel").pack(side=tk.RIGHT)

    def _setting_row(
        self,
        parent,
        label: str,
        variable: tk.StringVar,
        from_value: float,
        to_value: float,
        increment: float,
    ) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=3)
        ttk.Label(row, text=label).pack(side=tk.LEFT)
        spinbox = tk.Spinbox(
            row,
            from_=from_value,
            to=to_value,
            increment=increment,
            textvariable=variable,
            width=7,
            justify=tk.RIGHT,
            command=self.apply_timing_settings,
        )
        spinbox.pack(side=tk.RIGHT)
        spinbox.bind("<Return>", lambda _event: self.apply_timing_settings())
        spinbox.bind("<FocusOut>", lambda _event: self.apply_timing_settings())

    def poll(self) -> None:
        self._poll_frame()
        self._poll_state()
        self.root.after(100, self.poll)

    def _poll_frame(self) -> None:
        latest = None
        try:
            while True:
                latest = self.detector.frame_queue.get_nowait()
        except queue.Empty:
            pass
        if latest is None:
            return

        try:
            self.photo = tk.PhotoImage(data=latest, format="PPM")
            self.preview_label.configure(image=self.photo, text="")
        except tk.TclError:
            self.preview_label.configure(text="预览渲染失败")

    def _poll_state(self) -> None:
        state = self.detector.get_state()
        self.status_var.set(state.status_text)
        self.ratio_var.set(format_float(state.ratio))
        self.baseline_var.set(format_float(state.baseline))
        self.threshold_var.set(format_float(state.threshold))
        self.open_time_var.set(f"{state.open_seconds:.1f} 秒")
        self.cooldown_var.set(f"{state.cooldown_left:.0f} 秒" if state.cooldown_left > 0 else "--")
        self.last_alert_var.set(state.last_alert_text)
        self.calibration_var.set(f"{state.calibration_left:.1f} 秒" if state.calibration_left > 0 else "--")
        self.fps_var.set(f"{state.fps:.1f}")
        self.sound_var.set("提示音：开" if self.config.sound_enabled else "提示音：关")

    def recalibrate(self) -> None:
        self.detector.reset_calibration()
        save_config(self.config)

    def set_current_baseline(self) -> None:
        if self.detector.set_current_ratio_as_baseline():
            self.settings_hint_var.set("闭嘴基线已更新")
        else:
            self.settings_hint_var.set("请先让摄像头检测到人脸")
        save_config(self.config)

    def toggle_sound(self) -> None:
        self.detector.toggle_sound()
        save_config(self.config)

    def test_notification(self) -> None:
        self.detector.notifier.alert(ratio=self.detector.get_state().ratio, threshold=self.detector.get_state().threshold)
        self.settings_hint_var.set("已发送测试弹窗")

    def apply_timing_settings(self) -> None:
        try:
            alert_after = float(self.alert_after_var.get())
            cooldown = float(self.cooldown_setting_var.get())
        except ValueError:
            self.settings_hint_var.set("请输入数字")
            return

        alert_after = max(0.2, min(30.0, alert_after))
        cooldown = max(1.0, min(3600.0, cooldown))
        self.detector.set_timing(alert_after, cooldown)
        self.alert_after_var.set(f"{alert_after:.1f}")
        self.cooldown_setting_var.set(f"{cooldown:.0f}")
        save_config(self.config)
        self.settings_hint_var.set("设置已保存")

    def raise_threshold(self) -> None:
        self.detector.adjust_threshold(0.005)
        save_config(self.config)

    def lower_threshold(self) -> None:
        self.detector.adjust_threshold(-0.005)
        save_config(self.config)

    def close(self) -> None:
        save_config(self.config)
        self.detector.stop()
        self.root.destroy()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="本地离线口呼吸检测器")
    parser.add_argument("--self-test", action="store_true", help="运行依赖和 Face Mesh 自检后退出")
    parser.add_argument("--test-notification", action="store_true", help="发送一条 Windows 弹窗测试提醒后退出")
    parser.add_argument("--camera", type=int, help="摄像头索引，默认 0")
    parser.add_argument("--threshold", type=float, help="手动阈值，例如 0.12")
    parser.add_argument("--alert-after", type=float, help="持续张嘴多少秒后提醒，默认 2")
    parser.add_argument("--cooldown", type=float, help="提醒冷却秒数，默认 30")

    sound_group = parser.add_mutually_exclusive_group()
    sound_group.add_argument("--sound", dest="sound", action="store_true", default=None, help="开启提示音")
    sound_group.add_argument("--no-sound", dest="sound", action="store_false", help="关闭提示音")

    preview_group = parser.add_mutually_exclusive_group()
    preview_group.add_argument("--preview", dest="preview", action="store_true", default=None, help="显示中文调试界面")
    preview_group.add_argument("--no-preview", dest="preview", action="store_false", help="不显示界面，后台检测")
    return parser


def apply_args(config: DetectorConfig, args: argparse.Namespace) -> DetectorConfig:
    if args.camera is not None:
        config.camera_index = args.camera
    if args.threshold is not None:
        config.threshold_override = max(0.015, min(0.5, args.threshold))
    if args.alert_after is not None:
        config.alert_after = max(0.1, args.alert_after)
    if args.cooldown is not None:
        config.cooldown = max(1.0, args.cooldown)
    if args.sound is not None:
        config.sound_enabled = args.sound
    if args.preview is not None:
        config.preview = args.preview
    return config


def run_headless(detector: MouthBreatherDetector) -> None:
    detector.run()


def run_self_test() -> int:
    try:
        SELF_TEST_LOG.unlink(missing_ok=True)
    except OSError:
        pass

    self_test_log("自检开始")
    missing = load_runtime_dependencies(log_steps=True)
    if missing or cv2 is None or FaceMesh is None:
        self_test_log("自检失败：缺少依赖 " + "、".join(missing))
        print("自检失败：缺少 OpenCV 或 MediaPipe", file=sys.stderr)
        return 2

    self_test_log("开始创建 FaceMesh")
    face_mesh = FaceMesh(
        static_image_mode=False,
        max_num_faces=1,
        refine_landmarks=False,
    )
    self_test_log("FaceMesh 创建成功，准备关闭")
    face_mesh.close()
    self_test_log("自检通过")
    print("自检通过：OpenCV、MediaPipe Face Mesh、Tkinter 可用")
    return 0


def run_notification_test(sound_enabled: bool) -> int:
    notifier = WindowsNotifier(sound_enabled=sound_enabled)
    notifier.alert(ratio=0.123, threshold=0.080)
    return 0


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    if args.test_notification:
        sound_enabled = True if args.sound is None else args.sound
        return run_notification_test(sound_enabled)

    if fail_fast_if_missing_dependencies():
        return 2

    config = apply_args(load_config(), args)
    notifier = WindowsNotifier(config.sound_enabled)
    detector = MouthBreatherDetector(config, notifier)

    if config.preview:
        detector.start()
        root = tk.Tk()
        DetectorApp(root, detector, config)
        root.mainloop()
    else:
        try:
            run_headless(detector)
        except KeyboardInterrupt:
            detector.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
