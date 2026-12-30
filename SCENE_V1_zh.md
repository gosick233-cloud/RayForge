# 场景文件规范：dot.optix.scene/1

输入是 UTF-8 JSON 与场景目录内的相对路径资产。必填 schema、camera、materials、meshes、objects。render、world、lights 可省略。字段拼错会报出位置。坐标右手、**Y 朝上**。OBJ 按这个坐标解读；Blender 导出器会做 Z-up 转换。颜色数组是线性 RGB，贴图和输出采用 sRGB。

```json
{
  "schema":"dot.optix.scene/1",
  "render":{"size":[1920,1080],"fps":24,"frames":[1,24],"samples":8,"tone_map":"aces"},
  "world":{"horizon":[0.12,0.16,0.22],"zenith":[0.3,0.42,0.61],"nadir":[0.03,0.02,0.02],"ambient":0.5,"background":0.35},
  "camera":{"position":[3,2,5],"target":[0,0.65,0],"vertical_fov":35,"focus":5.6,"defocus":0.005,
            "keys":[{"frame":1},{"frame":24,"position":[1.5,2,5]}],"interpolation":"smooth"},
  "materials":{"teal":{"base_color":[0.02,0.35,0.28],"metallic":0.36,"roughness":0.29},
               "gray":{"base_color":[0.22,0.23,0.26],"roughness":0.7}},
  "meshes":{"beveled_cube":{"primitive":"box","size":[1,1,1],"bevel":0.08},"floor":{"primitive":"plane","size":[20,20]}},
  "objects":[{"mesh":"beveled_cube","material":"teal","translation":[0,0.64,0],
              "keys":[{"frame":1,"rotation_deg":[0,-20,0]},{"frame":24,"rotation_deg":[0,40,0]}]},
             {"mesh":"floor","material":"gray"}],
  "lights":[{"type":"area","position":[-2,5,4],"target":[0,0,0],"size":[2,1.6],"color":[1,0.82,0.65],"power":160}]
}
```

| 区块 | 字段和约定 |
|---|---|
| render | 偶数宽高 64–4096，总量 ≤4096×2160；整数 fps 1–120；frames 为 1 起算闭区间 [首,末]，最多 10000 帧；samples 取 1/2/4/8/16；exposure ±10 档；tone_map 取 aces/reinhard/linear；ao_strength 0–1、ao_radius 场景单位、bloom 0–1、reflections 布尔值。CLI 可覆盖尺寸、帧段、采样。 |
| world | horizon、zenith、nadir 是背景/环境梯度色；ambient、background、reflectivity 分别控制环境漫反射、可见背景和反射。没有内置灯组、HDRI 或固定色调。 |
| camera | position、target、up（默认 [0,1,0]）、vertical_fov（5–140 度）、focus（沿光轴的场景距离）、defocus（0–0.034，0 关闭焦外模糊）。也可提供 matrix 与光学参数。 |
| materials | base_color 0–1、metallic 0–1、roughness 0.02–1、emission 为线性 RGB。base_texture 接 png/jpg/jpeg/ppm 相对路径，活动 UV 重复、忽略 alpha；与 base_color 相乘，贴图原色请设白色基色。 |
| meshes | box: size=[x,y,z]、bevel、bevel_segments；plane: size=[x,z]；sphere: radius、segments、rings；cylinder: radius、height、segments；torus: radius（大半径）、tube_radius、segments、rings。也可用 obj 相对路径（支持 v/vt/vn、三角形或凸 n 边面、单材质，不自动读 MTL），或 vertices/triangles 联同可选 normals/uv 数组，三角索引从 0 开始。 |
| objects | name、mesh、material、translation、rotation_deg（XYZ，内部球面插值）、scale（正非零）。可复用同一网格、分别赋材质。另接受 matrix：行主序 3×4 矩阵展开，例如 [1,0,0,tx,0,1,0,ty,0,0,1,tz]。不要混用 TRS 与 matrix。 |
| lights | ≤16 盏灯。point: position、radius、power、color；area: position、target、up、size=[宽,高]、power、color；sun: direction（光线从太阳到场景）、spread_deg、power、color。power 是本渲染器强度，导入可重新调。 |

**动画**：camera、objects、lights 可有 keys，各项为 frame 加变化字段。键严格递增，未设字段继承上键；首键前保持首键，末键后保持末键。interpolation 可为 linear、smooth 或 step。烘焙矩阵只支持 step。Blender 每帧导出的机位能表示切镜。没有每帧拓扑/纹理/材质动画。

**边界**：展开后 ≤200 万三角。可承载更大还是更小取决于显存、灯量与尺寸。LDR 纹理单边 ≤8192、单张 ≤32M 像素、合计 ≤64M 像素。RT Core 求交、直接光、软阴影、近似环境光和一次材质反射/遮蔽；不是多次反弹全局光照或真实折射。开渲染前可用 verify 与 render --dry-run 验输入。
