#pragma once
// Engine ABI. All serialized scene types are packed as scalar 32-bit fields.
#ifdef __CUDACC__
#define BOTH __host__ __device__ __forceinline__
#define DEV __device__ __forceinline__
#else
#include <cmath>
#define BOTH inline
#define DEV inline
#endif
template<class T>BOTH T mn(T a,T b){return a<b?a:b;}
template<class T>BOTH T mx(T a,T b){return a>b?a:b;}
constexpr float PI=3.14159265359f;
constexpr float TAU=6.28318530718f;
BOTH float sat(float x){return mn(1.f,mx(0.f,x));}
BOTH float sq(float x){return x*x;}
BOTH float smooth(float t){t=sat(t);return t*t*(3-2*t);}
BOTH float fifth(float x){return sq(sq(x))*x;}
BOTH float fract(float x){return x-floorf(x);}
BOTH unsigned hash1(unsigned v){v^=v>>16;v*=0x7feb352du;v^=v>>15;v*=0x846ca68bu;v^=v>>16;return v;}
BOTH float rnd(unsigned v){return (hash1(v)>>8)*5.96046448e-8f;}
template<class T>BOTH T mix(T a,T b,float t){return a+(b-a)*t;}
struct V{
 float x,y,z;
 BOTH constexpr V(float a=0,float b=0,float c=0):x(a),y(b),z(c){}
 BOTH V operator+(V b)const{return V(x+b.x,y+b.y,z+b.z);}
 BOTH V operator-(V b)const{return V(x-b.x,y-b.y,z-b.z);}
 BOTH V operator-()const{return V(-x,-y,-z);}
 BOTH V operator*(V b)const{return V(x*b.x,y*b.y,z*b.z);}
 BOTH V operator*(float f)const{return V(x*f,y*f,z*f);}
 BOTH V operator/(float f)const{return *this*(1/f);}
 BOTH void operator+=(V b){x+=b.x;y+=b.y;z+=b.z;}
 BOTH float dot(V b)const{return x*b.x+y*b.y+z*b.z;}
 BOTH V cross(V b)const{return V(y*b.z-z*b.y,z*b.x-x*b.z,x*b.y-y*b.x);}
 BOTH float len2()const{return dot(*this);}
 BOTH V unit()const{return *this/sqrtf(mx(1e-25f,len2()));}
 BOTH float peak()const{return mx(x,mx(y,z));}
};
constexpr V O(0,0,0),W(1,1,1),Y(0,1,0),X(1,0,0);
struct T{
 V p,x,y,z;
 BOTH V v(V a)const{return x*a.x+y*a.y+z*a.z;}
 BOTH V operator()(V a)const{return p+v(a);}
};
struct Cam{T t;float width,dist,focus,aperture,shiftX,shiftY;};
struct World{
 V horizon,zenith,nadir;
 float ambient,background,reflectivity,exposure,ao_strength,ao_radius,bloom;
 unsigned tonemap,reflections;
 float rotation,intensity,fog;
 V fogColor,clip;
 float clipD;
};
struct Face{unsigned a,b,c;};
struct Mat{
 V c;float metal,rough;V emission;
 float normalStrength,bump,sx,sy,ox,oy,opacity,cutoff,transmission,ior,coat,aniso,sss,displacement,rotation,coatRough;
 int tex,normal,roughTex,metalTex,ao,height,opacityTex,emissive,arm,flags;
};
struct Light{unsigned kind;V p,n,x,y,c;float radius;};
struct Local{V p,n;float u,v;};
struct Tex{unsigned offset,w,h,format;};
struct Shape{const Local* v;const Face* f;};
struct Instance{T t;unsigned mesh,mat,visible;};
struct Passes{
 V albedo,emission,direct,indirect,reflection,normal;
 float z,object,material,shadow,mx,my;
};
struct Pixel{V direct,ambient,normal;float z,ao;};
struct Disc{int rad;float w0,w1;};
struct Volume{
 V color,emission;float density;unsigned steps,nx,ny,nz;
 T toUnit;const float* grid;
};
struct Params{
 unsigned long long handle;
 Cam cam;
 World wd;
 int Nx,Ny,spp,lightCount,quality,discMax,sampleIndex;
 int envW,envH,bounces,alpha,anyhit,physicalDOF;
 float dx,dy,adaptive;
 V* stats;
 const Shape* shapes;
 const Instance* instances;
 const Mat* mm;
 const Light* bulbs;
 const Tex* textures;
 const unsigned* texels;
 const V* env;
 const float* ies;
 const Volume* volumes;
 int volumeCount;
 Cam prevCam;
 const Instance* prev;
 Passes* passes;
 float* coverage;
 Pixel* gb;
 float* shade;
 float* filter;
 V* sum;
 V* resolved;
 Disc* discs;
 int* rowRadius;
 const int* edgeTab;
 const int* areaTab;
 V* blurA;
 V* blurB;
 unsigned char* output;
};
