# 高级建模与仿真

[安装与连接](../README.md) · [示例文件](../examples) · [English quick start](../README.en.md)

以下示例是传给各个 MCP 工具的 JSON 参数。用本机绝对路径替换示例路径，会话号、版本、草图编号和任务号均以本次返回值为准。长度用毫米，角度用度。流速用 m/s。

## P0　从当前窗口选取对象并编辑

先调用 `dm_live_sessions` 查看进程，用 `dm_live_attach` 传入目标 `pid`。核对返回的模型路径、体积和特征，记录 `session_id` 及 `revision`。多窗口时尤其要核对目录。

### 找到并高亮一条边

以下示例假设有一个最小角点为原点、厚度为 8 mm 的长方体。用 `dm_live_topology` 找出经过原点的竖边。

```json
{
  "session_id": "<session_id>",
  "entity": "edge",
  "selection": {"body": 1, "center": [0, 0, 4]},
  "offset": 0,
  "limit": 100
}
```

检查 `total` 和 `entities`。把返回的版本传入 `dm_live_select`，查看视窗中的高亮。省略 `selection` 会清空高亮。

```json
{
  "session_id": "<session_id>",
  "revision": "<revision>",
  "entity": "edge",
  "selection": {"body": 1, "center": [0, 0, 4], "expected": 1}
}
```

确认选区后，调用 `dm_live_apply` 倒圆。每个特征都明确指定作用对象，不依赖窗口上次的高亮。

```json
{
  "session_id": "<session_id>",
  "revision": "<revision>",
  "features": [
    {"kind": "fillet", "radius": 2, "edges": {"body": 1, "center": [0, 0, 4], "expected": 1}}
  ]
}
```

`entity` 支持 `body`、`face`、`edge`、`vertex`。每页最多 500 条。选区条件同时生效，按每一步执行时的几何解析。

| 选区字段 | 语义 |
| --- | --- |
| `ids` | 查询返回的 ACT 对象 ID 列表。重新生成或撤销后先重新查询。 |
| `indices` | 从 1 开始的当前序号。指定 `body` 时在该实体内编号。 |
| `body` | 从 1 开始的实体序号。 |
| `center`、`within` | 质心位置或质心所在的范围 `[最小XYZ, 最大XYZ]`。顶点使用自身坐标。默认坐标容差 `tolerance=0.0001` mm。 |
| `normal` | 平面的外法向，例如 `[0,0,1]`。 |
| `all` | 将 `all` 设为 `true` 可明确选取全部对象。 |
| `expected` | 高亮或编辑时校验选区数量。查询时直接查看 `total`。 |

布尔运算先创建分离实体，例如用 `operation="frozen"` 创建工具体。`targets` 和 `tools` 不能重复选中同一实体。`mode` 支持 `unite`、`intersect`、`subtract`。做差时可用 `preserve_tools=true` 保留工具体。倒角使用 `chamfer`，传入 `edges`、`distance` 和可选的 `second_distance`。完整顺序见[阵列安装座](../examples/bracket.json)。

### 撤销和保存

- `dm_live_apply`、`dm_live_depth`、`dm_live_sketch` 和 `dm_live_undo` 在写入前保存独立的 `geometry.agdb`。默认位置为 `output/live/<session_id>/<checkpoint_id>/`。保留所需的检查点，定期检查磁盘占用。
- 撤销时向 `dm_live_undo` 传入同一窗口的 `session_id`、操作后的 `revision` 和这次操作的 `checkpoint_id`。恢复会替换当前几何，范围是一次 MCP 请求中的全部编辑。恢复前也会建立检查点。其他 Workbench 系统保持原状。
- 版本冲突会阻止写入。出现 `partial` 或中断时，先重新连接、查看特征树和视图。前面的步骤可能已生效，服务不会自动回滚。版本来自可读取的模型信息，无法发现所有手动编辑。
- `dm_live_save` 也需要最新会话和版本。默认 `mode="backup"` 保存当前几何，并将上次落盘的工程和配套目录存为 `project.zip`。未保存的其他系统更改不在压缩包内。工程尚无保存路径时可能仅得到几何备份。
- 明确指定 `mode="geometry"` 会写回现有原生几何。`mode="project"` 向 Workbench 请求保存已有工程，返回 `save_requested` 后还要在界面核实完成。新工程请先在 Workbench 中另存一次。

