# Build from the editable engine source. Required only if modifying GPU/C++ code.
param([string]$Gcc="g++", [string]$Python="")
$ErrorActionPreference='Stop'
$root=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $root
try {
  if(-not $Python){$Python=Join-Path $root 'runtime\python.exe'; if(-not (Test-Path -LiteralPath $Python)){$Python=(Get-Command python -ErrorAction Stop).Source}}
  New-Item -ItemType Directory -Path 'bin' -Force | Out-Null
  if(-not (Test-Path -LiteralPath 'tools\sdk\optix\optix.h')){throw 'Missing pinned OptiX headers. See BUILD.md.'}
  if(-not (Test-Path -LiteralPath 'tools\sdk\cuda\cuda.h')){throw 'Missing CUDA 12.8.x headers. See BUILD.md.'}
  if(-not (Test-Path -LiteralPath 'tools\sdk\nvrtc\nvrtc64_120_0.dll')){throw 'Missing portable CUDA 12.8.x NVRTC. See BUILD.md.'}
  & $Python 'src\compile_device.py'
  if($LASTEXITCODE){throw 'Device module compilation failed.'}
  $dest=Join-Path $root 'bin\optix-render.exe'
  & $Gcc '-std=c++20' '-O3' '-DNDEBUG' '-municode' '-static' '-Itools/sdk/optix' '-Itools/sdk/cuda' 'src/render.cpp' '-lcfgmgr32' '-ladvapi32' '-lwindowscodecs' '-lole32' '-luuid' '-o' $dest
  if($LASTEXITCODE){throw 'C++ host compilation failed.'}
  & $dest '--probe' (Join-Path $root 'bin') 0
  if($LASTEXITCODE){throw 'GPU probe failed. Check NVIDIA driver.'}
}
finally { Pop-Location }
