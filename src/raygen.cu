// RTX triangle traversal + configurable direct and approximate indirect lighting.
#include <optix.h>
#include <optix_device.h>
#include "shared.h"
extern "C" {
__constant__ Params launch{};
}
#ifdef SIMPLE_SCENE
constexpr bool basic=true;
#else
constexpr bool basic=false;
#endif
#include "trace.cuh"
#include "medium.cuh"
DEV V brdf(V n,V view,V l,V diffuse,V f0,float rough,const Surface& s){
 const float nv=mx(.0001f,n.dot(view)),nl=mx(.0001f,n.dot(l));const V h=(l+view).unit();
 const float nh=sat(n.dot(h)),vh=sat(view.dot(h));
 const float alpha=mx(.002f,sq(rough)),a2=alpha*alpha,q=sq(nh)*(a2-1.f)+1.f;
 float D=a2/(PI*mx(1e-10f,q*q));
 if(!basic&&s.aniso!=0){
  const float scale=sqrtf(1-.9f*s.aniso),x=alpha/scale,y=alpha*scale;
  float denom=sq(h.dot(s.tan)/x)+sq(h.dot(n.cross(s.tan))/y)+nh*nh;
  D=1.f/(PI*x*y*mx(1.e-8f,denom*denom));
 }
 const float G=.5f/mx(.0005f,nl*sqrtf(nv*nv*(1.f-a2)+a2)+nv*sqrtf(nl*nl*(1.f-a2)+a2));
 const V F=f0+(W-f0)*fifth(1-vh);
 V out=diffuse*(W-F)+F*mn(160.f,D*G);
 if(!basic&&s.coat>0){
  float a=mx(.002f,sq(mx(s.coatRough,rough*.42f))),t=sq(nh)*(a*a-1)+1;
  float fc=s.coat*(.04f+.96f*fifth(1-vh));
  out=out*(1-fc)+W*(fc*mn(160.f,a*a*G/(PI*mx(1.e-10f,t*t))));
 }
 return out;
}
DEV V direct_lights(V offset,V n,V view,V diff,V f0,float rough,unsigned seed,const Surface& s,float& shadowLoss){
 V col;
 for(int i=0;i<launch.lightCount;i++){
  const Light q=launch.bulbs[i];
  const unsigned h=hash1(seed+unsigned(i)*71129u);
  V l,fc=q.c,tx,ty;
  float len=1e5f;
  float extent=q.radius;
  unsigned taps=1;
  if(q.kind==2){
   l=-q.p;if(q.radius>0){tangent(l,tx,ty);taps=2;}
  }else{
   const V delta=q.p-offset;
   const float dist2=mx(1e-8f,delta.len2());
   len=sqrtf(dist2);l=delta/len;
   if(q.kind==3){
     float fall=sat((q.n.dot(-l)-q.x.x)/mx(.000001f,q.x.y-q.x.x));
     fc=fc*smooth(fall);
    }
    if(!basic&&q.kind==4){
     const float* profile=launch.ies+int(q.y.x)*360*181;
     int az=int(360*fract(atan2f((-l).dot(q.n.cross(q.x)),(-l).dot(q.x))/TAU));
     int angle=int(acosf(mn(1.f,mx(-1.f,q.n.dot(-l))))*180/PI+.5f);
     fc=fc*profile[mn(359,az)*181+mn(angle,180)];
    }
    if(q.kind==0||q.kind>=3){
    fc=fc/(4.f*PI*mx(.0025f,mx(dist2,sq(q.radius)*.5f)));taps=q.radius>0?2:1;
   }else{
    fc=fc*(sat(q.n.dot(-l))/(PI*mx(.01f,dist2)));
    extent=.5f*sqrtf(q.x.len2()+q.y.len2());
    taps=3;
   }
  }
  float nl=n.dot(l);if(s.sss>0)nl=(nl+s.sss)/(1+s.sss);
  if(nl<=0||fc.peak()<=0)continue;
  // Integrate a stable broad specular lobe against the light's projected size.
  // Sample visibility separately so sparse shadow rays do not create specular fireflies.
  const float angular=q.kind==2?extent:extent/mx(len,.05f);
  const float blurred=mn(1.f,sqrtf(rough*rough+mn(.7f,.47f*angular)));
  float vis=0;
  for(unsigned u=0;u<taps;u++){
   const unsigned a=hash1(h+u*1069u);
   V dir=l;
   float tm=len;
   if(q.kind==2 && taps>1){
    const float theta=TAU*rnd(a+302),r=sqrtf(rnd(a+1))*q.radius;
    dir=(l+tx*(r*cosf(theta))+ty*(r*sinf(theta))).unit();
   }else if(q.kind!=2 && taps>1){
    const V jitter=q.kind!=1?dir_sphere(a)*q.radius:
                 q.x*((float(u)+rnd(a+13))/3.f-.5f)+q.y*(rnd(a+651)-.5f);
    const V delta=q.p+jitter-offset;
    tm=sqrtf(mx(1e-12f,delta.len2()));dir=delta/tm;
   }
   Ray shadow(offset,dir,tm*.9999f);
   if(!shadow.blocked())vis+=1;
  }
  if(!basic&&launch.passes)shadowLoss+=1.f-vis/taps;
  if(s.flags&8)nl=ceilf(nl*3.f)/3.f;
  if(vis>0)col+=brdf(n,view,l,diff,f0,blurred,s)*fc*(nl*vis/taps);
 }
 return col;
}
DEV V reflection(V dir,V n){return dir-n*(2*dir.dot(n));}
DEV V fresnel0(const Surface& s){
 if(basic)return mix(W*.04f,s.c,s.metal);
 return mix(W*sq((s.ior-1)/(s.ior+1)),s.c,s.metal);
}
DEV V lightAt(const Surface& s,V p,V view,unsigned seed,float& shadowLoss){
 if(s.flags&4)return s.c+s.emission;
 V diff=s.c*((1-s.metal)*(1-s.trans)/PI);
 return direct_lights(p,s.n,view,diff,fresnel0(s),s.rough,seed,s,shadowLoss)+s.emission;
}
DEV V roughDirection(V rr,V n,float rough,unsigned seed){
 V dir=(rr+dir_sphere(seed)*sq(rough)).unit();
 return dir.dot(n)>0?dir:rr;
}
DEV V nextGlass(const Surface& s,V dir,unsigned seed,bool& crossed){
 float nv=sat(-dir.dot(s.n)),eta=s.inside?s.ior:1/s.ior;
 float k=1-eta*eta*(1-nv*nv);
 float f=sq((s.ior-1)/(s.ior+1));
 crossed=k>0&&rnd(seed)>=f+(1-f)*fifth(1-nv);
 V d=crossed?dir*eta+s.n*(eta*nv-sqrtf(k)):reflection(dir,s.n);
 return roughDirection(d,crossed?-s.n:s.n,s.rough,seed+396);
}
DEV V bounce(const Ray& primary,const Surface& first,unsigned seed){
 // Iterative diffuse, glossy and dielectric transport. Only delta/analytic lamps
 // enter direct_lights, so emissive meshes and the sky are counted on ray hits.
 Ray r=primary;Surface s=first;V throughput=W,col;
 for(int depth=0;depth<launch.bounces;depth++){
  seed=hash1(seed+73561);
  if(s.flags&4)break;
  V next;bool crossed=false;
  if(s.trans>0&&rnd(seed+1)<s.trans){
   next=nextGlass(s,r.d,seed+5,crossed);
   if(crossed&&!s.inside)throughput=throughput*s.c;
  }else{
   V f0=fresnel0(s),F=f0+(W-f0)*fifth(1-sat(-s.n.dot(r.d)));
   float spec=mn(.97f,mx(.04f,F.peak()));
   if(rnd(seed+2)<spec){
    next=roughDirection(reflection(r.d,s.n),s.n,s.rough,seed+7);
    throughput=throughput*F/spec;
   }else{
    next=(s.n+dir_sphere(seed+19)).unit();
    throughput=throughput*s.c*(W-F)*((1-s.metal)/(1-spec));
   }
  }
  if(throughput.peak()<=.00001f)break;
  if(depth>=3){
   float q=mn(.95f,throughput.peak());if(rnd(seed+33)>q)break;throughput=throughput/q;
  }
  V p=r.p+r.d*r.maxT+s.gn*(crossed?-.00018f:.00018f);r=Ray(p,next);
  if(!r.hit()){col+=throughput*env(next)*launch.wd.reflectivity;break;}
  s=surface(r);float lost=0;
  col+=throughput*lightAt(s,p+next*r.maxT+s.gn*.00018f,-next,seed+241,lost);
  if(launch.quality!=2&&s.trans==0){
   col+=throughput*env(s.n)*s.c*((1-s.metal)*launch.wd.ambient*s.ao);break;
  }
 }
 return col;
}
DEV V project(const Cam& c,V p){
 V a=p-c.t.p;
 float scale=c.dist==0.f?1.f:mx(.00001f,-a.dot(c.t.z));
 return V(a.dot(c.t.x)/scale/c.width-c.shiftX,-a.dot(c.t.y)/scale/c.width+c.shiftY,0)*launch.Nx;
}
DEV void savePass(int k,const Surface& s,const Ray& r,Pixel p,V refl,float shadow){
 const auto& d=launch;
 Passes& a=d.passes[k];
 V motion=project(d.cam,d.instances[r.id].t(s.local))-project(d.prevCam,d.prev[r.id].t(s.local));
 float w=1.f/d.spp;
 a.albedo+=s.c*w;a.normal+=s.n*w;a.emission+=s.emission*w;a.reflection+=refl*w;
 a.direct+=(p.direct-s.emission)*w;a.indirect+=p.ambient*w;
 a.shadow+=shadow*w/mx(1,d.lightCount);a.mx+=motion.x*w;a.my+=motion.y*w;
 if(a.z==0||p.z<a.z){a.z=p.z;a.object=r.id+1;a.material=s.mat+1;}
}
DEV Pixel shading(int i,int j,int k,float& covered){
 const Params& d=launch;
 const unsigned seed=hash1(193*k+101u+13981u*d.sampleIndex);
 const Cam& c=d.cam;
 float sx=(i+d.dx-d.Nx*.5f)/d.Nx+c.shiftX,sy=(d.Ny*.5f-j-d.dy)/d.Nx+c.shiftY;
 V origin=c.t.p,point;
 if(c.dist==0){
  origin+=c.t.x*(sx*c.width)+c.t.y*(sy*c.width);point=-c.t.z;
 }else if(c.dist<0){
  const float u=TAU*sx,v=PI*sy*d.Nx/d.Ny;
  if(c.dist==-1)point=c.t.v(V(sinf(u)*cosf(v),sinf(v),-cosf(u)*cosf(v)));
  else{
   float r=sqrtf(sx*sx+sy*sy)*d.Nx/mn(d.Nx,d.Ny),a=atan2f(sy,sx);
   if(r>.5f)return Pixel{O,O,O,1e5f,0};
   point=c.t.v(V(cosf(a)*sinf(PI*r),sinf(a)*sinf(PI*r),-cosf(PI*r)));
  }
 }else{
  point=c.t.v(V(sx*c.width,sy*c.width,-1.f)).unit();
  if(c.aperture>0&&d.physicalDOF){
   V focus=origin+point*(c.focus/mx(.00001f,-point.dot(c.t.z)));
   float phi=rnd(seed+693)*TAU,r=sqrtf(rnd(seed+3))*c.aperture*c.width*c.focus;
   origin+=c.t.x*(r*cosf(phi))+c.t.y*(r*sinf(phi));point=(focus-origin).unit();
  }
 }
 Ray primary(origin,point);
 if(!primary.hit()){
  Pixel bg{d.alpha?O:env(point)*d.wd.background,O,O,1e5f,0};
  return !basic&&d.volumeCount?medium(bg,origin,point,1e5f,covered,seed):bg;
 }
 covered=true;
 Surface s=surface(primary);
 const V view=-point,n=s.n,p=origin+point*primary.maxT;
 const V offset=p+s.gn*mx(.0001f,primary.maxT*.000012f);
 float shadow=0;
 Pixel result{lightAt(s,offset,view,seed,shadow),O,n,c.dist<0?primary.maxT:primary.maxT*view.dot(c.t.z),0};
 V refl;
 if(!(s.flags&4)){
  if(!basic&&(d.quality==2||s.trans>0)){
   result.ambient=bounce(primary,s,seed);
   if(s.metal>.5f||s.trans>0)refl=result.ambient;
  }else{
   V amb=env(n)*s.c*((1-s.metal)*d.wd.ambient*s.ao);
   const V ideal=reflection(point,n);
   const V rr=!basic&&d.quality?roughDirection(ideal,n,s.rough,seed+862):ideal;
   const float fres=fifth(1-sat(n.dot(view)));
   V ref=env(rr)*d.wd.reflectivity;
   if(d.wd.reflections&&d.wd.reflectivity>0&&((!basic&&d.quality)||s.metal>.06f||fres>.08f||s.rough<.48f)){
    Ray r(offset,rr);
    if(r.hit()){
     Surface other=surface(r);
     V color=env(other.gn)*other.c*((d.quality?1.f:.54f)*d.wd.ambient)+other.emission;
     if(!basic&&d.quality){float tmp=0;color+=lightAt(other,offset+rr*r.maxT+other.gn*.00018f,-rr,seed+36,tmp)-other.emission;}
     ref=mix(color*d.wd.reflectivity,ref,!basic&&d.quality?0.f:smooth(s.rough*.94f));
    }
   }
   V f0=fresnel0(s);
   refl=ref*(f0+(W-f0)*fres)*(1-.52f*s.rough);
   result.ambient=amb+refl;
   if(d.wd.ao_strength>0){
    V a=dir_sphere(seed+22959);if(a.dot(n)<0)a=-a;
    Ray r(offset,(n+a*.89f).unit(),d.wd.ao_radius);
    if(r.hit())result.ao=smooth(1-r.maxT/d.wd.ao_radius);
   }
  }
 }
 if(d.wd.fog>0){
  float w=expf(-d.wd.fog*primary.maxT);
  result.direct=mix(d.wd.fogColor,result.direct,w);result.ambient=result.ambient*w;
 }
 if(!basic&&d.volumeCount)result=medium(result,origin,point,primary.maxT,covered,seed);
 if(!basic&&d.passes)savePass(k,s,primary,result,refl,shadow);
 return result;
}
extern "C" __global__ void __raygen__frame(){
 const auto t=optixGetLaunchIndex();const int i=t.x,j=t.y,k=i+j*launch.Nx;
 if(!basic&&launch.adaptive&&launch.sampleIndex&&launch.stats[k].z<0)return;
 if(!basic&&!launch.sampleIndex&&launch.passes)launch.passes[k]=Passes{};
 float hit=0;
 const Pixel p=shading(i,j,k,hit);
 if(!basic&&launch.coverage)launch.coverage[k]=(launch.sampleIndex?launch.coverage[k]:0.f)+float(hit);
 launch.gb[k]=p;launch.shade[k]=p.ao;
}
