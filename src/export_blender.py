"""Run inside Blender. Evaluate the source timeline and export portable mesh caches."""
import argparse,hashlib,json,math,struct,sys,shutil,re
from pathlib import Path
import bpy
import numpy as np
from mathutils import Matrix,Vector
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
from scene import Scene
import materials

p=argparse.ArgumentParser()
p.add_argument('--output',required=True)
p.add_argument('--input')
p.add_argument('--frames')
p.add_argument('--freeze-deformation',action='store_true')
p.add_argument('--strict-materials',action='store_true')
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
dest=Path(a.output).resolve()
if dest.exists() and any(dest.iterdir()):raise RuntimeError('Exporter requires an empty directory.')
source=Path(a.input or bpy.data.filepath)
if a.input:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext=source.suffix.lower()
    op={'.vdb':bpy.ops.object.volume_import,'.obj':bpy.ops.wm.obj_import,'.glb':bpy.ops.import_scene.gltf,'.gltf':bpy.ops.import_scene.gltf,
        '.abc':bpy.ops.wm.alembic_import,'.fbx':bpy.ops.import_scene.fbx,'.ply':bpy.ops.wm.ply_import,
        '.stl':bpy.ops.wm.stl_import}.get(ext,bpy.ops.wm.usd_import)
    extra={'as_background_job':False,'set_frame_range':True} if ext=='.abc' else {'anim_offset':0.} if ext=='.fbx' else {}
    if ext=='.vdb':extra={'directory':str(source.parent),'files':[{'name':source.name}]}
    if 'FINISHED' not in op(**(extra if ext=='.vdb' else dict(filepath=str(source),**extra))):raise RuntimeError(f'Import failed: {source}')
scene=bpy.context.scene
if a.frames:
    l,_,r=a.frames.partition(':');first=int(l);last=int(r or l)
elif a.input and ext.startswith('.usd') and not bpy.data.actions:
    from pxr import Usd
    stage=Usd.Stage.Open(str(source))
    if stage.HasAuthoredTimeCodeRange():
        first,last=math.floor(stage.GetStartTimeCode()),math.ceil(stage.GetEndTimeCode())
    else:first=last=scene.frame_start
elif a.input and ext!='.abc':
    spans=[v.frame_range for v in bpy.data.actions]
    first,last=(math.floor(min(v[0] for v in spans)),math.ceil(max(v[1] for v in spans))) if spans else (scene.frame_start,scene.frame_start)
else:first,last=scene.frame_start,scene.frame_end
if not first<=last or last-first>9999:raise RuntimeError('Invalid frame range (up to 10000).')
scene.frame_set(first)
if not scene.camera:
    cameras=[o for o in scene.objects if o.type=='CAMERA']
    if cameras:scene.camera=cameras[0]

ys=Matrix(((1,0,0,0),(0,0,1,0),(0,-1,0,0),(0,0,0,1)))
Z=Vector((0,0,1))
scale=scene.render.resolution_percentage*.01
width=int(scene.render.resolution_x*scale)//2*2;height=int(scene.render.resolution_y*scale)//2*2
if abs(scene.render.pixel_aspect_x-scene.render.pixel_aspect_y)>1e-5:raise RuntimeError('Set square pixels before exporting.')
fps=scene.render.fps/scene.render.fps_base
warnings=[]
def notice(reason,material=False):
    if material and a.strict_materials:raise RuntimeError(reason)
    if reason not in warnings:print('EXPORT NOTICE:',reason,flush=True);warnings.append(reason)
def bounded(x,l,h):return min(h,max(l,float(x)))
def rgb(values):return [bounded(v,0.,1.) for v in values[:3]]
def zvec(v):return list(ys.to_3x3()@v)
def to_matrix(m):
    b=ys@m
    return [float(b[i][j]) for i in range(3) for j in range(4)]
