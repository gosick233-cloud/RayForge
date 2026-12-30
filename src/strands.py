"""Tessellation of evaluated Blender point clouds and hair for triangle traversal."""
import numpy as np

def array_data(points,key,width):
    data=np.empty(len(points)*width,dtype=np.float32)
    points.foreach_get(key,data)
    return data.reshape(-1,width)

def octahedra(position,radius):
    axis=np.array([(1,0,0),(-1,0,0),(0,1,0),(0,-1,0),(0,0,1),(0,0,-1)],dtype=np.float32)
    face=np.array([(0,2,4),(2,1,4),(1,3,4),(3,0,4),(2,0,5),(1,2,5),(3,1,5),(0,3,5)],dtype=np.int32)
    n=len(position)
    v=np.zeros((n,6,8),dtype=np.float32)
    v[:,:,:3]=position[:,None,:]+radius[:,None,:]*axis
    v[:,:,3:6]=axis
    f=face[None,:,:]+6*np.arange(n,dtype=np.int32)[:,None,None]
    return v.reshape(-1,8),f.reshape(-1,3)

def tessellate(obj):
    data=obj.data
    if obj.type=='MESH':
        position=array_data(data.vertices,'co',3)
        return octahedra(position,np.full((len(position),1),obj.get('point_radius',.01)))
    pos=data.attributes.get('position')
    if not pos:return None
    p=array_data(pos.data,'vector',3)
    radii=data.attributes.get('radius')
    r=array_data(radii.data,'value',1) if radii else np.full((len(p),1),obj.get('point_radius',.005))
    if obj.type=='POINTCLOUD':return octahedra(p,r)
    # Parallel-transport a local frame along each strand. Two triangles per side.
    vertices=[];faces=[];base=0
    for spline in data.curves:
        n=spline.points_length
        if n<2:continue
        i=spline.first_point_index
        curve=p[i:i+n];tangent=np.gradient(curve,axis=0)
        tangent/=np.maximum(1e-10,np.linalg.norm(tangent,axis=1,keepdims=True))
        x=np.eye(3)[np.argmin(abs(tangent[0]))]
        for k,t in enumerate(tangent):
            x=x-t*np.dot(t,x);x/=max(1e-10,np.linalg.norm(x))
            y=np.cross(t,x)
            for j,normal in enumerate((x,y,-x,-y)):
                vertices.append((*list(curve[k]+normal*r[i+k,0]),*list(normal),j/4,k/(n-1)))
                if k:
                    a=base+4*(k-1)+j;b=base+4*(k-1)+(j+1)%4
                    faces.extend(((a,b,b+4),(a,b+4,a+4)))
        base+=n*4
    return np.asarray(vertices,dtype='<f4'),np.asarray(faces,dtype='<i4')
