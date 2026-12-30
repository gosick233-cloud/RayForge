"""Scene schemas v1/v2, input validation, mesh conversion, and portable packed scene writer.
Coordinate system is right-handed Y-up. OBJ vertices use the same coordinates.
"""
from pathlib import Path
from dataclasses import dataclass
import bisect, hashlib, json, math, struct
from array import array
from scene_io import binding,Cache,encode_mesh,Volume,ies_profile
import shutil

SCHEMA='dot.optix.scene/1'
ENGINE='RayForge 2.0.0'
MAGIC=0x52584f44
VERSION=2
MAX_TRI=24_000_000
SAMPLES=(1,2,4,8,16,32,64,128,256)
QUALITY=("fast","balanced","cinema")

class SceneError(ValueError):pass
def fail(where,message):raise SceneError(f'{where}: {message}')
def literal(v,where,choices):
    if v not in choices: fail(where,f'expected one of {", ".join(map(str,choices))}; got {v!r}')
    return v
def obj(v,where,permitted=None):
    if not isinstance(v,dict):fail(where,'expected a JSON object')
    if permitted is not None and (unknown:=set(v)-set(permitted)):fail(where,'unknown field(s): '+', '.join(sorted(unknown)))
    return v
def seq(v,where,length=None):
    if not isinstance(v,list) or (length is not None and len(v)!=length):fail(where,f'expected a list'+(f' with {length} items' if length is not None else ''))
    return v
def number(v,where,minimum=-1e8,maximum=1e8):
    if type(v) not in (int,float) or not math.isfinite(v) or not minimum<=v<=maximum:fail(where,f'expected a finite number in [{minimum:g}, {maximum:g}]')
    return float(v)
def integer(v,where,minimum=1,maximum=1_000_000):
    if type(v) is not int or not minimum<=v<=maximum:fail(where,f'expected an integer in [{minimum}, {maximum}]')
    return v
def vec(v,where,n=3,lo=-1e8,hi=1e8):
    return tuple(number(c,f'{where}[{i}]',lo,hi) for i,c in enumerate(seq(v,where,n)))
def boolean(v,where):
    if type(v) is not bool:fail(where,'expected true or false')
    return v
def string(v,where):
    if not isinstance(v,str) or not v or len(v)>4096 or '\x00' in v:fail(where,'expected a nonempty string')
    return v
def field(d,k,path):
    if k not in d:fail(path,f'missing "{k}"')
    return d[k]
def read_json(p):
    def hook(pairs):
        x={}
        for k,v in pairs:
            if k in x:fail(p,f'duplicate key {k!r}')
            x[k]=v
        return x
    try:return json.loads(p.read_text(encoding='utf-8-sig'),object_pairs_hook=hook)
    except (OSError,UnicodeError,json.JSONDecodeError) as e:fail(p,str(e))

def dot(a,b):return sum(x*y for x,y in zip(a,b))
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def add(a,b):return tuple(x+y for x,y in zip(a,b))
def sub(a,b):return tuple(x-y for x,y in zip(a,b))
def mul(a,k):return tuple(x*k for x in a)
def unit(a,at):
    d=dot(a,a)
    if d<1e-18:fail(at,'zero length vector or degenerate geometry')
    return mul(a,1/math.sqrt(d))
def blend(a,b,t):return tuple(x+(y-x)*t for x,y in zip(a,b))
def quat_euler(r):
    ax,ay,az=(math.radians(a)*.5 for a in r)
    sx,cx=math.sin(ax),math.cos(ax);sy,cy=math.sin(ay),math.cos(ay);sz,cz=math.sin(az),math.cos(az)
    return (cz*cy*sx-sz*sy*cx,cz*sy*cx+sz*cy*sx,sz*cy*cx-cz*sy*sx,cz*cy*cx+sz*sy*sx)
def slerp(a,b,t):
    k=dot(a,b)
    if k<0:b=mul(b,-1);k=-k
    if k>.9995:return unit(blend(a,b,t),'quaternion')
    th=math.acos(min(1,k))
    return add(mul(a,math.sin((1-t)*th)/math.sin(th)),mul(b,math.sin(t*th)/math.sin(th)))
def trs(p,q,scale):
    x,y,z,w=q
    # Storage is translation, X column, Y column, Z column. Scale is per local axis.
    return p+mul((1-2*(y*y+z*z),2*(x*y+z*w),2*(x*z-y*w)),scale[0])+mul((2*(x*y-z*w),1-2*(x*x+z*z),2*(y*z+x*w)),scale[1])+mul((2*(x*z+y*w),2*(y*z-x*w),1-2*(x*x+y*y)),scale[2])