def save_key(d,k,q):
    if not d.get('keys'):d.update(q)
    if not d['keys'] or any(d['keys'][-1].get(j)!=v for j,v in q.items()):d['keys'].append(dict(frame=k,**q))

assets=dest/'assets';assets.mkdir(parents=True)
camera={'keys':[],'interpolation':'step'}
opts={'schema':'dot.optix.scene/2','metadata':{'blender_version':bpy.app.version_string,'source_name':source.name,
    'blender_frames':[first,last]},'render':{'size':[width,height],'frames':[1,last-first+1],'fps':fps,
    'samples':4,'tone_map':'aces','exposure':bounded(scene.view_settings.exposure,-10,10),
    'ao_strength':.27,'ao_radius':.28,'bloom':.04,'transparent':scene.render.film_transparent},
    'world':{'horizon':[.18,.22,.28],'zenith':[.51,.61,.75],'nadir':[.06,.05,.04],
             'ambient':.68,'background':.44,'reflectivity':1},
    'camera':camera,'materials':{},'meshes':{},'objects':[],'lights':[]}
def link(sock):return sock.links[0].from_node if sock and sock.is_linked else None
textures={}
def store_image(img):
    key=img.name_full
    if key in textures:return textures[key]
    src=Path(bpy.path.abspath(img.filepath,library=img.library))
    suffix=src.suffix.lower()
    dst=assets/f'image_{len(textures):04d}'
    if suffix in ('.jpg','.jpeg','.png','.hdr','.exr','.tiff','.tif','.bmp') and (img.packed_file or src.is_file()):
        dst=dst.with_suffix(suffix)
        if img.packed_file:dst.write_bytes(img.packed_file.data)
        else:shutil.copyfile(src,dst)
    else:
        dst=dst.with_suffix('.png')
        copy=img.copy();copy.file_format='PNG';copy.filepath_raw=str(dst);copy.save();bpy.data.images.remove(copy)
    textures[key]='assets/'+dst.name
    return textures[key]

if scene.world and scene.world.use_nodes:
    bg=next((n for n in scene.world.node_tree.nodes if n.type=='BACKGROUND'),None)
    if bg:
        img=link(bg.inputs['Color'])
        strength=bg.inputs['Strength'].default_value
        if img and img.type=='TEX_ENVIRONMENT' and img.image:
            opts['world'].update(hdri=store_image(img.image),intensity=strength,background=1)
        elif not img and not bg.inputs['Strength'].is_linked:
            c=[bounded(q*strength,0,100) for q in bg.inputs['Color'].default_value[:3]]
            opts['world'].update(horizon=c,zenith=c,nadir=c,background=1)
        else:notice('Complex world approximated by a gradient.')
if scene.view_settings.view_transform!='Standard':notice('Using Dot tone mapping instead of the source view transform.')

def shader(m):
    if not m or not m.use_nodes or not m.node_tree:return None
    output=next((x for x in m.node_tree.nodes if x.type=='OUTPUT_MATERIAL' and x.is_active_output),None)
    node=link(output.inputs['Surface']) if output else None
    if node and node.type=='BSDF_PRINCIPLED':return node
    notice(f'{m.name}: surface outside Principled BSDF, using display color.',True)
    return None
def constants(m,node):
    if not node:return dict(base_color=rgb(m.diffuse_color) if m else [.54]*3,metallic=float(m.metallic) if m else 0,roughness=max(.02,float(m.roughness)) if m else .46)
    inputs=node.inputs;bc=inputs['Base Color'];e=inputs['Emission Color']
    result={'base_color':[1]*3 if bc.is_linked else rgb(bc.default_value),
            'emission':[max(0,c*inputs['Emission Strength'].default_value) for c in ([1]*3 if e.is_linked else e.default_value[:3])]}
    for field,bsdf,lo,hi in [('metallic','Metallic',0,1),('roughness','Roughness',.02,1),('opacity','Alpha',0,1),
                   ('transmission','Transmission Weight',0,1),('ior','IOR',1,4),('coat','Coat Weight',0,1),
                   ('coat_roughness','Coat Roughness',.02,1),('subsurface','Subsurface Weight',0,1),('anisotropy','Anisotropic IOR Level',-.99,.99)]:
        sock=inputs.get(bsdf)
        if not sock:continue
        if sock.is_linked and field not in ('metallic','roughness','opacity'):notice(f'{m.name}: linked {bsdf} approximated by a constant.',True)
        result[field]=1 if sock.is_linked and field in ('metallic','roughness','opacity') else bounded(sock.default_value,lo,hi)
    return result

