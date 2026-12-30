// CUDA vertex transformation, depth-aware filtering, exposure and post-processing.
#include "shared.h"
#include "maps.cuh"
extern "C" __global__ void displace(const Params* p,Local* v,int count,int material){
 const int i=blockIdx.x*blockDim.x+threadIdx.x;if(i>=count)return;
 const Mat& m=p->mm[material];Local a=v[i];
 float h=sampleMap(*p,m.height,mapUV(m,a.u,a.v)).x;
 v[i].p=a.p+a.n*((h-.5f)*m.displacement);
}
extern "C" __global__ void atrous(const Params* pp,int k,const float* in,float* out){
 const Params& p=*pp;
 const int i=blockIdx.x*blockDim.x+threadIdx.x,N=p.Nx*p.Ny;if(i>=N)return;
 const Pixel a=p.gb[i];
 const int x=i%p.Nx,y=i/p.Nx;
 float v=0,w=0;
 for(int h=-1;h<=1;h++)for(int u=-1;u<=1;u++){
  if(x+k*u<0||x+k*u>=p.Nx||y+k*h<0||y+k*h>=p.Ny)continue;
  const int j=i+(u+h*p.Nx)*k;
  const Pixel b=p.gb[j];
  const float dz=(b.z-a.z)/mx(.05f,mn(a.z,b.z));
  const float bound=1/(1+sq(dz*p.Nx/p.cam.width*.2f/k)+16*(1-sat(a.normal.dot(b.normal))));
  const float wt=bound*((u==0)?2:1)*((h==0)?2:1);w+=wt;v+=in[j]*wt;
 }
 out[i]=v/mx(1e-8f,w);
}
extern "C" __global__ void compose(const Params* pp,int sample,const float* in){
 const Params& p=*pp;
 const int i=blockIdx.x*blockDim.x+threadIdx.x,N=p.Nx*p.Ny;if(i>=N)return;
 if(p.adaptive&&sample&&p.stats[i].z<0)return;
 const Pixel a=p.gb[i];const V c=a.direct+a.ambient*(1.f-p.wd.ao_strength*in[i]);
 p.sum[i]=sample?p.sum[i]+c:c;
 if(p.adaptive){
  V q=sample?p.stats[i]:O;
  float lum=c.dot(V(.2126f,.7152f,.0722f)),d=lum-q.x;
  q.z+=1;q.x+=d/q.z;q.y+=d*(lum-q.x);
  if(q.z>=8&&(int(q.z)&3)==0&&q.y<sq(p.adaptive*mx(.025f,q.x))*q.z*(q.z-1))q.z=-q.z;
  p.stats[i]=q;
 }
}
extern "C" __global__ void normalizeAdaptive(const Params* pp){
 const Params& p=*pp;
 const int i=blockIdx.x*blockDim.x+threadIdx.x;if(i>=p.Nx*p.Ny)return;
 float scale=p.spp/fabsf(p.stats[i].z);
 p.sum[i]=p.sum[i]*scale;
 if(p.coverage)p.coverage[i]*=scale;
 if(p.passes){
  auto& a=p.passes[i];a.albedo=a.albedo*scale;a.normal=a.normal*scale;a.direct=a.direct*scale;
  a.indirect=a.indirect*scale;a.emission=a.emission*scale;a.reflection=a.reflection*scale;
  a.mx*=scale;a.my*=scale;a.shadow*=scale;
 }
}
extern "C" __global__ void average(const Params* pp){
 const Params& p=*pp;
 const int i=blockIdx.x*blockDim.x+threadIdx.x,N=p.Nx*p.Ny;if(i>=N)return;
 const V c=p.sum[i]/float(p.spp);p.resolved[i]=c;
 if(p.wd.bloom>0)p.blurA[i]=c*(1-.8f/(.8f+c.peak()));
}
extern "C" __global__ void disc_params(const Params* pp,int tile){
 // Every thread-block is one row segment; accumulate its maximum circle radius.
 const Params& p=*pp;const int y=blockIdx.y;
 const int x=blockIdx.x*tile+threadIdx.x;
 int radius=0;
 if(x<p.Nx){
  const int i=y*p.Nx+x,m=p.discMax;
  const float r=p.cam.aperture*p.Nx*(1-p.cam.focus/p.gb[i].z);
  const float a=mn(mx(0.f,fabsf(r)-.55f),float(m));const int b=int(a);
  const float w=(1-(a-b))/p.areaTab[b],q=(a-b)/p.areaTab[mn(m,b+1)];
  p.discs[i]={(r<0?-1:1)*(b+1),w,q};
  radius=mn(m,b+int(q>0));
 }
 for(int d=16;d>0;d>>=1)radius=mx(radius,__shfl_down_sync(~0u,radius,d));
 if((threadIdx.x&31)==0)atomicMax(&p.rowRadius[y],radius);
}
constexpr int TILE=256;
DEV void disc_plot(float (&bins)[8][TILE],const Params& p,int start,int count,int x,int dy,int r,bool near,V col,float w){
 if(abs(dy)>r||!w)return;
 const int dx=p.edgeTab[r*(2*p.discMax+1)+dy+p.discMax];
 const int begin=mx(0,x-dx-start),end=mn(count,x+dx+1-start);
 if(begin>=end)return;
 const int group=near?4:0;
 const V a=col*w;
 atomicAdd(&bins[group][begin],a.x);atomicAdd(&bins[group+1][begin],a.y);
 atomicAdd(&bins[group+2][begin],a.z);atomicAdd(&bins[group+3][begin],w);
 if(end<count){
  atomicAdd(&bins[group][end],-a.x);atomicAdd(&bins[group+1][end],-a.y);
  atomicAdd(&bins[group+2][end],-a.z);atomicAdd(&bins[group+3][end],-w);
 }
}
extern "C" __global__ void bokeh(const Params* pp){
 const Params& p=*pp;
 __shared__ float bins[8][TILE];
 __shared__ float totals[8][TILE/32];
 const int id=threadIdx.x,warp=id>>5,lane=id&31;
 const int start=blockIdx.x*TILE,y=blockIdx.y,count=mn(TILE,p.Nx-start),m=p.discMax;
 for(int a=0;a<8;a++)bins[a][id]=0;
 __syncthreads();
 const int lo=mx(0,start-m),hi=mn(p.Nx,start+count+m);
 for(int h=mx(0,y-m);h<mn(p.Ny,y+m+1);h++){
  const int d=y-h;
  if(abs(d)>p.rowRadius[h])continue;
  for(int x=lo+id;x<hi;x+=TILE){
   const int i=h*p.Nx+x;
   const Disc a=p.discs[i];
   const int r=abs(a.rad)-1;
   if(abs(d)>r+1)continue;
   const bool near=a.rad<0;
   const V col=p.sum[i]/float(p.spp);
   disc_plot(bins,p,start,count,x,d,r,near,col,a.w0);
   if(r<m)disc_plot(bins,p,start,count,x,d,r+1,near,col,a.w1);
  }
 }
 __syncthreads();
 float q[8];
 for(int a=0;a<8;a++){
  float v=bins[a][id];
  for(int k=1;k<32;k*=2){
   const float t=__shfl_up_sync(~0u,v,k);
   if(lane>=k)v+=t;
  }
  q[a]=v;
  if(lane==31)totals[a][warp]=v;
 }
 __syncthreads();
 if(id>=count)return;
 for(int a=0;a<8;a++)for(int j=0;j<warp;j++)q[a]+=totals[a][j];
 const int k=y*p.Nx+start+id;
 V c=q[3]>.002f?V(q[0],q[1],q[2])/q[3]:p.sum[k]/float(p.spp);
 if(q[7]>.002f)c=mix(c,V(q[4],q[5],q[6])/q[7],sat(q[7]));
 p.resolved[k]=c;
 p.blurA[k]=c*(1-.8f/(.8f+c.peak()));
}
constexpr int BLOCK=256;
constexpr int SPAN=512;
extern "C" __global__ void blurH(const Params* pp,const V* in,V* out,int r){
 // Parallel prefix sum of one horizontal tile plus its overlapping halos.
 const Params& p=*pp;
 const int y=blockIdx.y,start=blockIdx.x*BLOCK,t=threadIdx.x,base=start-r,x=base+t;
 const int lane=t&31,warp=t/32;
 __shared__ float ps[3][SPAN],carry[3][SPAN/32];
 const V a=(x<0||x>=p.Nx||t>=BLOCK+2*r)?O:in[y*p.Nx+x];
 for(int j=0;j<3;j++){
  float v=j==0?a.x:j==1?a.y:a.z;
  for(int k=1;k<32;k*=2){
   const float q=__shfl_up_sync(~0u,v,k);if(lane>=k)v+=q;
  }
  ps[j][t]=v;
  if(lane==31)carry[j][warp]=v;
 }
 __syncthreads();
 if(t>=BLOCK||start+t>=p.Nx)return;
 const int w=p.Nx,pixel=start+t,l=mx(0,pixel-r),h=mn(w-1,pixel+r),lo=l-1-base,hi=h-base;
 float z[3];
 for(int a=0;a<3;a++){
  const int end=hi/32,first=lo<0?0:lo/32;
  float s=ps[a][hi]-(lo<0?0:ps[a][lo]);
  for(int j=first;j<end;j++)s+=carry[a][j];z[a]=s;
 }
 out[y*p.Nx+pixel]=V(z[0],z[1],z[2])/float(h-l+1);
}
extern "C" __global__ void blurV(const Params* pp,const V* in,V* out,int r){
 const Params& p=*pp;const int x=blockIdx.x*blockDim.x+threadIdx.x;
 if(x>=p.Nx)return;
 V sum;
 for(int y=-r;y<p.Ny;y++){
  if(y+r<p.Ny)sum+=in[x+(y+r)*p.Nx];
  if(y>r)sum+=-in[x+(y-r-1)*p.Nx];
  if(y>=0)out[x+y*p.Nx]=sum/float(mn(y,r)+mn(r,p.Ny-1-y)+1);
 }
}
extern "C" __global__ void bloom_add(const Params* pp,float w){
 const Params& p=*pp;const int i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i<p.Nx*p.Ny)p.resolved[i]+=p.blurA[i]*w;
}

DEV float transfer(float a,unsigned curve){
 a=mx(0.f,a);
 const float x=curve==0?sat(a*(2.51f*a+.03f)/(a*(2.43f*a+.59f)+.14f)):
                       curve==1?a/(1.f+a):sat(a);
 return x<=.0031308f?12.92f*x:1.055f*powf(x,1.f/2.4f)-.055f;
}
extern "C" __global__ void finish(const Params* pp){
 const Params& p=*pp;
 const int i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i>=p.Nx*p.Ny)return;
 float alpha=p.alpha?sat(p.coverage[i]/p.spp):1.f;
 // PNG stores straight color. EXR receives premultiplied linear float radiance directly.
 const V c=alpha<.5f/255?O:p.resolved[i]*(p.wd.exposure/alpha);
 const int j=i*(3+p.alpha);
 p.output[j]=int(transfer(c.x,p.wd.tonemap)*255.f+.5f);
 p.output[j+1]=int(transfer(c.y,p.wd.tonemap)*255.f+.5f);
 p.output[j+2]=int(transfer(c.z,p.wd.tonemap)*255.f+.5f);
 if(p.alpha)p.output[j+3]=int(alpha*255+.5f);
}
