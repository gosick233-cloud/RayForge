// Portable NVIDIA OptiX / CUDA renderer host. No CPU fallback and no project-specific assets.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <wincodec.h>
#include <cctype>
#include <limits>
#include <system_error>
#include <cuda.h>
#include <optix.h>
#include <optix_function_table_definition.h>
#include <optix_stubs.h>
#include <optix_stack_size.h>
#include "shared.h"
#include <fstream>
#include <iostream>
#include <filesystem>
#include <vector>
#include <chrono>
#include <iomanip>
#include <array>
#include <algorithm>
#include <stdexcept>
#include <type_traits>
#include <string>
#include <cstring>
#include <memory>
#include <sstream>
#include "exr.h"

namespace fs=std::filesystem;
using namespace std;
using Clock=chrono::steady_clock;
double elapsed(Clock::time_point start){return chrono::duration<double,milli>(Clock::now()-start).count();}
#define CUDA_ENTRIES(X) \
 X(cuInit) X(cuDriverGetVersion) X(cuDeviceGet) X(cuDeviceGetName) X(cuDeviceGetAttribute) X(cuDeviceTotalMem) \
 X(cuCtxCreate) X(cuCtxDestroy) X(cuMemAlloc) X(cuMemFree) X(cuMemAllocHost) X(cuMemFreeHost) X(cuMemGetInfo) \
 X(cuMemcpyHtoD) X(cuMemcpyHtoDAsync) X(cuMemcpyDtoHAsync) X(cuMemcpyDtoDAsync) X(cuMemsetD32Async) X(cuStreamCreate) X(cuStreamDestroy) X(cuStreamSynchronize) \
 X(cuEventCreate) X(cuEventRecord) X(cuEventElapsedTime) X(cuEventDestroy) X(cuModuleLoadData) X(cuModuleUnload) X(cuModuleGetFunction) X(cuLaunchKernel) X(cuGetErrorString)
struct Driver{
 HMODULE dll=nullptr;
 #define DECL(x) decltype(&::x) _##x=nullptr;
 CUDA_ENTRIES(DECL)
 #undef DECL
 void init(){
  dll=LoadLibraryExW(L"nvcuda.dll",nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);
  if(!dll)throw runtime_error("No NVIDIA CUDA driver (nvcuda.dll). No CPU fallback.");
  #define NAME2(x) #x
  #define NAME(x) NAME2(x)
  #define LOAD(x) if(!(_##x=reinterpret_cast<decltype(_##x)>(GetProcAddress(dll,NAME(x)))))throw runtime_error("Missing CUDA entry: " NAME(x));
  CUDA_ENTRIES(LOAD)
  #undef LOAD
 }
 ~Driver(){if(dll)FreeLibrary(dll);}
} d;
void cc(CUresult e,const char* where){
 if(e==CUDA_SUCCESS)return;
 const char* msg=nullptr;d._cuGetErrorString(e,&msg);
 throw runtime_error(string(where)+": CUDA "+to_string(e)+" "+(msg?msg:""));
}
#define C(fn,...) cc(d._##fn(__VA_ARGS__),#fn)
void oo(OptixResult e,const char* name,const char* log=nullptr){
 if(e==OPTIX_SUCCESS)return;
 throw runtime_error(string(name)+": OptiX "+to_string(e)+" "+optixGetErrorName(e)+(log?string(":\n")+log:""));
}
#define OX(fn,...) oo(fn(__VA_ARGS__),#fn)
static_assert(sizeof(V)==12 && sizeof(Local)==32 && sizeof(Face)==12 && sizeof(T)==48 && sizeof(Cam)==72 && sizeof(Mat)==136 && sizeof(Instance)==60 && sizeof(Pixel)==44 && sizeof(World)==112 && sizeof(Light)==68);
static_assert(is_trivially_copyable_v<Params>);
struct File{
 ifstream f;fs::path path;
 File(const fs::path& name):f(name,ios::binary),path(name){if(!f)throw runtime_error("Cannot read "+name.string());}
 template<typename A>void read(A* data,size_t n=1){if(!f.read((char*)data,n*sizeof(A)))throw runtime_error("Truncated: "+path.string());}
 template<typename A>A get(){A data;read(&data);return data;}
};
vector<char> blob(const fs::path& p){
 vector<char> data(fs::file_size(p));File(p).read(data.data(),data.size());return data;
}
struct alignas(OPTIX_SBT_RECORD_ALIGNMENT) SbtRecord{char h[OPTIX_SBT_RECORD_HEADER_SIZE];};
constexpr int Tile=256;