## P1　特征、草图与工程准备

批处理用 `dm_build` 的 `model.features`，已有窗口用 `dm_live_apply` 的 `features`。示例通过 `dm_example` 获取。命令行也可以直接运行，例如 `.\.venv\Scripts\python.exe .\demo.py --example elbow`。

| 示例 | 关键参数 |
| --- | --- |
| [弯管](../examples/elbow.json) | `sweep` 在 `plane` 上画截面，在另一个 `path_plane` 上画路径。路径起点应在截面上。折线用连续点，逆时针圆弧用两个端点和 `arc_center`。开口抽壳指定 `shell.remove_faces` 和正厚度 `thickness`。 |
| [放样接头](../examples/loft.json) | `loft.sections` 包含 2 至 40 个平行截面，每个截面有 `offset` 和 `profile`，偏移严格递增或递减。随后用 `named_selection` 的 `name`、`entity`、`selection` 创建命名选择。 |
| [阵列安装座](../examples/bracket.json) | 对 `bodies` 中的实体做线性阵列、圆周阵列或镜像。`displacement` 为步进向量，`angle` 为绕全局轴相邻两份的间隔，`copies` 不含原件。镜像指定 `plane`，默认保留原件。 |
| [内腔与共享拓扑](../examples/cavity.json) | 封闭抽壳用 `shell.bodies`。`fluid_volume.faces` 选取围成空腔的全部内表面，调用 Fill。`share_topology.bodies` 选取至少两个实体，组成多体零件后共享拓扑。 |

内腔示例保留壁和填充体。仅需要流体体积时将 `preserve_solids` 设为 `false`，并去掉依赖多实体的共享拓扑步骤。存在开口或泄漏时先处理边界。封闭内腔示例用于检查填充，流动求解请用下文的流道示例。

通过 `import_cad` 导入本地 `.step`、`.stp`、`.x_t`、`.x_b`。例如给 `dm_build` 传入以下参数。导入后的几何可用于布尔和选区操作。原 CAD 软件中的历史特征不会随中性格式重建。

```json
{
  "model": {
    "name": "导入零件",
    "features": [{"kind": "import_cad", "path": "D:/CAD/housing.step"}],
    "exports": ["x_t"]
  }
}
```

### 修改现有草图

从 `dm_live_attach` 返回的 `sketches` 读取 `sketch_id`、`dimensions` 及 `edges`。草图边的 `index` 从 1 开始，仅在此草图内有效。坐标均在草图自身的平面中。

以下是给 100 × 70 mm 矩形标注宽度的 `dm_live_sketch` 参数。第 4 和第 2 条边分别位于左、右两侧。用 `points` 指定两条边上的拾取点，`location` 指定文字位置。

```json
{
  "session_id": "<session_id>",
  "revision": "<revision>",
  "edit": {
    "action": "horizontal_dim",
    "sketch_id": 49,
    "edges": [4, 2],
    "points": [[0, 0], [100, 70]],
    "location": [50, 80],
    "value": 110
  }
}
```

| `edit.action` | 其他字段及注意事项 |
| --- | --- |
| `set` | 用 `dimension` 指定读回的驱动尺寸名，例如 `H1`，用 `value` 指定正值。参考尺寸不可写。 |
| `radius`、`diameter` | 单条圆边，标注位置 `location`，可指定 `value`。 |
| `horizontal_dim`、`vertical_dim`、`distance_dim` | 两条边、两个拾取点和标注位置，可指定 `value`。 |
| `horizontal`、`vertical`、`fixed` | 一条边。 |
| `parallel`、`equal_length`、`equal_radius`、`concentric` | 两条适用的边。 |
| `perpendicular`、`coincident`、`tangent` | 两条边及两个拾取点。端点重合时给出端点坐标。 |

新建的普通矩形带有水平、竖直和端点重合约束。不要重复添加。草图求解受其他约束和下游特征影响，每次改动后核对尺寸、边坐标、实体体积及特征状态。

在 2024 R2 中，重新打开的模型创建检查点后可能出现直线端点约束状态丢失。工具检测到该情况时，会先确认模型版本未变，再从刚建立的检查点重载几何，以初始化草图求解器。此时返回 `sketch_reloaded=true`，请重新查询拓扑编号。

## P2　从图纸到网格和 Fluent

### 1. 读取 DXF 截面

