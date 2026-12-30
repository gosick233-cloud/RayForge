"""Scalar OpenVDB to dense, bounded, little-endian volume cache. Runs in Blender."""
from pathlib import Path
import struct

def convert(src,dst,grid_name='density',world=None):
    import numpy as np
    import pyopenvdb as vdb
    from mathutils import Matrix,Vector
    g=vdb.read(str(src),grid_name)
    lo,hi=g.evalActiveVoxelBoundingBox()
    shape=tuple(int(b-a+1) for a,b in zip(lo,hi))
    if min(shape)<1 or shape[0]*shape[1]*shape[2]>134217728:
        raise ValueError(f'{src}: empty grid or more than 128M dense voxels {shape}')
    data=np.empty(shape,dtype='<f4')
    g.copyToArray(data,ijk=lo)
    xyz=lambda p:Vector(g.transform.indexToWorld(tuple(p)))
    base=Vector(lo)-Vector((.5,.5,.5))
    origin=xyz(base)
    axes=[xyz(base+Vector(axis))-origin for axis in [(shape[0],0,0),(0,shape[1],0),(0,0,shape[2])]]
    mat=Matrix(axes).transposed().to_4x4();mat.translation=origin
    if world is not None:mat=world@mat
    tr=mat.inverted()
    with Path(dst).open('wb') as out:
        out.write(struct.pack('<3I12f',*shape,*tr.translation,*tr.col[0][:3],*tr.col[1][:3],*tr.col[2][:3]))
        out.write(data.tobytes())
    return [mat@Vector((x,y,z)) for x in (0,1) for y in (0,1) for z in (0,1)]
