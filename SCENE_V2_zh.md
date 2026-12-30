# RayForge 场景 2.0

声明 `"schema": "dot.optix.scene/2"`。原版的对象、坐标、相机、灯光和关键帧规则仍适用，详见 [scene/1](SCENE_V1_zh.md)。本页列出新增字段及实际行为。右手系，Y 向上，长度由场景约定。颜色常量使用线性 RGB，图像路径相对 JSON 所在目录。完整示例见 [无外部素材示例](examples/studio/scene.json)。

## 材质库和贴图

```json
{
  "library": "polyhaven/metal_plate/2k",
  "uv_scale": [2, 1],
  "normal_strength": 0.8,
  "coat": 0.25,
  "keys": [{"frame": 1}, {"frame": 48, "coat": 0.6}]
}
```

1. 在 `materials` 的某个材质内写以上字段。库根目录默认为 `%USERPROFILE%/RayForgeMaterials`，可用进程环境变量 `DOT_MATERIAL_LIBRARY` 覆盖。结构为 `textures/来源/资产ID/规格/material.json`。省略规格时使用 2k。可用 `render.cmd materials` 列出本机缓存。
2. 材质读取本机用户配置的缓存内的 maps、file、colorspace、normal_y。不会访问网络、复制整库或修改清单。未缓存条目需要使用者自行准备。分发场景到别的电脑时应带上引用的材质目录，或换成相对路径贴图。
3. 可以覆盖单个通道，指定 null 可移除该通道。颜色、金属度、粗糙度、发光、透明度常量与贴图相乘，有贴图时相应默认系数为 1。无贴图时默认金属度为 0、粗糙度为 0.45。直接贴图与库绑定可以混用。
4. 支持 PNG、JPEG、P6 PPM、BMP 和 TIFF。RGB 普通贴图解码至 8 位，PNG/TIFF 高度以 16 位灰度读取。单图边长最多 16384，最多 128M 像素，最多 4096 个纹理绑定。未使用的图建议省略，所有已绑定纹理和序列帧都占用显存，实际容量以 GPU 为准。

| 字段 | 说明 |
|---|---|
| base_texture、emission_texture | sRGB 颜色和发光，在线性光中参与计算。 |
| metallic_texture、roughness_texture、ao_texture | 标量取红通道，不进行伽马转换。环境遮蔽图用于近似环境光。 |
| arm_texture | R 环境遮蔽、G 粗糙度、B 金属度。独立通道优先。 |
| normal_texture、normal_strength、normal_dx | UV 切线法线，默认 OpenGL +Y。DirectX 格式用 normal_dx=true。强度默认 1。 |
| height_texture、bump、displacement | bump 为高度斜率系数。displacement 沿网格顶点法线按 (高度 − 0.5) × 幅度移动，使用模型局部单位。不会自动细分，网格稀疏时优先凹凸或法线。 |
| opacity、opacity_texture、base_alpha、alpha_cutoff | 材质透明度和剪切。base_alpha=true 取底图 Alpha。图像剪切阈值默认 0.5，设为 0 使用随机覆盖，需足够采样。连续透明度可用 opacity。 |
| transmission、ior | 透射权重 0–1 和折射率 1–4。实体玻璃建议闭合网格、正确法线、ior=1.5、roughness=0.04。 |
| coat、coat_roughness、anisotropy、subsurface | 清漆权重、清漆粗糙度、沿切线各向异性、高透光表面的包裹光近似。subsurface 不进行随机游走皮下散射。 |
| uv_scale、uv_offset、uv_rotation、flip_v | 二维平铺倍率、二维偏移、角度和纵向翻转。需要有效的活动 UV。 |
| toon、unlit | 阶梯漫反射和无光照显示。勾线使用 EXR 后处理。 |
| base_sequence、emission_sequence | 以 [{"frame":1,"file":"a.png"},{"frame":2,"file":"b.png"}] 按时间切换颜色或发光贴图。 |
| maps | 可显式传入 {"base":{"file":"albedo.png","srgb":true}}。通道名为 base、normal、roughness、metallic、ao、height、opacity、emission、arm。 |

材质的颜色、发光、粗糙度、金属度、UV、透明度、透射、清漆等标量或数组可用 keys 和 interpolation 设置动画。需要逐帧形变的位移请在源软件烘焙进几何缓存。遮挡和折射分别处理，透射阴影使用概率透过近似。

## 渲染和相机

