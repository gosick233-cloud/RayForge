"""Compact binary mesh cache and material bindings for the renderer and DCC bridge."""
import bisect, math, struct
from pathlib import Path
import materials

TEX_KEYS=('base','normal','roughness','metallic','ao','height','opacity','emission','arm')
SCALARS={
    'metallic':(0,0,1),'roughness':(.45,.02,1),'normal_strength':(1,0,10),
    'bump':(0,-10,10),'opacity':(1,0,1),'alpha_cutoff':(.5,0,1),
    'transmission':(0,0,1),'ior':(1.5,1,4),'coat':(0,0,1),'anisotropy':(0,-.99,.99),
    'subsurface':(0,0,1),'displacement':(0,-1e4,1e4),'uv_rotation':(0,-1e5,1e5),'coat_roughness':(.12,.02,1)}
VECTOR={'base_color':([.5]*3,0,1),'emission':([0]*3,0,1e4),'uv_scale':([1,1],-1e5,1e5),'uv_offset':([0,0],-1e5,1e5)}
MAP_FIELDS={k+'_texture':k for k in TEX_KEYS}
ANIM=set(SCALARS)|set(VECTOR)
IMAGE_TYPES={'.png','.jpg','.jpeg','.ppm','.bmp','.tif','.tiff'}
def checked_file(p):
    if not p.is_file() or p.suffix.lower() not in IMAGE_TYPES:raise ValueError(f'Unsupported or missing texture: {p}')
    with p.open('rb') as f:magic=f.read(8)
    if not magic.startswith((b'P6',b'\xff\xd8',b'\x89PNG\r\n\x1a\n',b'BM',b'II*\x00',b'MM\x00*')):
        raise ValueError(f'Invalid image header: {p}')

def binding(scene,d,path):
    from scene import obj,number,vec,boolean,track,fail,string,literal
    obj(d,path,ANIM|set(MAP_FIELDS)|{'keys','interpolation','library','normal_dx','base_alpha','unlit','toon','maps','flip_v','base_sequence','emission_sequence'})
    raw={}
    if 'library' in d:
        src=materials.manifest(string(d['library'],path+'.library'))
        raw=materials.maps(src)
        scene.assets.add(src)
        scene.libraries.add(d['library'])
    dx=raw.pop('normal_dx',False)
    for key,channel in MAP_FIELDS.items():
        if key in d:
            if d[key] is None:raw.pop('base_color' if channel=='base' else channel,None);continue
            raw['base_color' if channel=='base' else channel]=(scene.asset(d[key],path+'.'+key,IMAGE_TYPES),channel in ('base','emission'))
    if 'maps' in d:
        for k,v in obj(d['maps'],path+'.maps',set(TEX_KEYS)|{'base_color'}).items():
            obj(v,path+'.maps.'+k,{'file','srgb'})
            raw['base_color' if k=='base' else k]=(scene.asset(v['file'],path+'.maps.'+k,IMAGE_TYPES),boolean(v.get('srgb',k in ('base','base_color','emission')),path))
    def register(p,mode):
        key=(p,mode)
        if key not in scene.tex:
            checked_file(p);scene.assets.add(p)
            if len(scene.tex)>=4096:fail(path,'too many texture bindings')
            scene.tex[key]=len(scene.tex)
        return scene.tex[key]
    sequences={}
    for name in ('base','emission'):
        field=name+'_sequence'
        if field not in d:continue
        frames=[];ids=[]
        for entry in d[field]:
            obj(entry,path+'.'+field,['frame','file'])
            f=entry['frame']
            if type(f) is not int or f<1 or frames and f<=frames[-1]:fail(path,'image sequence frames must increase')
            frames.append(f);ids.append(register(scene.asset(entry['file'],path+'.'+field,IMAGE_TYPES),1))
        if not frames:fail(path,'empty image sequence')
        sequences[TEX_KEYS.index(name)]=(frames,ids)
    indices=[]
    for k in TEX_KEYS:
        entry=raw.get('base_color' if k=='base' else k)
        if entry is None:indices.append(-1);continue
        p,srgb=entry
        mode=2 if k=='height' and p.suffix.lower() in ('.png','.tif','.tiff') else int(srgb)
        indices.append(register(p,mode))
    flags=sum(1<<i for i,k in enumerate(['normal_dx','base_alpha','unlit','toon','flip_v'])
              if boolean(d.get(k,dx if i==0 else False),path+'.'+k))
    defaults={k:v[0] for k,v in {**SCALARS,**VECTOR}.items()}
    if 'base_color' in raw or 'base_sequence' in d:defaults['base_color']=[1]*3
    if 'emission' in raw or 'emission_sequence' in d:defaults['emission']=[1]*3
    if 'metallic' in raw or 'arm' in raw:defaults['metallic']=1
    if 'roughness' in raw or 'arm' in raw:defaults['roughness']=1
    if 'height' in raw and 'normal' not in raw and not d.get('displacement'):defaults['bump']=.002
    def parse(data,s,where):
        a=s.copy()
        for k,(v,l,h) in SCALARS.items():
            if k in data:a[k]=number(data[k],where+'.'+k,l,h)
        for k,(v,l,h) in VECTOR.items():
            if k in data:a[k]=vec(data[k],where+'.'+k,len(v),l,h)
        return a
    tr=track(d,path,parse(d,parse(defaults,{},path),path),parse,ANIM)
    if any(s['displacement']!=tr.values[0][1]['displacement'] for _,s in tr.values):
        fail(path,'animate displaced geometry via a mesh cache')
    def at(f):
        m=tr.at(f)
        for index,(keys,vals) in sequences.items():indices[index]=vals[max(0,bisect.bisect_right(keys,f)-1)]
        return struct.pack('<24f10i',*m['base_color'],m['metallic'],m['roughness'],*m['emission'],
            m['normal_strength'],m['bump'],*m['uv_scale'],*m['uv_offset'],m['opacity'],m['alpha_cutoff'],
            m['transmission'],m['ior'],m['coat'],m['anisotropy'],m['subsurface'],m['displacement'],
            math.radians(m['uv_rotation']),m['coat_roughness'],*indices,flags)
    if tr.values[0][1]['displacement'] and 'height' not in raw:fail(path,'displacement needs a height map')
    return at,bool(tr.values[0][1]['displacement'])