std::string u8s(const fs::path& a){
 auto s=a.u8string();return {reinterpret_cast<const char*>(s.data()),s.size()};
}
fs::path path8(const std::string& s){
 return fs::path(std::u8string(reinterpret_cast<const char8_t*>(s.data()),s.size()));
}
template<class C>struct Com{
 C* p=nullptr;
 ~Com(){if(p)p->Release();}
 C** address(){return &p;}
 C* operator->(){return p;}
};
void hr(HRESULT e,const string& where){
 if(FAILED(e)){char s[20];snprintf(s,sizeof(s),"0x%08lx",(unsigned long)e);throw runtime_error(where+" Windows codec error "+s);}
}
struct Wic{
 Com<IWICImagingFactory> factory;
 bool initialized=false;
 void start(){
  if(factory.p)return;
  hr(CoInitializeEx(nullptr,COINIT_MULTITHREADED),"Init WIC");
  initialized=true;
  hr(CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_IWICImagingFactory,reinterpret_cast<void**>(factory.address())),"Create WIC decoder");
 }
 ~Wic(){if(factory.p){factory.p->Release();factory.p=nullptr;}if(initialized)CoUninitialize();}
 static void limits(unsigned w,unsigned h){
  if(!w||!h||w>16384||h>16384||1ull*w*h>128ull*1024*1024)throw runtime_error("Texture exceeds limit: 16384px sides / 128M pixels.");
 }
 vector<unsigned> pixels(const fs::path& path,unsigned& w,unsigned& h,unsigned mode){
  if(path.extension()==L".ppm" || path.extension()==L".PPM"){
   ifstream f(path,ios::binary);
   if(!f)throw runtime_error("Cannot read texture "+u8s(path));
   auto token=[&](){
    while(f){f>>ws;if(f.peek()!='#')break;f.ignore(numeric_limits<streamsize>::max(),'\n');}
    string s;if(!(f>>s)||s.size()>64)throw runtime_error("Bad PPM header: "+u8s(path));return s;
   };
   if(token()!="P6")throw runtime_error("Only binary P6 PPM can be used as a texture.");
   w=stoul(token());h=stoul(token());limits(w,h);
   if(token()!="255")throw runtime_error("PPM texture expects max value 255.");
   const int sep=f.get();if(sep=='\r'&&f.peek()=='\n')f.get();
   if(sep==EOF||!isspace(sep))throw runtime_error("PPM has invalid header separator.");
   vector<unsigned char> rgb(3ull*w*h);vector<unsigned> px(1ull*w*h);
   if(!f.read((char*)rgb.data(),rgb.size()))throw runtime_error("Truncated PPM texture "+u8s(path));
   for(size_t i=0;i<px.size();i++)px[i]=0xff000000u+unsigned(rgb[i*3])+256u*rgb[i*3+1]+65536u*rgb[i*3+2];
   return px;
  }
  start();
  Com<IWICBitmapDecoder> dec;Com<IWICBitmapFrameDecode> frame;Com<IWICFormatConverter> conv;
  hr(factory->CreateDecoderFromFilename(path.c_str(),nullptr,GENERIC_READ,WICDecodeMetadataCacheOnDemand,dec.address()),"Open texture "+u8s(path));
  hr(dec->GetFrame(0,frame.address()),"Read texture "+u8s(path));
  hr(frame->GetSize(&w,&h),"Texture size");limits(w,h);
  hr(factory->CreateFormatConverter(conv.address()),"Create WIC converter");
  if(mode==2){
   hr(conv->Initialize(frame.p,GUID_WICPixelFormat16bppGray,WICBitmapDitherTypeNone,nullptr,0,WICBitmapPaletteTypeCustom),"Convert height");
   vector<unsigned short> px(1ull*w*h);hr(conv->CopyPixels(nullptr,w*2,2u*w*h,(BYTE*)px.data()),"Read height");
   return {px.begin(),px.end()};
  }
  hr(conv->Initialize(frame.p,GUID_WICPixelFormat32bppRGBA,WICBitmapDitherTypeNone,nullptr,0,WICBitmapPaletteTypeCustom),"Convert texture to RGBA8");
  vector<unsigned> px(1ull*w*h);
  hr(conv->CopyPixels(nullptr,w*4,4u*w*h,(BYTE*)px.data()),"Copy decoded texture");
  return px;
 }
};


