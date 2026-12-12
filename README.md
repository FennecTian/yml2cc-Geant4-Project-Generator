# yml2cc

![License](https://img.shields.io/badge/License-MIT-blue) ![Python](https://img.shields.io/badge/Language-Python-blue) ![Geant4](https://img.shields.io/badge/Framework-Geant4-orange) ![YAML](https://img.shields.io/badge/Configuration-YAML-red)

**简体中文** | [English Version](./README_en-US.md)

`yml2cc` 是一个基于 YAML ，面向 Geant4 的几何工程生成工具。本项目将 Geant4 建模时真正需要人为提供的信息剥离出来，自动生成一般 Geant4 工程中都有的重复代码，可大大降低完成一个 Geant4 项目的工程难度。它读取一个 YAML 文件中的探测器几何描述，生成一个可编译运行的 Geant4 CMake 工程，并支持内置 Geant4 solid、STL 模型和简单布尔几何。

仓库中还包含一个 PyVista/Qt 预览器，可以在生成和编译 Geant4 工程之前快速检查 YAML 几何层级、STL 位置、颜色和大致形状。

由于新版本 yml2cc 更新，预览器功能暂时移除，待后续更新完善。

## 文件说明

```text
.
├── yml2cc.py                    # YAML 到 Geant4 C++ 工程的生成器
├── construct.yml                # 示例几何描述文件
├── requirements.txt             # 生成器运行依赖（PyYAML）
├── example/                     # 示例 Geant4 工程及构建脚本
│   ├── CMakeLists.txt           # 示例工程的 CMake 配置
│   ├── main.cc                  # 示例工程程序入口
│   ├── build_and_run.sh         # 生成、编译并运行示例工程的脚本
│   ├── include/                 # 示例工程头文件
│   ├── src/                     # 示例工程源文件
│   ├── init_vis.mac             # 可视化初始化宏
│   ├── vis.mac                  # 可视化命令宏
│   ├── gui.mac                  # GUI 宏
│   ├── *.STL                    # 示例工程使用的 STL 模型
│   ├── licenses/                # 示例工程第三方许可证
│   └── THIRD_PARTY_NOTICES.md   # 示例工程第三方声明
├── models/                      # 示例 STL 模型
├── licenses/                    # 第三方许可证（CADMesh、Geant4）
├── tests/test_yml2cc/           # pytest 回归测试
│   ├── README.md                # 测试说明
│   ├── conftest.py              # 测试夹具
│   └── test_*.py                # 各功能测试用例
├── THIRD_PARTY_NOTICES.md       # 第三方声明
├── README.md                    # 中文说明文档
├── README_en-US.md              # 英文说明文档
└── LICENSE                      # MIT 许可证
```

## 依赖

生成器本身需要：

- Python 3
- PyYAML
- （可选）Geant4 开发环境，编译生成后的 C++ 工程
- （可选）CMake 3.16 或更高版本
- （可选）支持 C++17 的编译器

生成器生成 Geant4 项目的过程只用到了 Python，是不依赖于 C++ 和 Geant4 的。但是后续实际运行模拟需要，生成器仅用于辅助建模，不提供模拟能力。

预览器额外需要：

> ⚠️ **注意：**
> 预览功能在新版 yml2cc 下暂时无法使用，目前已从仓库中移除。

```bash
pip install -r g4_yml_pyvista_viewer_requirements.txt
```

等价依赖为：

```bash
pip install pyvista pyvistaqt PyQt6 PyYAML numpy
```

## 快速开始

使用当前目录下的 `construct.yml` 生成 Geant4 工程：

```bash
python yml2cc.py -f construct.yml
```

如果不提供 `-f/--file`，脚本会处理当前目录下所有 `.yml` 文件：

```bash
python yml2cc.py
```

示例配置中的 `projectname` 为 `test`，因此会生成：

```text
test/
├── CMakeLists.txt
├── main.cc
├── build_and_run.sh
├── init_vis.mac
├── vis.mac
├── gui.mac
├── include/
└── src/
```

生成的项目仅包含一个简单的 2.45 MeV 中子源和默认物理列表 FTFP_BERT，用于查看在实际模拟中几何是否正确并可以发射若干粒子查看轨迹，因此没有定义探测敏感体积，也没定义任何输出。

进入生成目录并编译运行：

```bash
cd test
./build_and_run.sh
```

`build_and_run.sh` 会自动切换到脚本所在目录，因此也可以在其他目录下直接调用。它支持以下参数：

- `-r, --reconstruction`：先执行 `python yml2cc.py -f <construct.yml> -c` 更新几何结构，然后重新编译并运行。
- `--clear`：编译前删除已有的 `build` 目录，进行完整重建。
- `-h, --help`：显示帮助信息。

也可以手动构建：

```bash
cd test
mkdir -p build
cd build
cmake ..
make
./test
```

批处理模式下可以传入 Geant4 macro：

```bash
./test run.mac
```

## 只更新几何构建代码

如果已经生成过完整工程，只想根据 YAML 更新 `src/DetectorConstruction.cc` 中的 `Construct()` 内容，可以使用：

```bash
python yml2cc.py -f construct.yml --construction-only
```

这个模式会保留已生成工程中的其它文件，适合在手动修改了源文件、宏文件或 CMake 配置后，仅刷新几何部分。具体刷新的内容包括 DetectorConstruction.cc 文件中的头文件部分以及Construct 函数。考虑到改变探测器结构有可能增加或删除 stl 模型，CMakeLists 也会被刷新。

注意：`--construction-only` 仍要求目标工程目录和 `src/DetectorConstruction.cc` 已经存在。

## 编辑 YAML 文件

一个最小 YAML 文件需要包含：

```yaml
namespace: testname
projectname: test
world:
  material: G4_AIR
  shape: G4Box
  parameters: 50.0*m, 50.0*m, 50.0*m
```

字段含义：

- `namespace`：生成 C++ 类所在命名空间；为空时默认使用 `G4`。
- `projectname`：生成的工程目录名、CMake project 名和可执行文件名；为空时默认使用 `TestProject`。
- `world`：最外层体积，必须存在且只能有一个。

每个体积采用：

```yaml
volume_name:
  material: G4_WATER
  shape: G4Box
  parameters: 10*cm, 10*cm, 10*cm
  position: [0, 0, 0]
  rotation:
    - z: 45*deg
  color: [0.0, 1.0, 1.0, 0.5]
  subvolumes:
    child_volume:
      material: G4_AIR
      shape: G4Tubs
      parameters: 0, 5*cm, 10*cm, 0, 360*deg
```

必填字段：

- `material`
- `shape`

可选字段：

- `parameters`：Geant4 内置 solid 的构造参数，会原样写入 C++。
- `position`：相对于母体积的位置，写法如 `[1.0*m, 0, 0]`。
- `rotation`：旋转列表，按 YAML 中的顺序依次执行。
- `color`：RGBA 数组，如 `[r, g, b, a]`，或 Geant4 颜色名，如 `White`。
- `subvolumes`：子体积字典，可递归嵌套。
- `placements`：显式列出该体积的多次放置，详见[物理体积复制规则](#物理体积复制规则)。
- `copynumber`：索引式放置时的复制数量或编号范围，详见[物理体积复制规则](#物理体积复制规则)。
- `checkoverlap`：是否对该 PV 开启构造时的重叠检查，详见[Overlap 检查规则](#overlap-检查规则)。

添加更多体积的具体方法见项目目录中的示例构建文档 `construct.yml`。

## 额外头文件规则

有时 `Construct()` 中需要引用生成器没有自动收集的头文件（例如 `<vector>`、自定义类或实验框架头文件），可以在 YAML 最外层用 `includes` 补充：

```yaml
includes:
  - G4Cons
  - G4Box
  - <cmath>
  - <vector>
  - MyCustomHeader.hpp
```

每一项的写法规则：

- 不含 `.` 的普通名称会自动补上 Geant4 的 `.hh` 后缀，并用双引号包裹：`G4Cons` → `#include "G4Cons.hh"`。
- 已经带后缀的名称保持原样，只加双引号：`MyCustomHeader.hpp` → `#include "MyCustomHeader.hpp"`。
- 已经写成 `<...>` 或 `"..."` 的项原样使用，且不会追加后缀：`<cmath>` → `#include <cmath>`。

限制与行为：

- 头文件名中不能包含空白、`<`、`>`、双引号或 `#`，否则生成器会报错退出，以免拼出非法的 `#include` 语句。
- 额外头文件会追加在生成器自动收集的头文件之后，并自动去重（例如 `includes` 中重复写了已自动收集的 `G4Box` 不会产生两行）。
- `--construction-only` 模式下也会补全头文件：已有的 `#include` 行（包括手动添加的）会原样保留，缺少的项会被追加到开头 include 区域的末尾。

## 变量规则

如果建模时需要中间变量（例如把 world 半长写成常量、复用坐标等），可以在 YAML 最外层用 `variables` 定义：

```yaml
variables: |
  G4double worldHalfSize = 50.0 * m;
  G4ThreeVector position1 = G4ThreeVector(1.0*m, 1.0*m, 0.0*m);
  auto position2 = new G4ThreeVector(2*cm, 2*cm, 2*cm);
```

也可以写成列表，每项一条语句，含义与多行文本写法完全相同：

```yaml
variables:
  - G4double worldHalfSize = 50.0 * m;
  - auto position2 = new G4ThreeVector(2*cm, 2*cm, 2*cm);
```

这些语句会原样写入 `Construct()` 函数最前面的变量区，位于材料、几何和可视化代码之前，因此后续字段可以直接引用：

```yaml
world:
  material: G4_AIR
  shape: G4Box
  parameters: worldHalfSize, worldHalfSize, worldHalfSize
```

规则与注意事项：

- 本质上这其实是直接注入了 C++ 代码，因此其实可以相当灵活，复杂变量的定义也是完全可以实现的。
- 需自行保证代码正确。多行文本写法会整段原样写入变量区，不逐行处理；列表写法会逐行写入，缺少 `;` 时打印警告。
- 变量按书写顺序依次写入，因此后面的变量可以引用前面已经定义的变量。
- `G4SystemOfUnits` 等常用头文件已自动包含，可以直接使用 `m`、`cm`、`deg` 等单位。
- 变量区由固定标记包围，即使没有定义 `variables` 也会生成这个区块：

```cpp
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83

const G4double worldSize = 50.0 * m;

// YML2CC END VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83
```

- 该区块在每次生成（包括 `--construction-only`）时都会按 YAML 重新生成，不要在标记之间手动添加内容，否则下次刷新时会丢失。

## 材料写法

内置 NIST 材料直接写字符串：

```yaml
material: G4_STAINLESS-STEEL
```

自定义材料写成字典：

```yaml
material:
  name: pXylene
  density: 0.861*g/cm3
  components:
    - element: C
      fraction: 8
    - element: H
      fraction: 10
```

生成器会使用 `G4NistManager::FindOrBuildMaterial()` 或 `G4Material` 生成对应 C++ 代码。

## 支持的形状

### Geant4 内置 solid

内置 solid 的 `parameters` 会原样传给对应构造函数：

```yaml
shape: G4Box
parameters: 50.0*m, 50.0*m, 50.0*m
```

当前生成器识别的 Geant4 solid 包括：

```text
G4Box, G4Tubs, G4CutTubs, G4Cons, G4Para, G4Trd, G4Sphere,
G4Trap, G4Orb, G4Torus, G4Polycone, G4GenericPolycone,
G4Polyhedra, G4EllipticalTube, G4Ellipsoid, G4EllipticalCone,
G4Hype, G4Tet, G4ExtrudedSolid, G4TwistedBox, G4TwistedTrap,
G4TwistedTrd, G4GenericTrap, G4TwistedTubs
```

### STL

STL 模型通过内置生成的 `CADMesh.hh` 读取：

```yaml
shape: STL
file: ./models/Scintillator.STL
scale: 1.0
offset: [0.0, 0.0, 0.0]
```

说明：

- `file` 可以是绝对路径，也可以是相对 YAML 文件所在目录的路径。
- 生成工程时，STL 会被复制到工程目录。
- 复制前会将非 ASCII 字节替换为 ASCII 字符，避免 STL 头部或文件内容编码导致读取失败。

### 布尔几何

支持：

- `union`
- `intersection`
- `subtraction`

示例：

```yaml
shape: subtraction
subshape1:
  name: outer
  shape: G4Box
  parameters: 10*cm, 10*cm, 10*cm
subshape2:
  name: inner
  shape: G4Box
  parameters: 5*cm, 5*cm, 12*cm
shape2position: [2*cm, 0, 0]
shape2rotation:
  - x: 45*deg
```

`shape2position` 和 `shape2rotation` 描述第二个子形状相对于第一个子形状的位置和旋转。

## 物理体积复制规则

Geant4 中同一个逻辑体积（LV）可以放置多次，每次用不同的 copy number 区分。yml2cc 支持两种写法，并且可以在同一个体积中混用：

- `placements`：显式列出每一次放置；
- 索引式放置：把 `position` / `rotation` 写成变量区中的可索引变量，批量索引位置和旋转。

### 显式 placements

```yaml
referenceBlocks:
  material: G4_Al
  shape: G4Box
  parameters: 15*mm, 20*mm, 25*mm
  placements:
    - position: [-0.4*m, -0.4*m, 0]
      rotation:
        - z: 30*deg
      copynumber: 9
    - copynumber: 7
```

- 出现 `placements` 时，该体积自身的 `position` / `rotation` 不再参与放置。
- `placements` 必须是非空列表，每项必须是字典且必须包含 `copynumber`。
- 显式放置的 `copynumber` 必须是 0 到 2³¹−1 之间的整数（G4int）。
- 每项的 `position` / `rotation` 可省略，分别默认为原点和无旋转。上面示例的第二个就是两者都省略了，只留 Copy Number。
- 每次只生成一个 SV 和一个 LV，按列表顺序生成多个 PV，名称依次为 `referenceBlocksPV0`、`referenceBlocksPV1`……；单次放置（不使用 `placements`）的 copy number 默认为 0。

### 索引式放置

当 `position` 或 `rotation` 中至少有一个是字符串时，该次放置按索引式处理：字符串应为变量区中定义的可索引变量（如 `std::array`、`std::vector`），生成器用同一组索引从中取位置和旋转。

```yaml
includes:
  - <array>

variables: |
  const std::array<G4ThreeVector, 3> calibrationPositions = {
      G4ThreeVector(-1.2*m, -0.9*m, 0),
      G4ThreeVector(-1.2*m, -0.7*m, 0),
      G4ThreeVector(-1.2*m, -0.5*m, 0)
  };

world:
  # ...
  subvolumes:
    calibrationCell:
      material: G4_WATER
      shape: G4Box
      parameters: 20*mm, 20*mm, 30*mm
      position: calibrationPositions
      rotation:
        - x: 15*deg
      copynumber: 3
```

- 索引式放置必须提供 `copynumber`；反过来，普通单次放置不能写顶层 `copynumber`。
- 两者中固定的一项（上例的 `rotation`）只构造一次，循环内复用。
- 字符串必须是非空单行文本。生成器不检查 C++ 语法，只检查该文本是否出现在变量区，未出现时打印警告。
- 生成的 PV 名称统一为 `<体积名>PV`，副本之间用 copy number 区分。

`copynumber` 支持以下写法，其中区间均为左闭右开，端点为非负整数：

| 写法                         | 含义                                                                 |
| ---------------------------- | -------------------------------------------------------------------- |
| `N`                        | 放置 N 次；copy number 与变量索引都是 0 到 N−1                      |
| `[c0, c1]`                 | copy number 为 c0 到 c1−1；变量索引从 0 开始，数量 c1−c0           |
| `[c0, step, c1]`           | copy number 从 c0 起按 step 递增或递减（不含 c1）；变量索引从 0 开始 |
| `[c0, c1, i0, i1]`         | copy number 为 c0 到 c1−1，变量索引为 i0 到 i1−1，两段长度必须相同 |
| `[c0, cs, c1, i0, is, i1]` | copy number 与变量索引各自按步长变化，两段数量必须相同               |

- `step` 必须是非零整数，且方向与区间一致：`c0 < c1` 时为正，`c0 > c1` 时为负。
- 生成器会检查两段数量相等，以及最终的 copy number 和索引不超出 G4int 范围，不符合时报错。
- `copynumber: 0` 表示不放置，生成一个空循环。

`placements` 中的每一项都可以独立选择显式放置或索引式放置，因此可以混合固定位置、固定旋转、范围映射以及零星单独放置：

```yaml
detectorArea:
  material: G4_AIR
  shape: G4Tubs
  parameters: 0, 35*mm, 60*mm, 0, 360*deg
  placements:
    - position: detectorPositions
      rotation: detectorRotations
      copynumber: [10, 13]                 # copy = 10, 11, 12；索引 = 0, 1, 2
    - position: oddGroupPositions
      rotation:
        - z: 15*deg
      copynumber: [21, 2, 27]              # copy = 21, 23, 25；索引 = 0, 1, 2
    - position: detectorPositions
      copynumber: [30, 33, 6, 9]           # copy = 30, 31, 32；索引 = 6, 7, 8
    - position: detectorPositions
      rotation: detectorRotations
      copynumber: [45, -2, 39, 14, -2, 8]  # copy = 45, 43, 41；索引 = 14, 12, 10
```

限制：

- 同一个体积下，`placements` 与顶层 `copynumber` 不能同时使用。
- world 体积只能放置一次，不能使用 `placements`、`copynumber` 或索引式放置。

代码运行时可以用 `GetCopyNumber(depth)` 取得副本编号。以 `detectorArea` 下的 `scintillator` 为例，在闪烁体中记录响应时，`GetCopyNumber(1)` 是外层 `detectorArea` 的通道编号，`GetCopyNumber(0)` 是闪烁体自身的编号。

## Overlap 检查规则

每个 `G4PVPlacement` 的最后一个参数控制是否在构造时检查该 PV 与已放置体积的重叠。

- 未指定时使用 `DetectorConstruction` 的成员 `fCheckOverlaps`，它在头文件中默认是 `true`，即默认对所有 PV 开启检查。
- 在体积定义中写 `checkoverlap: false` 可关闭该 PV 的检查，写 `true` 则显式开启。
- 使用 `placements` 时，需要在对应的每个 placement 项内单独设置。

```yaml
placements:
  - position: [-1.0*m, 0.6*m, 0]
    copynumber: 100

  - position: [1.0*m, 0.6*m, 0]
    copynumber: 101
    checkoverlap: false  # 只关闭这一个 PV 的构造时重叠检查
```

- 索引式放置中，`checkoverlap` 还可以写成变量区中的可索引变量，程序会按与位置、旋转相同的索引取值；也可以写布尔值或字符串 `"true"` / `"false"`（不区分大小写）。

```yaml
variables: |
  const std::vector<G4bool> sectorOverlapChecks = {true, false, true, false};

# ...
sectorArray:
  material: G4_Al
  shape: G4Tubs
  parameters: 45*mm, 75*mm, 15*mm, 0, 40*deg
  position: [0, -1.0*m, 0]
  rotation: sectorRotations
  copynumber: 4
  checkoverlap: sectorOverlapChecks
```

- 非索引式放置中，`checkoverlap` 只能是布尔值或字符串 `"true"` / `"false"`，其他字符串会报错。
- 关闭检查只跳过构造时的 overlap 检测，不改变几何。它适合已知的故意重叠（例如紧密贴合的包络体），建议先保持默认开启运行一次，确认没有意外重叠后再按需关闭。

## 返回前执行

如果需要在 `Construct()` 返回 world 体积之前执行一些代码，可以在 YAML 最外层使用 `beforereturn`：

```yaml
beforereturn: |
  G4cout << "Note: Construct Finished." << G4endl;
```

内容会原样插入 `Construct()` 末尾、`return worldPV;` 之前，位于变量、材料、几何和可视化代码之后：

```cpp
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755

G4cout << "Note: Construct Finished." << G4endl;

// YML2CC END BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755

    return worldPV;  // always return the world physical volume
```

规则与注意事项：

- 内容原样写入，不检查 C++ 语法，需要自行保证语句完整、正确。
- 只接受字符串；写成其他类型（如数字、列表）时该键会被忽略，不产生任何输出。
- 适合打印提示信息、在几何构建完成后做额外的初始化或清理工作；不要在这里返回或替换 `worldPV`。
- 与变量区一样由固定标记管理，每次生成（包括 `--construction-only`）都会按 YAML 重建该区块，不要在标记之间手动添加内容。

## 几何预览器

> ⚠️ **注意：**
> 该功能在新版 yml2cc 下暂时无法使用，目前已从仓库中移除。

启动预览器并打开示例 YAML：

```bash
python g4_yml_pyvista_viewer.py -f construct.yml
```

也可以不带参数启动，然后在菜单中选择 YAML：

```bash
python g4_yml_pyvista_viewer.py
```

预览器功能：

- 解析 `yml2cc.py` 风格的 YAML 几何。
- 显示体积树、shape、material 和 bounds。
- 支持显示/隐藏体积、选中高亮、重置相机。
- 监测 YAML 和引用的 STL 文件变化，保存后自动刷新。
- 支持示例中常用的 `G4Box`、`G4Tubs`、`G4Cons`、STL 和布尔运算。
- 对部分复杂 solid 使用近似预览或占位体。

注意：PyVista 布尔运算只用于快速预览，不等价于 Geant4 的几何导航和重叠检查。最终仍应编译运行 Geant4 工程，并查看 overlap check 输出。

## STL 装配辅助工具

> ⚠️ **注意：**
> 该功能在新版 yml2cc 下暂时无法使用，目前已从仓库中移除。

`viewer2.py` 是一个独立的 STL 装配管理器，用于加载文件夹中的 STL 文件、设置材料文本，并导出 YAML。运行方式：

```bash
python viewer2.py
```

它适合从一组 STL 模型快速生成初始 YAML，再根据 Geant4 几何需求手动补充 world、position、rotation、材料和参数。

## 常见问题

### 找不到 Geant4

确认当前 shell 已经加载 Geant4 环境。例如使用系统安装或 conda 安装时，需要先激活对应环境，再运行 `cmake ..`。

### STL 文件找不到

如果 YAML 中写的是：

```yaml
file: ./models/PMTHolder.STL
```

路径是相对于 YAML 文件所在目录解析的。请确认 `models/PMTHolder.STL` 实际存在。

### 生成目录已存在

生成器会复用 `projectname` 指定的目录，并覆盖其中自动生成的文件。若已经手动修改过生成工程，建议使用 `--construction-only` 只更新几何构建代码，或先备份手动改动。

### 参数表达式报 C++ 编译错误

`parameters` 会直接写入 C++，因此必须符合对应 Geant4 solid 构造函数签名，并使用 Geant4 可识别的单位和表达式。

### 预览结果和 Geant4 运行结果不完全一致

预览器用于快速检查位置、层级、颜色和模型是否大致正确。复杂 solid、布尔运算和 Geant4 导航精度仍以生成后的 Geant4 工程为准。

## License

The original code of yml2cc is licensed under the MIT License. See [LICENSE](LICENSE) for details.

This project incorporates third-party source code and templates from Geant4 and CADMesh. These components remain subject to their respective licenses.

- **Geant4** — Geant4 Software License 1.0. See [licenses/Geant4.txt](licenses/Geant4.txt).
- **CADMesh** — MIT License. See [licenses/CADMesh.txt](licenses/CADMesh.txt).

This product includes software developed by Members of the Geant4 Collaboration (http://cern.ch/geant4).

For further information regarding third-party components, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

yml2cc is an independent project and is not officially affiliated with or endorsed by the Geant4 Collaboration.