def encode_mesh(vertices,triangles):
    v=struct.Struct('<8f');t=struct.Struct('<3I')
    data=bytearray(8+v.size*len(vertices)+t.size*len(triangles))
    struct.pack_into('<2I',data,0,len(vertices),len(triangles))
    off=8
    for x in vertices:v.pack_into(data,off,*x);off+=v.size
    for x in triangles:t.pack_into(data,off,*x);off+=t.size
    return data

class Cache:
    def __init__(self,scene,rows,path):
        from scene import obj,integer,fail,field
        self.keys=[];self.files=[];self.nv=0;self.nf=0
        if not rows:fail(path,'empty mesh cache')
        for row in rows:
            obj(row,path,{'frame','file'})
            key=integer(field(row,'frame',path),path+'.frame')
            if self.keys and key<=self.keys[-1]:fail(path,'cache frames must increase')
            p=scene.asset(field(row,'file',path),path,{'.dmesh'})
            with p.open('rb') as f:head=f.read(8)
            if len(head)!=8:fail(path,'missing mesh header')
            nv,nf=struct.unpack('<2I',head)
            if nv<3 or nf<1 or 8+nv*32+nf*12!=p.stat().st_size:fail(path,'invalid mesh size')
            self.keys.append(key);self.files.append(p)
            self.nv=max(self.nv,nv);self.nf=max(self.nf,nf)
    def at(self,f):return self.files[max(0,bisect.bisect_right(self.keys,f)-1)]


def environment(path):
    """Return a little-endian, top-down, scene-linear float RGB panorama."""
    import subprocess,shutil
    if path.suffix.lower()=='.pfm':
        raw=path.read_bytes()
    else:
        ff=shutil.which('ffmpeg')
        if not ff:raise ValueError('HDR panorama conversion requires FFmpeg, or use a linear RGB .pfm file')
        raw=subprocess.check_output([ff,'-v','error','-i',str(path),'-frames:v','1','-f','image2pipe','-c:v','pfm','-pix_fmt','gbrpf32le','pipe:1'])
    header,size,scale,data=raw.split(b'\n',3)
    w,h=map(int,size.split())
    if header.strip()!=b'PF' or float(scale)!=-1 or len(data)!=w*h*12:raise ValueError(f'Expected RGB float little-endian PFM: {path}')
    pixels=b''.join(data[y*w*12:(y+1)*w*12] for y in reversed(range(h)))
    if path.suffix.lower() in {'.jpg','.jpeg','.png'}:
        from array import array
        pixels=array('f',(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in array('f',pixels))).tobytes()
    return w,h,pixels