struct Render{
 Params p{};
 Params* pinParams=nullptr;
 unsigned char* pinImage=nullptr;
 Instance* pinMoves=nullptr;
 Light* pinLights=nullptr;
 vector<CUdeviceptr> mem;
 CUdevice dev{};
 CUcontext ctx=nullptr;
 CUstream stream=nullptr;
 CUmodule post=nullptr;
 CUfunction adaptive{},geom{},atrous{},compose{},average{},disc{},bokeh{},blurH{},blurV{},bloom{},color{};
 vector<CUevent> ev;
 OptixDeviceContext opt=nullptr;
 OptixModule module=nullptr;
 OptixPipeline pipeline=nullptr;
 array<OptixProgramGroup,4> pg{};
 OptixShaderBindingTable sbt{};
 struct Buffer{CUdeviceptr ptr{};size_t bytes{};};
 struct Mesh{Buffer verts,indices,gas;OptixTraversableHandle handle{};};
 vector<Mesh> meshes;
 vector<OptixInstance> lastIAS;
 Buffer scratch,top,items;
 vector<Instance> previous;
 vector<Mat> materials;
 vector<Shape> geometry;
 vector<Volume> volumes;
 vector<Buffer> grids;
 OptixDenoiser denoiser=nullptr;
 OptixDenoiserSizes denSize{};
 CUdeviceptr state{},temp{},dparams{};
 V* clean=nullptr;
 CUdeviceptr guideA{},guideB{},history{};
 unsigned lastFrame=0;
 bool simple{};
 int objects{},lights{},imageSize{},discWidth{},frameCount{},mats{},textures{},unique{},denoise{},exr{},times{};
 unsigned gx{},nx{},ny{};
 double cudaInit{},optixInitMs{},hostLoad{},staticH2D{},setupMs{};
 size_t memoryTotal{};
 bool ownsDriver=false;
 ~Render(){
  if(stream)d._cuStreamSynchronize(stream);
  if(denoiser)optixDenoiserDestroy(denoiser);
  if(pipeline)optixPipelineDestroy(pipeline);
  for(auto x:pg)if(x)optixProgramGroupDestroy(x);
  if(module)optixModuleDestroy(module);
  if(opt)optixDeviceContextDestroy(opt);
  if(post)d._cuModuleUnload(post);
  for(auto x:ev)if(x)d._cuEventDestroy(x);
  for(auto x:mem)if(x)d._cuMemFree(x);
  if(pinParams)d._cuMemFreeHost(pinParams);
  if(pinImage)d._cuMemFreeHost(pinImage);
  if(pinMoves)d._cuMemFreeHost(pinMoves);
  if(pinLights)d._cuMemFreeHost(pinLights);
  if(stream)d._cuStreamDestroy(stream);
  if(ctx)d._cuCtxDestroy(ctx);
 }
 CUdeviceptr raw(size_t n){CUdeviceptr x;C(cuMemAlloc,&x,max<size_t>(n,4));mem.push_back(x);return x;}
 template<typename T>T* alloc(size_t n){return reinterpret_cast<T*>(raw(n*sizeof(T)));}
 template<typename T>void pin(T** a,size_t n){C(cuMemAllocHost,reinterpret_cast<void**>(a),max<size_t>(n,1)*sizeof(T));}
 template<typename T>void upload(const T* target,const T* src,size_t n){if(n)C(cuMemcpyHtoD,(CUdeviceptr)target,src,n*sizeof(T));}
 template<typename T>void async(const T* target,const T* src,size_t n){if(n)C(cuMemcpyHtoDAsync,(CUdeviceptr)target,src,n*sizeof(T),stream);}
 void mark(int i){C(cuEventRecord,ev[i],stream);}
 float between(int a,int b){float ms;C(cuEventElapsedTime,&ms,ev[a],ev[b]);return ms;}
 template<typename... Args>void kernel(CUfunction f,unsigned bx,unsigned by,unsigned threads,Args... vals){
  void* av[]{&vals...};C(cuLaunchKernel,f,bx,by,1,threads,1,1,0,stream,av,nullptr);
 }
 void header(File& f){
  if(f.get<unsigned>()!=0x52584f44u||f.get<unsigned>()!=2u)throw runtime_error("Invalid packed scene version. Use render.cmd.");
  objects=f.get<unsigned>();unique=f.get<unsigned>();mats=f.get<unsigned>();textures=f.get<unsigned>();
  lights=f.get<unsigned>();frameCount=f.get<unsigned>();p.Nx=f.get<unsigned>();p.Ny=f.get<unsigned>();
  p.quality=f.get<unsigned>();denoise=f.get<unsigned>();p.alpha=f.get<unsigned>();exr=f.get<unsigned>();
  p.bounces=f.get<unsigned>();p.physicalDOF=f.get<unsigned>();times=f.get<unsigned>();simple=f.get<unsigned>()!=0;p.adaptive=f.get<float>();
  if(objects<1||objects>65535||unique<1||unique>objects||mats<1||mats>4096||textures<0||textures>4096||lights<0||lights>512||
     frameCount<1||frameCount>10000||times<1||times>8||p.alpha<0||p.alpha>1||p.Nx<64||p.Ny<64||p.Nx>4096||p.Ny>4096||1ll*p.Nx*p.Ny>4096*2160)
      throw runtime_error("Compiled scene layout outside supported limits.");
  f.read(&p.wd);p.lightCount=lights;
 }
 void stages(const fs::path& binary,int spp,int gpu){
  auto t=Clock::now();
  const bool probe=spp==0;
  p.spp=probe?1:spp;
  imageSize=p.Nx*p.Ny;gx=(imageSize+255)/256;nx=(p.Nx+Tile-1)/Tile;ny=p.Ny;
  p.discMax=int(ceil(p.Nx*.034f));discWidth=2*p.discMax+1;
  d.init();C(cuInit,0);C(cuDeviceGet,&dev,gpu);
  int major,minor,api;char model[128]{};
  C(cuDriverGetVersion,&api);C(cuDeviceGetName,model,sizeof(model),dev);C(cuDeviceTotalMem,&memoryTotal,dev);
  C(cuDeviceGetAttribute,&major,CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR,dev);
  C(cuDeviceGetAttribute,&minor,CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR,dev);
  if(major<7)throw runtime_error("Needs a CUDA NVIDIA device with hardware ray tracing. GTX / AMD / Intel are not supported.");
  C(cuCtxCreate,&ctx,CU_CTX_SCHED_AUTO,dev);C(cuStreamCreate,&stream,CU_STREAM_DEFAULT);
  ev.resize(6+3*p.spp);
  for(auto& e:ev)C(cuEventCreate,&e,CU_EVENT_DEFAULT);
  cudaInit=elapsed(t);
  t=Clock::now();
  OX(optixInit);
  OptixDeviceContextOptions ctxOpt{};
  OX(optixDeviceContextCreate,ctx,&ctxOpt,&opt);

  unsigned rtVersion=0;
  OX(optixDeviceContextGetProperty,opt,OPTIX_DEVICE_PROPERTY_RTCORE_VERSION,&rtVersion,sizeof(rtVersion));
  if(!rtVersion)throw runtime_error("OptiX did not report hardware RT cores; halt.");
  OptixModuleCompileOptions moduleOpt{};
  moduleOpt.optLevel=OPTIX_COMPILE_OPTIMIZATION_DEFAULT;
  moduleOpt.debugLevel=OPTIX_COMPILE_DEBUG_LEVEL_NONE;
  OptixPipelineCompileOptions pc{};
  pc.traversableGraphFlags=OPTIX_TRAVERSABLE_GRAPH_FLAG_ALLOW_SINGLE_LEVEL_INSTANCING;
  pc.numPayloadValues=5;pc.numAttributeValues=2;
  pc.pipelineLaunchParamsVariableName="launch";
  pc.usesPrimitiveTypeFlags=OPTIX_PRIMITIVE_TYPE_FLAGS_TRIANGLE;
  auto ir=blob(binary/(simple?"fast.optixir":"render.optixir"));
  char log[8192]{};size_t size=sizeof(log);
  const auto made=optixModuleCreate(opt,&moduleOpt,&pc,ir.data(),ir.size(),log,&size,&module);
  oo(made,"optixModuleCreate",log);
  OptixProgramGroupOptions gopt{};
  array<OptixProgramGroupDesc,4> desc{};
  desc[0].kind=OPTIX_PROGRAM_GROUP_KIND_RAYGEN;
  desc[0].raygen={module,"__raygen__frame"};
  desc[1].kind=desc[2].kind=OPTIX_PROGRAM_GROUP_KIND_MISS;
  desc[1].miss={module,"__miss__primary"};desc[2].miss={module,"__miss__shadow"};
  desc[3].kind=OPTIX_PROGRAM_GROUP_KIND_HITGROUP;
  desc[3].hitgroup.moduleCH=module;desc[3].hitgroup.entryFunctionNameCH="__closesthit__tri";
  if(!simple){desc[3].hitgroup.moduleAH=module;desc[3].hitgroup.entryFunctionNameAH="__anyhit__mask";}
  size=sizeof(log);log[0]=0;
  const auto gpMade=optixProgramGroupCreate(opt,desc.data(),desc.size(),&gopt,log,&size,pg.data());
  oo(gpMade,"optixProgramGroupCreate",log);
  OptixPipelineLinkOptions lp{};lp.maxTraceDepth=1;
  size=sizeof(log);log[0]=0;
  const auto ppMade=optixPipelineCreate(opt,&pc,&lp,pg.data(),pg.size(),log,&size,&pipeline);
  oo(ppMade,"optixPipelineCreate",log);
  OptixStackSizes stack{};
  for(auto g:pg)OX(optixUtilAccumulateStackSizes,g,&stack,pipeline);
  unsigned fromTraversal=0,fromState=0,continuation=0;
  OX(optixUtilComputeStackSizes,&stack,1,0,0,&fromTraversal,&fromState,&continuation);
  OX(optixPipelineSetStackSize,pipeline,fromTraversal,fromState,continuation,2);
  SbtRecord sbtHost[4]{};
  for(int i=0;i<4;i++)OX(optixSbtRecordPackHeader,pg[i],sbtHost+i);
  auto rec=alloc<SbtRecord>(4);
  upload(rec,sbtHost,4);
  sbt.raygenRecord=(CUdeviceptr)rec;
  sbt.missRecordBase=(CUdeviceptr)(rec+1);sbt.missRecordStrideInBytes=sizeof(SbtRecord);sbt.missRecordCount=2;
  sbt.hitgroupRecordBase=(CUdeviceptr)(rec+3);sbt.hitgroupRecordStrideInBytes=sizeof(SbtRecord);sbt.hitgroupRecordCount=1;
  optixInitMs=elapsed(t);
  t=Clock::now();
  auto ptx=blob(binary/"post.ptx");ptx.push_back(0);
  C(cuModuleLoadData,&post,ptx.data());
  #define GET(k,n) C(cuModuleGetFunction,&k,post,n)
  GET(adaptive,"normalizeAdaptive");GET(geom,"displace");GET(atrous,"atrous");GET(compose,"compose");GET(average,"average");GET(disc,"disc_params");GET(bokeh,"bokeh");
  GET(blurH,"blurH");GET(blurV,"blurV");GET(bloom,"bloom_add");GET(color,"finish");
  #undef GET
  setupMs=elapsed(t);
  cout<<"GPU index "<<gpu<<" / Nvidia OptiX SDK "<<OPTIX_VERSION<<" RTCore version "<<rtVersion<<" / "<<model
      <<" / CUDA driver API "<<api<<" / SM "<<major<<"."<<minor<<" / vram_MiB "<<memoryTotal/(1024*1024)
      <<" / "<<(probe?"probe; kernel loaded":to_string(p.Nx)+"x"+to_string(p.Ny)+" samples "+to_string(p.spp))<<" / no CPU fallback"<<'\n';
 }


