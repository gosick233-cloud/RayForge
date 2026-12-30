#pragma once
// WIC textures are top-down. Mesh UVs, including tangent handedness, are bottom-up.
struct UV{float u,v;};
DEV UV mapUV(const Mat& m,float u,float v){
 u*=m.sx;v*=m.sy;
 if(m.rotation!=0){float a=cosf(m.rotation),b=sinf(m.rotation);float x=a*u-b*v;v=b*u+a*v;u=x;}
 return {u+m.ox,(m.flags&16?1-v:v)+m.oy};
}
DEV float srgb(float x){return x<=.04045f?x/12.92f:powf((x+.055f)/1.055f,2.4f);}
DEV V rgb8(unsigned x,unsigned mode){
 if(mode==2)return W*((x&65535)/65535.f);
 V c((x&255)/255.f,((x>>8)&255)/255.f,((x>>16)&255)/255.f);
 return mode==1?V(srgb(c.x),srgb(c.y),srgb(c.z)):c;
}
DEV V sampleMap(const Params& p,int index,UV st,bool alpha=false){
 const Tex t=p.textures[index];
 float u=fract(st.u)*t.w-.5f,v=(1-fract(st.v))*t.h-.5f;
 int x=int(floorf(u)),y=int(floorf(v));u-=x;v-=y;
 if(x<0)x+=t.w;if(y<0)y+=t.h;
 const int nx=x+1==t.w?0:x+1,ny=y+1==t.h?0:y+1;
 const unsigned* d=p.texels+t.offset;
 unsigned a=d[y*t.w+x],b=d[y*t.w+nx],c=d[ny*t.w+x],e=d[ny*t.w+nx];
 if(alpha)return W*(mix(mix(float(a>>24),float(b>>24),u),mix(float(c>>24),float(e>>24),u),v)/255.f);
 return mix(mix(rgb8(a,t.format),rgb8(b,t.format),u),mix(rgb8(c,t.format),rgb8(e,t.format),u),v);
}
