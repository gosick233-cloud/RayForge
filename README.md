# RayForge

**English** · [简体中文](README.zh-CN.md)

A compact, code-driven GPU ray-tracing renderer for Windows and NVIDIA RTX. Build scenes from JSON or use the persistent Python API, then render still images or animation without opening a DCC application.

## What it does

- Native C++ host, CUDA device programs and NVIDIA OptiX hardware ray tracing; no CPU fallback.
- Three quality modes: fast, balanced and cinema, with optional denoising and temporal filtering.
- Instanced meshes, procedural primitives, animated transforms, cameras and lights; PBR textures, normal/displacement maps, transparency and transmission.
- PNG, PPM, and layered EXR output; optional FFmpeg video encoding.
- Optional headless Blender import/export and color-managed EXR development. No Blender install, assets, texture libraries or media are bundled.
- Scene formats `dot.optix.scene/1` and `dot.optix.scene/2`, preserved for existing scenes.

## Requirements

Windows x64, an NVIDIA RTX GPU with an OptiX 9-compatible driver, Python 3.12 (tested with 3.12.10), and the separately installed compiler/SDK listed in [Build from source](BUILD.md). This is a source release; build the native executable and GPU modules before rendering. Blender and FFmpeg are optional.

## Quick start

From a PowerShell terminal at the repository root, after completing [the build](BUILD.md):

```powershell
.\render.cmd doctor
.\render.cmd verify --scene examples/studio --frames 1,30,60
.\render.cmd render --scene examples/studio --frames 1 --quality balanced --samples 16 --format png --output build/preview
.\render.cmd render --scene examples/studio --quality balanced --temporal --output build/animation
.\render.cmd encode --input build/animation --output build/animation.mp4
```

The studio sample uses only analytic primitives and constant materials, with no external files. Encoding requires FFmpeg on PATH, or `--ffmpeg` pointing to its executable.

| Mode | Suggested starting point | Use |
|---|---|---|
| Fast | `--quality fast --samples 8` | Motion preview and straightforward lighting |
| Balanced | `--quality balanced --samples 8 --temporal` | Everyday animation and PBR |
| Cinema | `--quality cinema --samples 32 --denoise` | More complex lighting and reflections |

## Python API

```python
from dotoptix import Renderer

with Renderer("examples/studio", size=(1280, 720), samples=16,
              quality="balanced", format="png") as r:
    r.frame(1, "build/studio.png")
```

The compatibility module and scene schema retain their existing identifiers; the public project name is RayForge.

## Bring your own assets

```powershell
.\render.cmd export-blender --blend path/to/scene.blend --frames 1:60 --output build/imported --blender C:/path/to/blender.exe
.\render.cmd import-scene --input path/to/scene.glb --output build/imported_glb --blender C:/path/to/blender.exe
```

Use relative texture paths or configure a cache with `DOT_MATERIAL_LIBRARY` (default: `~/RayForgeMaterials`). See the [scene specification](SCENE_V2_zh.md) for the manifest and material fields. Formats supported by the installed Blender can be imported subject to its exporter limitations.

## Scope and dependencies

RayForge is an independent project built on NVIDIA OptiX. It is not an NVIDIA product. It does not redistribute NVIDIA SDK headers, CUDA libraries, Blender, FFmpeg, third-party assets or precompiled native/device binaries. See [third-party dependencies](THIRD_PARTY.md) and the build guide. Source compatibility and performance were tested on Windows and an RTX 4060 8 GB; other systems are not yet verified.

[Scene format v1 (中文)](SCENE_V1_zh.md) · [Scene format v2 (中文)](SCENE_V2_zh.md) · [Build](BUILD.md)

Original project source is released under the [MIT License](LICENSE); external dependencies are governed by their own terms.
