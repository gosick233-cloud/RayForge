#pragma once
DEV float densityAt(const Volume& vol,V uv){
 float x=sat(uv.x)*(vol.nx-1),y=sat(uv.y)*(vol.ny-1),z=sat(uv.z)*(vol.nz-1);
 unsigned i=unsigned(x),j=unsigned(y),k=unsigned(z);
 const float* a=vol.grid+(i*vol.ny+j)*vol.nz+k;
 int sx=(i+1<vol.nx)?vol.ny*vol.nz:0,sy=(j+1<vol.ny)?vol.nz:0,sz=int(k+1<vol.nz);
 return mx(0.f,mix(mix(mix(a[0],a[sz],z-k),mix(a[sy],a[sy+sz],z-k),y-j),
      mix(mix(a[sx],a[sx+sz],z-k),mix(a[sx+sy],a[sx+sy+sz],z-k),y-j),x-i));
}
DEV Pixel medium(Pixel p,V origin,V direction,float distance,float& alpha,unsigned seed){
 for(int j=0;j<launch.volumeCount;j++){
  const auto& vol=launch.volumes[j];V o=vol.toUnit(origin),d=vol.toUnit.v(direction);
  float start=0,end=distance;
  for(int axis=0;axis<3;axis++){
   float a=axis==0?o.x:axis==1?o.y:o.z,b=axis==0?d.x:axis==1?d.y:d.z;
   if(fabsf(b)<1e-9f){if(a<0||a>1)end=-1;continue;}
   float t0=-a/b,t1=(1-a)/b;
   start=mx(start,mn(t0,t1));end=mn(end,mx(t0,t1));
  }
  if(start>=end)continue;
  float step=(end-start)/vol.steps,trans=1;V color;
  float dt=step*rnd(seed);
  for(unsigned i=0;i<vol.steps&&trans>.002f;i++){
   V u=o+d*(start+i*step+dt);
   float density=densityAt(vol,u)*vol.density;
   if(density<.00001f)continue;
   float amount=1-expf(-density*step);
   float up=expf(-densityAt(vol,u+V(0,.07f,0))*vol.density*.15f);
   color+=(vol.color*(.25f+.75f*up)+vol.emission)*(trans*amount);
   trans*=1-amount;
  }
  p.direct=color+p.direct*trans;p.ambient=p.ambient*trans;
  alpha=1-(1-alpha)*trans;
 }
 return p;
}