 void filmData(File& f){
  auto t=Clock::now();
  vector<Tex> desc;vector<unsigned> pixels;
  Wic wic;
  for(int i=0;i<textures;i++){
   auto mode=f.get<unsigned>(),n=f.get<unsigned>();
   if(n<1||n>65536||mode>2)throw runtime_error("Bad texture entry");
   string name(n,'\0');f.read(name.data(),n);
   unsigned w,h;auto px=wic.pixels(path8(name),w,h,mode);
   if(pixels.size()+px.size()>uint64_t(memoryTotal)/4)throw runtime_error("Texture data exceeds VRAM");
   desc.push_back({unsigned(pixels.size()),w,h,mode});
   pixels.insert(pixels.end(),px.begin(),px.end());
  }
  p.envW=f.get<unsigned>();p.envH=f.get<unsigned>();
  if(p.envW<0||p.envH<0||1ll*p.envW*p.envH>134217728)throw runtime_error("Invalid environment size");
  vector<V> sky(size_t(p.envW)*p.envH);
  if(!sky.empty())f.read(sky.data(),sky.size());
  unsigned webs=f.get<unsigned>();p.volumeCount=f.get<unsigned>();
  if(webs>512||p.volumeCount<0||p.volumeCount>65535)throw runtime_error("Invalid photometry or volume count");
  if(webs){
   vector<float> ies(webs*360*181);f.read(ies.data(),ies.size());
   p.ies=alloc<float>(ies.size());upload(p.ies,ies.data(),ies.size());
  }
  if(p.volumeCount){volumes.resize(p.volumeCount);grids.resize(p.volumeCount);p.volumes=alloc<Volume>(p.volumeCount);}
  vector<int> edge((p.discMax+1)*discWidth),area(p.discMax+1);
  for(int r=0;r<=p.discMax;r++)for(int h=-r;h<=r;h++){
   int k=int(sqrtf(sq(r+.42f)-h*h));
   edge[r*discWidth+h+p.discMax]=k;area[r]+=2*k+1;
  }
  hostLoad=elapsed(t);t=Clock::now();
  p.mm=alloc<Mat>(mats);p.bulbs=alloc<Light>(lights);p.instances=alloc<Instance>(objects);
  p.shapes=alloc<Shape>(unique);geometry.resize(unique);meshes.resize(unique);materials.resize(mats);
  if(p.adaptive)p.stats=alloc<V>(imageSize);
  if(exr||denoise==2){p.prev=alloc<Instance>(objects);previous.resize(objects);p.passes=alloc<Passes>(imageSize);}
  p.textures=alloc<Tex>(desc.size());p.texels=alloc<unsigned>(pixels.size());
  if(!sky.empty())p.env=alloc<V>(sky.size());
  p.gb=alloc<Pixel>(imageSize);p.shade=alloc<float>(imageSize);if(p.wd.ao_strength>0)p.filter=alloc<float>(imageSize);
  p.sum=alloc<V>(imageSize);p.resolved=alloc<V>(imageSize);
  if(!p.physicalDOF){p.discs=alloc<Disc>(imageSize);p.rowRadius=alloc<int>(p.Ny);}
  p.edgeTab=alloc<int>(edge.size());p.areaTab=alloc<int>(area.size());
  p.blurA=alloc<V>(imageSize);if(p.wd.bloom>0)p.blurB=alloc<V>(imageSize);
  if(p.alpha)p.coverage=alloc<float>(imageSize);
  if(!exr){p.output=alloc<unsigned char>(imageSize*(3+p.alpha));pin(&pinImage,imageSize*(3+p.alpha));}
  dparams=raw(sizeof(Params));
  pin(&pinParams,p.spp+1);pin(&pinMoves,objects*times);pin(&pinLights,lights*times);
  if(denoise){
   OptixDenoiserOptions optD{};
   if(denoise==2)optD.guideAlbedo=optD.guideNormal=1;
   OX(optixDenoiserCreate,opt,denoise==2?OPTIX_DENOISER_MODEL_KIND_TEMPORAL_AOV:OPTIX_DENOISER_MODEL_KIND_HDR,&optD,&denoiser);
   OX(optixDenoiserComputeMemoryResources,denoiser,p.Nx,p.Ny,&denSize);
   state=raw(denSize.stateSizeInBytes);temp=raw(denSize.withoutOverlapScratchSizeInBytes);
   OX(optixDenoiserSetup,denoiser,stream,p.Nx,p.Ny,state,denSize.stateSizeInBytes,temp,denSize.withoutOverlapScratchSizeInBytes);
   clean=alloc<V>(imageSize);
   if(denoise==2){
    guideA=raw(imageSize*denSize.internalGuideLayerPixelSizeInBytes);
    guideB=raw(imageSize*denSize.internalGuideLayerPixelSizeInBytes);history=raw(imageSize*sizeof(V));
   }
  }
  setupMs=elapsed(t);t=Clock::now();
  upload(p.textures,desc.data(),desc.size());upload(p.texels,pixels.data(),pixels.size());upload(p.env,sky.data(),sky.size());
  upload(p.edgeTab,edge.data(),edge.size());upload(p.areaTab,area.data(),area.size());
  staticH2D=elapsed(t);
  cout<<"scene "<<objects<<" instances "<<unique<<" meshes "<<mats<<" materials "<<textures<<" textures "<<lights<<" lights / "<<frameCount<<" frames"<<endl;
 }
 void reserve(Buffer& b,size_t n){
  if(b.bytes>=n)return;
  if(b.ptr){
   C(cuStreamSynchronize,stream);C(cuMemFree,b.ptr);
   mem.erase(find(mem.begin(),mem.end(),b.ptr));
  }
  b.ptr=raw(n);b.bytes=n;
 }
 OptixTraversableHandle buildAS(const OptixBuildInput& in,Buffer& out,bool fixed){
  OptixAccelBuildOptions optB{};
  optB.buildFlags=fixed?OPTIX_BUILD_FLAG_PREFER_FAST_TRACE:OPTIX_BUILD_FLAG_PREFER_FAST_BUILD;
  optB.operation=OPTIX_BUILD_OPERATION_BUILD;
  OptixAccelBufferSizes sizes{};
  OX(optixAccelComputeMemoryUsage,opt,&optB,&in,1,&sizes);
  reserve(scratch,sizes.tempSizeInBytes);reserve(out,sizes.outputSizeInBytes);
  OptixTraversableHandle handle{};
  OX(optixAccelBuild,opt,stream,&optB,&in,1,scratch.ptr,scratch.bytes,out.ptr,out.bytes,&handle,nullptr,0);
  return handle;
 }
 void loadGeometry(File& f){
  f.read(materials.data(),mats);
  for(const auto& m:materials){
   for(int idx:{m.tex,m.normal,m.roughTex,m.metalTex,m.ao,m.height,m.opacityTex,m.emissive,m.arm})
    if(idx<-1||idx>=textures)throw runtime_error("Invalid texture index");
  }
  upload(p.mm,materials.data(),mats);
  unsigned changes=f.get<unsigned>();
  if(!changes)return;
  if(changes>unique)throw runtime_error("Invalid mesh count");
  upload(reinterpret_cast<const Params*>(dparams),&p,1);
  for(unsigned k=0;k<changes;k++){
   auto idx=f.get<unsigned>();int mat=f.get<int>();auto nv=f.get<unsigned>(),nf=f.get<unsigned>();
   if(idx>=unique||nv<3||nv>72000000||nf<1||nf>24000000||mat>=mats||(mat>=0&&materials[mat].height<0))
    throw runtime_error("Invalid mesh record");
   vector<Local> v(nv);vector<Face> face(nf);f.read(v.data(),nv);f.read(face.data(),nf);
   for(auto& q:face)if(max({q.a,q.b,q.c})>=nv)throw runtime_error("Invalid triangle index");
   Mesh& mesh=meshes[idx];bool fixed=!mesh.handle;
   reserve(mesh.verts,nv*sizeof(Local));reserve(mesh.indices,nf*sizeof(Face));
   auto verts=reinterpret_cast<Local*>(mesh.verts.ptr);auto indices=reinterpret_cast<Face*>(mesh.indices.ptr);
   upload(verts,v.data(),nv);upload(indices,face.data(),nf);
   if(mat>=0)kernel(geom,(nv+255)/256,1,256,dparams,mesh.verts.ptr,nv,mat);
   OptixBuildInput input{};input.type=OPTIX_BUILD_INPUT_TYPE_TRIANGLES;
   auto& tri=input.triangleArray;tri.vertexBuffers=&mesh.verts.ptr;
   tri.numVertices=nv;tri.vertexFormat=OPTIX_VERTEX_FORMAT_FLOAT3;tri.vertexStrideInBytes=sizeof(Local);
   tri.indexBuffer=mesh.indices.ptr;tri.numIndexTriplets=nf;
   tri.indexFormat=OPTIX_INDICES_FORMAT_UNSIGNED_INT3;tri.indexStrideInBytes=sizeof(Face);
   unsigned flags=OPTIX_GEOMETRY_FLAG_NONE;tri.flags=&flags;tri.numSbtRecords=1;
   mesh.handle=buildAS(input,mesh.gas,fixed);
   geometry[idx]={verts,indices};
  }
  upload(p.shapes,geometry.data(),geometry.size());lastIAS.clear();
 }
 void loadVolumes(File& f){
  unsigned count=f.get<unsigned>();
  for(unsigned i=0;i<count;i++){
   unsigned id=f.get<unsigned>();Volume& v=volumes.at(id);
   f.read(&v.color,2);v.density=f.get<float>();v.steps=f.get<unsigned>();
   v.nx=f.get<unsigned>();v.ny=f.get<unsigned>();v.nz=f.get<unsigned>();f.read(&v.toUnit);
   if(!v.nx||!v.ny||!v.nz||v.nx>134217728/v.ny/v.nz||v.steps>1024)throw runtime_error("Invalid volume data");
   size_t n=size_t(v.nx)*v.ny*v.nz;vector<float> samples(n);f.read(samples.data(),n);
   reserve(grids[id],n*4);v.grid=reinterpret_cast<const float*>(grids[id].ptr);upload(v.grid,samples.data(),n);
  }
  if(count)upload(p.volumes,volumes.data(),volumes.size());
 }
 void pose(const Instance* instances,const Light* bulbs){
  vector<OptixInstance> rows(objects);p.anyhit=0;
  for(int j=0;j<objects;j++){
   auto& entry=rows[j];const auto& obj=instances[j];const T& q=obj.t;
   if(obj.mesh>=unique||obj.mat>=mats||!meshes[obj.mesh].handle)throw runtime_error("Invalid instance");
   float transform[]={q.x.x,q.y.x,q.z.x,q.p.x,q.x.y,q.y.y,q.z.y,q.p.y,q.x.z,q.y.z,q.z.z,q.p.z};
   memcpy(entry.transform,transform,sizeof(transform));
   entry.traversableHandle=meshes[obj.mesh].handle;entry.instanceId=j;
   entry.visibilityMask=obj.visible?255:0;
   const Mat& m=materials[obj.mat];
   if(m.opacityTex>=0||m.opacity<1||m.transmission>0||(m.flags&2)||p.wd.clip.len2()>0)p.anyhit=1;
   else entry.flags=OPTIX_INSTANCE_FLAG_DISABLE_ANYHIT;
  }
  async(p.instances,instances,objects);async(p.bulbs,bulbs,lights);
  size_t bytes=objects*sizeof(OptixInstance);
  if(!lastIAS.empty()&&!memcmp(lastIAS.data(),rows.data(),bytes))return;
  reserve(items,bytes);lastIAS.swap(rows);
  upload(reinterpret_cast<OptixInstance*>(items.ptr),lastIAS.data(),objects);
  OptixBuildInput in{};in.type=OPTIX_BUILD_INPUT_TYPE_INSTANCES;
  in.instanceArray.instances=items.ptr;in.instanceArray.numInstances=objects;
  p.handle=buildAS(in,top,false);
 }
 void runDenoiser(unsigned frame){
  OptixDenoiserParams params{};OptixDenoiserGuideLayer guides{};OptixDenoiserLayer layer{};
  auto img=[&](V* v){return OptixImage2D{(CUdeviceptr)v,(unsigned)p.Nx,(unsigned)p.Ny,(unsigned)(p.Nx*sizeof(V)),sizeof(V),OPTIX_PIXEL_FORMAT_FLOAT3};};
  layer.input=img(p.resolved);layer.output=img(clean);
  if(denoise==2){
   auto guide=[&](CUdeviceptr v,unsigned stride,OptixPixelFormat fmt){
    return OptixImage2D{v,(unsigned)p.Nx,(unsigned)p.Ny,(unsigned)p.Nx*stride,stride,fmt};
   };
   bool previousValid=lastFrame&&lastFrame+1==frame;
   params.temporalModeUsePreviousLayers=previousValid;
   layer.previousOutput=previousValid?img((V*)history):layer.input;
   layer.type=OPTIX_DENOISER_AOV_TYPE_BEAUTY;
   auto data=(CUdeviceptr)p.passes;
   guides.albedo=guide(data+offsetof(Passes,albedo),sizeof(Passes),OPTIX_PIXEL_FORMAT_FLOAT3);
   guides.normal=guide(data+offsetof(Passes,normal),sizeof(Passes),OPTIX_PIXEL_FORMAT_FLOAT3);
   guides.flow=guide(data+offsetof(Passes,mx),sizeof(Passes),OPTIX_PIXEL_FORMAT_FLOAT2);
   unsigned stride=denSize.internalGuideLayerPixelSizeInBytes;
   guides.previousOutputInternalGuideLayer=guide(guideA,stride,OPTIX_PIXEL_FORMAT_INTERNAL_GUIDE_LAYER);
   guides.outputInternalGuideLayer=guide(guideB,stride,OPTIX_PIXEL_FORMAT_INTERNAL_GUIDE_LAYER);
   if(!previousValid)C(cuMemsetD32Async,guideA,0,((size_t)stride*imageSize)/4,stream);
   lastFrame=frame;
  }
  OX(optixDenoiserInvoke,denoiser,stream,&params,state,denSize.stateSizeInBytes,&guides,&layer,1,0,0,temp,denSize.withoutOverlapScratchSizeInBytes);
  if(denoise==2){swap(guideA,guideB);C(cuMemcpyDtoDAsync,history,(CUdeviceptr)clean,imageSize*sizeof(V),stream);}
  swap(p.resolved,clean);
  pinParams[p.spp]=p;
  async(reinterpret_cast<Params*>(dparams),pinParams+p.spp,1);
 }