| 区块 | 字段和行为 |
|---|---|
| render.quality | fast、balanced、cinema。默认 fast。 |
| render.samples | 1 到 256 的二次幂。render.fps 可为 1–240 的小数。宽高为 64–4096 的偶数，总像素最多 4096×2160，一次最多 10000 帧。 |
| render.adaptive | 0 关闭，正值表示相对亮度误差目标。建议以 32 或 64 采样、0.02 起步。至少完成 8 次后每 4 次检查。开启快门时使用完整采样。 |
| render.shutter | 0–1，快门相对一帧的长度，默认 0。相机、刚体位姿和灯光在帧内最多采 8 个时间点。动态网格和材质取整数帧数据。 |
| render.physical_dof | true 用镜头圆盘采样，false 用快速景深后处理。focus 和 defocus 沿用旧字段。 |
| render.bounces | 透射和电影模式的最大反弹次数，默认 5，允许 1–32。 |
| render.denoise | false、true 或 "temporal"。分别关闭、启用单帧或时序 OptiX 降噪。 |
| render.transparent | 背景透明。输出 PNG 或 EXR。 |
| camera.type | perspective、orthographic、panorama（等距柱状）、fisheye（180 度圆形）。ortho_scale 表示正交画面宽度。shift 是以画面宽度为单位的二维偏移。 |
| world.hdri | 相对路径的经纬环境图。HDR、EXR、JPEG、PNG 经 FFmpeg 转换。线性小端 RGB PFM 可直接加载。rotation 为角度，intensity 是倍率。 |
| world.sky | 如 {"sun":[1,0.8,-1],"turbidity":2}，生成近似日光天空。sun 指向太阳，与太阳灯光线方向相反。与 hdri 二选一。 |
| world.fog、fog_color | 指数距离雾密度和颜色。 |
| world.clip_plane | [nx,ny,nz,d]，裁掉世界坐标中 n·p > d 的部分。切面不自动封口。 |
| lights | 最多 512 盏。保留 point、area、sun。spot 需 position、direction，可选 angle（全锥角）、blend、radius。ies 需 position、direction、profile（Type C、TILT=NONE 的 .ies 文件），up 调整配光朝向，power 乘归一化配光。 |

## 几何与动画数据

- 一份网格对应一个底层加速结构，多个物体共享其数据。逐帧更新变换和可见性，发生形变才替换网格。使用不同顶点位移的材料会拆成独立网格。上限按独立几何的峰值合计 2400 万三角面、7200 万顶点计算。物体最多 65535 个，材质最多 4096 个。这些是输入上限，8 GB 显卡无法保证跑满。
- 每个对象可给 visible 和 visibility，例如 `"visibility":[{"frame":1,"visible":true},{"frame":24,"visible":false}]`。第一关键帧前保持第一键。
- Blender 导出的网格使用 `"cache":[{"frame":1,"file":"assets/a.dmesh"}]`。每帧变化可含不同顶点数和拓扑。dmesh 为小端二进制，先两个 uint32 顶点数与三角数，每顶点八个 float32（位置、法线、UV），每三角三个 uint32 索引。Python 可调用 scene_io.encode_mesh。
- Blender 发丝曲线转为四边截面细管，点云和只有顶点的网格转为带平滑法线的八面体，粒子实例按求值结果获取。专用发丝散射、未求值的物理模拟和完整节点系统仍需源软件处理。
- 顶层 volumes 接受列表。通过 import-scene 导入 .vdb 的 density 标量网格，可用 cache 绑定 .dvol 帧序列。单个稠密化网格至多 128M 体素。density 是密度倍率，color 是近似散射色，emission 是自发光色，steps 默认 64。体积在相机光线上做吸收和发射积分，多个体积按列表顺序合成。无多次散射、体积投影或高温火焰自动解算。

## 合成通道

EXR 使用 FLOAT、无压缩、线性光。RGBA 为最终画面，另有 Z、Shadow、Normal.X/Y/Z、Albedo.R/G/B、Emission.R/G/B、Direct.R/G/B、Indirect.R/G/B、Reflection.R/G/B、Object.ID、Material.ID、Motion.X/Y。物体和材质编号从 1 开始，背景为 0。深度取最近的样本，运动矢量单位为像素，以刚体和相机运动计算，不包含变形顶点的局部运动。全景和鱼眼的运动矢量是近似值。

分量是便于合成的辅助数据。反射可能已计入间接光，部分通道在降噪、辉光、调色之前采集，不应直接相加还原最终图。当前电影档采用有限反弹和部分近似光照，复杂玻璃、焦散与多层折射可能有噪声。对要求精确匹配源软件的项目，应先导出一段代表镜头检查。
