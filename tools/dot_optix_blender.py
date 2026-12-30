"""Blender add-on. Install from Disk, or run this file in Blender's text editor."""
bl_info={'name':'RayForge','blender':(4,3,0),'category':'Render','version':(2,0,0),
         'description':'Export evaluated scene data and render through the external RayForge CLI'}
import bpy,subprocess,tempfile,os,shutil
from pathlib import Path

class DOTOPTIX_OT_render(bpy.types.Operator):
    bl_idname='dotoptix.render'
    bl_label='RayForge'
    animation:bpy.props.BoolProperty(default=False)
    def execute(self,context):
        scene=context.scene
        program=Path(bpy.path.abspath(scene.dot_exe)).resolve()
        output=Path(bpy.path.abspath(scene.dot_output)).resolve()
        if not program.is_file():
            self.report({'ERROR'},'Select the renderer’s render.cmd');return {'CANCELLED'}
        if output.exists() and any(output.iterdir()):
            self.report({'ERROR'},'Choose an empty or new destination.');return {'CANCELLED'}
        frame=scene.frame_current
        try:
            with tempfile.TemporaryDirectory(prefix='dot-blender-') as tmp:
                work=Path(tmp)
                copy=work/'project.blend'
                if 'FINISHED' not in bpy.ops.wm.save_as_mainfile(filepath=str(copy),copy=True,relative_remap=True,check_existing=False):
                    raise RuntimeError('Could not create the temporary scene snapshot')
                runtime=program.parent/'runtime'/'python.exe'
                python=str(runtime) if runtime.is_file() else shutil.which('python')
                if not python:raise RuntimeError('Python 3.12 is required')
                base=[python,'-X','utf8',str(program.parent/'render.py')]
                source=work/'scene'
                subprocess.run([*base,'export-blender','--blender',bpy.app.binary_path,'--blend',str(copy),'--output',str(source),
                                '--frames',f'{scene.frame_start}:{scene.frame_end}' if self.animation else str(frame)],check=True)
                subprocess.run([*base,'render','--scene',str(source),'--quality',scene.dot_quality,'--format',scene.dot_format,
                                '--output',str(output),'--samples',scene.dot_samples]+(['--denoise'] if scene.dot_denoise else []),check=True)
        except (OSError,RuntimeError,subprocess.CalledProcessError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},f'Rendered to {output}')
        return {'FINISHED'}

class DOTOPTIX_PT_output(bpy.types.Panel):
    bl_label='RayForge'
    bl_space_type='PROPERTIES'
    bl_region_type='WINDOW'
    bl_context='output'
    def draw(self,context):
        l=self.layout;s=context.scene
        for attr in ('exe','output','quality','samples','format','denoise'):l.prop(s,'dot_'+attr)
        row=l.row()
        row.operator('dotoptix.render',text='渲染当前帧').animation=False
        row.operator('dotoptix.render',text='渲染动画').animation=True

def register():
    s=bpy.types.Scene
    s.dot_exe=bpy.props.StringProperty(name='渲染入口',default='',subtype='FILE_PATH')
    s.dot_output=bpy.props.StringProperty(name='输出目录',default='//dot_frames',subtype='DIR_PATH')
    s.dot_samples=bpy.props.EnumProperty(name='采样',items=[(str(2**i),str(2**i),'') for i in range(9)],default='8')
    s.dot_quality=bpy.props.EnumProperty(name='画质',items=[('fast','极速',''),('balanced','均衡',''),('cinema','电影','')])
    s.dot_format=bpy.props.EnumProperty(name='格式',items=[('png','PNG',''),('exr','EXR',''),('ppm','PPM','')])
    s.dot_denoise=bpy.props.BoolProperty(name='OptiX 降噪')
    for cls in (DOTOPTIX_OT_render,DOTOPTIX_PT_output):bpy.utils.register_class(cls)
def unregister():
    for cls in (DOTOPTIX_PT_output,DOTOPTIX_OT_render):bpy.utils.unregister_class(cls)
    for attr in ('exe','output','quality','samples','format','denoise'):delattr(bpy.types.Scene,'dot_'+attr)
if __name__=='__main__':register()