 void one(File& scene,const fs::path& dest,ostream& csv){
  auto t=Clock::now();
  const unsigned f=scene.get<unsigned>();
  if(exr||denoise==2){
   scene.read(&p.prevCam);scene.read(previous.data(),objects);upload(p.prev,previous.data(),objects);
  }
  loadGeometry(scene);loadVolumes(scene);
  Cam cam[8];
  for(int j=0;j<times;j++){
   scene.read(cam+j);scene.read(pinMoves+objects*j,objects);scene.read(pinLights+lights*j,lights);
  }
  const double reading=elapsed(t);
  mark(0);p.cam=cam[0];mark(1);mark(2);pose(pinMoves,pinLights);mark(3);
  for(int k=0;k<p.spp;k++){
   int j=k*times/p.spp;
   if(k&&j!=(k-1)*times/p.spp){
    C(cuStreamSynchronize,stream);p.cam=cam[j];pose(pinMoves+j*objects,pinLights+j*lights);
   }
   unsigned rev=0;for(unsigned v=k,n=p.spp;n>1;n>>=1,v>>=1)rev=(rev<<1)|(v&1u);
   Params* q=pinParams+k;*q=p;q->sampleIndex=k;
   q->dx=(k+.5f)/p.spp;q->dy=p.spp==2?1-q->dx:(rev+.5f)/p.spp;
   if(p.adaptive){q->dx=fract(.5f+.754877666f*k);q->dy=fract(.5f+.569840296f*k);}
   async(reinterpret_cast<Params*>(dparams),q,1);mark(4+k*3);
   OX(optixLaunch,pipeline,stream,dparams,sizeof(Params),&sbt,p.Nx,p.Ny,1);mark(5+k*3);
   float* a=p.shade;float* b=p.filter;
   if(p.wd.ao_strength>0&&p.quality!=2)for(int step:{1,2,4}){kernel(atrous,gx,1,256,dparams,step,a,b);swap(a,b);}
   kernel(compose,gx,1,256,dparams,k,a);mark(6+k*3);
  }
  if(p.adaptive)kernel(adaptive,gx,1,256,dparams);
  if(p.cam.aperture>0&&!p.physicalDOF){
   C(cuMemsetD32Async,(CUdeviceptr)p.rowRadius,0,p.Ny,stream);
   kernel(disc,nx,ny,Tile,dparams,Tile);kernel(bokeh,nx,ny,Tile,dparams);
  }else kernel(average,gx,1,256,dparams);
  if(denoise)runDenoiser(f);
  if(p.wd.bloom>0)for(int j=0;j<3;j++){
   const float pr[3]{.0025f,.009f,.023f};const int r=max(1,int(pr[j]*p.Nx));
   for(int k=0;k<2;k++){
    kernel(blurH,nx,ny,512,dparams,p.blurA,p.blurB,r);
    kernel(blurV,(p.Nx+63)/64,1,64,dparams,p.blurB,p.blurA,r);
   }
   const float factors[3]{.45f,.32f,.23f};kernel(bloom,gx,1,256,dparams,p.wd.bloom*factors[j]);
  }
  const int prior=3+3*p.spp;
  if(!exr)kernel(color,gx,1,256,dparams);
  mark(prior+1);
  vector<V> rgb;vector<Passes> passes;vector<float> alpha;
  const size_t bytes=size_t(3+p.alpha)*imageSize;
  if(!exr)C(cuMemcpyDtoHAsync,pinImage,(CUdeviceptr)p.output,bytes,stream);
  else{
   rgb.resize(imageSize);passes.resize(imageSize);
   C(cuMemcpyDtoHAsync,rgb.data(),(CUdeviceptr)p.resolved,imageSize*sizeof(V),stream);
   C(cuMemcpyDtoHAsync,passes.data(),(CUdeviceptr)p.passes,imageSize*sizeof(Passes),stream);
   if(p.alpha){alpha.resize(imageSize);C(cuMemcpyDtoHAsync,alpha.data(),(CUdeviceptr)p.coverage,imageSize*sizeof(float),stream);}
  }
  mark(prior+2);C(cuStreamSynchronize,stream);
  const double gpuCpuWait=elapsed(t)-reading;
  const auto beforeWrite=Clock::now();
  char name[40];snprintf(name,sizeof(name),"f_%06u.%s",f,exr?"exr":p.alpha?"pam":"ppm");
  const auto path=dest/name;
  if(fs::exists(path))throw runtime_error("Target frame already exists: "+u8s(path));
  auto tmp=path;tmp += ".part";
  {
   ofstream out(tmp,ios::binary|ios::trunc);
   if(exr)Exr::write(out,p.Nx,p.Ny,p.spp,rgb.data(),passes.data(),p.alpha?alpha.data():nullptr);
   else{
    if(p.alpha)out<<"P7\nWIDTH "<<p.Nx<<"\nHEIGHT "<<p.Ny<<"\nDEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n";
    else out<<"P6\n"<<p.Nx<<" "<<p.Ny<<"\n255\n";
    out.write(reinterpret_cast<const char*>(pinImage),bytes);
   }
   out.close();if(!out)throw runtime_error("Write failed: "+u8s(tmp));
  }
  fs::rename(tmp,path);
  double write=elapsed(beforeWrite),wall=elapsed(t);
  float h2d=between(0,1),trace=0,filter=0;
  for(int k=0;k<p.spp;k++){
   h2d+=between(3+3*k,4+3*k);trace+=between(4+3*k,5+3*k);filter+=between(5+3*k,6+3*k);
  }
  const float lens=between(prior,prior+1);
  csv<<fixed<<setprecision(6)<<f<<','<<reading<<','<<h2d<<','<<between(1,2)<<','<<between(2,3)<<','<<trace<<','<<filter<<','<<lens<<','<<between(prior+1,prior+2)
      <<','<<gpuCpuWait<<','<<write<<','<<wall<<endl;
  cout<<fixed<<setprecision(3)<<"frame "<<f<<" optix_ms "<<trace<<" post_ms "<<lens<<" write_ms "<<write<<" total_ms "<<wall<<endl;
 }
};

