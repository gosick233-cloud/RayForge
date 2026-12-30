# RayForge 光铸

[English](README.md) · **简体中文**

一款面向 Windows 和 NVIDIA RTX 的轻量级代码驱动 GPU 光线追踪渲染器。可以用 JSON 或 Python 编写三维场景，直接输出静帧和动画，无需打开大型三维软件。

## 功能

- C++ 主程序、CUDA 着色程序、NVIDIA OptiX 硬件光追；不回退至 CPU 渲染。
- 快速、均衡、电影三档，支持降噪与时序滤波。
- 实例化网格、参数化几何、动画变换、相机及灯光；PBR 贴图、法线、位移、透明及透射。
- PNG、PPM、分层 EXR 输出，可选 FFmpeg 编码视频。
- 可选 Blender 后台导入动画及模型、色彩管理；不附带 Blender、模型库或材质库。
- 兼容既有 `dot.optix.scene/1` 与 `dot.optix.scene/2` 场景规范。

## 实际渲染速度与画质对比

测试设备：**NVIDIA GeForce RTX 4060（8 GB）**，Windows，使用同一 RayForge 2.0 GPU 渲染核心。四个原始无声视频均为 1080 × 1440、30 fps、90 帧（3 秒）。

| 场景 / 画质 | 采样 | 平均每帧耗时 | 渲染90帧 | 完整高清原视频 |
|---|---:|---:|---:|---|
| 简单场景 · 快速 | 8 | **36.1 毫秒** | 4.95 秒 | [MP4](https://github.com/gosick233-cloud/RayForge/releases/download/v2.0.0/simple_fast.mp4) |
| 简单场景 · 均衡 | 8 | 85.6 毫秒 | 9.21 秒 | [MP4](https://github.com/gosick233-cloud/RayForge/releases/download/v2.0.0/simple_balanced.mp4) |
| 简单场景 · 电影 | 32 | 292.2 毫秒 | 27.80 秒 | [MP4](https://github.com/gosick233-cloud/RayForge/releases/download/v2.0.0/simple_cinema.mp4) |
| 复杂场景 · 电影 | 32 | 326.8 毫秒 | 31.07 秒 | [MP4](https://github.com/gosick233-cloud/RayForge/releases/download/v2.0.0/complex_cinema.mp4) |

![四组同步画质与性能对比](docs/benchmarks/comparison.webp)

[查看高清同帧对比图](docs/benchmarks/comparison.jpg) · [下载四段原始测试视频](https://github.com/gosick233-cloud/RayForge/releases/tag/v2.0.0)

简单场景包含11个实例、约3.12万展开三角面；复杂场景包含361个实例、约116.2万展开三角面。同为电影档32采样，复杂场景平均每帧仅多耗时约12%。两场景采用共享静态网格、变换动画及2K PBR贴图。全段渲染耗时包括启动等开销，不含视频编码（约2秒/段）。页面 WebP 动图仅用于预览，画质请以原始 MP4 和高清同帧图为准。

以上是该测试的实际结果，不代表所有工程的速度。几何形变、纹理显存、光照、透明材质、分辨率及显卡负载都会影响速度。仅发布渲染视频，不附带场景资产与材质库。

## 环境要求

Windows x64、支持 OptiX 9 的 NVIDIA RTX 显卡驱动、Python 3.12（实测 3.12.10），以及[构建指南](BUILD.zh-CN.md)中的独立工具链。公开版为源码发行，需先构建本机程序和 GPU 模块。Blender 与 FFmpeg 为可选依赖。

## 快速开始

在仓库根目录打开 PowerShell，[完成构建](BUILD.zh-CN.md)后执行：

```powershell
.\render.cmd doctor
.\render.cmd verify --scene examples/studio --frames 1,30,60
.\render.cmd render --scene examples/studio --frames 1 --quality balanced --samples 16 --format png --output build/preview
.\render.cmd render --scene examples/studio --quality balanced --temporal --output build/animation
.\render.cmd encode --input build/animation --output build/animation.mp4
```

内置工作室示例采用参数化几何和常量材质，不需要外部素材。视频编码需安装 FFmpeg，或通过 `--ffmpeg` 指定路径。

| 模式 | 推荐起点 | 适合 |
|---|---|---|
| 快速 | `--quality fast --samples 8` | 动作预览和简单光照 |
| 均衡 | `--quality balanced --samples 8 --temporal` | 日常动画与 PBR |
| 电影 | `--quality cinema --samples 32 --denoise` | 更复杂的光照和反射 |

## Python 调用

```python
from dotoptix import Renderer

with Renderer("examples/studio", size=(1280, 720), samples=16,
              quality="balanced", format="png") as r:
    r.frame(1, "build/studio.png")
```

项目公开名称为 RayForge，保留原有兼容接口及场景标识。

## 使用自己的素材

```powershell
.\render.cmd export-blender --blend path/to/scene.blend --frames 1:60 --output build/imported --blender C:/path/to/blender.exe
.\render.cmd import-scene --input path/to/scene.glb --output build/imported_glb --blender C:/path/to/blender.exe
```

可以直接使用场景相对贴图，或者设置 `DOT_MATERIAL_LIBRARY` 指向自己准备的缓存目录（默认 `~/RayForgeMaterials`）。缓存格式与材质字段详见[场景规范](SCENE_V2_zh.md)。

## 范围与依赖

RayForge 是独立项目，调用 NVIDIA OptiX，不是 NVIDIA 官方产品。公开版不含 NVIDIA SDK 头文件、CUDA 库、Blender、FFmpeg、第三方模型素材或预编译本机/GPU二进制。详见[第三方依赖说明](THIRD_PARTY.md)。已在 Windows 和 RTX 4060 8 GB 验证，其他系统尚未实测。

[场景规范 v1](SCENE_V1_zh.md) · [场景规范 v2](SCENE_V2_zh.md) · [构建指南](BUILD.zh-CN.md)

原创工程源码采用 [MIT 许可证](LICENSE)，外部依赖遵循各自许可证。
