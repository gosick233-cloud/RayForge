"""Color-manage raw Dot EXRs using the OCIO config supplied with the chosen Blender."""
import argparse,sys
from pathlib import Path
import bpy
import numpy as np
import OpenImageIO as oi
import PyOpenColorIO as ocio

p=argparse.ArgumentParser()
p.add_argument('--input',type=Path,required=True)
p.add_argument('--output',type=Path,required=True)
p.add_argument('--view',default='AgX')
p.add_argument('--exposure',type=float,default=0)
p.add_argument('--outline',type=int,default=0)
args=p.parse_args(sys.argv[sys.argv.index('--')+1:])
config=ocio.Config.CreateFromFile(str(Path(bpy.utils.resource_path('LOCAL'))/'datafiles'/'colormanagement'/'config.ocio'))
processor=config.getProcessor('scene_linear','sRGB',args.view,ocio.TRANSFORM_DIR_FORWARD).getDefaultCPUProcessor()
frames=sorted(args.input.glob('f_*.exr')) if args.input.is_dir() else [args.input]
if not frames:raise ValueError('No frames')
for src in frames:
    dst=args.output/(src.stem+'.png') if args.input.is_dir() else args.output
    if dst.exists() or dst.suffix.lower()!='.png':raise ValueError(f'Expected a new PNG: {dst}')
    dst.parent.mkdir(exist_ok=True,parents=True)
    file=oi.ImageInput.open(str(src))
    if not file:raise ValueError(f'Cannot open {src}')
    spec=file.spec()
    if spec.channelnames[:4]!=('R','G','B','A'):raise ValueError('Expected Dot RGBA EXR')
    data=file.read_image(0,0,0,4,oi.FLOAT)
    if args.outline:
        i=spec.channelnames.index('Object.ID')
        ids=file.read_image(0,0,i,i+1,oi.FLOAT)[:,:,0]
        edge=np.zeros_like(ids,dtype=bool)
        for width in range(1,args.outline+1):
            dx=ids[:,width:]!=ids[:,:-width]
            dy=ids[width:]!=ids[:-width]
            edge[:,width:]|=dx;edge[:,:-width]|=dx;edge[width:]|=dy;edge[:-width]|=dy
        data[edge,:3]=0
    file.close()
    alpha=data[:,:,3:]
    rgb=np.ascontiguousarray(data[:,:,:3]*2**args.exposure/np.maximum(1e-7,alpha))
    processor.applyRGB(rgb)
    data[:,:,:3]=np.where(alpha>0,rgb,0)
    fmt=oi.ImageSpec(spec.width,spec.height,4,oi.UINT16)
    fmt.attribute('oiio:UnassociatedAlpha',1)
    output=oi.ImageOutput.create(str(dst))
    if not output.open(str(dst),fmt) or not output.write_image(data) or not output.close():raise RuntimeError(output.geterror())
    print(dst)
