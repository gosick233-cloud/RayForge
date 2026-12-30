"""Public Python API for interactive or scripted GPU frame rendering."""
import json,sys,subprocess,tempfile,shutil
from pathlib import Path

HOME=Path(__file__).resolve().parent
sys.path.insert(0,str(HOME/'src'))
from materials import load_material,cached
from scene import Scene,SAMPLES,QUALITY,sane_dim

class Renderer:
    """One persistent OptiX session. Use as a context manager, call frame() in any order."""
    def __init__(self,scene,*,size=None,samples=None,quality=None,gpu=0,format=None,denoise=None,assets=None):
        self.temp=tempfile.TemporaryDirectory(prefix='dot-session-')
        self.root=Path(self.temp.name)
        self.proc=None
        if isinstance(scene,dict):
            src=self.root/'scene.json'
            src.write_text(json.dumps(scene,ensure_ascii=False),encoding='utf-8')
            if assets:
                # Reference the caller's project without copying its assets.
                self.scene=Scene(src,asset_root=assets)
            else:self.scene=Scene(src)
        else:
            src=Path(scene)
            self.scene=Scene(src/'scene.json' if src.is_dir() else src)
        s=self.scene
        if quality is not None:s.quality=quality
        if denoise is not None:s.denoise=denoise
        self.spp=samples if samples is not None else s.samples
        self.format=format or ('png' if s.transparent else 'ppm')
        self.w,self.h=sane_dim(list(size),'size') if size else (s.w,s.h)
        if self.spp not in SAMPLES or s.quality not in QUALITY:raise ValueError('Unsupported quality or sample count')
        if self.format not in ('png','ppm','exr') or s.transparent and self.format=='ppm':raise ValueError('Use png/exr for alpha')
        self.gpu=gpu
        self.prior={}

    def _wait(self,token):
        log=[]
        for row in self.proc.stdout:
            if row.strip()==token:return log
            log.append(row.strip())
        raise RuntimeError('\n'.join(log) or 'Renderer exited before completing the request')

    def __enter__(self):
        path=self.root/'scene.bin'
        self.scene.pack(path,self.w,self.h,[],self.spp,self.format)
        cmd=[str(HOME/'bin'/'optix-render.exe'),str(HOME/'bin'),str(path),str(self.root),str(self.spp),str(self.gpu),
             str(self.root/'timings.csv'),'--session']
        self.proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                   text=True,encoding='utf8',errors='replace')
        self.startup=self._wait('session_ready')
        return self

    def frame(self,number,output=None):
        """Return PPM/PNG/EXR bytes or save them to a new file and return its Path."""
        if not self.proc:raise RuntimeError('Open the renderer with a with statement')
        if type(number) is not int or not self.scene.begin<=number<=self.scene.end:raise ValueError('Frame outside timeline')
        if output:
            dst=Path(output)
            if dst.suffix.lower()!='.'+self.format:raise ValueError('Output extension does not match format')
            if dst.exists():raise FileExistsError(dst)
        prior=self.prior.copy()
        with (self.root/'frame.bin').open('wb') as out:
            self.scene.packet(out,self.w,self.h,number,prior,self.spp,self.format)
        self.proc.stdin.write('render\n');self.proc.stdin.flush()
        self.last_log=self._wait('frame_ready')
        self.prior=prior
        src=self.root/f'f_{number:06d}.{"exr" if self.format=="exr" else "pam" if self.scene.transparent else "ppm"}'
        if self.format=='png':
            from render import png_from_ppm
            png=src.with_suffix('.png')
            png_from_ppm(src,png,self.w,self.h)
            src.unlink();src=png
        if output:
            dst.parent.mkdir(parents=True,exist_ok=True)
            with src.open('rb') as data,dst.open('xb') as out:shutil.copyfileobj(data,out)
            src.unlink()
            return dst
        result=src.read_bytes();src.unlink()
        return result

    def __exit__(self,*args):
        if self.proc:
            self.proc.stdin.close();self.proc.wait();self.proc.stdout.close()
            self.proc=None
        self.temp.cleanup()