def matrix(v,at):
    a=vec(v,at,12)
    out=(a[3],a[7],a[11],a[0],a[4],a[8],a[1],a[5],a[9],a[2],a[6],a[10])
    if abs(dot(out[3:6],cross(out[6:9],out[9:12])))<1e-12:fail(at,'matrix is singular; use visible nonzero scale')
    return out
def lens_basis(p,target,up,at):
    z=unit(sub(p,target),at+'.position / .target')
    x=unit(cross(up,z),at+'.up (must not align with view)')
    return p+x+cross(z,x)+z
def sane_dim(v,where):
    w,h=(integer(x,f'{where}[{i}]',64,4096) for i,x in enumerate(seq(v,where,2)))
    if w%2 or h%2:fail(where,'width and height must be even')
    if w*h>4096*2160:fail(where,'too many pixels (max 8,847,360)')
    return w,h
def frame_range(v,where):
    l,h=(integer(x,f'{where}[{i}]') for i,x in enumerate(seq(v,where,2)))
    if l>h or h-l>9999:fail(where,'frame range must be increasing, max 10000 frames')
    return l,h

@dataclass
class Mesh:
    vertices:list
    triangles:list
def mesh_builder():
    vs=[];fs=[]
    def quad(p,n,uv=((0,0),(1,0),(1,1),(0,1))):
        j=len(vs)
        vs.extend(tuple(a)+tuple(n)+tuple(u) for a,u in zip(p,uv))
        fs.extend([(j,j+1,j+2),(j,j+2,j+3)])
    return vs,fs,quad
def sphere(rad,seg,rings):
    # Duplicate UV seam, avoid zero-area pole triangles.
    vs=[];fs=[]
    for j in range(rings+1):
        t=math.pi*j/rings
        for i in range(seg+1):
            a=math.tau*i/seg
            n=(math.sin(t)*math.cos(a),math.cos(t),math.sin(t)*math.sin(a))
            vs.append(mul(n,rad)+n+(i/seg,1.-j/rings))
    for j in range(rings):
        for i in range(seg):
            a=j*(seg+1)+i;b=a+seg+1
            if j>0:fs.append((a,a+1,b))
            if j<rings-1:fs.append((a+1,b+1,b))
    return Mesh(vs,fs)
def cylinder(rad,height,seg):
    vs=[];fs=[]
    for j in range(seg+1):
        a=math.tau*j/seg;c,s=math.cos(a),math.sin(a)
        for y,v in [(-height/2,0),(height/2,1)]:vs.append((c*rad,y,s*rad,c,0,s,j/seg,v))
        if j<seg:fs.extend([(2*j,2*j+1,2*j+2),(2*j+1,2*j+3,2*j+2)])
    for sign in (1,-1):
        cent=len(vs);vs.append((0,sign*height/2,0,0,sign,0,.5,.5))
        for j in range(seg+1):
            a=math.tau*j/seg;c,s=math.cos(a),math.sin(a)
            vs.append((rad*c,sign*height/2,rad*s,0,sign,0,.5+c*.5,.5+s*.5))
            if j<seg:fs.append((cent,cent+j+2,cent+j+1) if sign==1 else (cent,cent+j+1,cent+j+2))
    return Mesh(vs,fs)
def torus(r,t,seg,rings):
    vs=[];fs=[]
    for i in range(seg+1):
        u=math.tau*i/seg;co,si=math.cos(u),math.sin(u)
        for j in range(rings+1):
            a=math.tau*j/rings;ca,sa=math.cos(a),math.sin(a)
            vs.append(((r+t*ca)*co,t*sa,(r+t*ca)*si,co*ca,sa,si*ca,i/seg,j/rings))
    for i in range(seg):
        for j in range(rings):
            a=i*(rings+1)+j;b=a+rings+1
            fs.extend([(a,a+1,b),(a+1,b+1,b)])
    return Mesh(vs,fs)
def box(size,bevel,segments):
    h=mul(size,.5);v,f,_=mesh_builder()
    # Each outward oriented face samples a rounded solid. Shared face boundaries meet
    # exactly; abutting normals agree on the bevel except if bevel = 0.
    for axis,a,b in ((0,1,2),(1,2,0),(2,0,1)):
        for sign in (-1,1):
            def ticks(k):
                if not bevel:return [-h[k],h[k]]
                d=bevel
                return [-h[k]+d*i/segments for i in range(segments)]+[-h[k]+d,h[k]-d]+[h[k]-d+d*i/segments for i in range(1,segments+1)]
            aa=ticks(a);bb=ticks(b);offset=len(v)
            for j,y in enumerate(bb):
                for i,x in enumerate(aa):
                    p=[0.,0.,0.];p[axis]=sign*h[axis];p[a]=x;p[b]=y
                    n=[0.,0.,0.];n[axis]=sign
                    if bevel:
                        q=tuple(max(-z+bevel,min(z-bevel,u)) for u,z in zip(p,h))
                        n=unit(sub(p,q),'bevel')
                        p=add(q,mul(n,bevel))
                    v.append(tuple(p)+tuple(n)+(i/(len(aa)-1),j/(len(bb)-1)))
            fn=len(aa)
            for j in range(len(bb)-1):
                for i in range(fn-1):
                    k=offset+j*fn+i
                    for u in [(k,k+1,k+1+fn),(k,k+1+fn,k+fn)]:f.append(u if sign==1 else u[::-1])
    return Mesh(v,f)
