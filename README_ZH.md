<div align="center">

# VanishCam

**在 Zoom、Microsoft Teams 或 Google Meet 视频会议中，比出 ✌️ 剪刀手、🙏 合十或 👋 挥手，即可化作一团真实 3D 体积烟雾瞬间消失。**

[English](README.md) · 简体中文

[![GitHub Stars](https://img.shields.io/github/stars/Virtualriotc/Vanish-cam?style=flat&color=2b7fff)](https://github.com/Virtualriotc/Vanish-cam/stargazers)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platform-macOS%2014%2B%20%7C%20Windows%20%7C%20Linux-1f2430)](README_ZH.md#快速开始)
[![Privacy](https://img.shields.io/badge/Privacy-100%25%20%E7%A6%BB%E7%BA%BF%20%C2%B7%20%E9%9B%B6%E9%BA%A6%E5%85%8B%E9%A3%8E%E6%9D%83%E9%99%90-6e48ff)](README_ZH.md#隐私与技术架构)

<br />

<img src="assets/demo.gif" alt="VanishCam 实时演示：比出剪刀手在视频会议中化作 3D 烟雾消失" width="780" />

<br />

*比出 **✌️ 剪刀手**、**🙏 合十** 或 **👋 挥手** → 触发 `0% GPU` 预烘焙 3D 体积烟雾特效 → 仅留空椅子或虚拟背景，并可选自动退出会议。*

</div>

---

## 核心特性

- **3 种可实时切换的消失手势：**
  - **✌️ 剪刀手（Peace Sign）** — 经典“比耶闪人”触发，容忍手部倾斜与遮挡，同时屏蔽单指指点、比 3、比心/摇滚手势与摊开手掌。
  - **🙏 合十（Namaste）** — macOS 原生 **Apple Vision ANE** 手部关键点 + `PoseLandmarker` 面部区域防误触保护，解决了 MediaPipe 双掌贴合 NMS 合并误判问题，托腮、捂嘴、正常说话均不误触发。
  - **👋 挥手告别（Wave Goodbye）** — 基于滞回振荡检测，需连续两次清晰横向挥手才触发，屏蔽举手、握拳或正常比划。
  - 再次比出同一手势即可从烟雾中平滑重现。
- **可选「消失后自动退出会议」（默认关闭，按需开启）：**
  - 烟雾散去后自动安全退出当前 **Microsoft Teams**、**Zoom** 或 **Google Meet** 通话。
  - **macOS：** 基于系统辅助功能（`AXUIElement` + `CGEvent`），校验前台窗口并精准点击 Zoom 的 **Leave Meeting** 按钮（绝不盲发回车导致主持人误结束全员会议）。
  - **Windows：** 纯 `ctypes` Win32 前台窗口校验快捷键（Teams `Ctrl+Shift+H`、Zoom `Alt+Q`、Meet 标签页 `Ctrl+W`）。
- **3 套纯 CPU 渲染的 3D 体积特效（`0% GPU`）：**
  - **Smoke Poof（默认）** — 54 帧光线步进预烘焙 3D 魔术师烟雾团。
  - **Soft Mist** — 适合职场会议的轻柔雾气消散。
  - **Dust Devil** — 48 帧 3D 体积旋风漩涡。
- **原生 macOS 应用 + 3 步引导向导：**
  - 精致原生 SwiftUI `704×556` 16:9 实时预览控制窗 + 轻量菜单栏常驻（关闭摄像头时 `0.0% CPU`，彻底释放摄像头）。
  - 支持内置虚拟背景（**Mountains**、**Office**、**Studio**）、单反级 **Blur** 虚化、**Real Room** 实景空房间，以及 **Choose…** 导入自定义背景图。

<p align="center">
  <img src="assets/app_preview.jpg" alt="VanishCam macOS 原生控制面板" width="680" />
</p>

---

## 隐私与技术架构

| 模块 | macOS (Apple Silicon) | Windows & Linux |
|---|---|---|
| **人像抠图** | 原生 Apple Vision ANE (`VNGeneratePersonSegmentationRequest`, ~68 FPS) | MediaPipe 6 分类 `selfie_multiclass_256x256` + 导向滤波 |
| **手势识别** | 原生 Apple Vision ANE 手部姿态 (~6.8 ms) + `PoseLandmarker` | MediaPipe `HandLandmarker` + `PoseLandmarker` |
| **3D 烟雾特效** | C++ 离线光线步进预烘焙 RGBA 精灵表 (`0% GPU`) | C++ 离线光线步进预烘焙 RGBA 精灵表 (`0% GPU`) |
| **麦克风 / 联网** | **零权限**（不含 `NSMicrophoneUsageDescription`，100% 本地离线） | **零权限**（无音频依赖，100% 本地离线） |
| **模型安全** | 下载与启动时双重 SHA-256 哈希校验 | 下载与启动时双重 SHA-256 哈希校验 |

---

## 快速开始

### 依赖准备
1. **[uv](https://docs.astral.sh/uv/)** 与 Python 3.11/3.12（安装脚本会自动配置环境）。
2. **虚拟摄像头驱动（OBS 无需保持打开）：**
   - **macOS：** `brew install --cask obs`
   - **Windows：** `winget install OBSProject.OBSStudio`
   - **Linux：** `sudo apt install v4l2loopback-dkms && sudo modprobe v4l2loopback exclusive_caps=1`

### macOS 一键安装原生应用（macOS 14+ Apple Silicon）
```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
./scripts/install_mac.sh
```
首次使用：打开一次 OBS Studio 并退出（`Cmd+Q`），在 **系统设置 → 通用 → 登录项与扩展 → 摄像头扩展** 中启用 **OBS Virtual Camera**，重启 Teams/Zoom/浏览器后选择 **OBS Virtual Camera** 即可。

### Windows 一键安装
```powershell
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
powershell -ExecutionPolicy Bypass -File .\scripts\install_win.ps1
```

### 离线视频特效渲染（`--record-out`）
可直接将任意 16:9 或 9:16 竖屏 MP4 传入 VanishCam 真实抠图 + 3D 烟雾引擎导出视频：
```bash
uv run vanish-cam --video clip.mp4 --record-out out.mp4 --no-vcam \
  --gesture peace --effect poof --bg-mode virtual --no-reappear
```

---

## 常见问题（FAQ）

- **开会时需要一直开着 OBS Studio 吗？**  
  不需要。VanishCam 仅复用 OBS 虚拟摄像头系统驱动，初次授权后即可彻底退出 OBS。
- **为什么 3D 烟雾特效占用 0% GPU？**  
  所有 3D 体积烟雾与旋风动画均通过 `scripts/bake_vfx.cpp` 预先光线步进烘焙为紧凑 RGBA 序列帧，在 CPU 端极速合成，完全不与 Zoom/Teams 的硬件视频编码抢占 GPU。
- **平时托腮、捂嘴或说话比划会误触发吗？**  
  不会。内置面部区域与手部几何防误触守卫，可过滤托腮、捂嘴、单指比划和日常手势；关闭开关后 CPU 占用 `0.0%`。

## 开源协议

[MIT](LICENSE)