int wmain(int argc,wchar_t** argv){
 try{
  if(argc==4&&wstring(argv[1])==L"--probe"){
   Render r;r.stages(fs::path(argv[2]),0,stoi(argv[3]));return 0;
  }
  bool interactive=argc==8&&wstring(argv[7])==L"--session";
  if(argc!=7&&!interactive)throw runtime_error("Use render.cmd --help (the native EXE accepts a compiled internal scene only).");
  const fs::path bin=argv[1],path=argv[2],dest=argv[3],report=argv[6];
  const int spp=stoi(argv[4]),gpu=stoi(argv[5]);
  if(spp<1||spp>256||(spp&(spp-1)))throw runtime_error("Samples must be a power of two up to 256.");
  if(!fs::is_directory(dest))throw runtime_error("Output directory does not exist.");
  File inputFile(path);Render r;
  auto start=Clock::now();r.header(inputFile);r.stages(bin,spp,gpu);r.filmData(inputFile);
  cout<<fixed<<setprecision(4)<<"startup_ms "<<elapsed(start)<<" cuda_context_ms "<<r.cudaInit<<" optix_pipeline_ms "<<r.optixInitMs
      <<" static_read_ms "<<r.hostLoad<<" static_h2d_ms "<<r.staticH2D<<" gpu_allocation_and_module_ms "<<r.setupMs<<endl;
  ofstream csv(report);
  if(!csv)throw runtime_error("Cannot write timing file: "+u8s(report));
  csv<<"frame,host_input_ms,h2d_ms,vertex_transform_ms,bvh_build_ms,optix_shade_ms,cuda_filter_ms,cuda_post_ms,d2h_ms,submission_and_gpu_wait_ms,write_ms,frame_total_ms"<<endl;
  if(interactive){
   string command;cout<<"session_ready"<<endl;
   while(getline(cin,command)&&command=="render"){
    File packet(path.parent_path()/"frame.bin");r.one(packet,dest,csv);cout<<"frame_ready"<<endl;
   }
  }else for(int k=0;k<r.frameCount;k++)r.one(inputFile,dest,csv);
  cout<<"render_complete "<<r.frameCount<<" process_work_ms "<<elapsed(start)<<endl;
  return 0;
 }catch(const exception& e){cerr<<"OptiX renderer: "<<e.what()<<endl;return 1;}
}