def parse_obj(path):
    ps=[];ts=[];ns=[];vs=[];fs=[];remap={};groups=set()
    def ref(raw,count,at):
        try:i=int(raw)
        except ValueError:fail(at,f'invalid OBJ index {raw!r}')
        idx=i-1 if i>0 else count+i if i<0 else -1
        if idx<0 or idx>=count:fail(at,'OBJ index out of range')
        return idx
    with path.open(encoding='utf-8-sig',errors='strict') as src:
        for no,line in enumerate(src,1):
            words=line.split('#',1)[0].split()
            if not words:continue
            where=f'{path.name}:{no}'
            tag,args=words[0],words[1:]
            try:
                if tag=='v':ps.append(vec(list(map(float,args[:3])),where))
                if tag=='vt':ts.append(vec(list(map(float,args[:2])),where,2))
                if tag=='vn':ns.append(unit(vec(list(map(float,args[:3])),where),where))
            except ValueError as e:fail(where,str(e))
            if tag=='usemtl':groups.add(' '.join(args))
            if tag!='f':continue
            if len(args)<3 or len(args)>128:fail(where,'face needs 3 to 128 vertices (triangulating convex faces only)')
            ids=[]
            for a in args:
                g=a.split('/')
                if len(g)>3:fail(where,'invalid v/vt/vn face entry')
                pi=ref(g[0],len(ps),where)
                ti=ref(g[1],len(ts),where) if len(g)>1 and g[1] else None
                ni=ref(g[2],len(ns),where) if len(g)>2 and g[2] else None
                ids.append((pi,ti,ni))
            for j in range(1,len(ids)-1):
                tri=[ids[0],ids[j],ids[j+1]]
                a,b,c=[ps[k[0]] for k in tri]
                flat=unit(cross(sub(b,a),sub(c,a)),where)
                ix=[]
                for p,t,n in tri:
                    key=(p,t,n) if n is not None else (p,t,flat)
                    if key not in remap:
                        remap[key]=len(vs)
                        vs.append(ps[p]+(ns[n] if n is not None else flat)+(ts[t] if t is not None else (0.,0.)))
                    ix.append(remap[key])
                fs.append(tuple(ix))
                if len(fs)>MAX_TRI:fail(path,'OBJ exceeds triangle limit')
    if not fs:fail(path,'no OBJ triangle faces')
    if len(groups)>1:fail(path,'multiple usemtl slots; split OBJ per material, or use the Blender exporter')
    return Mesh(vs,fs)

def inline_mesh(d,path):
    ps=[vec(a,f'{path}.vertices[{i}]') for i,a in enumerate(seq(field(d,'vertices',path),path+'.vertices'))]
    if len(ps)<3:fail(path,'need at least 3 vertices')
    if len(ps)>MAX_TRI*3:fail(path,'too many vertices')
    fs=[tuple(integer(a,f'{path}.triangles[{i}]',0,len(ps)-1) for a in seq(f,f'{path}.triangles[{i}]',3)) for i,f in enumerate(seq(field(d,'triangles',path),path+'.triangles'))]
    if not fs or len(fs)>MAX_TRI:fail(path,'invalid triangle count')
    ns=[(0.,0.,0.)]*len(ps)
    for a,b,c in fs:
        n=cross(sub(ps[b],ps[a]),sub(ps[c],ps[a]))
        if dot(n,n)<1e-20: fail(path,'zero-area triangles are not allowed')
        if 'normals' not in d:
            for j in (a,b,c):ns[j]=add(ns[j],n)
    if 'normals' in d:ns=[vec(x,path+'.normals[]') for x in seq(d['normals'],path+'.normals',len(ps))]
    uv=[vec(x,path+'.uv[]',2) for x in seq(d['uv'],path+'.uv',len(ps))] if 'uv' in d else [(0.,0.)]*len(ps)
    ns=[unit(n,path+'.normals[]') if dot(n,n)>1e-18 else (0.,1.,0.) for n in ns]
    return Mesh([p+n+t for p,n,t in zip(ps,ns,uv)],fs)

