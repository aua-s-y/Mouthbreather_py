# 口呼吸检测器

一个本地离线运行的 Windows 口呼吸提醒工具。它使用摄像头、MediaPipe Face Mesh 和嘴唇关键点距离判断疑似口呼吸，并通过 Windows 通知和可选提示音提醒你。

## 运行

构建完成后双击：

```powershell
dist\MouthbreatherDetector.exe
```

首次启动会进行 5 秒闭嘴校准。请正对摄像头、闭嘴、保持自然表情。

## 界面

- 实时摄像头预览会显示唇部关键点和参考线。
- 右侧显示当前状态、嘴唇开合比例、闭嘴基线、阈值、持续张嘴时间、冷却时间和上次提醒时间。
- 按钮：重新校准、用当前值设为闭嘴基线、开启/关闭提示音、测试弹窗提醒、提高/降低阈值、退出。
- “用当前值设为闭嘴基线”：闭嘴时点击，会用当前开合比例更新基线，并重新按基线计算阈值。
- 提醒设置：可以在界面里调整“检测开口时间”和“提醒间隔”，点击“应用设置”后保存。
- 快捷键：`C` 重新校准，`S` 开关提示音，`+/-` 调整阈值，`Q` 退出。

## 命令行参数

```powershell
MouthbreatherDetector.exe --camera 0 --alert-after 2 --cooldown 30
MouthbreatherDetector.exe --threshold 0.12
MouthbreatherDetector.exe --no-sound
MouthbreatherDetector.exe --no-preview
MouthbreatherDetector.exe --self-test
MouthbreatherDetector.exe --test-notification
```

参数说明：

- `--camera`：摄像头索引，默认 `0`。
- `--threshold`：手动阈值，例如 `0.12`。
- `--alert-after`：持续张嘴多少秒后提醒，默认 `2`。
- `--cooldown`：提醒冷却秒数，默认 `30`。
- `--sound` / `--no-sound`：开启或关闭提示音。
- `--preview` / `--no-preview`：显示或关闭中文调试界面。
- `--self-test`：不打开摄像头，只验证依赖和 MediaPipe Face Mesh 是否可用。
- `--test-notification`：发送一条 Windows 弹窗测试提醒后退出。

配置会保存到：

```text
%APPDATA%\Mouthbreather\config.json
```

## 构建

在 PowerShell 中运行：

```powershell
.\build.ps1
```

构建脚本会使用 `D:\Python311\python.exe`，安装依赖并生成单文件 EXE：

```text
dist\MouthbreatherDetector.exe
```

构建阶段需要联网安装依赖；生成后的 EXE 可以离线运行。

## 注意

这个工具只用于习惯提醒，不是医学诊断工具。说话、喝水、打哈欠、摄像头角度变化都可能影响判断；如果误报较多，请重新校准或提高阈值。
