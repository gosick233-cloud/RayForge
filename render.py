"""User entry point for RayForge. Standard library only."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,re,shutil,struct,subprocess,sys,tempfile,time,zlib
HOME=Path(__file__).resolve().parent
sys.path.insert(0,str(HOME/'src'))
from scene import Scene,SceneError,SAMPLES,ENGINE,sane_dim,QUALITY
import materials
from concurrent.futures import ThreadPoolExecutor

NATIVE=HOME/'bin'/'optix-render.exe'
BIN=HOME/'bin'
MANIFEST='optix_output.json'
LOCK='.optix_output.lock'
EXTENSIONS=('ppm','png','exr')
RANGE=re.compile(r'([0-9]+)(?::([0-9]+))?$')
FILE_RE=re.compile(r'f_([0-9]{6})\.(ppm|png)$')
def bad(message):raise SceneError(message)
def load_scene(p):
    a=Path(p)
    return Scene(a/'scene.json' if a.is_dir() else a)
def frame_selection(s,available):
    if not s:return list(range(available[0],available[1]+1))
    result=set()
    for a in s.split(','):
        m=RANGE.fullmatch(a.strip())
        if not m:bad('frames: use 1:48, 12, or 1:4,20,35:40; ranges are inclusive.')
        lo=int(m[1]);hi=int(m[2] or m[1])
        if not available[0]<=lo<=hi<=available[1]:bad(f'frames: {a!r} falls outside {available[0]}:{available[1]}.')
        result.update(range(lo,hi+1))
    return sorted(result)
def shape(s,scene):
    if not s:return scene.w,scene.h
    x=re.fullmatch(r'([0-9]+)[xX]([0-9]+)',s)
    if not x:bad('size: write WIDTHxHEIGHT, e.g. 1920x1080')
    return sane_dim([int(x[1]),int(x[2])],'size')
def filename(f,ext):return f'f_{f:06d}.{ext}'
def frame_file_good(f,w,h,ext):
    if not f.is_file():return False
    with f.open('rb') as x:
        if ext=='exr':
            head=x.read(4096)
            data=b'dataWindow\x00box2i\x00'+struct.pack('<5I',16,0,0,w-1,h-1)
            return head[:4]==b'\x76\x2f\x31\x01' and data in head and f.stat().st_size>=w*h*4*28
        if ext=='ppm':
            header=f'P6\n{w} {h}\n255\n'.encode()
            return x.read(len(header))==header and f.stat().st_size==len(header)+w*h*3
        a=x.read(24)
        if len(a)!=24 or a[:16]!=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' or struct.unpack('>II',a[16:24])!=(w,h):return False
        if f.stat().st_size<57:return False
        x.seek(-12,os.SEEK_END);return x.read()==b'\x00\x00\x00\x00IEND\xaeB\x60\x82'
def write_json(path,value):
    tmp=path.with_name(path.name+'.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    tmp.replace(path)
def path_exists_file(p,what):
    if not p.is_file():bad(f'Missing {what}: {p}')
    return p
def device_args():
    for f in (NATIVE,BIN/'render.optixir',BIN/'fast.optixir',BIN/'post.ptx'):path_exists_file(f,'compiled renderer')
    return str(NATIVE),str(BIN)
def runtime_env():
    return dict(os.environ)
def device_probe(gpu):
    exe,bin=device_args()
    subprocess.run([exe,'--probe',bin,str(gpu)],check=True,env=runtime_env())
def stamp():
    return datetime.datetime.now().astimezone().strftime('%Y%m%d_%H%M%S_%f')
def summary(s,w,h,frames,spp,gpu,fmt):
    return {'engine':ENGINE,**s.desc(),'output_size':[w,h],'selected_frames':frames,'samples':spp,'gpu_index':gpu,'format':fmt}
def engine_snapshot(info):
    keys=('engine','renderer_id','schema','input_fingerprint','output_size','samples','format','fps','gpu_index','quality','transparent','denoise','shutter')
    return {k:info.get(k) for k in keys}
def png_from_ppm(src,dest,w,h):
    p=src.read_bytes()
    alpha=src.suffix=='.pam'
    head=(f'P7\nWIDTH {w}\nHEIGHT {h}\nDEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n' if alpha else f'P6\n{w} {h}\n255\n').encode()
    stride=4 if alpha else 3
    if not p.startswith(head) or len(p)!=len(head)+w*h*stride:bad(f'Incomplete frame: {src}')
    rgb=memoryview(p)[len(head):]
    def chunk(fp,tag,data):
        fp.write(struct.pack('>I',len(data)));fp.write(tag);fp.write(data)
        fp.write(struct.pack('>I',zlib.crc32(data,zlib.crc32(tag))))
    t=dest.with_suffix('.png.part')
    with t.open('xb') as o:
        o.write(b'\x89PNG\r\n\x1a\n')
        chunk(o,b'IHDR',struct.pack('>IIBBBBB',w,h,8,6 if alpha else 2,0,0,0))
        chunk(o,b'sRGB',b'\x00')
        q=zlib.compressobj(4);row=w*stride
        blocks=[]
        for i in range(h):
            blocks.append(q.compress(b'\x00'));blocks.append(q.compress(rgb[i*row:(i+1)*row]))
        blocks.append(q.flush())
        chunk(o,b'IDAT',b''.join(blocks))
        chunk(o,b'IEND',b'')
    t.rename(dest)
def configured(a):
    s=load_scene(a.scene)
    if a.quality:s.quality=a.quality
    if a.denoise is not None:s.denoise=a.denoise
    if a.transparent:s.transparent=True
    if a.format is None:a.format='png' if s.transparent else 'ppm'
    if s.transparent and a.format=='ppm':bad('Transparent output requires PNG or EXR')
    return s

def verify(a):
    s=configured(a);w,h=shape(a.size,s)
    frames=frame_selection(a.frames,(s.begin,s.end));s.cameras_and_lights(frames,w,h)
    if a.gpu is not None:device_probe(a.gpu)
    print(json.dumps(summary(s,w,h,frames,a.samples or s.samples,a.gpu,a.format),ensure_ascii=False,indent=2))
def stream_frames(cmd,s,stage,frames,w,h,spp,fmt,dest):
    # Keep at most one cache packet and two uncompressed frames on disk.
    prior={};conversions=[];pack_time=0.
    def png(frame):
        start=time.perf_counter()
        source=stage/'ppm'/filename(frame,'pam' if s.transparent else 'ppm')
        png_from_ppm(source,dest/filename(frame,'png'),w,h)
        source.unlink()
        return time.perf_counter()-start
    def wait(child,token):
        for line in child.stdout:
            if line.strip()==token:return
            print(line,end='',flush=True)
        bad(f'Native render stopped before {token}')
    with ThreadPoolExecutor(max_workers=1) as pool,subprocess.Popen([*cmd,'--session'],env=runtime_env(),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf8',errors='replace') as child:
        try:
            wait(child,'session_ready')
            for f in frames:
                start=time.perf_counter()
                with (stage/'frame.bin').open('wb') as output:s.packet(output,w,h,f,prior,spp,fmt)
                pack_time+=time.perf_counter()-start
                child.stdin.write('render\n');child.stdin.flush()
                wait(child,'frame_ready')
                if fmt=='png':
                    if conversions:conversions[-1].result()
                    conversions.append(pool.submit(png,f))
        finally:
            child.stdin.close()
        child.stdout.read()
        if child.wait():bad('GPU process stopped unexpectedly')
    return pack_time,sum(x.result() for x in conversions)

def render(a):
    s=configured(a);w,h=shape(a.size,s)
    all_frames=frame_selection(a.frames,(s.begin,s.end))
    s.cameras_and_lights(all_frames,w,h)
    spp=a.samples or s.samples;info=summary(s,w,h,all_frames,spp,a.gpu,a.format)
    dest=Path(a.output).resolve();manifest=dest/MANIFEST
    if a.dry_run:
        info['destination']=str(dest);info['dry_run']=True
        print(json.dumps(info,indent=2,ensure_ascii=False));return
    exe,bin=device_args()
    hsh=hashlib.sha256()
    for f in [NATIVE,BIN/'render.optixir',BIN/'fast.optixir',BIN/'post.ptx']:
        with f.open('rb') as p:hsh.update(hashlib.file_digest(p,'sha256').digest())
    info['renderer_id']=hsh.hexdigest()
    if dest.exists() and not dest.is_dir():bad(f'Output path is not a directory: {dest}')
    dest.mkdir(parents=True,exist_ok=True)
    try:l=(dest/LOCK).open('x',encoding='utf-8')
    except FileExistsError:bad(f'Output is locked: {dest/LOCK}. Use another directory. If a previous render was interrupted, only remove the lock after verifying it stopped.')
    previous=None
    try:
        with l:l.write(json.dumps({'pid':os.getpid(),'start':stamp()},indent=2))
        targets=list(dest.glob('f_??????.*'))
        snap=engine_snapshot(info)
        if manifest.is_file():
            previous=json.loads(manifest.read_text(encoding='utf-8'))
            if engine_snapshot(previous)!=snap:bad(f'Output uses different render settings or scene: {dest}. Choose a new directory.')
        elif targets:bad(f'Output has previous frames but no {MANIFEST}. Choose a new directory.')
        existing=[f for f in all_frames if (dest/filename(f,a.format)).exists()]
        if existing:
            if not a.resume:bad(f'{len(existing)} requested frame(s) already exist. Use --resume if settings are unchanged.')
            bad_existing=[f for f in existing if not frame_file_good(dest/filename(f,a.format),w,h,a.format)]
            if bad_existing:bad(f'Invalid existing frame {bad_existing[0]}; keep it for diagnosis and choose a fresh output folder.')
        existing_set=set(existing)
        frames=[f for f in all_frames if f not in existing_set]
        if not frames:
            print(f'All {len(existing)} requested frames already verified in {dest}');return
        info['destination']=str(dest)
        info['status']='rendering'
        job=stamp()
        report=dest/('timings_'+job+'.csv')
        info['latest_timings']=report.name
        write_json(manifest,info)
        ts=time.perf_counter()
        with tempfile.TemporaryDirectory(prefix='dot-optix-') as d:
            stage=Path(d)
            intermediate=stage/'ppm' if a.format=='png' else dest
            intermediate.mkdir(exist_ok=True)
            native=stage/'scene.bin'
            stream=a.format=='png' or any(len(getattr(g[0],'keys',()))>1 for g in s.geometry) or bool(s.volumes)
            s.pack(native,w,h,frames,spp,a.format,header_only=stream)
            compile_time=time.perf_counter()-ts
            cmd=[exe,bin,str(native),str(intermediate),str(spp),str(a.gpu),str(report)]
            ts=time.perf_counter()
            if stream:
                packet_time,convert_time=stream_frames(cmd,s,stage,frames,w,h,spp,a.format,dest)
                compile_time+=packet_time
                info['overlapped_output']=True
            else:
                subprocess.run(cmd,check=True,env=runtime_env())
                convert_time=0.
            gpu_time=time.perf_counter()-ts
        missing=[f for f in all_frames if not frame_file_good(dest/filename(f,a.format),w,h,a.format)]
        if missing:bad(f'Output verification failed on frame {missing[0]}')
        info.update(status='complete',new_frames=len(frames),skipped=len(existing),
                    input_conversion_seconds=round(compile_time,4),render_process_seconds=round(gpu_time,4),
                    png_conversion_seconds=round(convert_time,4))
        write_json(manifest,info)
        print(f'{len(frames)} new frame(s) verified in {dest}',flush=True)
    finally:
        try:(dest/LOCK).unlink()
        except FileNotFoundError:pass
def encode(a):
    d=Path(a.input).resolve()
    if not d.is_dir():bad(f'Missing input image directory: {d}')
    m=d/MANIFEST
    provenance=json.loads(m.read_text(encoding='utf-8')) if m.is_file() else {}
    ext=a.format or provenance.get('format') or 'ppm'
    if ext=='exr':bad('Use develop to convert EXR to a PNG sequence, then encode that directory.')
    candidates=sorted((int(k[1]),f) for f in d.iterdir() if (k:=FILE_RE.fullmatch(f.name)) and k[2]==ext)
    if not candidates:bad(f'No {ext} image sequence in {d}')
    f0=candidates[0][0];f1=candidates[-1][0]
    frames=frame_selection(a.frames,(f0,f1))
    if frames!=list(range(frames[0],frames[-1]+1)):bad('Encode a contiguous frame range, e.g. 1:48.')
    for f in frames:path_exists_file(d/filename(f,ext),'numbered frame')
    fps=a.fps or provenance.get('fps')
    if not fps or not 1<=fps<=240:bad('Set --fps 24 (or use a renderer output with a manifest).')
    exe=str(path_exists_file(Path(a.ffmpeg).resolve(),'FFmpeg executable')) if a.ffmpeg else shutil.which('ffmpeg')
    if not exe:bad('FFmpeg needed only for MP4. Supply --ffmpeg "X:/path/ffmpeg.exe" or place it on PATH.')
    dest=Path(a.output).resolve()
    if dest.suffix.lower()!='.mp4' or dest.exists():bad('Output must be a new .mp4 file; nothing is overwritten.')
    dest.parent.mkdir(parents=True,exist_ok=True)
    audio=Path(a.audio).resolve() if a.audio else None
    temp=dest.with_name(dest.stem+'.part.mp4')
    if temp.exists():bad(f'Temporary encoding output already exists: {temp}')
    cmd=[exe,'-nostdin','-hide_banner','-v','warning','-n','-framerate',str(fps),'-start_number',str(frames[0]),
         '-i',str(d/('f_%06d.'+ext))]
    if audio:cmd+=['-i',str(path_exists_file(audio,'audio'))]
    cmd+=['-map','0:v:0','-frames:v',str(len(frames)),'-vf',
          'scale=in_range=pc:out_range=tv:out_color_matrix=bt709:flags=lanczos+accurate_rnd,format=yuv420p',
          '-c:v','libx264','-crf',str(a.crf),'-preset','medium','-pix_fmt','yuv420p','-color_range','tv',
          '-colorspace','bt709','-color_trc','iec61966-2-1','-color_primaries','bt709','-movflags','+faststart']
    cmd+=['-map','1:a:0','-c:a','aac','-b:a','192k','-af','apad','-t',str(len(frames)/fps)] if audio else ['-an']
    t=time.perf_counter()
    subprocess.run([*cmd,str(temp)],check=True)
    subprocess.run([exe,'-nostdin','-v','error','-xerror','-i',str(temp),'-f','null','-'],check=True)
    temp.rename(dest)
    print(f'Encoded and decoded {dest} at {fps} fps ({len(frames)} source frames, {time.perf_counter()-t:.2f}s).')
def blender_exe(a):
    location=a.blender or HOME/'tools'/'blender-4.3.2-windows-x64'/'blender.exe'
    if not a.blender and not Path(location).is_file():location=shutil.which('blender') or location
    return path_exists_file(Path(location).resolve(),'Blender executable')
def develop(a):
    cmd=[str(blender_exe(a)),'--background','--factory-startup','--disable-autoexec','--python-exit-code','7',
         '--python',str(HOME/'src'/'develop.py'),'--','--input',str(Path(a.input).resolve()),'--output',str(Path(a.output).resolve()),
         '--view',a.view,'--exposure',str(a.exposure),'--outline',str(a.outline)]
    subprocess.run(cmd,check=True)
def export_blender(a):
    exe=blender_exe(a)
    source=path_exists_file(Path(a.blend).resolve(),'3D project')
    suffix=source.suffix.lower()
    if suffix not in ('.blend','.glb','.gltf','.obj','.fbx','.usd','.usda','.usdc','.usdz','.abc','.ply','.stl','.vdb'):
        bad('Choose a .blend, glTF/GLB, OBJ, FBX, Alembic, PLY, STL, VDB or USD project')
    dest=Path(a.output).resolve()
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):bad(f'Blender export needs a new or empty directory: {dest}')
    command=[str(exe),'--background','--factory-startup','--disable-autoexec','--threads','4',*([str(source)] if suffix=='.blend' else []),
             '--python-exit-code','7','--python',str(HOME/'src'/'export_blender.py'),'--','--output',str(dest)]
    if suffix!='.blend':command+=['--input',str(source)]
    if a.frames:command+=['--frames',a.frames]
    if a.freeze_deformation:command+=['--freeze-deformation']
    if a.strict_materials:command+=['--strict-materials']
    with tempfile.TemporaryDirectory(prefix='dot-optix-blender-') as scratch:
        e=dict(os.environ)
        for k in ['CONFIG','SCRIPTS','EXTENSIONS','DATAFILES']:
            d=Path(scratch)/k;d.mkdir();e['BLENDER_USER_'+k]=str(d)
        subprocess.run(command,check=True,env=e)
    s=load_scene(dest)
    print(json.dumps(s.desc(),indent=2,ensure_ascii=False))
    print(f'Next: render.cmd render --scene "{dest / "scene.json"}" --output "YOUR_FRAME_DIRECTORY"')
def parser():
    p=argparse.ArgumentParser(prog='render.cmd',description='Independent Windows RTX renderer. OptiX triangle traversal + CUDA shading. No CPU fallback.')
    p.add_argument('--version',action='version',version=ENGINE)
    sub=p.add_subparsers(dest='command',required=True)
    for cmd,func,help in [('verify',verify,'validate JSON, local assets, requested camera/light poses and optional GPU'),
                          ('render',render,'render a new or resumed sequence into a specified folder')]:
        q=sub.add_parser(cmd,help=help)
        q.add_argument('--scene',required=True,help='scene.json file or directory containing scene.json')
        q.add_argument('--frames',help='1:48, 12, or 1:4,20,35:40; default is the entire scene range')
        q.add_argument('--size',help='WIDTHxHEIGHT (even), default from scene')
        q.add_argument('--samples',type=int,choices=SAMPLES)
        q.add_argument('--gpu',type=int,default=0 if cmd=='render' else None)
        q.add_argument('--format',choices=EXTENSIONS)
        q.add_argument('--quality',choices=QUALITY)
        mode=q.add_mutually_exclusive_group()
        mode.add_argument('--denoise',action=argparse.BooleanOptionalAction)
        mode.add_argument('--temporal',dest='denoise',action='store_const',const='temporal')
        q.add_argument('--transparent',action='store_true')
        if cmd=='render':
            q.add_argument('--output',required=True)
            q.add_argument('--resume',action='store_true',help='only skip matching and valid existing frames')
            q.add_argument('--dry-run',action='store_true',help='validate without writing or initializing the GPU')
        q.set_defaults(run=func)
    q=sub.add_parser('materials',help='list offline PBR manifests in DOT_MATERIAL_LIBRARY')
    q.set_defaults(run=lambda a:print(json.dumps({'root':str(materials.root()),'cached':list(materials.cached())},indent=2,ensure_ascii=False)))
    q=sub.add_parser('doctor',help='verify real NVIDIA RT hardware and load the device programs')
    q.add_argument('--gpu',type=int,default=0)
    q.set_defaults(run=lambda a:device_probe(a.gpu))
    for command in ('export-blender','import-scene'):
        q=sub.add_parser(command,help='Bake evaluated animation, cameras and materials with headless Blender')
        q.add_argument('--blender',help='Blender executable, defaults to the portable installation')
        q.add_argument('--blend' if command=='export-blender' else '--input',dest='blend',required=True)
        q.add_argument('--output',required=True)
        q.add_argument('--frames',help='Source timeline start:end (output is renumbered from 1)')
        q.add_argument('--freeze-deformation',action='store_true',help='Keep first frame geometry and animate transforms')
        q.add_argument('--strict-materials',action='store_true',help='Fail when a material cannot be represented')
        q.set_defaults(run=export_blender)
    q=sub.add_parser('develop',help='EXR to 16-bit PNG using Blender OpenColorIO')
    q.add_argument('--input',required=True);q.add_argument('--output',required=True)
    q.add_argument('--blender');q.add_argument('--view',default='AgX');q.add_argument('--exposure',type=float,default=0)
    q.add_argument('--outline',type=int,choices=range(0,17),default=0)
    q.set_defaults(run=develop)
    q=sub.add_parser('encode',help='optional FFmpeg to MP4; not needed for rendering')
    q.add_argument('--input',required=True);q.add_argument('--output',required=True)
    q.add_argument('--frames');q.add_argument('--fps',type=float);q.add_argument('--ffmpeg')
    q.add_argument('--format',choices=('png','ppm'));q.add_argument('--audio')
    q.add_argument('--crf',type=int,default=17,choices=range(0,52),metavar='0..51')
    q.set_defaults(run=encode)
    return p
if __name__=='__main__':
    args=parser().parse_args()
    try:
        if getattr(args,'gpu',None) is not None and args.gpu<0:bad('GPU index cannot be negative.')
        args.run(args)
    except (SceneError,UnicodeError,OSError,KeyError,ValueError) as e:
        sys.exit(f'Renderer error: {e}')
    except subprocess.CalledProcessError as e:
        sys.exit(f'Renderer child process stopped with exit code {e.returncode}. See the diagnostic above.')