@dataclass
class Track:
    values:list
    interp:str
    def __post_init__(self):self.frames=[a for a,b in self.values]
    def at(self,f):
        i=bisect.bisect_right(self.frames,f)-1
        if i<0:return self.values[0][1]
        a,b=self.values[i]
        if i==len(self.frames)-1 or f==a or self.interp=='step':return b
        c,d=self.values[i+1];t=(f-a)/(c-a)
        if self.interp=='smooth':t=t*t*(3-2*t)
        return {k:(slerp(v,d[k],t) if k=='quat' else blend(v,d[k],t)) if isinstance(v,tuple) else v+(d[k]-v)*t for k,v in b.items()}
def track(d,path,base,parse,keys,default_mode='linear'):
    mode=literal(d.get('interpolation',default_mode),path+'.interpolation',['linear','smooth','step'])
    current=dict(base)
    values=[(0,current.copy())]
    for i,k in enumerate(seq(d.get('keys',[]),path+'.keys')):
        at=f'{path}.keys[{i}]';q=obj(k,at,['frame',*keys])
        f=integer(field(q,'frame',at),at+'.frame')
        if f<=values[-1][0]:fail(at,'frame keys must be unique and increasing')
        current=parse(q,current,at)
        values.append((f,current.copy()))
    # First keyed shot holds before first key. Base values are fallbacks for omitted fields.
    return Track(values[1:] or values,mode)
def trs_parse(d,s,p):
    ans=s.copy()
    if 'translation' in d:ans['translation']=vec(d['translation'],p+'.translation')
    if 'rotation_deg' in d:ans['quat']=quat_euler(vec(d['rotation_deg'],p+'.rotation_deg'))
    if 'scale' in d:
        ans['scale']=vec(d['scale'],p+'.scale',3,1e-5,1e5)
    return ans
def cam_parse(d,s,p,matrix_mode=False):
    a=s.copy()
    if 'shift' in d:a['shift']=vec(d['shift'],p+'.shift',2,-10,10)
    if 'ortho_scale' in d:a['ortho_scale']=number(d['ortho_scale'],p+'.ortho_scale',.00001,1e6)
    if 'matrix' in d:a['matrix']=matrix(d['matrix'],p+'.matrix')
    if not matrix_mode:
        for x in ('position','target','up'):
            if x in d:a[x]=vec(d[x],p+'.'+x)
    for k,lo,hi in [('vertical_fov',5,140),('focus',.01,1e5),('defocus',0,.034)]:
        if k in d:a[k]=number(d[k],p+'.'+k,lo,hi)
    return a
def lt_parse(d,s,p):
    a=s.copy()
    for k in ('position','target','direction','up'):
        if k in d:a[k]=vec(d[k],p+'.'+k)
    if 'color' in d:a['color']=vec(d['color'],p+'.color',3,0,1)
    if 'size' in d:a['size']=vec(d['size'],p+'.size',2,1e-4,1e5)
    for k,lo,hi in [('power',0,1e6),('radius',0,1e3),('spread_deg',0,20),('angle',.001,179.99),('blend',0,1)]:
        if k in d:a[k]=number(d[k],p+'.'+k,lo,hi)
    return a

