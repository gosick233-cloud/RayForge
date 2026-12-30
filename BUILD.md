# Build RayForge from source

[中文](BUILD.zh-CN.md)

Tested on Windows x64 with Python 3.12.10, MinGW-w64 g++ 16.1 UCRT and an RTX 4060. Obtain each dependency from its official distribution and comply with its own license. None of the following SDKs or runtimes is distributed in this repository.

1. Install [Python 3.12.10](https://www.python.org/downloads/release/python-31210/), ensure `python` is available on PATH, or extract its optional official Windows embeddable package into `runtime/`.
2. Install a C++20-capable MinGW-w64 g++ (tested with [WinLibs](https://winlibs.com/), x64 UCRT). Put it on PATH or use the explicit `-Gcc` parameter.
3. Obtain [OptiX 9.0.0 API headers](https://github.com/NVIDIA/optix-dev/tree/v9.0.0) from NVIDIA and put the include contents under `tools/sdk/optix/`.
4. Obtain CUDA 12.8 Windows AMD64 components via [NVIDIA CUDA redistributable index](https://developer.download.nvidia.com/compute/cuda/redist/redistrib_12.8.1.json) or the [CUDA toolkit](https://developer.nvidia.com/cuda-toolkit-archive). Put the CUDA 12.8.90 runtime include contents under `tools/sdk/cuda/`, and CUDA NVRTC 12.8.93 DLLs `nvrtc64_120_0.dll` and `nvrtc-builtins64_128.dll` under `tools/sdk/nvrtc/`. See [NVRTC documentation](https://docs.nvidia.com/cuda/archive/12.8.1/nvrtc/index.html).
5. With a compatible NVIDIA driver installed, execute:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1
# Or explicitly specify paths:
# powershell -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1 -Gcc C:/path/to/g++.exe -Python C:/path/to/python.exe
.\render.cmd doctor
```

This writes the four local native/GPU artifacts to `bin/`; NVIDIA CUDA driver and OptiX runtime are loaded from the installed driver. Render with the [quick start](README.md).

Optional Blender 4.3.2+ for DCC import and EXR development: [download](https://www.blender.org/download/). Set `--blender` explicitly or put it on PATH. Optional [FFmpeg](https://ffmpeg.org/download.html) for MP4 encoding.

The authored source does not include SDK header files or compiled NVIDIA-dependent artifacts. For redistribution of your own build, review NVIDIA's applicable license separately.