把[流道示例](../examples/channel.dxf)的绝对路径传给 `dm_drawing`。默认只解析图纸，返回可检查、可修改的 `model`。文件里的 `CHANNEL` 图层包括 100 × 20 mm 的外轮廓和两个圆孔，厚度为 10 mm。

```json
{"path": "D:/DesignModeler-MCP/examples/channel.dxf", "layer": "CHANNEL"}
```

检查 `layers`、`contours`、`mm_per_unit`、`depth_mm` 和 `approximated_handles`，将返回的 `model` 传给 `dm_build`。也可在首次解析时加入 `"build":true` 直接创建新工程。保留默认的 STEP 和 Parasolid 导出。

- 支持单个平行于 XY 的截面，保留 XY 坐标，起始高度归零，原高度见 `source_z_mm`。嵌套的轮廓按深度交替加料、切除。外轮廓和孔之间不能相交或相切。
- 支持直线、多段线、圆、圆弧、椭圆和样条。整圆保留为圆。其他曲线离散成折线，`chord_mm` 默认 0.05。单个多边形最多 256 点，最多 150 个轮廓，文件上限 32 MiB。
- 图纸缺少单位时指定 `unit`，可选 `mm`、`cm`、`m`、`in`。缺少唯一正厚度时传入 `depth_mm`，单位始终为 mm。仅解析模型空间几何，忽略文字和尺寸标注。若有图框、中心线、块参照或多个视图，请先分离轮廓图层，必要时分解块。
- 自动建模的范围是截面拉伸。扫描件、PNG、PDF 和任意三视图的语义重建仍需另行处理。

### 2. 创建网格或求解任务

先用 `dm_job` 确认几何工程已生成。调用 `dm_cfd` 时选择一个来源。批处理使用几何任务 `job_id`，实时窗口使用 `session_id` 和最新 `revision`。后者会导出当前实体的 Parasolid 副本，冲突时停止。两种方式均创建单独的网格工程。

只划网格时传入单元尺寸即可。下面示例使用当前窗口。

```json
{
  "session_id": "<session_id>",
  "revision": "<revision>",
  "flow": {"element_size_mm": 1.5}
}
```

对上面的 DXF 流道，下面的调用会重新划网格并启动 Fluent。使用生成几何时得到的任务号。

```json
{
  "job_id": "<geometry_job_id>",
  "flow": {
    "element_size_mm": 1.5,
    "inlet": "min_x",
    "outlet": "max_x",
    "velocity_m_s": 0.025,
    "iterations": 220
  }
}
```

- 需有可用的 Ansys Meshing 和相应求解许可。网格尺寸是全局目标值。`iterations` 默认为 0，仅划网格。设为 1 至 2000 时运行三维双精度稳态层流空气预设，指定速度入口、零表压出口，其余面为壁面。
- 求解要求单个代表流体空间的实体。确认输入的实体是流体占据的区域，避免误算管壁。入口和出口按面质心的唯一极值选择，例如沿 Z 轴用 `min_z` 和 `max_z`，也可直接给出质心 `[x,y,z]`。传递 CAD 后会在网格系统内重新建立入口、出口命名选择。请核对 `ports`，尤其是弯曲和带分支的通道。
- 轮询新任务号，例如给 `dm_job` 传入 `{"job_id":"<cfd_job_id>","wait_seconds":20}`。保持 MCP 客户端连接。Workbench 阶段最多 300 秒，Fluent 阶段最多 600 秒。若为 `partial`，检查 `error` 和已保存的网格。
- 网格工程为 `mesh.wbpj` 及其配套目录。另有 `grid.msh`。求解后检查 `flow.cas.h5`、`flow.dat.h5`、日志及 `result.json`。重点核对迭代数、残差、收敛标志、警告、质量流量和压降。

### 3. 核对示例结果

本地 Ansys 2024 R2 的一次示例运行中，流体体积约 19,520.907 mm³，得到 7,400 个单元、9,207 个节点。Fluent 第 24 步报告收敛，面积加权平均入口压力减出口压力约 0.01131 Pa，进出口质量流量之和的绝对值除以入口流量绝对值约为 5.93 × 10⁻⁶。安装版本、网格和求解设置会影响结果。

`completed` 表示任务执行完成。收敛情况单独查看 `solver.reported_convergence`，并复核残差、守恒、边界条件和网格无关性。该预设没有覆盖多流体域、湍流、传热或瞬态仿真。