class Scene:
    def __init__(self,path,asset_root=None):
        self.path=Path(path).resolve()
        self.asset_root=Path(asset_root).resolve() if asset_root else self.path.parent
        self.assets={self.path}
        self.tex={}
        self.geometry=[]
        self.instances=[]
        self.matnames={}
        self.mats=[]
        self.lights=[]
        self.simple=True;self.bindings=[];self.displaced=set();self.visible=[];self.libraries=set()
        self.tri_count=0
        self.vert_count=0
        u=obj(read_json(self.path),'scene',['schema','metadata','render','world','camera','materials','meshes','objects','lights','volumes'])
        self.schema=literal(field(u,'schema','scene'),'scene.schema',[SCHEMA,'dot.optix.scene/2'])
        re=obj(u.get('render',{}),'render',['size','fps','frames','samples','exposure','tone_map','ao_strength','ao_radius','bloom','reflections','quality','denoise','bounces','transparent','shutter','physical_dof','adaptive'])
        self.w,self.h=sane_dim(re.get('size',[1920,1080]),'render.size')
        self.fps=number(re.get('fps',24),'render.fps',1,240)
        self.quality=literal(re.get('quality','fast'),'render.quality',QUALITY)
        self.shutter=number(re.get('shutter',0),'render.shutter',0,1)
        self.bounces=integer(re.get('bounces',5),'render.bounces',1,32)
        self.denoise='temporal' if re.get('denoise')=='temporal' else boolean(re.get('denoise',False),'render.denoise')
        self.adaptive=number(re.get('adaptive',0),'render.adaptive',0,1)
        self.physical=boolean(re.get('physical_dof',False),'render.physical_dof')
        self.transparent=boolean(re.get('transparent',False),'render.transparent')
        self.begin,self.end=frame_range(re.get('frames',[1,1]),'render.frames')
        self.samples=literal(re.get('samples',4),'render.samples',SAMPLES)
        if type(self.samples) is not int:fail('render.samples','expected integer')
        self.exposure=number(re.get('exposure',0),'render.exposure',-10,10)
        self.tonemap=literal(re.get('tone_map','aces'),'render.tone_map',['aces','reinhard','linear'])
        self.ao=number(re.get('ao_strength',0),'render.ao_strength',0,1)
        self.aoradius=number(re.get('ao_radius',.5),'render.ao_radius',.001,1e3)
        self.bloom=number(re.get('bloom',0),'render.bloom',0,1)
        self.reflections=boolean(re.get('reflections',True),'render.reflections')
        wd=obj(u.get('world',{}),'world',['horizon','zenith','nadir','ambient','background','reflectivity','hdri','rotation','intensity','fog','fog_color','clip_plane','sky'])
        self.world={k:vec(wd.get(k,[0.,0.,0.]),'world.'+k,3,0,100) for k in ['horizon','zenith','nadir']}
        for k,default in [('ambient',1),('background',1),('reflectivity',1)]:
            self.world[k]=number(wd.get(k,default),'world.'+k,0,100)
        self.env=self.asset(wd['hdri'],'world.hdri',{'.hdr','.exr','.pfm','.png','.jpg','.jpeg'}) if wd.get('hdri') else None
        self.sky=None
        if 'sky' in wd:
            if self.env:fail('world','choose sky or hdri')
            sky=obj(wd['sky'],'sky',['sun','turbidity'])
            self.sky=(unit(vec(sky.get('sun',[.35,.7,.3]),'sky.sun'),'sky.sun'),number(sky.get('turbidity',2),'turbidity',1,10))
        self.effects=(math.radians(number(wd.get('rotation',0),'rotation')),number(wd.get('intensity',1),'intensity',0,1e5),
                      number(wd.get('fog',0),'fog',0,100),*vec(wd.get('fog_color',[.5,.55,.6]),'fog_color',3,0,100),
                      *vec(wd.get('clip_plane',[0,0,0,0]),'clip_plane',4))
        cam_keys=['position','target','up','vertical_fov','focus','defocus']
        cam_m=['matrix','vertical_fov','focus','defocus']
        cam_keys+=['shift','ortho_scale'];cam_m+=['shift','ortho_scale']
        ca=obj(field(u,'camera','scene'),'camera',['interpolation','keys',*cam_keys,'matrix','type'])
        self.projection=literal(ca.get('type','perspective'),'camera.type',('perspective','orthographic','panorama','fisheye'))
        matrix_mode='matrix' in ca
        form=cam_m if matrix_mode else cam_keys
        if matrix_mode and set(ca)&{'position','target','up'}:fail('camera','do not mix matrix with position/target/up')
        defaults={'shift':(0.,0.),'ortho_scale':5.,'vertical_fov':42.,'focus':6.,'defocus':0.}
        if not matrix_mode:
            for x in ('position','target'):field(ca,x,'camera')
            defaults['up']=(0.,1.,0.)
        self.cam=track(ca,'camera',cam_parse(ca,defaults,'camera',matrix_mode),
                       lambda d,s,p:cam_parse(d,s,p,matrix_mode),form,'step' if matrix_mode else 'linear')
        if matrix_mode and self.cam.interp!='step':fail('camera.interpolation','baked matrix cameras must use step')
        for m,q in obj(field(u,'materials','scene'),'materials').items():
            string(m,'material name')
            path=f'materials.{m}'
            mdata,displace=binding(self,q,path)
            basic={'base_color','emission','metallic','roughness','base_texture','keys','interpolation','uv_scale','uv_rotation','uv_offset'}
            if set(q)-basic or any(set(k)-basic-{'frame'} for k in q.get('keys',[])):self.simple=False
            if displace:self.displaced.add(len(self.mats))
            self.matnames[m]=len(self.mats);self.mats.append(mdata)
        if not self.mats or len(self.mats)>4096:fail('materials','need 1 to 4096 materials')
        raw_mesh=obj(field(u,'meshes','scene'),'meshes')
        parsed={}
        for m,q in raw_mesh.items():
            string(m,'mesh name');path=f'meshes.{m}';d=obj(q,path)
            if 'cache' in d:
                obj(d,path,['cache']);parsed[m]=Cache(self,seq(d['cache'],path+'.cache'),path)
            elif 'obj' in d:
                obj(d,path,['obj']);p=self.asset(d['obj'],path+'.obj',{'.obj'})
                try:parsed[m]=parse_obj(p)
                except (UnicodeError,OSError) as e:fail(path,str(e))
            elif 'primitive' in d:
                kind=literal(d['primitive'],path+'.primitive',['box','plane','sphere','cylinder','torus'])
                allowed={'box':['size','bevel','bevel_segments'],'plane':['size'],'sphere':['radius','segments','rings'],
                         'cylinder':['radius','height','segments'],'torus':['radius','tube_radius','segments','rings']}[kind]
                obj(d,path,['primitive',*allowed])
                size=lambda n:vec(d.get('size',[1]*n),path+'.size',n,.0001,1e5)
                rad=lambda k,default:number(d.get(k,default),path+'.'+k,.00001,1e4)
                seg=lambda k,default:integer(d.get(k,default),path+'.'+k,3,256)
                if kind=='box':
                    sides=size(3);b=number(d.get('bevel',0),path+'.bevel',0,min(sides)*.49)
                    parsed[m]=box(sides,b,integer(d.get('bevel_segments',3),path+'.bevel_segments',1,16))
                if kind=='plane':
                    x,z=mul(size(2),.5);v,f,g=mesh_builder()
                    g([(-x,0,-z),(-x,0,z),(x,0,z),(x,0,-z)],(0,1,0))
                    parsed[m]=Mesh(v,f)
                if kind=='sphere':parsed[m]=sphere(rad('radius',.5),seg('segments',32),seg('rings',16))
                if kind=='cylinder':parsed[m]=cylinder(rad('radius',.5),rad('height',1),seg('segments',32))
                if kind=='torus':
                    r,t=rad('radius',.5),rad('tube_radius',.1)
                    if t>=r:fail(path,'tube_radius must be smaller than radius')
                    parsed[m]=torus(r,t,seg('segments',48),seg('rings',12))
            else:
                obj(d,path,['vertices','triangles','normals','uv']);parsed[m]=inline_mesh(d,path)
        names=set();mesh_ids={}
        os=seq(field(u,'objects','scene'),'objects')
        if not os or len(os)>65535:fail('objects','need 1 to 65535 instances')
        for i,v in enumerate(os):
            at=f'objects[{i}]'
            kk=['translation','rotation_deg','scale']
            d=obj(v,at,['name','mesh','material','matrix','interpolation','keys','visible','visibility',*kk])
            name=string(d.get('name',f'object{i}'),at+'.name')
            if name in names:fail(at,'duplicate instance name '+name)
            names.add(name)
            mesh=string(field(d,'mesh',at),at+'.mesh');mat=string(field(d,'material',at),at+'.material')
            if mesh not in parsed:fail(at,f'mesh {mesh!r} is not declared')
            if mat not in self.matnames:fail(at,f'material {mat!r} is not declared')
            if 'matrix' in d:
                if set(d)&set(kk):fail(at,'do not mix matrix and TRS (translation/rotation_deg/scale)')
                tr=track(d,at,{'matrix':matrix(d['matrix'],at+'.matrix')},
                     lambda d,s,p:{'matrix':matrix(d['matrix'],p+'.matrix')} if 'matrix' in d else s,['matrix'],'step')
                if tr.interp!='step':fail(at,'baked matrices must use step')
            else:
                a=trs_parse(d,{'translation':(0.,0.,0.),'quat':(0.,0.,0.,1.),'scale':(1.,1.,1.)},at)
                tr=track(d,at,a,trs_parse,kk)
            ms=parsed[mesh];mi=self.matnames[mat]
            nv,nf=(ms.nv,ms.nf) if isinstance(ms,Cache) else (len(ms.vertices),len(ms.triangles))
            self.vert_count+=nv;self.tri_count+=nf
            key=(mesh,mi if mi in self.displaced else -1)
            if key not in mesh_ids:
                mesh_ids[key]=len(self.geometry)
                self.geometry.append((ms,key[1],nv,nf))
            self.bindings.append((mesh_ids[key],mi));self.instances.append(tr)
            vis={'visible':boolean(d.get('visible',True),at+'.visible')}
            self.visible.append(track({'keys':d.get('visibility',[])},at,vis,
                lambda q,s,p:{'visible':boolean(field(q,'visible',p),p)},['visible'],'step'))
        self.unique_tri=sum(g[3] for g in self.geometry)
        if self.unique_tri>MAX_TRI or sum(g[2] for g in self.geometry)>MAX_TRI*3:fail('meshes','unique mesh budget exceeded')
        self.volumes=[Volume(self,d,f'volume {i}') for i,d in enumerate(seq(u.get('volumes',[]),'volumes'))]
        self.ies={}
        for j,q in enumerate(seq(u.get('lights',[]),'lights')):
            at=f'lights[{j}]';dd=obj(q,at);kind=literal(field(dd,'type',at),at+'.type',['point','area','sun','spot','ies'])
            keys=['color','power']+{'point':['position','radius'],'ies':['position','direction','radius','up'],'spot':['position','direction','radius','angle','blend'],'area':['position','target','up','size'],'sun':['direction','spread_deg']}[kind]
            obj(dd,at,['name','type','interpolation','keys',*keys,*(['profile'] if kind=='ies' else [])])
            req={'point':['position'],'ies':['position','direction'],'spot':['position','direction'],'area':['position','target'],'sun':['direction']}[kind]
            for k in req:field(dd,k,at)
            a=lt_parse(dd,{'color':(1.,1.,1.),'power':1. if kind=='sun' else 60.,'up':(0.,1.,0.),'size':(1.,1.),'radius':0.,'spread_deg':0.,'angle':45.,'blend':.15},at)
            if kind=='ies':
                src=self.asset(field(dd,'profile',at),at+'.profile',{'.ies'})
                if src not in self.ies:self.ies[src]=ies_profile(src)
                a['profile']=list(self.ies).index(src)
            self.lights.append((kind,track(dd,at,a,lt_parse,keys)))
        if len(self.lights)>512:fail('lights','max 512 lights')
        self.cameras_and_lights((self.begin,self.end),self.w,self.h)
    def asset(self,n,where,extensions):
        name=Path(string(n,where))
        p=(self.asset_root/name).resolve()
        if name.is_absolute() or not p.is_relative_to(self.asset_root):fail(where,'asset path must be relative to, and inside, the scene directory')
        if p.suffix.lower() not in extensions:fail(where,'unsupported extension; use '+', '.join(sorted(extensions)))
        if not p.is_file():fail(where,'missing local asset '+str(p))
        self.assets.add(p)
        return p
    def fingerprint(self):
        a=hashlib.sha256()
        for f in sorted(self.assets):
            key=(f.relative_to(self.path.parent) if f.is_relative_to(self.path.parent) else f).as_posix().encode()
            a.update(struct.pack('<I',len(key)));a.update(key)
            with f.open('rb') as h:a.update(hashlib.file_digest(h,'sha256').digest())
        return a.hexdigest()
    def pose_at(self,tr,f):
        # Adjacent evaluated matrix samples give rigid shutter motion without
        # changing step interpolation on the integer frames.
        if self.shutter and 'matrix' in tr.values[0][1] and f!=int(f):
            n=math.floor(f);a,b=tr.at(n),tr.at(n+1)
            return {k:blend(v,b[k],f-n) if isinstance(v,tuple) else v+(b[k]-v)*(f-n) for k,v in a.items()}
        return tr.at(f)
    def camera_frame(self,f,w,h):
        t=self.pose_at(self.cam,f)
        mat=t.get('matrix')
        if mat is None:mat=lens_basis(t['position'],t['target'],t['up'],f'camera frame {f}')
        # Use the normalized orthonormal camera axes for hand-written and Blender cameras.
        p,z=mat[:3],unit(mat[9:12],f'camera frame {f}');x=unit(cross(mat[6:9],z),f'camera frame {f}')
        m=p+x+cross(z,x)+z
        width=2*math.tan(math.radians(t['vertical_fov'])*.5)*w/h
        if self.projection=='orthographic':width=t['ortho_scale']
        proj={'perspective':1.,'orthographic':0.,'panorama':-1.,'fisheye':-2.}[self.projection]
        return m+(width,proj,t['focus'],t['defocus'] if proj==1 else 0.,*t['shift'])
    def light_frame(self,kind,t,f):
        z=(0.,0.,0.);p=t.get('position',z);c=mul(t['color'],t['power'])
        if kind=='point':return (0,*p,*z,*z,*z,*c,t['radius'])
        if kind=='ies':
            n=unit(t['direction'],'IES direction')
            up=t['up'] if abs(dot(unit(t['up'],'IES up'),n))<.999 else (1.,0.,0.)
            x=unit(cross(n,up),'IES right')
            return (4,*p,*n,*x,float(t['profile']),0.,0.,*c,t['radius'])
        if kind=='spot':
            half=math.radians(t['angle']*.5)
            return (3,*p,*unit(t['direction'],'spot direction'),math.cos(half),math.cos(half*(1-t['blend'])),0.,*z,*c,t['radius'])
        if kind=='area':
            n=unit(sub(t['target'],p),f'area light at frame {f}')
            right=unit(cross(n,t['up']),f'area light at frame {f}: up')
            up=cross(right,n)
            return (1,*p,*n,*mul(right,t['size'][0]),*mul(up,t['size'][1]),*c,0.)
        d=unit(t['direction'],f'sun frame {f}')
        return (2,*d,*z,*z,*z,*c,math.tan(math.radians(t['spread_deg'])))
    def cameras_and_lights(self,frames,w,h):
        for f in frames:
            self.camera_frame(f,w,h)
            for kind,t in self.lights:self.light_frame(kind,t.at(f),f)
    def desc(self):
        return dict(schema=self.schema,objects=len(self.instances),unique_meshes=len(self.geometry),unique_triangles=self.unique_tri,
                    expanded_triangles=self.tri_count,expanded_vertices=self.vert_count,volumes=len(self.volumes),library=sorted(self.libraries),quality=self.quality,
                    transparent=self.transparent,denoise=self.denoise,adaptive=self.adaptive,shutter=self.shutter,
                  materials=len(self.mats),textures=len(self.tex),lights=len(self.lights),fps=self.fps,frames=[self.begin,self.end],
                  base_size=[self.w,self.h],base_samples=self.samples,input_fingerprint=self.fingerprint())

    def matrices(self,f):
        out=bytearray()
        for tr,vis,(mesh,mat) in zip(self.instances,self.visible,self.bindings):
            x=self.pose_at(tr,f)
            m=x['matrix'] if 'matrix' in x else trs(x['translation'],x['quat'],x['scale'])
            out+=struct.pack('<12f3I',*m,mesh,mat,vis.at(round(f))['visible'])
        return out

    def pack(self,path,w,h,frames,spp=None,fmt='ppm',header_only=False):
        spp=spp or self.samples
        wd=self.world
        exr=fmt=='exr'
        times=min(8,spp) if self.shutter else 1
        with Path(path).open('wb') as out:
            def write(fmt,*items):out.write(struct.pack('<'+fmt,*items))
            write('17I',MAGIC,VERSION,len(self.instances),len(self.geometry),len(self.mats),len(self.tex),
                  len(self.lights),max(1,len(frames)),w,h,QUALITY.index(self.quality),2 if self.denoise=='temporal' else self.denoise,self.transparent,exr,
                  self.bounces,self.physical,times)
            write('I',self.simple and self.quality=='fast' and not (exr or self.sky or self.ies or self.volumes or self.denoise=='temporal' or self.adaptive or self.env or self.transparent or any(self.effects[6:9])))
            write('f',self.adaptive if not self.shutter else 0.)
            write('16f2I10f',*(wd['horizon']+wd['zenith']+wd['nadir']),wd['ambient'],wd['background'],wd['reflectivity'],
                  2**self.exposure,self.ao,self.aoradius,self.bloom,['aces','reinhard','linear'].index(self.tonemap),
                  self.reflections,*self.effects)
            for p,mode in self.tex:
                name=str(p).encode('utf-8')
                write('2I',mode,len(name));out.write(name)
            if self.env or self.sky:
                from scene_io import environment,day_sky
                ew,eh,pixels=day_sky(self.sky) if self.sky else environment(self.env)
                write('2I',ew,eh);out.write(pixels)
            else:write('2I',0,0)
            write('2I',len(self.ies),len(self.volumes))
            for web in self.ies.values():out.write(web)
            if header_only:return
            prior={}
            for f in frames:self.packet(out,w,h,f,prior,spp,fmt)

    def packet(self,out,w,h,f,prior,spp,fmt):
        def write(fmt,*items):out.write(struct.pack('<'+fmt,*items))
        times=min(8,spp) if self.shutter else 1
        exr=fmt=='exr'
        write('I',f)
        if exr or self.denoise=='temporal':
            last=max(self.begin,f-1)
            write('18f',*self.camera_frame(last,w,h));out.write(self.matrices(last))
        for material in self.mats:out.write(material(f))
        updates=[]
        for i,(ms,mat,nv,nf) in enumerate(self.geometry):
            src=ms.at(f) if isinstance(ms,Cache) else None
            if i not in prior or prior[i]!=src:updates.append((i,mat,src,ms))
            prior[i]=src
        write('I',len(updates))
        for i,mat,src,ms in updates:
            write('Ii',i,mat)
            if src:
                with src.open('rb') as m:shutil.copyfileobj(m,out)
            else:out.write(encode_mesh(ms.vertices,ms.triangles))
        grids=[]
        for i,vol in enumerate(self.volumes):
            src=vol.at(f)
            if prior.get(('volume',i))!=src:grids.append((i,vol,src))
            prior['volume',i]=src
        write('I',len(grids))
        for i,vol,src in grids:
            write('I',i);out.write(vol.params)
            with src.open('rb') as m:shutil.copyfileobj(m,out)
        for sample in range(times):
            t=f+((sample+.5)/times-.5)*self.shutter
            write('18f',*self.camera_frame(t,w,h));out.write(self.matrices(t))
            for kind,track in self.lights:write('I16f',*self.light_frame(kind,track.at(t),t))