def image_bindings(m,node,d):
    if not node:return
    if m.get('cc0_manifest'):
        src=Path(m['cc0_manifest']).resolve()
        if src.is_file() and src.is_relative_to(materials.root()/'textures'):
            d['library']='/'.join(src.parts[-4:-1])
    for key,socket in [('base','Base Color'),('normal','Normal'),('metallic','Metallic'),('roughness','Roughness'),('opacity','Alpha'),('emission','Emission Color')]:
        sock=node.inputs.get(socket);tex=link(sock)
        if not tex:continue
        if tex.type=='NORMAL_MAP':
            d['normal_strength']=float(tex.inputs['Strength'].default_value)
            tex=link(tex.inputs['Color'])
        elif tex.type=='BUMP':
            key='height';d['bump']=tex.inputs['Strength'].default_value*tex.inputs['Distance'].default_value
            tex=link(tex.inputs['Height'])
        elif tex.type in ('SEPARATE_COLOR','SEPRGB') and key in ('metallic','roughness'):
            key='arm';tex=link(tex.inputs[0])
        elif tex.type=='MIX_RGB' and key=='base' and d.get('library'):continue
        if not tex or tex.type!='TEX_IMAGE' or not tex.image:
            notice(f'{m.name}: unsupported {socket} node graph, bake it to a texture.',True);continue
        if tex.image.source=='SEQUENCE' and key in ('base','emission'):
            user=tex.image_user
            base=Path(bpy.path.abspath(tex.image.filepath,library=tex.image.library))
            match=re.fullmatch(r'(.*?)(\d+)',base.stem)
            if not match:notice(f'{m.name}: image sequence has no frame suffix.',True);continue
            prefix,digits=match.groups()
            frames=[]
            for f in range(first,last+1):
                n=f-user.frame_start
                n=(n%user.frame_duration if user.use_cyclic else min(max(0,n),user.frame_duration-1))+user.frame_offset
                file=base.with_name(prefix+str(int(digits)+n).zfill(len(digits))+base.suffix)
                if not file.is_file():raise FileNotFoundError(file)
                dst=assets/f'seq_{len(textures):06d}{file.suffix}'
                if str(file) not in textures:
                    shutil.copyfile(file,dst);textures[str(file)]='assets/'+dst.name
                if not frames or frames[-1]['file']!=textures[str(file)]:frames.append(dict(frame=f-first+1,file=textures[str(file)]))
            d[key+'_sequence']=frames
            continue
        if tex.image.source in ('MOVIE','SEQUENCE'):notice(f'{m.name}: image sequence requires explicit frame images.',True);continue
        coord=link(tex.inputs['Vector'])
        if coord and coord.type=='MAPPING':
            d['uv_scale']=list(coord.inputs['Scale'].default_value[:2])
            d['uv_offset']=list(coord.inputs['Location'].default_value[:2])
            d['uv_rotation']=math.degrees(coord.inputs['Rotation'].default_value[2])
        if key=='opacity' and sock.links[0].from_socket.name=='Alpha' and link(node.inputs['Base Color'])==tex:
            d['base_alpha']=True;continue
        if d.get('library'):continue
        d.setdefault('maps',{})[key]={'file':store_image(tex.image),'srgb':tex.image.colorspace_settings.name=='sRGB' and key in ('base','emission')}

