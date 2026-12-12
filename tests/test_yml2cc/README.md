# yml2cc 回归测试

这组测试检查仓库根目录的 `yml2cc.py`。每个用例用独立的临时目录存放 YAML、生成工程和手写文件，不需要改动仓库的 `construct.yml`、STL 模型或已有工程。

## 运行

在仓库根目录执行以下命令。常规测试使用 Python 3.10 或更高版本、PyYAML 和 pytest。

```sh
cd /home/FennecTian/Fennec/codes/g4/yml2cc
python -m pytest -q tests/test_yml2cc
```

只检查[额外头文件改动](chatgpt-conversation://6b17c62e-7b78-83e8-aae4-c3166a643597)的完整生成和增量更新，可运行下面两组。加 `-v` 能看到具体 YAML 输入或 C++ 边界场景的用例名。

```sh
python -m pytest -v tests/test_yml2cc/test_includes.py tests/test_yml2cc/test_incremental.py
```

默认跳过真实编译，以便没有 Geant4 的机器也能运行常规测试。在 CMake 能找到 Geant4 开发环境、C++ 编译器和构建工具的机器上，使用下列命令同时验证编译和链接。

```sh
YML2CC_TEST_GEANT4=1 python -m pytest -q tests/test_yml2cc
```

| 文件 | 检查内容 |
| --- | --- |
| `test_includes.py` | 裸名称、后缀、相对路径、引号和尖括号。自动收集和用户指定的头文件合并后的顺序及去重，不同哈希种子的输出。可选字段兼容性、无效输入和元素索引。 |
| `test_incremental.py` | 更新已有源码时保留手写引用、注释和条件块，区分有效引用和被注释的引用。检查 `Construct()` 的替换范围、重复更新的字节一致性，以及旧版集合参数的兼容性。 |
| `test_geometry.py` | 工程文件、嵌套体积和母子关系、材料、旋转顺序、颜色、三种布尔形状，以及从不同路径加载和复制 STL。 |
| `test_variables.py` | `variables` 的多行文本与列表写法生成相同的变量区、写入顺序，以及非法类型的报错。 |
| `test_cli.py` | 指定单个 YAML、批量发现、空名称的默认值、无效几何、缺少已有工程及更新失败时的源码保留。 |
| `test_geant4_build.py` | 几何尺寸取自手写的 `geometry/Dimensions.hpp`。用生成的 CMake 工程编译并链接，然后通过 `--construction-only` 引入第二个头文件，再次构建。此测试不启动模拟或图形界面。 |

## 首次实测结果

2026-12-09 使用 Geant4 11.4.3 开启真实编译，共 48 项，44 项通过、4 项失败。完整生成的 22 个头文件用例全部通过。将同组用例放到临时目录，对修改前的 Git 版本 `8588756` 测试时，只有 2 个空配置兼容用例通过。

下列四项保留为普通断言。修复对应问题后直接重跑即可，无需手动取消跳过或更改预期。

| 场景 | 观测到的结果 |
| --- | --- |
| 增量更新时，已有 `ConstructSDandField()` 定义排在 `Construct()` 之前 | 先出现的回调函数体被覆盖，真正的 `Construct()` 仍是旧几何。这是原有函数定位方式的问题。 |
| C++ 的 `//` 注释行尾带反斜杠，下一行看似引用了 YAML 所需头文件 | C++ 会将下一行也当作注释，生成器却将其计为已有引用，导致缺少有效的 `#include`。 |
| 已有无条件 `#include` 通过反斜杠把头文件名放在下一行 | 增量更新重复添加了同一头文件。 |
| 从 YAML 目录外运行，STL 路径为 `models/sample.stl` | 脚本输出警告，以状态码 0 退出，生成目录中缺少模型。同一文件写成 `./models/sample.stl` 或绝对路径均通过。此问题在本次头文件改动前已存在。 |

另有一个引用对话已说明的限制。在临时工程中给 `CMakeLists.txt` 加入手写注释后执行 `-c`，该注释被覆盖。测试据此区分手写的源码、宏文件和 CMake 配置，不将保留手改 CMake 配置列入本次头文件功能的通过条件。
