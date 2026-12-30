#pragma once
// Scanline OpenEXR 2, no compression. All color channels are scene-linear.
#include <map>
struct Exr {
 using Bytes=std::string;
 template<class T> static Bytes raw(const T& v){return Bytes(reinterpret_cast<const char*>(&v),sizeof(T));}
 static Bytes z(std::string v){return v+'\0';}
 static void write(std::ostream& out,int w,int h,int spp,const V* beauty,const Passes* passes,const float* alpha){
  std::map<std::string,std::pair<const float*,int>> channels;
  auto rgb=[&](std::string prefix,const V* v,int stride,const char* letters="RGB"){
   for(int i=0;i<3;i++)channels[prefix+letters[i]]={reinterpret_cast<const float*>(v)+i,stride};
  };
  constexpr int step=sizeof(Passes)/4;
  rgb("",beauty,3);
  rgb("Normal.",&passes->normal,step,"XYZ");
  rgb("Albedo.",&passes->albedo,step);
  rgb("Emission.",&passes->emission,step);
  rgb("Direct.",&passes->direct,step);
  rgb("Indirect.",&passes->indirect,step);
  rgb("Reflection.",&passes->reflection,step);
  channels["A"]={alpha,1};channels["Z"]={&passes->z,step};
  channels["Object.ID"]={&passes->object,step};channels["Material.ID"]={&passes->material,step};
  channels["Motion.X"]={&passes->mx,step};channels["Motion.Y"]={&passes->my,step};
  channels["Shadow"]={&passes->shadow,step};
  Bytes header=raw(20000630)+raw(2),ch;
  for(auto& [name,_]:channels)ch+=z(name)+raw(2)+raw(0)+raw(1)+raw(1);
  auto attr=[&](Bytes name,Bytes type,const Bytes& data){header+=z(name)+z(type)+raw((int)data.size())+data;};
  attr("channels","chlist",z(ch));attr("compression","compression",Bytes(1,0));
  for(auto k:{"dataWindow","displayWindow"})attr(k,"box2i",raw(0)+raw(0)+raw(w-1)+raw(h-1));
  attr("lineOrder","lineOrder",Bytes(1,0));attr("pixelAspectRatio","float",raw(1.f));
  attr("screenWindowCenter","v2f",raw(0.f)+raw(0.f));attr("screenWindowWidth","float",raw(1.f));
  out<<z(header);
  int size=int(channels.size())*w*4;
  uint64_t offset=header.size()+1+8ull*h;
  for(int y=0;y<h;y++,offset+=size+8)out<<raw(offset);
  std::vector<float> buf(w);
  for(int y=0;y<h;y++){
   out<<raw(y)<<raw(size);
   for(auto& [name,channel]:channels){
    auto [v,stride]=channel;
    float scale=(name=="A"&&alpha)?1.f/spp:1.f;
    for(int x=0;x<w;x++)buf[x]=v?v[(size_t(y)*w+x)*stride]*scale:1.f;
    out.write(reinterpret_cast<const char*>(buf.data()),w*4);
   }
  }
 }
};