matmap={}
def resolve_material(m,k):
    key=m.name_full if m else '__default'
    if key in seen_material:return matmap[key]
    seen_material.add(key)
    node=shader(m);values=constants(m,node)
    if key not in matmap:
        name=f'M{len(matmap):04d}';matmap[key]=name
        d={'keys':[],'interpolation':'step'}
        image_bindings(m,node,d)
        opts['materials'][name]=d
    d=opts['materials'][matmap[key]]
    save_key(d,k,values)
    return matmap[key]


def camera_data(dg):
    o=scene.camera.evaluated_get(dg);c=o.data
    if c.type not in ('PERSP','ORTHO','PANO'):raise RuntimeError(f'Unsupported camera {c.type}')
    typ={'ORTHO':'orthographic','PERSP':'perspective','PANO':'panorama'}[c.type]
    if camera.get('type',typ)!=typ:raise RuntimeError('Split shots using different projection types.')
    camera['type']=typ
    vertical=c.sensor_fit=='VERTICAL' or (c.sensor_fit=='AUTO' and height>width)
    fit=height/width if vertical else 1.
    sensor=c.sensor_height if c.sensor_fit=='VERTICAL' else c.sensor_width
    yf=2*math.atan(sensor/(2*c.lens)*height/width/fit)
    lens=c.lens*.001
    fl=c.dof.focus_distance if c.dof.use_dof else 4.0
    if c.dof.use_dof and c.dof.focus_object:
        pt=c.dof.focus_object.evaluated_get(dg).matrix_world.translation
        fl=(o.matrix_world.translation-pt).dot((o.matrix_world.to_3x3()@Z).normalized())
    fl=bounded(fl,.01,1e5)
    sen=2*lens*math.tan(yf*.5)*width/height
    radius=bounded(lens*lens/(2*max(.08,c.dof.aperture_fstop)*sen*max(.02,fl-lens)),0,.034) if c.dof.use_dof else 0
    return dict(matrix=to_matrix(o.matrix_world),vertical_fov=bounded(math.degrees(yf),5,140),focus=fl,defocus=radius,
                ortho_scale=c.ortho_scale/fit,shift=[c.shift_x*fit,c.shift_y*fit])

def light_data(ob,dg):
    o=ob.evaluated_get(dg);m=o.matrix_world;c=o.data
    pos=m.translation;fwd=-(m.to_quaternion()@Z).normalized()
    stable=dict(color=rgb(c.color),power=0 if o.hide_render else bounded(c.energy,0,1e6))
    if c.type=='SUN':return dict(stable,direction=zvec(fwd),spread_deg=bounded(math.degrees(c.angle)*.5,0,20))
    if c.type=='AREA':
        return dict(stable,position=zvec(pos),target=zvec(pos+fwd),up=zvec(m.to_quaternion()@Vector((0,1,0))),
                    size=[max(.0001,c.size*abs(o.scale.x)),max(.0001,(c.size_y if c.shape in ('RECTANGLE','ELLIPSE') else c.size)*abs(o.scale.y))])
    if c.type=='SPOT':stable.update(direction=zvec(fwd),angle=bounded(math.degrees(c.spot_size),.001,179.99),blend=c.spot_blend)
    return dict(stable,position=zvec(pos),radius=bounded(c.shadow_soft_size,0,1000))

def read_array(data,attr,cols,dtype=np.float32):
    arr=np.empty(len(data)*cols,dtype=dtype)
    data.foreach_get(attr,arr)
    return arr.reshape(-1,cols)