class Volume:
    def __init__(self,scene,d,where):
        from scene import obj,integer,vec,number,field,fail
        obj(d,where,{'cache','file','density','color','emission','steps'})
        self.keys=[];self.files=[]
        rows=d['cache'] if 'cache' in d else [dict(frame=1,file=field(d,'file',where))]
        if not rows:fail(where,'empty volume')
        for row in rows:
            key=integer(field(row,'frame',where),where)
            if self.keys and key<=self.keys[-1]:fail(where,'frames must increase')
            src=scene.asset(field(row,'file',where),where,{'.dvol'})
            with src.open('rb') as f:head=f.read(12)
            if len(head)!=12:fail(where,'missing volume header')
            x,y,z=struct.unpack('<3I',head)
            if min(x,y,z)<1 or x*y*z>134217728 or src.stat().st_size!=60+x*y*z*4:fail(where,'invalid volume')
            self.files.append(src);self.keys.append(key)
        self.params=struct.pack('<7fI',*vec(d.get('color',[.6,.68,.76]),where,3,0,100),
                                *vec(d.get('emission',[0,0,0]),where,3,0,1e4),
                                number(d.get('density',1),where,0,1e6),integer(d.get('steps',64),where,1,1024))
    def at(self,f):return self.files[max(0,bisect.bisect_right(self.keys,f)-1)]

def ies_profile(path):
    """Resample a Type-C photometric web to one-degree polar/azimuth bins."""
    from array import array
    lines=path.read_text(encoding='ascii',errors='replace').splitlines()
    stop=next((i for i,line in enumerate(lines) if line.strip().upper()=='TILT=NONE'),None)
    if stop is None:raise ValueError(f'{path}: expected TILT=NONE')
    values=[float(x) for line in lines[stop+1:] for x in line.replace(',',' ').split()]
    if len(values)<13 or values[5]!=1:raise ValueError(f'{path}: only type C IES photometry is supported')
    n,h=int(values[3]),int(values[4])
    v=values[13:13+n];u=values[13+n:13+n+h];data=values[13+n+h:]
    if n<2 or h<1 or len(data)!=h*n or max(data)<=0:raise ValueError(f'{path}: malformed IES web')
    scale=1/max(data)
    def loc(a,x):
        i=max(0,min(len(a)-2,bisect.bisect_right(a,x)-1))
        return i,max(0.,min(1.,(x-a[i])/(a[i+1]-a[i])))
    def sample(i,z):
        if not v[0]<=z<=v[-1]:return 0
        j,t=loc(v,z);return (data[i*n+j]*(1-t)+data[i*n+j+1]*t)*scale
    table=array('f')
    for az in range(360):
        x=az
        if u[-1]<=180:x=min(az,360-az)
        if u[-1]<=90:x=min(x,180-x)
        if h==1:table.extend(sample(0,z) for z in range(181))
        else:
            i,t=loc(u,x)
            table.extend(sample(i,z)*(1-t)+sample(i+1,z)*t for z in range(181))
    return table.tobytes()


def day_sky(params):
    """Low-resolution daylight dome with approximate Rayleigh and aerosol lobes."""
    from array import array
    sun,turbidity=params
    w,h=512,256
    result=array('f')
    for y in range(h):
        a=math.pi*(y+.5)/h
        z=math.cos(a);r=math.sin(a)
        air=1/(max(z,0)+.09)
        for x in range(w):
            b=math.tau*((x+.5)/w-.5)
            c=max(-1,min(1,r*(sun[0]*math.cos(b)+sun[2]*math.sin(b))+sun[1]*z))
            ray=.75*(1+c*c)
            mie=.035*turbidity/(1.64-1.6*c)**1.5
            mix=max(0.,min(1.,(z+.035)/.07))
            for beta,ground in zip((.095,.193,.39),(.12,.11,.10)):
                t=math.exp(-air*(beta+.025*turbidity))
                light=(1-t)*(ray*beta+.025*turbidity*mie)/(beta+.025*turbidity)
                result.append(mix*(light+15*max(0,(c-.9998)/.0002))+(1-mix)*ground)
    return w,h,result.tobytes()
