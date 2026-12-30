# 从源码构建 RayForge

[English](BUILD.md)

实测环境：Windows x64、Python 3.12.10、MinGW-w64 g++ 16.1 UCRT、RTX 4060。以下均为独立第三方依赖，请从官方来源获取并遵循各自许可证，仓库不附带它们。

1. 安装 [Python 3.12.10](https://www.python.org/downloads/release/python-31210/)，确保 PATH 中有 `python`；也可将官方 Windows embeddable 压缩包解压到 `runtime/`。
2. 安装支持 C++20 的 MinGW-w64 g++（实测 [WinLibs](https://winlibs.com/) x64 UCRT），放入 PATH，或用 `-Gcc` 显式指定。
3. 获取 [OptiX 9.0.0 API 头文件](https://github.com/NVIDIA/optix-dev/tree/v9.0.0)，将 include 内容放入 `tools/sdk/optix/`。
4. 从 [NVIDIA CUDA 组件索引](https://developer.download.nvidia.com/compute/cuda/redist/redistrib_12.8.1.json) 或 [CUDA Toolkit](https://developer.nvidia.com/cuda-toolkit-archive) 获取 CUDA 12.8 Windows AMD64 组件。将 CUDA runtime 12.8.90 的 include 内容放到 `tools/sdk/cuda/`；NVRTC 12.8.93 的 `nvrtc64_120_0.dll` 和 `nvrtc-builtins64_128.dll` 放到 `tools/sdk/nvrtc/`。[NVRTC 文档](https://docs.nvidia.com/cuda/archive/12.8.1/nvrtc/index.html)。
5. 安装兼容 NVIDIA 显卡驱动后，执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1
# 或显式设置路径：
# powershell -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1 -Gcc C:/path/to/g++.exe -Python C:/path/to/python.exe
.\render.cmd doctor
```

构建会在本机 `bin/` 生成四个渲染核心文件，运行时从已安装驱动载入 CUDA 和 OptiX。接下来按[快速开始](README.zh-CN.md)渲染示例。

可选 [Blender](https://www.blender.org/download/) 4.3.2+ 用于导入模型动画和 EXR 色彩转换，可通过 PATH 或 `--blender` 指定。可选 [FFmpeg](https://ffmpeg.org/download.html) 用于 MP4 编码。

公开源码不含 SDK 头文件或编译后的 NVIDIA 相关二进制；若需再分发自己构建的程序，请另外审阅适用的 NVIDIA 许可。
