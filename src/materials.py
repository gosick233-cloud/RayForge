"""Read the local CC0 library offline and map its manifest to Dot material channels."""
import json, os, re
from pathlib import Path

def root():
    return Path(os.environ.get('DOT_MATERIAL_LIBRARY',str(Path.home() / 'RayForgeMaterials'))).resolve()

def manifest(name):
    parts=name.split('/')
    if len(parts)==2:parts.append('2k')
    if len(parts)!=3 or not all(re.fullmatch(r'[\w.-]+',x) and x not in ('.','..') for x in parts):
        raise ValueError('library: use provider/id or provider/id/2k')
    directory=root()/'textures'
    path=(directory/Path(*parts)/'material.json').resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f'Material not cached: {name} ({path}). Supply a locally cached manifest via DOT_MATERIAL_LIBRARY')
    return path

def cached():
    for p in sorted((root()/'textures').glob('*/*/*/material.json')):
        yield '/'.join(p.parts[-4:-1])

def load_material(provider,asset,resolution='2k',**overrides):
    """Return a JSON-serializable material. Explicit scene values override the manifest."""
    name=f'{provider}/{asset}/{resolution}'
    manifest(name)
    return dict(library=name,**overrides)

def maps(path):
    raw=json.loads(path.read_text(encoding='utf-8-sig'))['maps']
    result={}
    for key in ('base_color','metallic','roughness','ao','height','opacity','emission','normal_gl','normal_dx','arm'):
        if key not in raw:continue
        item=raw[key]
        img=(path.parent/item['file']).resolve()
        if not img.is_relative_to(path.parent):raise ValueError(f'{path}: invalid map path {img}')
        cs=item['colorspace']
        if cs not in ('sRGB','Non-Color','Linear Rec.709','Linear'):raise ValueError(f'{img}: unknown colorspace {cs}')
        if key in ('normal_dx','normal_gl'):
            if 'normal' in result:continue
            if key=='normal_dx' or item.get('normal_y','').startswith('-Y'):result['normal_dx']=True
            key='normal'
        result[key]=(img,cs=='sRGB')
    return result
