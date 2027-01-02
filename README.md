# DesignModeler MCP

[English quick start](README.en.md) · [MIT 许可证](LICENSE) · [建模示例](examples)

这是一个运行在 Windows 上的本地 [Model Context Protocol](https://modelcontextprotocol.io/)（MCP）服务。AI 可以连接已打开的 Ansys DesignModeler，读取模型、追加特征、调整拉伸深度并查看原生视图。也可以批量新建独立的 Workbench 工程和导出 CAD 文件。两种工作方式都已在 Ansys 2024 R2 中文环境中实测。

| 已打开的原模型 | 同一窗口完成修改后 |
| --- | --- |
| ![原生视窗中的底板](docs/live-before.png) | ![加高凸台并切出两个长圆孔和两个侧面盲孔](docs/live-after.png) |

| [阵列安装座](examples/bracket.json) | [三截面放样](examples/loft.json) |
| --- | --- |
| ![布尔切除后进行倒圆、倒角、镜像和阵列](docs/bracket.png) | ![三截面放样的 DesignModeler 原生视图](docs/loft.png) |

也可以从 [DXF 流道图纸](examples/channel.dxf) 生成实体，调用 Ansys Meshing 和 Fluent 做单流体域稳态层流计算。完整示例见[高级建模与仿真](docs/advanced.md)。

## 快速开始

准备一台已安装 Ansys Workbench 和 DesignModeler 且有可用许可的 Windows 电脑。安装脚本会查找 Python 3.10 及以上版本，包括 Ansys 自带的 Python。在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/charmhong63/DesignModeler-MCP.git
cd DesignModeler-MCP
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup.ps1
.\.venv\Scripts\python.exe .\demo.py --dry-run
```

使用源码压缩包时，解压后在含有 `setup.ps1` 的目录中运行后两条命令即可。`RemoteSigned` 只对这次启动的 PowerShell 进程生效。最后一条命令会列出 19 个 MCP 工具并生成示例脚本，无需启动 Ansys。按[客户端配置](#客户端配置)接入支持本地 stdio 的 AI 工具。升级后请重跑安装脚本以安装 DXF 依赖，并重启客户端里的 MCP 服务以刷新工具和参数列表。

> **首次实时编辑请使用工程副本。** 服务直接修改当前窗口中的模型。模型路径、特征、几何数据及请求的图像会返回给 AI 客户端。处理保密项目时，请先核实客户端的数据处理方式。

## 直接编辑已打开的模型

1. 在本机 Workbench 中用 **DesignModeler** 打开几何，等待模型加载完毕。结束当前草图、特征编辑或弹窗，切换到“建模”选项卡。
2. 在同一个 Windows 桌面上启动已接入的 AI 客户端。如果看不到 `dm_live_sessions`，重启客户端中的 `designmodeler` 服务。无需重启 Ansys，也无需手动运行连接脚本。
3. 先说“连接已经打开的 DesignModeler，列出模型路径、实体数量、特征和当前视图，先不要修改”。有多个窗口时按路径和进程号选择。
4. 确认模型后再下建模指令。窗口会直接显示重新生成的几何。检查结果后按平时的方式保存工程。

对本项目的 [底板示例](examples/plate.json)，可以这样继续。

> 在当前窗口里，把 F002_Boss 的拉伸深度从 12 mm 改为 18 mm。在 XY 平面切两个 10 × 28 mm 的长圆通孔，左下角分别为 (10, 21) 和 (80, 21)，圆角半径 5 mm。再从 (28, 70, 4) 和 (72, 70, 4) 沿负 Y 方向钻直径 4 mm、深 12 mm 的盲孔。显示等轴测图并报告体积，先不要保存。

实测结果为一个实体、29 个面，总体积约 59,667.398 mm³。图片来自 DesignModeler 原生视窗。

### 实时工具

| 工具 | 用法 |
| --- | --- |
| `dm_live_sessions` | 列出可识别窗口的 `pid`、模型目录、会话编号、单位及忙碌状态。 |
| `dm_live_attach` | 按 `pid` 读取当前模型。仅有一个窗口时可以省略。返回特征、草图、尺寸、实体、`session_id` 和 `revision`。再次调用可读取手工修改后的模型。 |
| `dm_live_topology` | 分页查看实体、面、边、顶点，按中心坐标、法向、范围、编号或所属实体筛选。 |
| `dm_live_select` | 在原生视窗选中并高亮匹配对象，省略 `selection` 可清空高亮。 |
| `dm_live_apply` | 使用最新的 `session_id` 和 `revision`，只传要追加的 `features` 数组，每次 1 到 30 项。已有实体时第一步即可打孔或切除。 |
| `dm_live_depth` | 传入 `session_id`、`revision`、`feature_id` 和正数 `depth_mm`，修改已有定深拉伸的主深度，保留方向。只选读回结果中带 `depth_mm` 的特征。 |
| `dm_live_sketch` | 读出草图编号后，按名称改驱动尺寸，或按边序号添加尺寸和几何约束。 |
| `dm_live_save` | 默认备份当前几何和上次保存的工程。可显式保存原生几何或请求 Workbench 保存项目。 |
| `dm_live_undo` | 用刚才操作返回的 `checkpoint_id` 和最新版本，恢复该次 MCP 编辑前的几何。 |
| `dm_live_view` | 用 `session_id` 直接获取原生 PNG。默认 `current` 保持相机方向，`iso`、`top`、`front`、`right` 会调整窗口视角并适应模型。 |

追加特征、修改拉伸和编辑草图后默认缩放到整个模型，设置 `fit=false` 可以保留缩放。参数始终用毫米和度。实时模式会保留现有长度单位，支持 XZPlane 和 ZXPlane 两种平面约定。旋转和圆周阵列要求当前角度单位为度。实测长度单位为 m 和 mm。

**实时编辑直接改变当前模型。** 服务会在写入前单独保存几何检查点，默认不覆盖原工程，也不自动回滚。发送下一次编辑时，使用上一次操作返回的新版 `revision`。该值根据可读特征、草图和实体信息计算，不能覆盖每一种手工编辑。建模时请避免同时手动操作。

- `conflict` 表示读到的模型状态已变化，本次写入已拦截。重新检查后再决定如何修改。
- `partial`、超时或连接中断时，部分操作可能已经生效。先用 `dm_live_attach` 和 `dm_live_view` 核实，不要重复提交全部特征。
- 实时模式使用本机 Windows COM、DesignModeler 的 ACT 和 JScript 接口。部分接口依赖版本。如果找不到窗口，请确认是 DesignModeler、两个程序处于同一桌面且权限级别相同，并关闭启动提示。其他 Ansys 版本尚未验证。
- 草图工具支持正值驱动尺寸和常用几何约束。引用尺寸、删除已有约束、任意特征属性编辑仍需使用界面。实时修改不会同步更新批处理的 `model.json` 和旧导出文件。

## 客户端配置

安装脚本会在本机生成 `.venv`、`.codex/config.toml` 和 `client-config/mcp.json`。服务由 AI 客户端按需启动，不需要常驻进程或端口。

- **Codex**　在受信任的项目中使用 `.codex/config.toml`。重新打开项目或重启 MCP 服务，检查工具列表中是否出现 `designmodeler`。若当前客户端没有加载项目配置，可以将 `client-config/codex.toml` 中的服务段合并到个人配置。避免重复定义同名服务。详见 [OpenAI 的 MCP 配置指南](https://developers.openai.com/codex/mcp/)。
- **支持本地 stdio 的其他客户端**　导入 `client-config/mcp.json`，或复制其中 `mcpServers.designmodeler` 的 `command`、`args` 和 `env`。保留原有的其他服务。仅支持远程 URL 的客户端无法直接启动本地进程。

如需另建一个独立工程，可以在已接入的 AI 对话框里试试这句话。

> 使用 DesignModeler MCP 创建 100 × 70 × 8 mm 的底板，四角半径 8 mm。顶面中央加直径 36 mm、高 12 mm 的凸台。沿 Z 轴打直径 20 mm 的中心通孔，四角各开直径 8 mm 的通孔，孔心距两条相邻边各 10 mm。保存 Workbench 工程和 STEP，展示等轴测图，报告体积和实体数量。

后续可以说“把刚才的四个安装孔改成直径 10 mm，保留中心孔和旧工程，生成新版”。AI 可以用 `dm_job(include_model=true)` 读取原始参数，修改后再调用 `dm_build`。每次生成新的任务目录。工作台中的手工修改不会回写到输入参数。

## 自定义安装

安装脚本仅在项目的 `.venv` 中安装依赖，首次安装需能访问 Python 软件包源。自动查找失败时可以指定 Python 和 Workbench 的实际路径。

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup.ps1 -PythonExe 'C:\Python312\python.exe' -RunWB2 'C:\Program Files\ANSYS Inc\v242\Framework\bin\Win64\RunWB2.exe'
```

如果系统限制运行 PowerShell 脚本，可在项目目录中直接使用 Python。仅运行离线测试时可以跳过最后一行配置命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 .\configure.py
```

- `DM_MCP_RUNWB2` 可以固定 `RunWB2.exe` 的完整路径。未指定时，从 `AWP_ROOT###`、Ansys Python 所在目录和标准安装目录中选择版本号最高的可用启动器。
- `DM_MCP_OUTPUT` 可以指定本机输出根目录，默认使用项目的 `output`。在客户端配置的 `env` 中设置可确保服务收到该值。
- 移动或复制时请使用源码包重新安装。虚拟环境和生成的客户端配置引用本机路径。安装脚本保留已有的 `.codex/config.toml`，需要时可对照新生成的 `client-config/codex.toml` 更新路径。

## 环境及批处理工具

| 工具 | 用法 |
| --- | --- |
| `dm_info` | 查看 Workbench 路径、输出位置和可用功能。找到程序只代表路径有效，实际建模时才会使用许可。 |
| `dm_example` | 获取可直接传给 `dm_build` 的示例参数。可选 `plate`、`shaft`、`elbow`、`loft`、`bracket`、`cavity`。 |
| `dm_drawing` | 解析本地二维 DXF 闭合截面并识别嵌套孔。默认返回建模参数，`build=true` 时新建工程。 |
| `dm_cfd` | 根据批处理任务或当前窗口的几何副本创建独立 Meshing 工程。默认只划网格，指定迭代数和边界条件后调用 Fluent。 |
| `dm_build` | 传入 `model` 建模。`dry_run=true` 只校验参数并生成 JScript。`wait_seconds` 取 0 到 45，默认 40。 |
| `dm_job` | 按 `job_id` 查进度、每步体积变化、实体、文件路径和错误。`include_model=true` 同时返回原参数。 |
| `dm_list` | 按目录修改时间列出最近任务，`limit` 默认为 10。 |
| `dm_preview` | 返回 PNG。`view` 支持 `iso`、`top`、`front`、`right`。使用本机 Chrome 或 Edge 的临时独立配置渲染。 |
| `dm_open` | 按 `job_id` 启动可见的 Workbench 和 DesignModeler 窗口。返回值表示已请求启动。仅在需要桌面界面时调用。 |

建模过程中请保持客户端运行。同一输出目录一次运行一个批处理任务。收到 `starting` 或 `running` 时，用原 `job_id` 调用 `dm_job` 并设置 `wait_seconds=20`，直到状态变为 `completed`、`partial` 或 `failed`。轮询无需重复提交建模请求。`partial` 表示原生工程已保存，部分导出或预览失败，详情见 `export_errors`。

## 建模参数

以下是包含一个向下盲孔的 `dm_build` 调用。所有坐标和长度用毫米，角度用度。特征按数组顺序生成，可以给特征设置中英文 `name`。

```json
{
  "model": {
    "name": "盲孔底板",
    "features": [
      {"kind": "box", "size": [80, 50, 10], "corner_radius": 4},
      {"kind": "hole", "center": [40, 25, 10], "diameter": 12, "depth": -6}
    ],
    "exports": ["step", "x_t"],
    "preview": true
  }
}
```

| 特征 | 几何定义 |
| --- | --- |
| `box` | `corner` 是最小角点，默认原点。`size` 为 X、Y、Z 三个正长度。`corner_radius` 对 XY 轮廓的四角倒圆。 |
| `cylinder` | `base` 是底面圆心，默认原点。`radius` 为半径。`height` 是沿 `axis` 的有符号高度。 |
| `hole` | `center` 为起始面圆心，`diameter` 为直径。`depth` 为有符号深度，省略时沿两个方向贯穿全部活动实体，此时忽略轴向起点。轴可选 `X`、`Y`、`Z`，默认 `Z`。 |
| `extrude` | `profile` 是闭合草图，`depth` 沿剩余全局轴取有符号距离。切除时支持 `"through_all"`。 |
| `revolve` | `profile` 绕经过草图原点的水平轴 `u` 或竖直轴 `v` 旋转。`angle` 默认为 360，允许反向旋转。 |
| `sweep`、`loft` | 沿另一平面的折线或圆弧扫掠，或在多个平行截面之间放样。 |
| `fillet`、`chamfer`、`shell` | 对指定边倒圆或倒角，对实体或移除指定面的实体抽壳。 |
| `boolean` | 对单独的实体执行合并、求交或相减。相减可保留工具体。 |
| `linear_pattern`、`circular_pattern`、`mirror` | 对指定实体做线性阵列、绕全局轴圆周阵列、沿基准平面镜像。 |
| `named_selection`、`share_topology`、`fluid_volume` | 命名选择、合并成多体零件后共享拓扑、用内表面集合填充空腔。 |
| `import_cad` | 从本地绝对路径导入 STEP 或 Parasolid 实体。 |

- 长方体、圆柱、拉伸、旋转、扫掠、放样可用 `operation` 选择 `add` 加料、`cut` 切除或 `frozen` 新建冻结实体。冻结实体不参与普通切除。布尔运算可以单独选取它们。
- 使用高级特征的批处理会在独立的 Workbench 进程里临时打开交互编辑器。`model.js` 中的 `// ACT` 行记录操作参数，完整执行流程由 `build.wbjn` 驱动。预览阵列或共享拓扑时会重新读入 Parasolid 副本，避免 STL 遗漏阵列实例或共享界面。
- `plane` 默认为 `XY`。`XY`、`YZ`、`XZ` 的二维点依次表示 (x,y)、(y,z)、(x,z)。`offset` 分别是全局 Z、X、Y 坐标。批处理中的 `XZ` 和 Y 轴圆柱或孔使用 DesignModeler 的 XZPlane 约定。
- 轮廓支持 `{"kind":"circle","center":[0,0],"radius":4}`、`{"kind":"rectangle","corner":[0,0],"size":[20,8],"corner_radius":4}` 和 `{"kind":"polygon","points":[[0,0],[10,0],[0,6]]}`。第二个轮廓用于长圆槽。多边形自动闭合。
- 批处理每个工程支持 1 到 150 个特征，多边形最多 256 个顶点。更多输入见[底板](examples/plate.json)和[阶梯轴](examples/shaft.json)。

## 批处理文件与校验

在 `output/<job_id>/` 中双击 `model.wbpj` 打开工程。移动工程时一起保留 `model_files` 目录，原生 `.agdb` 位于其中。`model.json` 保留输入参数，`model.js` 可供检查，`build.wbjn` 是本次 Workbench 执行记录，包含本机绝对路径。重新建模请使用参数文件创建新任务。

默认导出 STEP。可在 `exports` 中选择 `step`、`x_t` 和 `iges`，空数组仅保存原生工程及启用的预览。默认 `preview=true` 还会生成以毫米计的 `model_mm.stl` 和可离线旋转、缩放的 `preview.html`。PNG 和 HTML 使用 DesignModeler 导出的三角网格。精确几何请以原生工程或 CAD 文件为准。

服务逐特征读回 ACT 实体信息，检查特征名称和体积增减，最终核对工程和数据库文件。`bounds_mm` 依次为最小 XYZ 与最大 XYZ。三角网格还会核对方向、体积和外包尺寸。校验可以发现没有切到材料的孔，无法判断所有设计意图。涉及配合、公差或仿真时仍需复核尺寸和拓扑。

## 故障排查与测试

- 工作目录支持中文和空格。若 `dm_info` 找不到程序，请检查客户端的 `DM_MCP_RUNWB2`。若模型启动失败，先确认这台电脑可以正常新建 DesignModeler 几何，并查看任务目录下的 `progress.log`、`workbench.log`、`worker.log` 和 `result.json`。
- Workbench 批处理阶段限时 300 秒，Fluent 求解阶段另限 600 秒。部分 Windows 客户端退出时会结束子进程。遇到 `interrupted=true` 时取回 `model`，在保持连接的情况下重新提交。通过 `dm_open` 手工编辑时，先在 Workbench 内保存，再关闭客户端。
- 实时操作只绑定选定的窗口，关闭窗口后无需手工断开。批处理每次创建独立工程。两种模式都只接受结构化建模参数，无需向 Ansys 安装目录写入插件。

```powershell
# 列出窗口，只有一个时读取模型。多窗口可以追加 --pid 进程号
.\.venv\Scripts\python.exe .\demo.py --live

# 运行底板示例，并通过 MCP 取回等轴测 PNG
.\.venv\Scripts\python.exe .\demo.py --example plate --image iso

# 运行离线测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 加入真实 Workbench、独立编辑器和可选的 Meshing / Fluent 测试。需要对应许可
$env:DM_MCP_TEST_ANSYS = '1'
$env:DM_MCP_TEST_LIVE = '1'
$env:DM_MCP_TEST_CFD = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Remove-Item Env:DM_MCP_TEST_ANSYS
Remove-Item Env:DM_MCP_TEST_LIVE
Remove-Item Env:DM_MCP_TEST_CFD
```

实现参考了 [Workbench Geometry 容器接口](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/wb2_js/ContainerName56.html)、[DesignModeler 草图及特征脚本](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/wb_dm/dmScriptFeatures.html) 和 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)。

## 许可

本项目的源代码采用 [MIT 许可证](LICENSE)。这是独立开发的社区项目，与 Ansys 官方无隶属关系。仓库不包含 Ansys 软件、安装包或许可证。Ansys 产品和第三方依赖各自适用其原有许可条款。