def store_part(vertices,indices):
    data=struct.pack('<2I',len(vertices),indices.size//3)+vertices.astype('<f4',copy=False).tobytes()+indices.astype('<u4',copy=False).tobytes()
    sig=hashlib.sha256(data).digest()
    if sig not in files:
        path=assets/f'mesh_{len(files):06d}.dmesh'
        path.write_bytes(data);files[sig]='assets/'+path.name
    return files[sig]

def mesh_parts(obj,dg):
    if obj.type in ('CURVES','POINTCLOUD') or obj.type=='MESH' and not len(obj.data.polygons) and not len(obj.data.edges):
        from strands import tessellate
        result=tessellate(obj)
        return [(0,store_part(*result))] if result is not None and len(result[1]) else []
    mesh=obj.to_mesh(preserve_all_data_layers=True,depsgraph=dg)
    if not mesh:return []
    result=[]
    try:
        mesh.calc_loop_triangles()
        if not len(mesh.loop_triangles):return []
        vi=read_array(mesh.loops,'vertex_index',1,np.int32).ravel()
        vertices=np.empty((len(vi),8),dtype='<f4')
        vertices[:,:3]=read_array(mesh.vertices,'co',3)[vi]
        vertices[:,3:6]=read_array(mesh.corner_normals,'vector',3)
        uv=mesh.uv_layers.active
        vertices[:,6:]=read_array(uv.data,'uv',2) if uv else 0
        triangles=read_array(mesh.loop_triangles,'loops',3,np.int32)
        mat=read_array(mesh.loop_triangles,'material_index',1,np.int32).ravel()
        for slot in np.unique(mat):
            used,indices=np.unique(triangles[mat==slot].ravel(),return_inverse=True)
            result.append((int(slot),store_part(vertices[used],indices)))
    finally:obj.to_mesh_clear()
    return result

def active_objects():
    result=set()
    def walk(node):
        if node.exclude or node.collection.hide_render:return
        for ob in node.collection.objects:result.add(ob.name_full)
        for child in node.children:walk(child)
    walk(bpy.context.view_layer.layer_collection)
    return result

allowed=active_objects()
lights=[o for o in scene.objects if o.name_full in allowed and o.type=='LIGHT' and o.data.type in ('SUN','AREA','POINT','SPOT')]
for ob in lights:opts['lights'].append(dict(name=ob.name,type=ob.data.type.lower(),keys=[],interpolation='step'))
files={};tracks={};frozen={};bounds=[]
volumes={};volume_files={}
def write_volume(o,world,k):
    from volume import convert
    grids=o.data.grids
    grids.load()
    path=Path(bpy.path.abspath(grids.frame_filepath or o.data.filepath,library=o.data.library))
    if not path.is_file() or 'density' not in grids:
        notice(f'{o.name}: volume requires a file with a density grid.');return
    key=(str(path),tuple(to_matrix(world)))
    if key not in volume_files:
        out=assets/f'volume_{len(volume_files):05d}.dvol'
        box=convert(path,out,'density',ys@world)
        volume_files[key]='assets/'+out.name
        if not scene.camera:bounds.extend(ys.inverted()@corner for corner in box)
    vol=volumes.setdefault(o.name_full,{'cache':[],'density':2})
    if not vol['cache'] or vol['cache'][-1]['file']!=volume_files[key]:
        vol['cache'].append({'frame':k,'file':volume_files[key]})

for k,f in enumerate(range(first,last+1),1):
    scene.frame_set(f);dg=bpy.context.evaluated_depsgraph_get()
    seen_material=set();by_data={};shown=set()
    if scene.camera:save_key(camera,k,camera_data(dg))
    for i,l in enumerate(lights):save_key(opts['lights'][i],k,light_data(l,dg))
    for item in dg.object_instances:
        obj=item.object
        if obj.type=='VOLUME' and not obj.hide_render:
            write_volume(obj,item.matrix_world.copy(),k);continue
        if obj.type not in ('MESH','CURVE','FONT','SURFACE','META','CURVES','POINTCLOUD'):continue
        origin=obj.original.name_full
        if item.is_instance:
            if item.parent and item.parent.original.name_full not in allowed:continue
            prefix=(origin,item.parent.original.name_full if item.parent else '',tuple(item.persistent_id))
        else:
            if origin not in allowed:continue
            prefix=(origin,)
        world=item.matrix_world.copy()
        if abs(world.to_3x3().determinant())<1e-12:continue
        if k==1 and not scene.camera:bounds.extend(world@Vector(v) for v in obj.bound_box)
        key=obj.data.as_pointer()
        if a.freeze_deformation and prefix in frozen:parts=frozen[prefix]
        else:
            if key not in by_data:by_data[key]=mesh_parts(obj,dg)
            parts=by_data[key]
            if a.freeze_deformation:frozen[prefix]=parts
        for slot,path in parts:
            m=obj.material_slots[slot].material if slot<len(obj.material_slots) else None
            mat=resolve_material(m,k)
            name=(*prefix,slot,mat);shown.add(name)
            if name not in tracks:
                index=len(tracks);meshname=f'mesh_{index:05d}'
                track={'name':f'{origin} / {index}','mesh':meshname,'material':mat,'keys':[],'visibility':[],'interpolation':'step'}
                if k>1:track['visibility'].append(dict(frame=1,visible=False))
                opts['objects'].append(track);tracks[name]=track
                opts['meshes'][meshname]={'cache':[]}
            tr=tracks[name];cache=opts['meshes'][tr['mesh']]['cache']
            if not cache or cache[-1]['file']!=path:cache.append({'frame':k,'file':path})
            visible=not obj.hide_render
            if not tr['visibility'] or tr['visibility'][-1]['visible']!=visible:tr['visibility'].append(dict(frame=k,visible=visible))
            save_key(tr,k,dict(matrix=to_matrix(world)))
    for name,tr in tracks.items():
        if name not in shown and tr['visibility'][-1]['visible']:tr['visibility'].append(dict(frame=k,visible=False))
opts['volumes']=list(volumes.values())
if not tracks and volumes:
    opts['materials']['anchor']={}
    opts['objects'].append(dict(mesh='anchor',material='anchor',visible=False))
    opts['meshes']['anchor']={'primitive':'plane'}
elif not tracks:raise RuntimeError('No evaluated triangle geometry on the requested timeline.')
if not camera['keys']:
    if not bounds:raise RuntimeError('No camera and no visible bounds at first frame.')
    lo=Vector([min(v[i] for v in bounds) for i in range(3)]);hi=Vector([max(v[i] for v in bounds) for i in range(3)])
    center=(hi+lo)*.5;radius=max(.01,(hi-lo).length*.5)
    pos=center+Vector((.55,-1,.46)).normalized()*(radius*3.05*max(1,height/width))
    opts['camera']=dict(position=zvec(pos),target=zvec(center),vertical_fov=42,focus=(pos-center).length)
    notice('No source camera. Framed the first-frame bounds with an automatic perspective camera.')
if not lights and a.input:
    opts['lights'].append(dict(type='sun',direction=[-.45,-.85,-.65],power=2.3,spread_deg=2))
    notice('No source light. Added a sun for the imported asset.')
# Share one GPU mesh only when the entire animation of the geometry matches.
canonical={};unique={}
for ob in opts['objects']:
    name=ob['mesh'];spec=opts['meshes'][name]
    signature=tuple((q['frame'],q['file']) for q in spec.get('cache',[]))
    ob['mesh']=canonical.setdefault(signature,name)
    unique[ob['mesh']]=spec
opts['meshes']=unique
opts['metadata'].update(notices=warnings,geometry_samples=len(files),frozen_deformation=a.freeze_deformation)
path=dest/'scene.json';path.write_text(json.dumps(opts,ensure_ascii=False,indent=2),encoding='utf-8')
checked=Scene(path)
(dest/'blender_export_report.json').write_text(json.dumps({'summary':checked.desc(),'source':source.name,
     'from_blender_frames':[first,last],'notes':warnings,'frozen_deformation':a.freeze_deformation},indent=2,ensure_ascii=False),encoding='utf-8')
print(f'Exported and verified {path}',flush=True)
