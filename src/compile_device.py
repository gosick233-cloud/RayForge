"""Compile the two device modules with an official portable NVIDIA runtime."""
from pathlib import Path
import ctypes as c
import subprocess
import sys
import os
import time
from ctypes import byref as ref, c_char_p as string, c_void_p as ptr, c_int as integer, c_size_t as size
root=Path(__file__).resolve().parents[1]
src=root/'src'
cache=root/'bin'
tools=root/'tools'/'sdk'
include=tools/'optix'
cudart=tools/'cuda'
nvrtc_bin=tools/'nvrtc'
os.add_dll_directory(str(nvrtc_bin))
os.environ['PATH']=str(nvrtc_bin)+os.pathsep+os.environ.get('PATH','')
c.WinDLL(str(nvrtc_bin/'nvrtc-builtins64_128.dll'))
lib=c.WinDLL(str(nvrtc_bin/'nvrtc64_120_0.dll'))
def api(name,*types):
    f=getattr(lib,name)
    f.restype=integer
    f.argtypes=list(types)
    return f
create=api('nvrtcCreateProgram',c.POINTER(ptr),string,string,integer,c.POINTER(string),c.POINTER(string))
compile=api('nvrtcCompileProgram',ptr,integer,c.POINTER(string))
logsz=api('nvrtcGetProgramLogSize',ptr,c.POINTER(size))
logget=api('nvrtcGetProgramLog',ptr,ptr)
destroy=api('nvrtcDestroyProgram',c.POINTER(ptr))
def check(code):
    if code:
        lib.nvrtcGetErrorString.restype=string
        raise RuntimeError(f'NVRTC {code}: {lib.nvrtcGetErrorString(code).decode()}')
opts=[b'--std=c++17',b'--gpu-architecture=compute_75',b'--use_fast_math',b'--restrict',b'--generate-line-info',b'--device-as-default-execution-space']
incs=[include,src,cudart]
nc=list((tools/'cuda_nvcc').glob('*/include'))
fold=[x for x in nc if x.exists()]
args=opts+[('--include-path='+str(x)).encode() for x in incs+fold]
for variant in ['raygen','fast','post']:
    name='raygen' if variant=='fast' else variant
    p=ptr()
    filename=src/(name+'.cu')
    check(create(ref(p),filename.read_bytes(),filename.name.encode(),0,None,None))
    s=time.perf_counter()
    actual=args+([b'--optix-ir'] if name=='raygen' else [])
    if variant=='fast':actual=actual+[b'-DSIMPLE_SCENE=1']
    status=compile(p,len(actual),(string*len(actual))(*actual))
    l=size()
    check(logsz(p,ref(l)))
    message=c.create_string_buffer(l.value)
    check(logget(p,message))
    if len(message.value):print(message.value.decode(),flush=True)
    check(status)
    ext='optixir' if name=='raygen' else 'ptx'
    cap='OptiXIR' if name=='raygen' else 'PTX'
    check(api('nvrtcGet'+cap+'Size',ptr,c.POINTER(size))(p,ref(l)))
    data=c.create_string_buffer(l.value)
    check(api('nvrtcGet'+cap,ptr,ptr)(p,data))
    (cache/(('render' if variant=='raygen' else variant)+'.'+ext)).write_bytes(data.raw if ext=='optixir' else data.value)
    check(destroy(ref(p)))
    assert l.value>0, name
    print(f'{name} {ext} {l.value} bytes, NVRTC compile {time.perf_counter()-s:.3f}s',flush=True)
