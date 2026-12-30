#pragma once
#include "maps.cuh"
DEV UV uvAt(const Shape& g,const Face& f,const Mat& m,float u,float v){
 const Local& a=g.v[f.a];const Local& b=g.v[f.b];const Local& c=g.v[f.c];
 return mapUV(m,a.u*(1-u-v)+b.u*u+c.u*v,a.v*(1-u-v)+b.v*u+c.v*v);
}
extern "C" {
__global__ void __closesthit__tri(){
 const float2 q=optixGetTriangleBarycentrics();
 optixSetPayload_0(optixGetPrimitiveIndex());optixSetPayload_1(__float_as_uint(optixGetRayTmax()));
 optixSetPayload_2(__float_as_uint(q.x));optixSetPayload_3(__float_as_uint(q.y));
 optixSetPayload_4(optixGetInstanceId());
}
__global__ void __anyhit__mask(){
 const auto& p=launch;
 if(p.wd.clip.len2()>0){
  float3 o=optixGetWorldRayOrigin(),d=optixGetWorldRayDirection();
  if((V(o.x,o.y,o.z)+V(d.x,d.y,d.z)*optixGetRayTmax()).dot(p.wd.clip)>p.wd.clipD){optixIgnoreIntersection();return;}
 }
 const Instance& inst=p.instances[optixGetInstanceId()];
 const Mat& m=p.mm[inst.mat];float a=m.opacity;
 if(m.opacityTex>=0||(m.tex>=0&&(m.flags&2))){
  const Shape& s=p.shapes[inst.mesh];float2 b=optixGetTriangleBarycentrics();
  UV t=uvAt(s,s.f[optixGetPrimitiveIndex()],m,b.x,b.y);
  if(m.opacityTex>=0)a*=sampleMap(p,m.opacityTex,t).x;
  if((m.flags&2)&&m.tex>=0)a*=sampleMap(p,m.tex,t,true).x;
 }
 if(optixGetPayload_0()==1u && optixGetPayload_4()==~0u)a*=1-m.transmission;
 uint3 pixel=optixGetLaunchIndex();
 float cutoff=m.cutoff>0&&(m.opacityTex>=0||(m.flags&2))?m.cutoff:rnd(pixel.x+pixel.y*p.Nx+1931*p.sampleIndex+optixGetInstanceId()*8191);
 if(a<=0||a<cutoff)optixIgnoreIntersection();
}
__global__ void __miss__primary(){}
__global__ void __miss__shadow(){optixSetPayload_0(0);}
}
struct Ray{
 V p,d;float maxT,u,v;unsigned face,id;
 DEV Ray(V a,V b,float t=1e5f):p(a),d(b),maxT(t){}
 DEV bool hit(){
  unsigned a=~0u,b=0,c=0,e=0,i=0;
  optixTrace(launch.handle,make_float3(p.x,p.y,p.z),make_float3(d.x,d.y,d.z),.00008f,maxT,0,255,
   !basic&&launch.anyhit?OPTIX_RAY_FLAG_NONE:OPTIX_RAY_FLAG_DISABLE_ANYHIT,0,1,0,a,b,c,e,i);
  if(a==~0u)return false;
  id=i;face=a;u=__uint_as_float(c);v=__uint_as_float(e);maxT=__uint_as_float(b);return true;
 }
 DEV bool blocked(){
  if(maxT<=.00008f)return false;
  unsigned a=1,b=0,c=0,e=0,i=~0u;
  optixTrace(launch.handle,make_float3(p.x,p.y,p.z),make_float3(d.x,d.y,d.z),.00008f,maxT,0,255,
   (!basic&&launch.anyhit?0:OPTIX_RAY_FLAG_DISABLE_ANYHIT)|OPTIX_RAY_FLAG_DISABLE_CLOSESTHIT|OPTIX_RAY_FLAG_TERMINATE_ON_FIRST_HIT,0,1,1,a,b,c,e,i);
  return a!=0;
 }
};
DEV V env(V d){
 const auto& p=launch;const auto& w=p.wd;
 if(basic||!p.env)return mix(w.horizon,d.y>=0?w.zenith:w.nadir,powf(fabsf(d.y),.7f))*w.intensity;
 float u=fract(atan2f(d.z,d.x)/TAU+.5f+w.rotation/TAU)*p.envW-.5f;
 float v=mx(0.f,acosf(mn(1.f,mx(-1.f,d.y)))*p.envH/PI-.5f);
 int x=int(floorf(u)),y=mn(p.envH-1,int(v));u-=x;v-=y;if(x<0)x+=p.envW;
 int b=x+1==p.envW?0:x+1,a=y*p.envW,c=mn(p.envH-1,y+1)*p.envW;
 return mix(mix(p.env[a+x],p.env[a+b],u),mix(p.env[c+x],p.env[c+b],u),v)*w.intensity;
}
DEV void tangent(V n,V& x,V& y){x=(fabsf(n.y)>.91f?X:Y).cross(n).unit();y=n.cross(x);}
DEV V dir_sphere(unsigned u){
 const float z=2.f*rnd(u)-1,theta=TAU*rnd(u+81),r=sqrtf(mx(0.f,1-z*z));
 return V(r*cosf(theta),z,r*sinf(theta));
}
DEV V toWorldNormal(const T& t,V n){
 V x=t.y.cross(t.z);
 return (x*n.x+t.z.cross(t.x)*n.y+t.x.cross(t.y)*n.z).unit()*(t.x.dot(x)<0?-1.f:1.f);
}
struct Surface{
 V c,emission,n,gn,tan,local;
 float metal,rough,ao,coat,coatRough,aniso,sss,trans,ior;
 unsigned flags,mat;
 bool inside;
};
DEV Surface surface(const Ray& r){
 const Instance& ins=launch.instances[r.id];const T& tr=ins.t;
 const Shape g=launch.shapes[ins.mesh];const Face f=g.f[r.face];const Mat& m=launch.mm[ins.mat];
 const Local& a=g.v[f.a];const Local& b=g.v[f.b];const Local& c=g.v[f.c];
 const float u=r.u,v=r.v,w=1-u-v;
 const V e1=b.p-a.p,e2=c.p-a.p;
 Surface s;
 s.local=a.p*w+b.p*u+c.p*v;
 s.gn=toWorldNormal(tr,e1.cross(e2));s.inside=s.gn.dot(r.d)>0;
 if(s.inside)s.gn=-s.gn;
 s.n=toWorldNormal(tr,a.n*w+b.n*u+c.n*v);
 if(s.n.dot(r.d)>0)s.n=-s.n;
 if(s.n.len2()<.01f)s.n=s.gn;
 s.c=m.c;s.emission=m.emission;s.rough=m.rough;s.metal=m.metal;s.ao=1;
 s.coat=m.coat;s.coatRough=m.coatRough;s.aniso=m.aniso;s.sss=m.sss;s.trans=m.transmission;s.ior=m.ior;s.flags=m.flags;s.mat=ins.mat;s.tan=O;
 const UV st=uvAt(g,f,m,u,v);
 if(m.tex>=0)s.c=s.c*sampleMap(launch,m.tex,st);
 if(basic){s.sss=s.trans=0;s.flags=0;return s;}
 if(m.emissive>=0)s.emission=s.emission*sampleMap(launch,m.emissive,st);
 if(m.roughTex>=0)s.rough*=sampleMap(launch,m.roughTex,st).x;
 if(m.metalTex>=0)s.metal*=sampleMap(launch,m.metalTex,st).x;
 if(m.ao>=0)s.ao=sampleMap(launch,m.ao,st).x;
 if(m.arm>=0){
  V packed=sampleMap(launch,m.arm,st);
  if(m.ao<0)s.ao=packed.x;
  if(m.roughTex<0)s.rough*=packed.y;
  if(m.metalTex<0)s.metal*=packed.z;
 }
 s.rough=mx(.02f,s.rough);
 if(m.normal>=0||(m.height>=0&&m.bump!=0)||m.aniso!=0){
  UV A=mapUV(m,a.u,a.v),B=mapUV(m,b.u,b.v),C=mapUV(m,c.u,c.v);
  float x=B.u-A.u,y=B.v-A.v,z=C.u-A.u,q=C.v-A.v,det=x*q-y*z;
  V t,bt;
  if(fabsf(det)>1e-12f){
   t=tr.v((e1*q-e2*y)/det);bt=tr.v((e2*x-e1*z)/det);
   t=(t-s.n*t.dot(s.n)).unit();bt=s.n.cross(t)*(s.n.cross(t).dot(bt)<0?-1.f:1.f);
  }else tangent(s.n,t,bt);
  s.tan=t;
  V vec(0,0,1);
  if(m.normal>=0){
   vec=sampleMap(launch,m.normal,st)*2-W;
   vec.x*=m.normalStrength;vec.y*=m.normalStrength*((m.flags&1)?-1.f:1.f);
  }
  if(m.height>=0&&m.bump!=0){
   const Tex& h=launch.textures[m.height];float du=1.f/h.w,dv=1.f/h.h;
   vec.x-=.5f*m.bump*(sampleMap(launch,m.height,{st.u+du,st.v}).x-sampleMap(launch,m.height,{st.u-du,st.v}).x)/du;
   vec.y-=.5f*m.bump*(sampleMap(launch,m.height,{st.u,st.v+dv}).x-sampleMap(launch,m.height,{st.u,st.v-dv}).x)/dv;
  }
  V normal=(t*vec.x+bt*vec.y+s.n*vec.z).unit();
  if(normal.dot(s.gn)>0&&normal.dot(r.d)<0)s.n=normal;
 }
 return s;
}
