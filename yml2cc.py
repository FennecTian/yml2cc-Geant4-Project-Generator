# version 1.1.2

import yaml
from pathlib import Path
import shutil
import os
import shlex
import re
from bisect import bisect_left


# 头文件检查与额外头文件添加用函数 ==============================================================
def normalize_include(value: str) -> str:
    """
    将头文件名称规范化为可直接写入 C++ 代码的 #include 形式。

    返回的字符串形如 "<xxx.hh>" 或 "\"xxx.hh\""：
      - 如果 value 已经写成 <xxx> 或 "xxx"，则原样返回（不再添加后缀）；
      - 否则视为普通头文件名，若没有扩展名则默认补上 Geant4 的 .hh 后缀，
        并以双引号形式返回。

    为防止生成非法的 C++ 代码（例如通过换行注入额外语句），
    只接受不含空白符、尖括号、引号和 '#' 的合法头文件名，
    非法输入会抛出 ValueError。
    """
    # 类型检查：必须是非空字符串，否则无法安全地拼接进 #include 指令
    if not isinstance(value, str):
        raise ValueError(f"Invalid header name: {value!r}")

    # 拒绝换行符和空字符，避免恶意输入把代码拆分到多行或截断字符串
    if any(c in value for c in '\r\n\0'):
        raise ValueError(f"Invalid header name: {value!r}")

    # 去掉首尾空白，便于统一判断
    value = value.strip()

    # 已明确指定尖括号或双引号的：格式合法则直接返回，保留用户原本的写法
    # 这里同时禁止内部出现 <、>、"、空白和 '#'，防止 '"a" "b"' 之类的注入
    if re.fullmatch(r'<[^<>"\s#]+>|"[^<>"\s#]+"', value):
        return value

    # 检查普通头文件名称：不允许出现尖括号、引号、空白或 '#'，
    # 否则加入 <...> / "..." 后可能破坏 #include 语法
    if not re.fullmatch(r'[^<>"\s#]+', value):
        raise ValueError(f"Invalid header name: {value!r}")

    if '.' not in value:  # 没有写明后缀则默认采用 Geant4 的 .hh 后缀
        value += '.hh'
    return f'"{value}"'  # 普通文件名统一用双引号包裹，生成 #include "xxx.hh"


def parse_extra_includes(construct: dict) -> list:
    """解析额外的头文件列表，并返回规范化后的 #include 形式的列表。"""
    values = construct.get('includes')  # 获取额外的头文件列表
    if values is None: return []

    if not isinstance(values, list):
        raise ValueError("Top-level 'includes' must be a list of header names.")

    result = []
    for i, value in enumerate(values):
        try:
            result.append(normalize_include(value))  # 添加规范的头文件名
        except ValueError as exc:
            raise ValueError(f"includes[{i}]: {exc}") from exc

    return result


def collect_include_tokens(automatic: set, extra: list) -> list:
    names = sorted(  # 把 DetectorConstruction.hh 总是排在前面
        automatic,
        key=lambda name: (name != 'DetectorConstruction', name)
    )
    tokens = [normalize_include(name) for name in names] + extra  # 规范化自动收集的头文件名，并添加额外的头文件
    return list(dict.fromkeys(tokens))  # 合并重复的头文件，保持顺序

def render_includes(tokens) -> str:
    return ''.join(f'#include {token}\n' for token in tokens)  # 将原本的 include 行生成最终的 #include 代码块

# C++ 续行、字面量以及预处理指令的识别规则。
_CPP_SPLICE = re.compile(r'\\[ \t\v\f]*(?:\r\n|\r|\n)')
_CPP_RAW_START = re.compile(r'(?:u8|u|U|L)?R"([^\s()\\]{0,16})\(')
_CPP_NUMBER = re.compile(r"(?:[0-9]|\.[0-9])(?:[eEpP][+-]|[A-Za-z_0-9.]|'[A-Za-z_0-9])*")
_LITERAL_INCLUDE = re.compile(r'^\s*#\s*include\s*(<[^<>"\r\n]+>|"[^"\r\n]+")\s*$')
_PP_DIRECTIVE = re.compile(r'^\s*#\s*([A-Za-z_]\w*)\b')


def _splice_cpp_lines(source: str) -> tuple:
    """拼接 C++ 逻辑行，并记录每个字符在原文中的位置。

    必须先拼接续行，再识别注释。
    这里只建立分析视图，不修改输出源文件。
    兼容 LF、CRLF 和 CR。
    """
    chars, offsets = [], []
    index = 1 if source.startswith('\ufeff') else 0

    while index < len(source):
        if source[index] == '\\':
            splice = _CPP_SPLICE.match(source, index)
            if splice:
                index = splice.end()
                continue

        offsets.append(index)

        if source[index] == '\r':
            chars.append('\n')
            index += 2 if source.startswith('\r\n', index) else 1
        else:
            chars.append(source[index])
            index += 1

    return ''.join(chars), offsets


def _mask_cpp_tokens(
    text: str,
    mask_literals: bool = False,
    source: str = None,
    offsets: list = None,
) -> str:
    """屏蔽注释，可选屏蔽字面量；长度和换行位置保持不变。

    source/offsets 用于按原文识别 raw string 的结束位置，
    避免续行拼接制造一个原文中不存在的结束符。
    数字分隔符不当作字符引号。
    """
    masked = list(text)

    def blank(start, end):
        for position in range(start, end):
            if masked[position] != '\n':
                masked[position] = ' '

    index = 0

    while index < len(text):
        if text.startswith('//', index):
            end = text.find('\n', index + 2)
            end = len(text) if end == -1 else end
            blank(index, end)

        elif text.startswith('/*', index):
            closing = text.find('*/', index + 2)
            if closing == -1:
                raise ValueError(
                    'Unterminated C++ block comment in old code.'
                )
            end = closing + 2
            blank(index, end)

        else:
            raw = _CPP_RAW_START.match(text, index)

            if raw:
                delimiter = ')' + raw.group(1) + '"'

                if source is not None and offsets is not None:
                    closing = source.find(
                        delimiter,
                        offsets[raw.end() - 1] + 1,
                    )
                    if closing == -1:
                        raise ValueError(
                            'Unterminated C++ raw string in old code.'
                        )
                    end = bisect_left(
                        offsets,
                        closing + len(delimiter),
                    )
                else:
                    closing = text.find(delimiter, raw.end())
                    if closing == -1:
                        raise ValueError(
                            'Unterminated C++ raw string in old code.'
                        )
                    end = closing + len(delimiter)

                if mask_literals:
                    blank(index, end)

            elif text[index] in ('"', "'"):
                quote = text[index]
                end = index + 1

                while end < len(text) and text[end] != '\n':
                    if text[end] == '\\':
                        end += 2
                    elif text[end] == quote:
                        end += 1
                        break
                    else:
                        end += 1
                else:
                    raise ValueError(
                        'Unterminated C++ string/character literal in old code.'
                    )

                if mask_literals:
                    blank(index, end)

            else:
                number = _CPP_NUMBER.match(text, index)
                end = number.end() if number else index + 1

        index = end

    return ''.join(masked)


def merge_construct_includes(old_code: str, new_includes) -> str:
    """按逻辑行补充缺少的无条件引用，保留已有物理行及其顺序。"""
    logical, offsets = _splice_cpp_lines(old_code)

    masked = _mask_cpp_tokens(
        logical,
        source=old_code,
        offsets=offsets,
    )

    existing = set()
    depth = 0
    outer_if_start = None
    offset = 0
    insertion = len(old_code)

    for line in masked.splitlines(keepends=True):
        start = offset
        offset += len(line)

        if not line.strip():
            continue

        directive = _PP_DIRECTIVE.match(line)

        if not directive:
            first_token = start + len(line) - len(line.lstrip())
            insertion = (
                outer_if_start
                if depth
                else offsets[first_token]
            )
            break

        kind = directive.group(1)

        if kind in ('if', 'ifdef', 'ifndef'):
            if depth == 0:
                outer_if_start = offsets[start + line.index('#')]
            depth += 1

        elif kind == 'endif' and depth:
            depth -= 1
            if depth == 0:
                outer_if_start = None

        elif kind == 'include' and depth == 0:
            match = _LITERAL_INCLUDE.fullmatch(line)
            if match:
                existing.add(match.group(1))

    else:
        if depth and outer_if_start is not None:
            insertion = outer_if_start

    missing = [
        token
        for token in dict.fromkeys(new_includes)
        if token not in existing
    ]

    if not missing:
        return old_code

    prefix, suffix = old_code[:insertion], old_code[insertion:]
    newline = '\r\n' if '\r\n' in old_code else '\n'

    if prefix and not prefix.endswith(('\r', '\n')):
        prefix += newline

    # 文件末尾可能是仍被续行的 // 注释。
    # 补一个未被拼接的换行，避免新增 include 也被注释。
    if re.search(r'\\[ \t\v\f]*(?:\r\n|\r|\n)\Z', prefix):
        prefix += newline

    include_code = render_includes(missing).replace('\n', newline)

    return prefix + include_code + newline + suffix


def _cpp_expr(value, context):
    '''
    将 YAML 中的数值或 C++ 表达式规范化为可直接写入源码的文本。

    value 可以是 int/float（转换为字符串），也可以是非空字符串（去掉首尾空白后原样保留，
    例如 "5*cm"）。布尔值和其它类型视为非法输入，会连同出错位置 context 一起抛出 ValueError，
    便于在多个体积、多个字段的批量生成中定位具体字段。
    '''
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{context}: expected a number or C++ expression.")
    if isinstance(value, str) and not value.strip():
        raise ValueError(f"{context}: empty C++ expression.")
    return str(value).strip() if isinstance(value, str) else str(value)


def _position_expr(value, context):
    '''
    将位置字段转换为 G4ThreeVector(...) 构造表达式。

    value 为 None 时按原点 [0, 0, 0] 处理；否则必须是 3 元素列表。
    每个分量都交给 _cpp_expr 规范化，因此既可以写数值，也可以写 "1.0*m" 之类的表达式。
    格式不符合要求时连同出错位置 context 一起抛出 ValueError。
    '''
    value = [0, 0, 0] if value is None else value

    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{context}: position must be a 3-element list.")

    return "G4ThreeVector(" + ", ".join(
        _cpp_expr(v, f"{context}.position[{i}]")
        for i, v in enumerate(value)
    ) + ")"


def _rotation_ops(value, context):
    '''
    将 rotation 字段展开成按顺序执行的 (轴, 角度) 列表。

    value 为 None 时表示没有旋转，返回空列表；否则必须是字典列表，每个字典非空且只能包含
    x/y/z 键（可同时给出多个轴），键值交给 _cpp_expr 规范化。
    返回形如 [("z", "45*deg"), ("x", "90*deg")] 的列表，调用方按该顺序依次生成旋转代码，
    因此书写顺序即实际旋转顺序。格式不符合要求时连同出错位置 context 一起抛出 ValueError。
    '''
    if value is None:
        return []

    if not isinstance(value, list):
        raise ValueError(
            f"{context}: rotation must be a list or indexed variable name."
        )

    result = []

    for i, item in enumerate(value):
        if not isinstance(item, dict) or not item or set(item) - {"x", "y", "z"}:
            raise ValueError(f"{context}.rotation[{i}]: invalid rotation entry.")

        for axis in "xyz":
            if axis in item:
                result.append((
                    axis,
                    _cpp_expr(item[axis], f"{context}.rotation[{i}].{axis}")
                ))

    return result

def _parse_indexed_copynumber(value, context):
    '''
    解析 placements 中的 copynumber 字段，返回 (copy_start, copy_step, index_start, index_step, count)。

    count 是本次需要放置的副本总数，第 i 个副本（i = 0..count-1）的复制编号为
    copy_start + i*copy_step，索引编号为 index_start + i*index_step。copynumber 支持以下写法：
    - 整数 n：复制编号从 0 开始连续增加，共 n 个副本；
    - [c_start, c_stop]：复制编号取 c_start..c_stop-1，索引编号从 0 开始；
    - [c_start, c_step, c_stop]：复制编号按 c_step 等差递增（不含 c_stop）；
    - [c_start, c_stop, i_start, i_stop]：复制编号与索引编号同步递增，两段长度必须相同；
    - [c_start, c_step, c_stop, i_start, i_step, i_stop]：复制编号与索引编号各自按步长递增，
      两段数量必须相同。
    非上述写法、空区间、长度不一致或结果超出 G4int 范围时抛出 ValueError。
    '''
    def nn(v):  # 区间端点必须是非负整数
        if type(v) is not int or v < 0:
            raise ValueError(f"{context}: range endpoints must be non-negative integers.")
        return v

    def length(start, step, stop, label):  # 校验步长与方向，返回 range(start, stop, step) 的元素个数
        start, stop = nn(start), nn(stop)
        if type(step) is not int or step == 0:
            raise ValueError(f"{label}: step must be a non-zero integer.")
        if start == stop or (start < stop and step < 0) or (start > stop and step > 0):
            raise ValueError(f"{label}: invalid direction or empty range.")
        try:
            n = len(range(start, stop, step))
        except OverflowError as exc:
            raise ValueError(f"{label}: range is too large.") from exc
        if not n:
            raise ValueError(f"{label}: empty range.")
        return n

    if type(value) is int:  # 整数：从 0 开始连续复制 value 次
        if value < 0:
            raise ValueError(f"{context}: copynumber must be non-negative.")
        result = (0, 1, 0, 1, value)
    elif isinstance(value, list) and len(value) == 2:  # [c_start, c_stop]：复制编号步长为 1
        c0, c1 = map(nn, value)
        if c1 <= c0:
            raise ValueError(f"{context}: expected copy_stop > copy_start.")
        result = (c0, 1, 0, 1, c1 - c0)
    elif isinstance(value, list) and len(value) == 3:  # [c_start, c_step, c_stop]：等差复制编号
        c0, step, c1 = value
        result = (nn(c0), step, 0, 1, length(c0, step, c1, context))
    elif isinstance(value, list) and len(value) == 4:  # [c_start, c_stop, i_start, i_stop]：复制编号与索引同步
        c0, c1, i0, i1 = map(nn, value)
        if c1 <= c0 or i1 <= i0 or c1 - c0 != i1 - i0:
            raise ValueError(f"{context}: copy and index ranges must be non-empty and equal in length.")
        result = (c0, 1, i0, 1, c1 - c0)
    elif isinstance(value, list) and len(value) == 6:  # 两段区间各自带步长
        c0, cs, c1, i0, ins, i1 = value
        nc = length(c0, cs, c1, f"{context} copy range")
        ni = length(i0, ins, i1, f"{context} index range")
        if nc != ni:
            raise ValueError(f"{context}: copy and index ranges must have equal lengths.")
        result = (nn(c0), cs, nn(i0), ins, nc)
    else:
        raise ValueError(f"{context}: copynumber must be an int or a list of 2, 3, 4, or 6 ints.")

    # G4int 是有符号 32 位整数：先检查副本总数，再检查首尾复制编号与索引是否越界
    c0, cs, i0, ins, count = result
    limit = 2**31 - 1
    if count > limit:
        raise ValueError(f"{context}: too many placements for G4int.")
    if count:
        c_last = c0 + (count - 1) * cs
        i_last = i0 + (count - 1) * ins
        if min(c0, c_last, i0, i_last) < 0 or max(c0, c_last, i0, i_last) > limit:
            raise ValueError(f"{context}: generated copy numbers or indices exceed G4int.")
    return result






# 主要生成时用的函数，输入是一个体积的名称和这个体积的定义（字典），以及父逻辑体积的名称（如果有的话），以及一些用于收集信息的变量（需要包含的头文件，使用到的STL文件，使用到的材料，颜色和可见性设置）。输出是这个体积的代码字符串。

def generate_placement_code(volume_name, volume_data, parent_logical_volume,
                            includes, variables_code=""):
    """Generate single, explicit, or indexed PV placements with G4Transform3D."""

    includes.add("G4Transform3D")
    variables_code = variables_code or ""
    mother = (f"{parent_logical_volume}LV" if parent_logical_volume is not None else "nullptr")  # 母体积

    def is_indexed(volume_data):  # 检查某个体积/placement的 position 和 rotation 中是否是字符串
        return any(isinstance(volume_data.get(k), str) for k in ("position", "rotation"))

    def check_overlap(data, context, data_index=None):
        # 检查重叠标记是否启用。未指定时，使用全局默认设置
        if "checkoverlap" not in data:
            return "fCheckOverlaps"
        v = data["checkoverlap"]
        if type(v) is bool: return "true" if v else "false" # YAML 布尔值

        if isinstance(v, str):
            text = v.strip()
            # 优先识别字符串形式的布尔常量，不区分大小写
            if text.lower() in ("true", "false"): return text.lower()

            if data_index is not None:  # 只有索引式放置才允许使用可索引变量
                name = variable(v, "checkoverlap", context)
                return f"({name})[{data_index}]"

        raise ValueError(f"{context}: checkoverlap must be true or false, or an indexable variable in indexed placement mode.")

    def variable(value, key, context):  # 检查传入 position / rotation 中的变量是否包括换行符并检查在变量区是否出现。
        value = value.strip()
        if not value or any(c in value for c in "\r\n\0"):
            raise ValueError(f"{context}: {key} must be a single-line indexable expression.")

        if value not in variables_code:
            print(f"Warning: {context}: '{value}' not found in variables; check it manually.")

        return value

    # ----------------------------------------------------------
    # 生成单次放置的代码：普通放置和 placements 中的显式放置
    # ----------------------------------------------------------
    def single(data, suffix, copy_no, context):
        if is_indexed(data):
            raise ValueError(f"{context}: indexed variables require indexed placement mode.")

        pos = _position_expr(data.get("position"), context)
        ops = _rotation_ops(data.get("rotation"), context)

        code = ""
        rot_expr = "G4RotationMatrix()"

        if ops:
            rot = f"yml2cc_{volume_name}_rotation_{suffix or 'single'}"
            code += f"G4RotationMatrix {rot};\n"

            for axis, angle in ops:
                code += f"{rot}.rotate{axis.upper()}({angle});\n"

            rot_expr = f"{rot}.inverse()"

        pv = f"{volume_name}PV{suffix}"

        return code + (
            f"auto {pv} = new G4PVPlacement(\n"
            f"    G4Transform3D({rot_expr}, {pos}),\n"
            f"    {volume_name}LV,\n"
            f'    "{pv}",\n'
            f"    {mother},\n"
            f"    false, // pMany\n"
            f"    {copy_no}, // Copy number\n"
            f"    {check_overlap(data, context)} // Check overlaps\n"
            ");\n\n"
        )

    # ----------------------------------------------------------
    # 索引式放置：position / rotation 至少一个为字符串
    # ----------------------------------------------------------
    def indexed_group(data, suffix, context):

        pv_pos = data.get("position")
        pv_rot = data.get("rotation")

        pos_var = isinstance(pv_pos, str)
        rot_var = isinstance(pv_rot, str)

        if not (pos_var or rot_var):
            raise ValueError(f"{context}: indexed placement needs position or rotation as a string.")

        if "copynumber" not in data:
            raise ValueError(f"{context}: indexed placement requires copynumber.")

        c0, cs, i0, ins, count = _parse_indexed_copynumber(data["copynumber"], context)

        if pos_var:
            pv_pos = variable(pv_pos, "position", context)
        else:
            pv_pos = _position_expr(pv_pos, context)

        if rot_var:
            pv_rot = variable(pv_rot, "rotation", context)
        else:
            ops = _rotation_ops(pv_rot, context)

        tag = f"{volume_name}_{suffix or 'top'}"  #

        loop_i, data_i, copy_i = (f"yml2cc_{tag}_{s}" for s in ("i", "index", "copy"))

        code = "{\n"

        # 固定位置只构造一次
        if not pos_var:
            code += (f"    const G4ThreeVector yml2cc_{tag}_position = {pv_pos};\n")

        # 固定旋转只构造一次
        if not rot_var and ops:
            rot_name = f"yml2cc_{tag}_rotation"
            code += f"    G4RotationMatrix {rot_name};\n"

            for axis, angle in ops:
                code += (f"    {rot_name}.rotate{axis.upper()}({angle});\n")

        code += (
            f"    for (G4int {loop_i} = 0; "
            f"{loop_i} < {count}; ++{loop_i}) {{\n"

            f"        const G4int {data_i} = "
            f"{i0} + {loop_i} * ({ins});\n"

            f"        const G4int {copy_i} = "
            f"{c0} + {loop_i} * ({cs});\n"
        )

        pos_expr = (
            f"({pv_pos})[{data_i}]"
            if pos_var
            else f"yml2cc_{tag}_position"
        )

        if rot_var:
            rot_expr = f"({pv_rot})[{data_i}].inverse()"
        elif ops:
            rot_expr = f"{rot_name}.inverse()"
        else:
            rot_expr = "G4RotationMatrix()"

        code += (
            f"        new G4PVPlacement(\n"
            f"            G4Transform3D({rot_expr}, {pos_expr}),\n"
            f"            {volume_name}LV,\n"
            f'            "{volume_name}PV",\n'
            f"            {mother},\n"
            f"            false, // pMany\n"
            f"            {copy_i}, // Copy number\n"
            f"            {check_overlap(data, context, data_index=data_i)} // Check overlaps\n"
            "        );\n"
            "    }\n"
            "}\n\n"
        )

        return code

    # ----------------------------------------------------------
    # 世界体积不允许多次放置
    # ----------------------------------------------------------
    if parent_logical_volume is None and (
        "placements" in volume_data
        or "copynumber" in volume_data
        or is_indexed(volume_data)
    ):
        raise ValueError("World volume must use a single placement.")

    # ----------------------------------------------------------
    # 模式1：显式 placements，允许混合两种放置形式
    # ----------------------------------------------------------
    if "placements" in volume_data:

        placements = volume_data["placements"]

        if not isinstance(placements, list) or not placements:
            raise ValueError(f"{volume_name}: placements must be a non-empty list.")

        if "copynumber" in volume_data:
            raise ValueError(f"{volume_name}: top-level copynumber conflicts with placements.")

        code = ""

        for i, item in enumerate(placements):  # 对于每个 placement 中的项目

            context = f"{volume_name}.placements[{i}]"  # 上下文设置为当前 placement

            if not isinstance(item, dict) or "copynumber" not in item:
                raise ValueError(f"{context}: each item must be a mapping with copynumber.")

            if is_indexed(item):  # 如果这一项是索引式放置的
                code += indexed_group(item, str(i), context)

            else:  # 否则是单次放置的
                n = item["copynumber"]
                if type(n) is not int or not (0 <= n <= 2**31 - 1):
                    raise ValueError(f"{context}: literal copynumber must be a non-negative G4int.")
                code += single(item, str(i), n, context)

        return code

    # ----------------------------------------------------------
    # 模式2：体积直接定义索引式放置
    # ----------------------------------------------------------
    if is_indexed(volume_data):
        return indexed_group(volume_data, "", volume_name)

    if "copynumber" in volume_data:
        raise ValueError(
            f"{volume_name}: top-level copynumber requires indexed position or rotation."
        )

    # ----------------------------------------------------------
    # 模式3：普通单次放置
    # ----------------------------------------------------------
    return single(volume_data, "", 0, volume_name)





def parse_shape(shape_name: str, shape_data: dict, includes: set, stl_files: set):
    '''
    针对体积的形状部分，生成相应的代码，并将需要包含的头文件添加到includes中，将需要使用到的STL文件添加到stl_files中。
    已支持G4内置的形状
    stl文件定义的形状
    以及形状的布尔运算。
    '''
    main_code = ''
    if 'shape' in shape_data:  # 这个volume需要有一个形状。如果没有形状的话，就无法定义这个volume了，需要报错
        shape = shape_data['shape']

    # 情况1：如果是G4已有的形状，那么直接按照G4官方文档来生成代码，并在includes中添加相应的头文件
    if shape in ['G4Box', 'G4Tubs', 'G4CutTubs', 'G4Cons', 'G4Para', 'G4Trd', 'G4Sphere',
                  'G4Trap', 'G4Orb', 'G4Torus', 'G4Polycone', 'G4GenericPolycone',
                  'G4Polyhedra', 'G4EllipticalTube', 'G4Ellipsoid', 'G4EllipticalCone',
                  'G4Hype', 'G4Tet', 'G4ExtrudedSolid', 'G4TwistedBox', 'G4TwistedTrap',
                  'G4TwistedTrd', 'G4GenericTrap', 'G4TwistedTubs']:
        includes.add(shape)  # 需要在includes中添加相应的头文件
        if 'parameters' not in shape_data:
            raise ValueError(f"Volume {shape_name} does not have a valid shape parameters set.")
        else:
            main_code += f"auto {shape_name}SV = new {shape}(\"{shape_name}\", {shape_data['parameters']}); // SV of {shape_name}\n\n"

        
    # 情况2：如果是自定义的形状，那么需要通过STL文件来定义，并在includes中添加CADMesh的头文件
    elif shape.lower() == 'stl':
        includes.add('CADMesh')
        if 'file' not in shape_data:
            raise ValueError(f"Volume {shape_name} is defined as STL but does not have an STL file specified.")
        stl_file = shape_data['file']
        stl_files.add(stl_file)  # 将这个STL文件（字符串）添加到stl_files中，以便后续检查这些STL文件是否存在
        # 生成代码
        main_code += f"auto {shape_name}Model = CADMesh::TessellatedMesh::FromSTL(\"./{Path(stl_file).name}\");\n"  # 加载STL文件
        if 'scale' in shape_data:
            main_code += f"{shape_name}Model->SetScale({shape_data['scale']});\n"  # 设置缩放比例
        else:
            main_code += f"{shape_name}Model->SetScale(1.0); // Default scale\n"  # 默认缩放比例为1.0
        if 'offset' in shape_data:
            main_code += f"{shape_name}Model->SetOffset({shape_data['offset'][0]}, {shape_data['offset'][1]}, {shape_data['offset'][2]});\n"  # 设置偏移
        else:
            main_code += f"{shape_name}Model->SetOffset(0.0, 0.0, 0.0); // Default offset\n"  # 默认偏移为(0, 0, 0)
        main_code += f"auto {shape_name}SV = {shape_name}Model->GetSolid(); // SV of {shape_name}\n\n"  # 获取G4VSolid对象

    # 情况3：如果是体积的布尔运算：
    elif shape.lower() in ['union', 'intersection', 'subtraction']:
        if ('subshape1' not in shape_data) or ('subshape2' not in shape_data):  # 如果缺少子形状1或者缺少子形状2，则不能成功定义
            raise ValueError(f"Volume {shape_name} has {shape.lower()} operation but does not have valid subshapes.")
        if ('name' not in shape_data['subshape1']) or ('name' not in shape_data['subshape2']):  # 如果子形状1或者缺少子形状2没有名字，也不能成功定义
            raise ValueError(f"Volume {shape_name} has {shape.lower()} operation but does not have valid subshapes.")
        # 首先定义子形状1,拿到{subshape1_name}SV
        main_code += parse_shape(shape_data['subshape1']['name'], shape_data['subshape1'], includes=includes, stl_files=stl_files)
        # 然后定义子形状2,拿到{subshape2_name}SV
        main_code += parse_shape(shape_data['subshape2']['name'], shape_data['subshape2'], includes=includes, stl_files=stl_files)
        # 然后处理相对位置和旋转
        if 'shape2position' in shape_data:  # 有相对位置
            main_code += f"auto {shape_data['subshape2']['name']}Position = G4ThreeVector({shape_data['shape2position'][0]}, {shape_data['shape2position'][1]}, {shape_data['shape2position'][2]});\n"
        else:
            main_code += f"auto {shape_data['subshape2']['name']}Position = G4ThreeVector();\n"

# 旧版的直接使用旋转矩阵的代码，可能在未来版本中删除
        # if 'shape2rotation' in shape_data:
        #     rotation_of_shape = shape_data['shape2rotation']
        #     main_code += f"auto {shape_data['subshape2']['name']}Rotation = new G4RotationMatrix();\n"
        #     for one_rotation in rotation_of_shape:  # 依次处理每个旋转，如果没有旋转的话，默认不旋转
        #         if 'x' in one_rotation:
        #             main_code += f"{shape_data['subshape2']['name']}Rotation->rotateX({one_rotation['x']});\n"
        #         if 'y' in one_rotation:
        #             main_code += f"{shape_data['subshape2']['name']}Rotation->rotateY({one_rotation['y']});\n"
        #         if 'z' in one_rotation:
        #             main_code += f"{shape_data['subshape2']['name']}Rotation->rotateZ({one_rotation['z']});\n"
        # else:
        #     main_code += f"auto {shape_data['subshape2']['name']}Rotation = new G4RotationMatrix();\n"

        # 使用 G4Transform3D 处理布尔几何体的旋转
        includes.add('G4Transform3D')
        rotation_name = f"{shape_data['subshape2']['name']}Rotation"
        # 默认构造单位旋转矩阵
        main_code += f"G4RotationMatrix {rotation_name};\n"
        # 如果没有指定旋转，则保持单位旋转矩阵
        for axis, angle in _rotation_ops(shape_data.get('shape2rotation', []),f"{shape_name}.shape2rotation"):
            main_code += f"{rotation_name}.rotate{axis.upper()}({angle});\n"

        # 最后添加组合的代码
        if shape.lower() == 'union':
            includes.add('G4UnionSolid')
            main_code += f"auto {shape_name}SV = new G4UnionSolid(\"{shape_name}\",\n"
        elif shape.lower() == 'intersection':
            includes.add('G4IntersectionSolid')
            main_code += f"auto {shape_name}SV = new G4IntersectionSolid(\"{shape_name}\",\n"
        elif shape.lower() == 'subtraction':
            includes.add('G4SubtractionSolid')
            main_code += f"auto {shape_name}SV = new G4SubtractionSolid(\"{shape_name}\",\n"
        main_code += f"                          {shape_data['subshape1']['name']}SV, {shape_data['subshape2']['name']}SV, \n"
        main_code += (
            f"                          G4Transform3D("
            f"{rotation_name}.inverse(), "
            f"{shape_data['subshape2']['name']}Position));\n\n"
        )

    else:  # 如果shape既不是G4内置的形状，也不是STL，那么就不支持这个形状，需要报错
        raise ValueError(f"Volume {shape_name} has an unsupported shape: {shape}")
    
    return main_code


def generate_code_for_one_volume(volume_name: str, volume_data: dict, parent_logical_volume: str = None,
                                 includes: set = None, stl_files: set = None,materials: dict = None,visual_attributes: dict = None,
                                 variables_code: str = None) -> str:
    '''
    生成一个体积的代码，并将其添加到main_code中。如果该体积有父逻辑体积，则在生成代码时考虑父逻辑体积。
    注意：
    1. 每个体积必须有一个唯一的名称，作为其在代码中的标识。
    2. 每个体积必须指定一个材料，可以是G4已有的材料，也可以是用户自定义的材料。如果是自定义的材料的话，需要有
    3. 每个体积必须指定一个形状，可以通过G4已有的形状来定义。这个时候需要在includes中添加相应的头文件，并需要包括参数列表。
       如果是自定义形状，需要通过STL文件来定义，并给出STL文件名。
    '''
    # 这一部分为材料收集器。用于收集在所有体积中使用到的材料，并在includes中添加相应的头文件。最后材料定义的代码会统一在main_code的前面生成。
    main_code_for_one_volume = f"//\n// Volume {volume_name} definition\n//\n"  # 开始这个体积定义
    if 'material' in volume_data:  # 这个volume需要有一个材料。如果没有材料的话，就无法定义这个volume了，需要报错
        material_of_volume = volume_data['material']
        if type(material_of_volume) == str:  # 字符串说明是G4内置材料
            materials[volume_name+'Mat'] = material_of_volume  # 将这个材料添加到materials中，key是volume_name+'Mat'（变量名），value是material_of_volume
            includes.add('G4NistManager')
        elif type(material_of_volume) == dict:  # 字典说明是用户自定义材料
            materials[volume_name+'Mat'] = material_of_volume  # 将这个材料添加到materials中，key是volume_name+'Mat'（变量名），value是material_of_volume
            includes.add('G4Material')  # 在includes中添加G4Material的头
    else:
        raise ValueError(f"Volume {volume_name} does not have a material specified.")
    



    if 'shape' in volume_data:  # 这个volume需要有一个形状。如果没有形状的话，就无法定义这个volume了，需要报错
        main_code_for_one_volume += parse_shape(volume_name, volume_data, includes=includes, stl_files=stl_files)
    else:
        raise ValueError(f"Volume {volume_name} does not have a shape specified.")


    # 生成逻辑体积的代码
    main_code_for_one_volume += f"auto {volume_name}LV = new G4LogicalVolume({volume_name}SV, {volume_name}Mat, \"{volume_name}LV\"); // LV of {volume_name}\n\n"


    # 生成物理体积的代码
    main_code_for_one_volume += generate_placement_code(
        volume_name=volume_name,
        volume_data=volume_data,
        parent_logical_volume=parent_logical_volume,
        includes=includes,
        variables_code=variables_code or "",
    )








    # 颜色和可见性设置的代码
    if 'color' in volume_data:  # 如果在体积详情中指定了color键，那么就生成设置颜色和可见性的代码，并在includes中添加相应的头文件
        includes.add('G4VisAttributes')
        includes.add('G4Colour')
        visual_attributes[volume_name+'LV'] = volume_data['color']  # 将这个颜色设置添加到visual_attributes中，key是volume_name的物理体积名，value是颜色的定义


    # 递归处理子体积，并将变量传递下去，以便在生成子体积的代码时能够正确地处理父体积的信息
    if 'subvolumes' in volume_data:
        subvolumes = volume_data['subvolumes']
        for subvolume_name, subvolume_data in subvolumes.items(): 
            main_code_for_one_volume += generate_code_for_one_volume(subvolume_name, subvolume_data,parent_logical_volume=volume_name, 
                                                     includes=includes,stl_files=stl_files,materials=materials,visual_attributes=visual_attributes,
                                                    variables_code=variables_code)
    return main_code_for_one_volume


_CONSTRUCT_DEFINITION = re.compile(
    r'\bDetectorConstruction\s*::\s*Construct\s*'
    r'\(\s*(?:void\s*)?\)\s*\{'
)  # 匹配 DetectorConstruction::Construct() 函数的定义，注意这里不匹配函数体，只匹配函数头和开括号


def _find_construct_body(source: str) -> tuple:
    """返回普通 Construct() 定义的花括号在原文中的位置。

    只识别显式定义，不展开宏或求值条件编译。
    没有唯一候选时拒绝修改。
    """
    logical, offsets = _splice_cpp_lines(source)
    masked = _mask_cpp_tokens(logical, mask_literals=True, source=source, offsets=offsets)

    # 记录条件编译指令的位置。
    # 如果目标函数体内部存在条件编译，就不能直接对所有分支配平括号。
    conditional_positions = {
        match.start()
        for match in re.finditer(
            r'(?m)^[^\S\r\n]*#\s*(?:if|ifdef|ifndef|elif|else|endif)\b',
            masked,
        )
    }

    # 预处理指令本身不能被当作函数定义或函数体中的括号。
    masked = re.sub(
        r'(?m)^[^\S\r\n]*#[^\r\n]*',
        lambda match: ' ' * len(match.group()),
        masked,
    )

    definitions = list(_CONSTRUCT_DEFINITION.finditer(masked))  # 找到所有 DetectorConstruction::Construct() 函数的定义

    if not definitions:  # 没找到的话，报错
        raise ValueError(
            "Could not find an explicit DetectorConstruction::Construct() "
            "definition in old code."
        )

    if len(definitions) != 1:  # 如果找到多个的话，也报错
        raise ValueError(
            "Found multiple DetectorConstruction::Construct() definitions; "
            "refusing to replace an ambiguous function body."
        )

    opening = definitions[0].end() - 1  # 找到开括号的位置
    depth = 0

    for index in range(opening, len(masked)):
        if index in conditional_positions:  # 如果在函数体内遇到条件编译指令，就报错
            raise ValueError(
                "Conditional preprocessing inside "
                "DetectorConstruction::Construct() is not supported; "
                "refusing to guess the function boundary."
            )

        if masked[index] == '{':
            depth += 1
        elif masked[index] == '}':
            depth -= 1
            if depth == 0:  # 如果找到了匹配的闭括号，就返回开括号和闭括号的位置
                return offsets[opening], offsets[index]

    raise ValueError(
        "Could not find closing brace of DetectorConstruction::Construct()."
    )


def renew_construct_code(
    old_code: str,
    new_includes,
    new_construct_code: str,
):
    """补充头文件，并仅替换唯一的 Construct() 函数体。"""
    if isinstance(new_includes, set):
        new_includes = collect_include_tokens(new_includes, [])
    else:
        new_includes = [normalize_include(value) for value in new_includes]

    final_code = merge_construct_includes(old_code, new_includes)  # 生成最终代码的头文件部分
    open_brace_pos, close_brace_pos = _find_construct_body(final_code)
    return (  # 返回从开括号到闭括号之间的代码替换为新的构建代码，并保留原来的头文件和其他代码
        final_code[:open_brace_pos + 1]
        + '\n\n'
        + new_construct_code
        + final_code[close_brace_pos:]
    )


# 生成总的代码
def generate_code_all(construct_file: str, construction_only: bool = False):

    with open(construct_file, 'r', encoding='utf-8') as f:  # 读取探测器构建文件
        construct = yaml.safe_load(f)
    extra_includes = parse_extra_includes(construct)  # 解析额外的头文件列表，并规范化，留作备用
    print("Construct file loaded successfully.")

    # 初始化各种变量
    includes = {'DetectorConstruction', 'G4Material', 'G4NistManager', 'G4LogicalVolume', 'G4PVPlacement', 'G4SystemOfUnits', 'G4ThreeVector', 'G4RotationMatrix', 'G4VisAttributes'}  # 需要在生成的代码中包含的头文件，初始时直接包含一些常用的头文件
    materials = {}  # 体积使用到的材料，key是变量名，value是材料的定义（字符串说明是G4内置材料，字典说明是用户自定义材料）。这个字典会在生成代码时被更新，并且在main_code的前面生成相应的材料定义代码
    visual_attributes = {}  # 体积使用到的颜色和可见性设置，key是变量名，value是颜色的定义。这个字典会在生成代码时被更新，并且在main_code的后面生成相应的颜色和可见性设置代码
    main_code = ""  # 承载主代码
    stl_files = set()  # 用于收集在所有体积中使用到的STL文件


    # 新建工程文件夹，并在里面创建src文件夹和include文件夹
    project_folder = Path(construct_file).parent / (construct['projectname'] if construct['projectname'] else 'TestProject')
    project_folder.mkdir(exist_ok=True)
    src_folder = project_folder / 'src'
    include_folder = project_folder / 'include'
    src_folder.mkdir(exist_ok=True)
    include_folder.mkdir(exist_ok=True)


    # 生成变量区的代码
    variables_code = '''
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83

'''
    if 'variables' in construct:
        raw_variables = construct['variables']
        if isinstance(raw_variables, str):  # 多行文本写法：整段原样写入变量区，不逐行处理
            text = raw_variables.strip('\n')
            if text.strip():
                variables_code += text + '\n\n'
        elif raw_variables is not None and not isinstance(raw_variables, list):
            raise ValueError("Top-level 'variables' must be a list of C++ statements or a multi-line string.")
        else:
            for variable in raw_variables or []:
                # 假设变量区每一行都是一句合理的 C++ 代码，并正确添加了分号
                line = str(variable).strip()
                if not line: continue
                if ';' not in line:
                    print(f"Warning: Variable line '{line}' does not contain a semicolon. Please check if it is a valid C++ statement.")
                variables_code += line + '\n'

            # 变量之间以及与结束标记之间留一个空行，便于阅读
            if raw_variables:
                variables_code += '\n'

    # 变量区结束标记
    variables_code += '// YML2CC END VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83\n\n'


    # 生成主代码，并收集需要自动收集的头文件，材料定义，颜色和可见性设置。变量区代码也传递进去，用于生成PV时检查。
    if 'world' in construct:
        main_code = generate_code_for_one_volume('world', construct['world'], includes=includes,stl_files=stl_files,
                                                 materials=materials,visual_attributes=visual_attributes,variables_code=variables_code)
    else:
        raise ValueError("The construct does not have a world volume defined.")


    # 生成材料定义的代码
    materials_code = "//\n// Materials definition\n//\n"
    materials_code += "G4NistManager* nist = G4NistManager::Instance();\n"
    materials_code += "G4bool isotopes = false;\n\n"  # TODO：目前默认不支持同位素
    for material_var, material_def in materials.items():
        if type(material_def) == str:  # G4内置材料
            materials_code += f"G4Material* {material_var} = nist->FindOrBuildMaterial(\"{material_def}\");\n"
        elif type(material_def) == dict:  # 用户自定义材料
            materials_code += f"G4Material* {material_var} = new G4Material(\"{material_def['name']}\", {material_def['density']}, {len(material_def['components'])});\n"
            for component in material_def['components']:
                materials_code += f"{material_var}->AddElement(nist->FindOrBuildElement(\"{component['element']}\", isotopes), {component['fraction']});\n"
    materials_code += "\n\n"

    # 生成颜色和可见性设置的代码
    visual_attributes_code = "//\n// Visual attributes definition\n//\n"
    for volume_var, color_def in visual_attributes.items():
        if volume_var == 'worldLV':  # 世界体积默认不可见
            visual_attributes_code += f"worldLV->SetVisAttributes(G4VisAttributes::GetInvisible()); // Set visibility of worldLV\n"
        if type(color_def) == list:  # RGBA颜色定义
            visual_attributes_code += f"{volume_var}->SetVisAttributes(G4VisAttributes(G4Color({color_def[0]}, {color_def[1]}, {color_def[2]}, {color_def[3]})));\n"
        elif type(color_def) == str:  # 内置颜色定义
            visual_attributes_code += f"{volume_var}->SetVisAttributes(G4VisAttributes(G4Color::{color_def}()));\n"

    # 添加额外的头文件，并生成最终的 #include 代码块
    include_tokens = collect_include_tokens(includes, extra_includes)  # 收集需要包含的头文件，并生成规范化的 #include 形式的列表

    before_return_code = '''\n
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755

'''
    if 'beforereturn' in construct and isinstance(construct['beforereturn'], str):  # 添加返回前的代码。
        before_return_code += construct['beforereturn'] + '\n'

    # 变量区结束标记
    before_return_code += '// YML2CC END BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755\n\n'

  
    if not construction_only:  # 如果不是只生成构建代码，那么就生成完整的DetectorConstruction.cc文件
        includes_code = render_includes(include_tokens)  # 生成最终的 #include 代码块
    # 生成最终的DetectorConstruction.cc文件
    # 首先是license部分
        final_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file DetectorConstruction.cc
/// \\brief Implementation of the {construct['namespace'] if construct['namespace'] else 'G4'}::DetectorConstruction class
/// \\author Generated by yml2cc.py based on construct.yml

"""

        final_code += includes_code + "\n\n"  # 添加头文件
        final_code += "namespace " + (construct['namespace'] if construct['namespace'] else 'G4') + " {\n\n"  # 添加命名空间
        final_code += "G4VPhysicalVolume*  DetectorConstruction::Construct() {\n\n"  # 添加Construct函数的定义
        final_code += variables_code  # 添加变量定义的代码
        final_code += materials_code  # 添加材料定义的代码
        final_code += main_code  # 添加主代码
        final_code += visual_attributes_code  # 添加颜色和可见性设置的代码
        final_code += before_return_code  # 添加返回前的代码段
        final_code += "    return worldPV;  // always return the world physical volume\n"  # 返回世界体积的物理体积指针
        final_code += "    }\n\n"  # 结束Construct函数
        final_code += "} // namespace " + (construct['namespace'] if construct['namespace'] else 'G4') + "\n"  # 结束命名空间

    else:  # 如果只重新构建几何，则用 renew_construct_code 函数来更新旧的DetectorConstruction.cc文件
        # 新的构建代码是变量区 + 材料定义 + 主代码 + 颜色和可见性设置 + 返回世界体积的物理体积指针
        new_construct_code = variables_code + materials_code + main_code + visual_attributes_code + before_return_code +"    return worldPV;  // always return the world physical volume\n"
        with open(src_folder / 'DetectorConstruction.cc', 'r') as f:
            old_code = f.read()  # 读取旧的DetectorConstruction.cc文件
        final_code = renew_construct_code(old_code, include_tokens, new_construct_code)

    with open(src_folder / 'DetectorConstruction.cc', 'w') as f:
        f.write(final_code)


























    # 生成项目的其他部分(一个可以运行，发射粒子及可视化的基本部分)
    # DetectorConstruction.hh
    DetectorConstruction_hh_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file DetectorConstruction.hh
/// \\brief Definition of the {construct['namespace'] if construct['namespace'] else 'G4'}::DetectorConstruction class

#ifndef {construct['namespace'].upper() + 'DETECTORCONSTRUCTION_H' if construct['namespace'] else 'G4DETECTORCONSTRUCTION_H'}
#define {construct['namespace'].upper() + 'DETECTORCONSTRUCTION_H' if construct['namespace'] else 'G4DETECTORCONSTRUCTION_H'} 1

#include "G4VUserDetectorConstruction.hh"
#include "G4Threading.hh"
#include "globals.hh"

class G4VPhysicalVolume;  // 声明用到的Volume
class G4LogicalVolume;
class G4Material;

namespace {construct['namespace'] if construct['namespace'] else 'G4'} 
"""

    DetectorConstruction_hh_code += """
{

	class DetectorConstruction : public G4VUserDetectorConstruction
	{
	public:
		DetectorConstruction() = default;
		~DetectorConstruction() override = default;

	public:
		G4VPhysicalVolume* Construct() override;

	private:
		G4bool fCheckOverlaps = true;  // option to activate checking of volumes overlaps
	};
}
#endif
"""
    if not construction_only:
        with open(include_folder / 'DetectorConstruction.hh', 'w') as f:
            f.write(DetectorConstruction_hh_code)




    # ActionInitialization.hh
    ActionInitialization_hh_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file ActionInitialization.hh
/// \\brief Definition of the {construct['namespace'] if construct['namespace'] else 'G4'}::ActionInitialization class

#ifndef {construct['namespace'].upper() + 'ACTIONINITIALIZATION_H' if construct['namespace'] else 'G4ACTIONINITIALIZATION_H'}
#define {construct['namespace'].upper() + 'ACTIONINITIALIZATION_H' if construct['namespace'] else 'G4ACTIONINITIALIZATION_H'} 1

#include "G4VUserActionInitialization.hh"

namespace {construct['namespace'] if construct['namespace'] else 'G4'}
"""

    ActionInitialization_hh_code += """
{

    /// Action initialization class.

    class ActionInitialization : public G4VUserActionInitialization
    {
    public:
        ActionInitialization() = default;
        ~ActionInitialization() override = default;

        void BuildForMaster() const override;
        void Build() const override;
    };

    
}  """

    ActionInitialization_hh_code += f"""// namespace {construct['namespace'] if construct['namespace'] else 'G4'}

#endif
"""

    if not construction_only:
        with open(include_folder / 'ActionInitialization.hh', 'w') as f:
            f.write(ActionInitialization_hh_code)












# ActionInitialization.cc
    ActionInitialization_cc_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file ActionInitialization.cc
/// \\brief Implementation of the {construct['namespace'] if construct['namespace'] else 'G4'}::ActionInitialization class

#include "ActionInitialization.hh"
#include "PrimaryGeneratorAction.hh"

namespace {construct['namespace'] if construct['namespace'] else 'G4'}
"""
    ActionInitialization_cc_code += """
{

	// -------------------------------------------------------------------

	void ActionInitialization::BuildForMaster() const
	{
		return;  
        /* No actions are needed for the master thread in this example
           since we are not using any run action or event action that 
           needs to be executed in the master thread. If you have actions 
           that need to be executed in the master thread, you can create 
           them here and set them using SetUserAction.*/
	}

	// -------------------------------------------------------------------

	void ActionInitialization::Build() const
	{
		SetUserAction(new PrimaryGeneratorAction);
	}

	// -------------------------------------------------------------------


}"""

    ActionInitialization_cc_code += f"// namespace {construct['namespace'] if construct['namespace'] else 'G4'}\n"

    if not construction_only:
        with open(src_folder / 'ActionInitialization.cc', 'w') as f:
            f.write(ActionInitialization_cc_code)











    primary_generator_action_hh_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file PrimaryGeneratorAction.hh
/// \\brief Definition of the {construct['namespace'] if construct['namespace'] else 'G4'}::PrimaryGeneratorAction class

#ifndef {construct['namespace'].upper() + 'PrimaryGeneratorAction_h' if construct['namespace'] else 'G4PrimaryGeneratorAction_h'}
#define {construct['namespace'].upper() + 'PrimaryGeneratorAction_h' if construct['namespace'] else 'G4PrimaryGeneratorAction_h'} 1

#include "G4VUserPrimaryGeneratorAction.hh"
#include "G4GeneralParticleSource.hh"
#include "G4ParticleTable.hh"

class G4Event;

namespace {construct['namespace'] if construct['namespace'] else 'G4'}
"""
    primary_generator_action_hh_code += """
{

class PrimaryGeneratorAction : public G4VUserPrimaryGeneratorAction
{
public:
    PrimaryGeneratorAction();
    ~PrimaryGeneratorAction() override;

    void GeneratePrimaries(G4Event* event) override;

    G4GeneralParticleSource* GetParticleSource() { return fParticleSource; }

private:
    G4GeneralParticleSource* fParticleSource;
};

}

#endif
"""

    primary_generator_action_hh_code += f"// namespace {construct['namespace'] if construct['namespace'] else 'G4'}\n"

    if not construction_only:
        with open(include_folder / 'PrimaryGeneratorAction.hh', 'w') as f:
            f.write(primary_generator_action_hh_code)








    primary_generator_action_cc_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file PrimaryGeneratorAction.cc
/// \\brief Implementation of the {construct['namespace'] if construct['namespace'] else 'G4'}::PrimaryGeneratorAction class

#include "PrimaryGeneratorAction.hh"
#include "G4Event.hh"
#include "G4GeneralParticleSource.hh"
#include "G4Neutron.hh"

namespace {construct['namespace'] if construct['namespace'] else 'G4'}
"""

    primary_generator_action_cc_code += """
{

    PrimaryGeneratorAction::PrimaryGeneratorAction()
    {
        fParticleSource = new G4GeneralParticleSource();
        fParticleSource->SetParticleDefinition(G4Neutron::Definition());
        fParticleSource->GetCurrentSource()->GetAngDist()->SetAngDistType("iso");

        fParticleSource->SetParticlePosition(G4ThreeVector(0, 0, 0));  // Default position at the origin

    }


    PrimaryGeneratorAction::~PrimaryGeneratorAction()
    {
        delete fParticleSource;
    }


    void PrimaryGeneratorAction::GeneratePrimaries(G4Event* event)
    {
        fParticleSource->GeneratePrimaryVertex(event);
    }

}"""

    primary_generator_action_cc_code += f"// namespace {construct['namespace'] if construct['namespace'] else 'G4'}\n"

    if not construction_only:
        with open(src_folder / 'PrimaryGeneratorAction.cc', 'w') as f:
            f.write(primary_generator_action_cc_code)



















    # main.cc
    main_cc_code = f"""//
// ********************************************************************
// * License and Disclaimer                                           *
// *                                                                  *
// * The  Geant4 software  is  copyright of the Copyright Holders  of *
// * the Geant4 Collaboration.  It is provided  under  the terms  and *
// * conditions of the Geant4 Software License,  included in the file *
// * LICENSE and available at  http://cern.ch/geant4/license .  These *
// * include a list of copyright holders.                             *
// *                                                                  *
// * Neither the authors of this software system, nor their employing *
// * institutes,nor the agencies providing financial support for this *
// * work  make  any representation or  warranty, express or implied, *
// * regarding  this  software system or assume any liability for its *
// * use.  Please see the license in the file  LICENSE  and URL above *
// * for the full disclaimer and the limitation of liability.         *
// *                                                                  *
// * This  code  implementation is the result of  the  scientific and *
// * technical work of the GEANT4 collaboration.                      *
// * By using,  copying,  modifying or  distributing the software (or *
// * any work based  on the software)  you  agree  to acknowledge its *
// * use  in  resulting  scientific  publications,  and indicate your *
// * acceptance of all terms of the Geant4 Software license.          *
// ********************************************************************
//
//
/// \\file main.cc


#include "ActionInitialization.hh"
#include "DetectorConstruction.hh"
#include "FTFP_BERT.hh"
#include "G4RunManagerFactory.hh"
#include "G4UIExecutive.hh"
#include "G4UImanager.hh"
#include "G4VisExecutive.hh"


// -------------------------------------------------------------------

int main(int argc, char** argv)
"""

    main_cc_code += """
{
    // Detect interactive mode (if no arguments) and define UI session
    G4UIExecutive* ui = nullptr;
    if (argc == 1) {
        ui = new G4UIExecutive(argc, argv);
    }

    // Construct the default run manager
    auto* runManager = G4RunManagerFactory::CreateRunManager(G4RunManagerType::Default);
    runManager->SetVerboseLevel(1);

    // Set mandatory initialization classes
"""
    main_cc_code += f"""
    auto* detConstruction = new {construct['namespace'] if construct['namespace'] else 'G4'}::DetectorConstruction();
    runManager->SetUserInitialization(detConstruction);
    runManager->SetUserInitialization(new FTFP_BERT);
    runManager->SetUserInitialization(new {construct['namespace'] if construct['namespace'] else 'G4'}::ActionInitialization());

    // Initialize visualization
    G4VisManager* visManager = new G4VisExecutive(argc, argv);
    visManager->Initialize();
    G4cout << "visManager Initialized." << G4endl;
    // Start interactive session
"""
    main_cc_code += """
    // Get the pointer to the User Interface manager
    auto UImanager = G4UImanager::GetUIpointer();

    // Process macro or start UI session
    if (!ui) {
        // batch mode
        G4String command = "/control/execute ";
        G4String fileName = argv[1];
        UImanager->ApplyCommand(command + fileName);
    }
    else {
        // interactive mode
        G4cout << "UImanager Ready To Apply init_vis.mac." << G4endl;
        UImanager->ApplyCommand("/control/execute init_vis.mac");
        G4cout << "UImanager finished Applying init_vis.mac." << G4endl;
        if (ui->IsGUI()) {
            UImanager->ApplyCommand("/control/execute gui.mac");
        }
        ui->SessionStart();
        delete ui;
    }

    delete visManager;
    delete runManager;
    return 0;
}
"""

    if not construction_only:
        with open(project_folder / 'main.cc', 'w') as f:
            f.write(main_cc_code)



    # 生成vis.mac
    vis_mac_code = f"""#----------------------------------------------------------------------------
# Macro file for the visualization setting for the initialization phase 
# of the {construct['projectname'] if construct['projectname'] else 'TestProject'} when running in interactive mode
#

# Open a viewer
/vis/open
# This opens the default viewer - see examples/basic/B1/vis.mac for a
# more comprehensive overview of options. Also the documentation.
#
# Disable auto refresh and quieten vis messages whilst scene and
# trajectories are established:
/vis/viewer/set/autoRefresh false
/vis/verbose errors
#
# Draw geometry:
/vis/drawVolume
/vis/scene/add/axes 0 0 0 1 m
/vis/viewer/set/style surface
#
# Draw smooth trajectories at end of event, showing trajectory points
# as markers 2 pixels wide:
/vis/scene/add/trajectories smooth
/vis/modeling/trajectories/create/drawByCharge
/vis/modeling/trajectories/drawByCharge-0/default/setDrawStepPts true
/vis/modeling/trajectories/drawByCharge-0/default/setStepPtsSize 1
# (if too many tracks cause core dump => /tracking/storeTrajectory 0)
#
# Draw hits at end of event:
#/vis/scene/add/hits
#
# To superimpose all of the events from a given run:
/vis/scene/endOfEventAction accumulate
#
# Re-establish auto refreshing and verbosity:
/vis/viewer/set/autoRefresh true
/vis/verbose warnings
#
# For file-based drivers, use this to create an empty detector view:
#/vis/viewer/flush
"""
    if not construction_only:
        with open(project_folder / 'vis.mac', 'w') as f:
            f.write(vis_mac_code)


    # 生成init_vis.mac
    init_vis_mac_code = f"""#----------------------------------------------------------------------------
# Macro file for the initialization of the {construct['projectname'] if construct['projectname'] else 'TestProject'} when running in interactive mode
# in interactive session
#
# Set some default verbose
#
/control/verbose 2
/control/saveHistory
/run/verbose 2
#
# Change the default number of threads (in multi-threaded mode)
#/run/numberOfThreads 4
#
# Initialize kernel
/run/initialize
#
# Visualization setting
/control/execute vis.mac
"""

    if not construction_only:
        with open(project_folder / 'init_vis.mac', 'w') as f:
            f.write(init_vis_mac_code)


    # 生成gui.mac
    gui_mac_code = f"""#----------------------------------------------------------------------------
#
# This file permits to customize, with commands,
# the menu bar of the G4UIXm, G4UIQt, G4UIWin32 sessions.
# It has no effect with G4UIterminal.
#
# File menu :
/gui/addMenu file File
/gui/addButton file Quit exit
#
# Run menu :
/gui/addMenu run Run
/gui/addButton run "beamOn 1" "/run/beamOn 1"
/gui/addButton run run1 "/control/execute run1.mac"
#
# Gun menu :
/gui/addMenu gun Gun
/gui/addButton gun "50 MeV"  "/gun/energy 50 MeV"
/gui/addButton gun "1 GeV"   "/gun/energy 1 GeV"
/gui/addButton gun "10 GeV"  "/gun/energy 10 GeV"
/gui/addButton gun "e-"      "/gun/particle e-"
/gui/addButton gun "pi0"     "/gun/particle pi0"
/gui/addButton gun "pi+"     "/gun/particle pi+"
/gui/addButton gun "neutron" "/gun/particle neutron"
/gui/addButton gun "proton"  "/gun/particle proton"
#
# Viewer menu :
/gui/addMenu viewer Viewer
/gui/addButton viewer "Set style surface" "/vis/viewer/set/style surface"
/gui/addButton viewer "Set style wireframe" "/vis/viewer/set/style wireframe"
/gui/addButton viewer "Refresh viewer" "/vis/viewer/refresh"
/gui/addButton viewer "Update viewer (interaction or end-of-file)" "/vis/viewer/update"
/gui/addButton viewer "Flush viewer (= refresh + update)" "/vis/viewer/flush"
/gui/addButton viewer "Update scene" "/vis/scene/notifyHandlers"
#
# To limit the output flow in the "dump" widget :
/run/printProgress 100
#
"""

    if not construction_only:
        with open(project_folder / 'gui.mac', 'w') as f:
            f.write(gui_mac_code)

















    # CADMesh
    cad_mesh = r"""
// The MIT License (MIT)
//
// Copyright (c) 2011-2020 Christopher M. Poole <mail@christopherpoole.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
// THE SOFTWARE.

// CADMESH - Load CAD files into Geant4 quickly and easily.
//
// Read all about it at: https://github.com/christopherpoole/CADMesh
//
// Basic usage:
//
//     #include "CADMesh.hh" // This file.
//     ...
//     auto mesh = CADMesh::TessellatedMesh::FromSTL("mesh.stl");
//     G4VSolid* solid = mesh->GetSolid();
//     ...
//

// !! THIS FILE HAS BEEN AUTOMATICALLY GENERATED. DON'T EDIT IT DIRECTLY. !!

#pragma once

class BuiltInReader;
class CADMeshTemplate;
class Mesh;
class STLReader;
class ASSIMPReader;
class PLYReader;
class FileTypes;
class OBJReader;
class Exceptions;
class TetrahedralMesh;
class Reader;
class Lexer;
class LexerMacros;
class TessellatedMesh;

#include "G4String.hh"

#include <algorithm>
#include <map>

namespace CADMesh {

namespace File {

enum Type {
  Unknown,
  PLY,
  STL,
  DAE,
  OBJ,
  TET,
  OFF,
};

static std::map<Type, G4String> Extension = {
    {Unknown, "unknown"}, {PLY, "ply"}, {STL, "stl"}, {DAE, "dae"},
    {OBJ, "obj"},         {TET, "tet"}, {OFF, "off"}};

static std::map<Type, G4String> TypeString = {
    {Unknown, "UNKNOWN"}, {PLY, "PLY"}, {STL, "STL"}, {DAE, "DAE"},
    {OBJ, "OBJ"},         {TET, "TET"}, {OFF, "OFF"}};

static std::map<Type, G4String> TypeName = {
    {Unknown, "Unknown File Format"}, {PLY, "Stanford Triangle Format (PLY)"},
    {STL, "Stereolithography (STL)"}, {DAE, "COLLADA (DAE)"},
    {OBJ, "Wavefront (OBJ)"},         {TET, "TetGet (TET)"},
    {OFF, "Object File Format (OFF)"}};

Type TypeFromExtension(G4String extension);
Type TypeFromName(G4String name);
}
}

#include "G4ThreeVector.hh"
#include "G4TriangularFacet.hh"

#include <memory>
#include <vector>

namespace CADMesh {

typedef std::vector<G4ThreeVector> Points;
typedef std::vector<G4TriangularFacet *> Triangles;

class Mesh {
public:
  Mesh(Points points, Triangles triangles, G4String name = "");

  static std::shared_ptr<Mesh> New(Points points, Triangles triangles,
                                   G4String name = "");

  static std::shared_ptr<Mesh> New(Triangles triangles, G4String name = "");

  static std::shared_ptr<Mesh> New(std::shared_ptr<Mesh> mesh,
                                   G4String name = "");

public:
  G4String GetName();
  Points GetPoints();
  Triangles GetTriangles();

  G4bool IsValidForNavigation();

private:
  G4String name_ = "";

  Points points_;
  Triangles triangles_;
};

typedef std::vector<std::shared_ptr<Mesh>> Meshes;
}

namespace CADMesh {

namespace File {

class Reader {
public:
  Reader(G4String reader_name);
  ~Reader();

  virtual G4bool Read(G4String filepath) = 0;
  virtual G4bool CanRead(Type file_type) = 0;

public:
  G4String GetName();

  std::shared_ptr<Mesh> GetMesh();
  std::shared_ptr<Mesh> GetMesh(size_t index);
  std::shared_ptr<Mesh> GetMesh(G4String name, G4bool exact = true);

  size_t GetNumberOfMeshes();

  Meshes GetMeshes();

protected:
  size_t AddMesh(std::shared_ptr<Mesh> mesh);
  void SetMeshes(Meshes meshs);

private:
  Meshes meshes_;

  G4String name_ = "";
};
}
}

#include <iostream>
#include <string>

namespace CADMesh {

namespace File {

struct Token {
  std::string name;

  bool operator==(Token other) { return name == other.name; };
  bool operator!=(Token other) { return name != other.name; };
};

static Token ErrorToken{"ErrorToken"};
static Token EnfOfFileToken{"EndOfFileToken"};

static Token ParentToken{"Parent"};
static Token WordToken{"Word"};
static Token NumberToken{"Number"};
static Token ThreeVectorToken{"ThreeVector"};
static Token VertexToken{"Vertex"};
static Token VerticesToken{"Vertices"};
static Token FacetToken{"Facet"};
static Token LineToken{"Line"};
static Token NormalToken{"Normal"};
static Token TextureToken{"Texture"};
static Token SolidToken{"Solid"};
static Token ObjectToken{"Object"};
static Token CommentToken{"Comment"};
static Token BlankLineToken{"BlankLine"};

struct Item {
  Token token;

  size_t position;
  size_t line;

  std::string value;
  std::string error;

  Item *parent;

  std::vector<Item> children;
};

typedef std::vector<Item> Items;
typedef Items::iterator ItemsIterator;

class Lexer;

struct State {
  virtual State *operator()(Lexer *) const = 0;
};

struct __FinalState : public State {
  State *operator()(Lexer *) const { return nullptr; }
};

class Lexer {
public:
  Lexer(std::string filepath, State *initial_state = nullptr);

public:
  std::string String();

  void Run(State *initial_state, size_t lines = 0);
  Items GetItems();

  void Backup();
  void BackupTo(int position);

  std::string Next();
  std::string Peek();

  void Skip();

  Item *ThisIsA(Token token, std::string error = "");
  Item *StartOfA(Token token, std::string error = "");
  Item *EndOfA(Token token, std::string error = "");
  Item *MaybeEndOfA(Token token, std::string error = "");

  bool OneOf(std::string possibles);
  bool ManyOf(std::string possibles);
  bool Until(std::string match);
  bool MatchExactly(std::string match);

  bool OneDigit();
  bool ManyDigits();

  bool OneLetter();
  bool ManyLetters();

  bool ManyCharacters();

  bool Integer();
  bool Float();
  bool Number();

  bool SkipWhiteSpace();
  bool SkipLineBreak();
  bool SkipLineBreaks();
  bool SkipLine();

  State *Error(std::string message);
  State *LastError();

  bool TestState(State *state);

  bool IsDryRun();

  void PrintMessage(std::string name, std::string message);
  void PrintItem(Item item);

  size_t LineNumber();

private:
  State *state_;

  Item *parent_item_ = nullptr;
  Items items_;

  std::string input_;

  size_t position_ = 0;
  size_t start_ = 0;
  size_t width_ = 1;
  size_t line_ = 1;
  size_t end_line_ = 0;

  bool dry_run_ = false;

  int depth_ = 0;

  std::string last_error_ = "";
};
}
}

#ifdef USE_CADMESH_ASSIMP_READER

#include "assimp/Importer.hpp"
#include "assimp/postprocess.h"
#include "assimp/scene.h"

namespace CADMesh {

namespace File {

class ASSIMPReader : public File::Reader {
public:
  ASSIMPReader();
  ~ASSIMPReader();

public:
  G4bool Read(G4String filepath);
  G4bool CanRead(Type file_type);

private:
  Assimp::Importer *importer_;
};

std::shared_ptr<ASSIMPReader> ASSIMP();
}
}
#endif

namespace CADMesh {

namespace File {

class BuiltInReader : public Reader {
public:
  BuiltInReader() : Reader("BuiltInReader"){};

public:
  G4bool Read(G4String filepath);
  G4bool CanRead(File::Type file_type);
};

std::shared_ptr<BuiltInReader> BuiltIn();
}
}
#ifndef CADMESH_DEFAULT_READER
#define CADMESH_DEFAULT_READER BuiltIn
#endif

#include "G4AssemblyVolume.hh"
#include "G4LogicalVolume.hh"
#include "G4Material.hh"
#include "G4TessellatedSolid.hh"
#include "G4Tet.hh"
#include "G4UIcommand.hh"

namespace CADMesh {

template <typename T> class CADMeshTemplate {
public:
  CADMeshTemplate();

  CADMeshTemplate(G4String file_name);

  CADMeshTemplate(G4String file_name, File::Type file_type);

  CADMeshTemplate(std::shared_ptr<File::Reader> reader);

  CADMeshTemplate(G4String file_name, std::shared_ptr<File::Reader> reader);

  CADMeshTemplate(G4String file_name, File::Type file_type,
                  std::shared_ptr<File::Reader> reader);

  static std::shared_ptr<T> From(G4String file_name);

  static std::shared_ptr<T> From(G4String file_name,
                                 std::shared_ptr<File::Reader> reader);

  static std::shared_ptr<T> FromPLY(G4String file_name);

  static std::shared_ptr<T> FromPLY(G4String file_name,
                                    std::shared_ptr<File::Reader> reader);

  static std::shared_ptr<T> FromSTL(G4String file_name);

  static std::shared_ptr<T> FromSTL(G4String file_name,
                                    std::shared_ptr<File::Reader> reader);

  static std::shared_ptr<T> FromOBJ(G4String file_name);

  static std::shared_ptr<T> FromOBJ(G4String file_name,
                                    std::shared_ptr<File::Reader> reader);

  ~CADMeshTemplate();

public:
  virtual G4VSolid *GetSolid() = 0;
  virtual G4VSolid *GetSolid(G4int index) = 0;
  virtual G4VSolid *GetSolid(G4String name, G4bool exact = true) = 0;

  virtual std::vector<G4VSolid *> GetSolids() = 0;

  virtual G4AssemblyVolume *GetAssembly() = 0;

  bool IsValidForNavigation();

public:
  G4String GetFileName();

  File::Type GetFileType();

  void SetVerbose(G4int verbose);
  G4int GetVerbose();

  void SetScale(G4double scale);
  G4double GetScale();

  void SetOffset(G4double x, G4double y, G4double z);
  void SetOffset(G4ThreeVector offset);
  G4ThreeVector GetOffset();

protected:
  G4String file_name_;
  File::Type file_type_;
  G4int verbose_;
  G4double scale_;
  G4ThreeVector offset_;

  G4AssemblyVolume *assembly_ = nullptr;

  std::shared_ptr<File::Reader> reader_ = nullptr;
};
}

#include "globals.hh"

namespace CADMesh {

namespace Exceptions {

void FileNotFound(G4String origin, G4String filepath);

void LexerError(G4String origin, G4String message);

void ParserError(G4String origin, G4String message);

void ReaderCantReadError(G4String origin, File::Type file_type,
                         G4String filepath);

void MeshNotFound(G4String origin, size_t index);
void MeshNotFound(G4String origin, G4String name);
}
}

namespace CADMesh {

class TessellatedMesh : public CADMeshTemplate<TessellatedMesh> {
  using CADMeshTemplate::CADMeshTemplate;

public:
  G4VSolid *GetSolid();
  G4VSolid *GetSolid(G4int index);
  G4VSolid *GetSolid(G4String name, G4bool exact = true);

  std::vector<G4VSolid *> GetSolids();

  G4TessellatedSolid *GetTessellatedSolid();
  G4TessellatedSolid *GetTessellatedSolid(G4int index);
  G4TessellatedSolid *GetTessellatedSolid(G4String name, G4bool exact = true);
  G4TessellatedSolid *GetTessellatedSolid(std::shared_ptr<Mesh> mesh);

  G4AssemblyVolume *GetAssembly();

public:
  void SetReverse(G4bool reverse) { this->reverse_ = reverse; };

  G4bool GetReverse() { return this->reverse_; };

private:
  G4bool reverse_;
};
}

#ifdef USE_CADMESH_TETGEN

#include "tetgen.h"

namespace CADMesh {

class TetrahedralMesh : public CADMeshTemplate<TetrahedralMesh> {
public:
  using CADMeshTemplate::CADMeshTemplate;

  TetrahedralMesh();
  ~TetrahedralMesh();

public:
  G4VSolid *GetSolid();
  G4VSolid *GetSolid(G4int index);
  G4VSolid *GetSolid(G4String name, G4bool exact = true);

  std::vector<G4VSolid *> GetSolids();

  G4AssemblyVolume *GetAssembly();

public:
  void SetMaterial(G4Material *material) { this->material_ = material; };

  G4Material *GetMaterial() { return this->material_; };

  void SetQuality(G4double quality) { this->quality_ = quality; };

  G4double GetQuality() { return this->quality_; };

  std::shared_ptr<tetgenio> GetTetgenInput() { return in_; };

  std::shared_ptr<tetgenio> GetTetgenOutput() { return out_; };

private:
  G4ThreeVector GetTetPoint(G4int index_offset);

private:
  std::shared_ptr<tetgenio> in_ = nullptr;
  std::shared_ptr<tetgenio> out_ = nullptr;

  G4double quality_;

  G4Material *material_;
};
}
#endif

namespace CADMesh {

namespace File {

inline Type TypeFromExtension(G4String extension) {
  std::for_each(extension.begin(), extension.end(),
                [](char &e) { e = ::tolower(e); });

  for (auto e = Extension.begin(); e != Extension.end(); ++e) {
    if (e->second == extension) {
      return e->first;
    }
  }

  return Unknown;
}

inline Type TypeFromName(G4String name) {
  auto extension = name.substr(name.find_last_of(".") + 1);

  return TypeFromExtension(extension);
}
}
}

namespace CADMesh {

inline Mesh::Mesh(Points points, Triangles triangles, G4String name)
    : name_(name), points_(points), triangles_(triangles) {}

inline std::shared_ptr<Mesh> Mesh::New(Points points, Triangles triangles,
                                       G4String name) {
  return std::make_shared<Mesh>(points, triangles, name);
}

inline std::shared_ptr<Mesh> Mesh::New(Triangles triangles, G4String name) {
  Points points;

  return New(points, triangles, name);
}

inline std::shared_ptr<Mesh> Mesh::New(std::shared_ptr<Mesh> mesh,
                                       G4String name) {
  return New(mesh->GetPoints(), mesh->GetTriangles(), name);
}

inline G4String Mesh::GetName() { return name_; }

inline Points Mesh::GetPoints() { return points_; }

inline Triangles Mesh::GetTriangles() { return triangles_; }

inline G4bool Mesh::IsValidForNavigation() {
  std::map<G4ThreeVector, size_t> point_index;

  size_t index = 0;
  for (auto point : points_) {
    point_index[point] = index;
    index++;
  }

  typedef std::pair<size_t, size_t> Edge;
  std::map<Edge, G4int> edge_use_count;

  for (size_t i = 0; i < triangles_.size(); i++) {
    auto triangle = triangles_[i];

    size_t a = point_index[triangle->GetVertex(0)];
    size_t b = point_index[triangle->GetVertex(1)];
    size_t c = point_index[triangle->GetVertex(2)];

    if (a < b) {
      edge_use_count[Edge(a, b)] += 1;
    }

    else if (a > b) {
      edge_use_count[Edge(b, a)] += 1;
    }

    if (b < c) {
      edge_use_count[Edge(b, c)] += 1;
    }

    else if (b > c) {
      edge_use_count[Edge(c, b)] += 1;
    }

    if (c < a) {
      edge_use_count[Edge(c, a)] += 1;
    }

    else if (c > a) {
      edge_use_count[Edge(a, c)] += 1;
    }
  }

  for (auto count : edge_use_count) {
    if (count.second != 2) {
      return false;
    }
  }

  return true;
}
}

namespace CADMesh {

namespace File {

inline Reader::Reader(G4String reader_name) : name_(reader_name) {}

inline Reader::~Reader() {}

inline G4String Reader::GetName() { return name_; }

inline std::shared_ptr<Mesh> Reader::GetMesh() {
  if (meshes_.size() > 0) {
    return meshes_[0];
  }

  return nullptr;
}

inline std::shared_ptr<Mesh> Reader::GetMesh(size_t index) {
  if (index < meshes_.size()) {
    return meshes_[index];
  }

  Exceptions::MeshNotFound("Reader::GetMesh", index);

  return nullptr;
}

inline std::shared_ptr<Mesh> Reader::GetMesh(G4String name, G4bool exact) {
  for (auto mesh : meshes_) {
    if (exact) {
      if (mesh->GetName() == name)
        return mesh;
    }

    else {
      if (mesh->GetName().find(name) != std::string::npos)
        return mesh;
    }
  }

  Exceptions::MeshNotFound("Reader::GetMesh", name);

  return nullptr;
}

inline Meshes Reader::GetMeshes() { return meshes_; }

inline size_t Reader::GetNumberOfMeshes() { return meshes_.size(); }

inline size_t Reader::AddMesh(std::shared_ptr<Mesh> mesh) {
  meshes_.push_back(mesh);

  return meshes_.size();
}

inline void Reader::SetMeshes(Meshes meshes) { meshes_ = meshes; }
}
}

#include <fstream>
#include <sstream>
#include <streambuf>

namespace CADMesh {

namespace File {

inline Lexer::Lexer(std::string filepath, State *initial_state) {
  std::ifstream file(filepath);
  input_ = std::string((std::istreambuf_iterator<char>(file)),
                       std::istreambuf_iterator<char>());

  if (initial_state) {
    Run(initial_state);
  }
}

inline std::string Lexer::String() {
  return input_.substr(start_, position_ - start_);
}

inline void Lexer::Run(State *initial_state, size_t lines) {
  parent_item_ = new Item{ParentToken, position_,          line_, "", "",
                          nullptr,     std::vector<Item>()};

  state_ = initial_state;

  end_line_ = 0;

  if (lines > 0)
    end_line_ = line_ + lines;

  while (state_) {
    state_ = (*state_)(this);
  }
}

inline Items Lexer::GetItems() { return parent_item_->children; }

inline void Lexer::Backup() {
  position_ -= width_;

  auto next = input_.substr(position_, 1);

  if (next == "\n") {
    line_--;
  }
}

inline void Lexer::BackupTo(int position) {
  auto s = input_.substr(position, position_ - position);
  line_ -= std::count(s.begin(), s.end(), '\n');

  position_ = position;
}

inline std::string Lexer::Next() {
  if (position_ >= input_.length()) {
    return "";
  }

  auto next = input_.substr(position_, 1);

  width_ = 1;
  position_ += width_;

  if (next == "\n")
    line_++;

  return next;
}

inline std::string Lexer::Peek() {
  auto next = Next();

  if (next != "")
    Backup();

  return next;
}

inline void Lexer::Skip() { start_ = position_; }

inline Item *Lexer::ThisIsA(Token token, std::string error) {
  if (dry_run_)
    return nullptr;

  auto item =
      Item{token, position_, line_, String(), error, parent_item_, Items()};
  Skip();

  if (parent_item_) {
    PrintItem(item);

    parent_item_->children.push_back(item);
    return &(parent_item_->children.back());
  }

  else {
    depth_++;
    PrintItem(item);

    items_.push_back(item);
    return &(items_.back());
  }
}

inline Item *Lexer::StartOfA(Token token, std::string error) {
  if (dry_run_)
    return nullptr;

  parent_item_ = ThisIsA(token, error);

  depth_++;

  return parent_item_;
}

inline Item *Lexer::EndOfA(Token token, std::string /*error*/) {
  if (dry_run_)
    return nullptr;

  depth_--;

  PrintItem(*parent_item_);

  if (parent_item_->token.name != token.name) {
    Exceptions::LexerError("Lexer::EndOfA",
                           "Trying to end a '" + parent_item_->token.name +
                               "' with a '" + token.name + "' token.");
  }

  if (parent_item_) {
    parent_item_ = parent_item_->parent;
  }

  return nullptr;
}

inline Item *Lexer::MaybeEndOfA(Token token, std::string error) {
  if (parent_item_->token.name == token.name) {
    return EndOfA(token, error);
  }

  else {
    return nullptr;
  }
}

inline bool Lexer::OneOf(std::string possibles) {
  auto peek = Peek();

  size_t position = possibles.find(Peek());

  if (position != std::string::npos) {
    auto next = Next();
    return next != "";
  }

  return false;
}

inline bool Lexer::ManyOf(std::string possibles) {
  bool has = false;

  while (OneOf(possibles)) {
    has = true;
  }

  return has;
}

inline bool Lexer::Until(std::string match) {
  while (!OneOf(match)) {
    if (Next() == "")
      return false;
  }

  return true;
}

inline bool Lexer::MatchExactly(std::string match) {
  auto start_position = position_;

  for (auto m : match) {
    if (!OneOf(std::string(1, m))) {
      BackupTo(start_position);
      return false;
    }
  }

  return true;
}

inline bool Lexer::OneDigit() { return OneOf("0123456789"); }

inline bool Lexer::ManyDigits() { return ManyOf("0123456789"); }

inline bool Lexer::OneLetter() {
  return OneOf("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ");
}

inline bool Lexer::ManyLetters() {
  return ManyOf("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ");
}

inline bool Lexer::ManyCharacters() {
  return ManyOf("!\"#$%&\\\'()*+,-./"
                "0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[|]^_`"
                "abcdefghijklmnopqrstuvwxyz{}~");
}

inline bool Lexer::Integer() {
  auto start_position = position_;

  OneOf("+-");

  if (!ManyDigits()) {
    BackupTo(start_position);
    return false;
  }

  return true;
}

inline bool Lexer::Float() {
  auto start_position = position_;

  OneOf("+-");

  bool has_integer = Integer();

  if (!OneOf(".")) {
    BackupTo(start_position);
    return false;
  }

  bool has_decimal = ManyDigits();

  if (!has_integer || !has_decimal) {
    BackupTo(start_position);
    return false;
  }

  return true;
}

inline bool Lexer::Number() {
  if (!Float()) {
    if (!Integer()) {
      return false;
    }
  }

  auto start_position = position_;

  if (OneOf("eE")) {
    if (!Float()) {
      if (!Integer()) {
        BackupTo(start_position);
      }
    }
  }

  return true;
}

inline bool Lexer::SkipWhiteSpace() {
  if (!ManyOf(" \t\r")) {
    Skip();
    return false;
  }

  Skip();
  return true;
}

inline bool Lexer::SkipLineBreak() {
  if (!OneOf("\n")) {
    return false;
  }

  Skip();
  return true;
}

inline bool Lexer::SkipLineBreaks() {
  if (!ManyOf("\n")) {
    return false;
  }

  Skip();
  return true;
}

inline bool Lexer::SkipLine() {
  if (!Until("\n")) {
    return false;
  }

  Skip();
  return true;
}

inline State *Lexer::Error(std::string message) {

  std::stringstream error;
  error << "Error around line " << line_ << ": " << message << std::endl;

  last_error_ = error.str();

  if (dry_run_)
    return nullptr;

  Item item{ErrorToken,  position_,    line_,  "",
            error.str(), parent_item_, Items()};
  items_.push_back(item);

  Exceptions::LexerError("Lexer", error.str());

  return nullptr;
}

inline State *Lexer::LastError() {
  if (last_error_ == "") {
    Exceptions::LexerError("Lexer", "Something went wrong.");
  }

  else {
    Exceptions::LexerError("Lexer", last_error_);
  }

  return nullptr;
}

inline bool Lexer::TestState(State *state) {
  if (dry_run_)
    return false;

  if (end_line_ > 0 && line_ > end_line_)
    return false;

  auto start_position = position_;

  dry_run_ = true;

  bool state_transition = ((*state)(this) != nullptr);

  dry_run_ = false;

  BackupTo(start_position);

  return state_transition;
}

inline bool Lexer::IsDryRun() { return dry_run_; }

inline size_t Lexer::LineNumber() { return line_; }

#ifdef CADMESH_LEXER_VERBOSE
inline void Lexer::PrintMessage(std::string name, std::string message) {
  std::cout << "Lexer::" << name << " : " << message << std::endl;
}
#else
inline void Lexer::PrintMessage(std::string, std::string) {}
#endif

#ifdef CADMESH_LEXER_VERBOSE
inline void Lexer::PrintItem(Item item) {
  auto depth = std::max(0, depth_) * 2;
  std::cout << std::string(depth, ' ') << item.token.name << ": " << item.value
            << std::endl;
}
#else
inline void Lexer::PrintItem(Item) {}
#endif
}
}

namespace CADMesh {

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate() : CADMeshTemplate<T>("") {}

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate(G4String file_name)
    : CADMeshTemplate<T>(file_name, File::Unknown) {}

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate(G4String file_name, File::Type file_type)
    : CADMeshTemplate<T>(file_name, file_type, File::CADMESH_DEFAULT_READER()) {
}

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate(std::shared_ptr<File::Reader> reader)
    : CADMeshTemplate<T>("", reader) {}

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate(G4String file_name,
                                    std::shared_ptr<File::Reader> reader)
    : CADMeshTemplate<T>(file_name, File::Unknown, reader) {}

template <typename T>
CADMeshTemplate<T>::CADMeshTemplate(G4String file_name, File::Type file_type,
                                    std::shared_ptr<File::Reader> reader) {
  if (!reader->CanRead(file_type)) {
    Exceptions::ReaderCantReadError(reader->GetName(), file_type, file_name);
  }

  file_name_ = file_name;
  file_type_ = file_type;

  scale_ = 1.0;

  offset_ = G4ThreeVector();

  verbose_ = 0;

  reader_ = reader;

  reader_->Read(file_name_);
}

template <typename T>
std::shared_ptr<T> CADMeshTemplate<T>::From(G4String file_name) {
  return std::make_shared<T>(file_name);
}

template <typename T>
std::shared_ptr<T>
CADMeshTemplate<T>::From(G4String file_name,
                         std::shared_ptr<File::Reader> reader) {
  return std::make_shared<T>(file_name, reader);
}

template <typename T>
std::shared_ptr<T> CADMeshTemplate<T>::FromPLY(G4String file_name) {
  return std::make_shared<T>(file_name, File::PLY);
}

template <typename T>
std::shared_ptr<T>
CADMeshTemplate<T>::FromPLY(G4String file_name,
                            std::shared_ptr<File::Reader> reader) {
  return std::make_shared<T>(file_name, File::PLY, reader);
}

template <typename T>
std::shared_ptr<T> CADMeshTemplate<T>::FromSTL(G4String file_name) {
  return std::make_shared<T>(file_name, File::STL);
}

template <typename T>
std::shared_ptr<T>
CADMeshTemplate<T>::FromSTL(G4String file_name,
                            std::shared_ptr<File::Reader> reader) {
  return std::make_shared<T>(file_name, File::STL, reader);
}

template <typename T>
std::shared_ptr<T> CADMeshTemplate<T>::FromOBJ(G4String file_name) {
  return std::make_shared<T>(file_name, File::OBJ);
}

template <typename T>
std::shared_ptr<T>
CADMeshTemplate<T>::FromOBJ(G4String file_name,
                            std::shared_ptr<File::Reader> reader) {
  return std::make_shared<T>(file_name, File::OBJ, reader);
}

template <typename T> CADMeshTemplate<T>::~CADMeshTemplate() {}

template <typename T> bool CADMeshTemplate<T>::IsValidForNavigation() {
  return reader_->GetMesh()->IsValidForNavigation();
}

template <typename T> G4String CADMeshTemplate<T>::GetFileName() {
  return file_name_;
}

template <typename T> File::Type CADMeshTemplate<T>::GetFileType() {
  return file_type_;
}

template <typename T> void CADMeshTemplate<T>::SetVerbose(G4int verbose) {
  verbose_ = verbose;
}

template <typename T> G4int CADMeshTemplate<T>::GetVerbose() {
  return verbose_;
}

template <typename T> void CADMeshTemplate<T>::SetScale(G4double scale) {
  scale_ = scale;
}

template <typename T> G4double CADMeshTemplate<T>::GetScale() { return scale_; }

template <typename T>
void CADMeshTemplate<T>::SetOffset(G4double x, G4double y, G4double z) {
  SetOffset(G4ThreeVector(x, y, z));
}

template <typename T> void CADMeshTemplate<T>::SetOffset(G4ThreeVector offset) {
  offset_ = offset;
}

template <typename T> G4ThreeVector CADMeshTemplate<T>::GetOffset() {
  return offset_;
}
}

namespace CADMesh {

namespace Exceptions {

inline void FileNotFound(G4String origin, G4String filepath) {
  G4Exception(
      ("CADMesh in " + origin).c_str(), "FileNotFound", FatalException,
      ("\nThe file: \n\t" + filepath + "\ncould not be found.").c_str());
}

inline void LexerError(G4String origin, G4String message) {
  G4Exception(
      ("CADMesh in " + origin).c_str(), "LexerError", FatalException,
      ("\nThe CAD file appears to contain incorrect syntax:\n\t" + message)
          .c_str());
}

inline void ParserError(G4String origin, G4String message) {
  G4Exception(("CADMesh in " + origin).c_str(), "ParserError", FatalException,
              ("\nThe CAD file appears to contain invalid data:\n\t" + message)
                  .c_str());
}

inline void ReaderCantReadError(G4String origin, File::Type file_type,
                                G4String filepath) {
  G4Exception(
      ("CADMesh in " + origin).c_str(), "ReaderCantReadError", FatalException,
      (G4String("\nThe the reader can't read files of type '") +
       File::TypeString[file_type] +
       ".'\n\tSpecified the incorrect file type (?) for file:\n\t\t" + filepath)
          .c_str());
}

inline void MeshNotFound(G4String origin, size_t index) {
  std::stringstream message;
  message << "\nThe mesh with index '" << index << "' could not be found.";

  G4Exception(("CADMesh in " + origin).c_str(), "MeshNotFound", FatalException,
              message.str().c_str());
}

inline void MeshNotFound(G4String origin, G4String name) {
  G4Exception(
      ("CADMesh in " + origin).c_str(), "MeshNotFound", FatalException,
      ("\nThe mesh with name '" + name + "' could not be found.").c_str());
}
}
}

#include "Randomize.hh"

namespace CADMesh {

inline G4VSolid *TessellatedMesh::GetSolid() {
  return (G4VSolid *)GetTessellatedSolid();
}

inline G4VSolid *TessellatedMesh::GetSolid(G4int index) {
  return (G4VSolid *)GetTessellatedSolid(index);
}

inline G4VSolid *TessellatedMesh::GetSolid(G4String name, G4bool exact) {
  return (G4VSolid *)GetTessellatedSolid(name, exact);
}

inline std::vector<G4VSolid *> TessellatedMesh::GetSolids() {
  std::vector<G4VSolid *> solids;

  for (auto mesh : reader_->GetMeshes()) {
    solids.push_back(GetTessellatedSolid(mesh));
  }

  return solids;
}

inline G4AssemblyVolume *TessellatedMesh::GetAssembly() {
  if (assembly_) {
    return assembly_;
  }

  for (auto mesh : reader_->GetMeshes()) {
    auto solid = GetTessellatedSolid(mesh);

    G4Material *material = nullptr;

    auto logical =
        new G4LogicalVolume(solid, material, mesh->GetName() + "_logical");

    G4ThreeVector position = G4ThreeVector();
    G4RotationMatrix *rotation = new G4RotationMatrix();

    assembly_->AddPlacedVolume(logical, position, rotation);
  }

  return assembly_;
}

inline G4TessellatedSolid *TessellatedMesh::GetTessellatedSolid() {
  return GetTessellatedSolid(0);
}

inline G4TessellatedSolid *TessellatedMesh::GetTessellatedSolid(G4int index) {
  return GetTessellatedSolid(reader_->GetMesh(index));
}

inline G4TessellatedSolid *TessellatedMesh::GetTessellatedSolid(G4String name,
                                                                G4bool exact) {
  return GetTessellatedSolid(reader_->GetMesh(name, exact));
}

inline G4TessellatedSolid *
TessellatedMesh::GetTessellatedSolid(std::shared_ptr<Mesh> mesh) {
  auto volume_solid = new G4TessellatedSolid(mesh->GetName());

  for (auto triangle : mesh->GetTriangles()) {
    auto a = triangle->GetVertex(0) * scale_ + offset_;
    auto b = triangle->GetVertex(1) * scale_ + offset_;
    auto c = triangle->GetVertex(2) * scale_ + offset_;

    auto t = new G4TriangularFacet(a, b, c, ABSOLUTE);

    if (reverse_) {
      volume_solid->AddFacet((G4VFacet *)t->GetFlippedFacet());
    }

    else {
      volume_solid->AddFacet((G4VFacet *)t);
    }
  }

  volume_solid->SetSolidClosed(true);
  if (volume_solid->GetNumberOfFacets() == 0) {
    G4Exception("TessellatedMesh::GetTessellatedSolid",
                "The loaded mesh has 0 faces.", FatalException,
                "The file may be empty.");
    return nullptr;
  }
  return volume_solid;
}
}

#ifdef USE_CADMESH_TETGEN

namespace CADMesh {

inline TetrahedralMesh::TetrahedralMesh() {}

inline TetrahedralMesh::~TetrahedralMesh() {}

inline G4VSolid *TetrahedralMesh::GetSolid() { return GetSolid(0); }

inline G4VSolid *TetrahedralMesh::GetSolid(G4int /*index*/) { return nullptr; }

inline G4VSolid *TetrahedralMesh::GetSolid(G4String /*name*/,
                                           G4bool /*exact*/) {

  return nullptr;
}

inline std::vector<G4VSolid *> TetrahedralMesh::GetSolids() {

  return std::vector<G4VSolid *>();
}

inline G4AssemblyVolume *TetrahedralMesh::GetAssembly() {
  if (assembly_) {
    return assembly_;
  }

  assembly_ = new G4AssemblyVolume();

  in_ = std::make_shared<tetgenio>();
  out_ = std::make_shared<tetgenio>();

  char *fn = (char *)file_name_.c_str();

  G4bool do_tet = true;

  if (file_type_ == File::STL) {
    in_->load_stl(fn);
  }

  else if (file_type_ == File::PLY) {
    in_->load_ply(fn);
  }

  else if (file_type_ == File::TET) {
    out_->load_tetmesh(fn, 0);
    do_tet = false;
  }

  else if (file_type_ == File::OFF) {
    out_->load_off(fn);
    do_tet = false;
  }

  if (do_tet) {
    tetgenbehavior *behavior = new tetgenbehavior();
    behavior->nobisect = 1;
    behavior->plc = 1;
    behavior->quality = quality_;

    tetrahedralize(behavior, in_.get(), out_.get());
  }

  G4RotationMatrix *element_rotation = new G4RotationMatrix();
  G4ThreeVector element_position = G4ThreeVector();
  G4Transform3D assembly_transform = G4Translate3D();

  for (int i = 0; i < out_->numberoftetrahedra; i++) {
    int index_offset = i * 4;

    G4ThreeVector p1 = GetTetPoint(index_offset);
    G4ThreeVector p2 = GetTetPoint(index_offset + 1);
    G4ThreeVector p3 = GetTetPoint(index_offset + 2);
    G4ThreeVector p4 = GetTetPoint(index_offset + 3);

    G4String tet_name =
        file_name_ + G4String("_tet_") + G4UIcommand::ConvertToString(i);

    auto tet_solid =
        new G4Tet(tet_name + G4String("_solid"), p1, p2, p3, p4, 0);

    auto tet_logical = new G4LogicalVolume(
        tet_solid, material_, tet_name + G4String("_logical"), 0, 0, 0);

    assembly_->AddPlacedVolume(tet_logical, element_position, element_rotation);
  }

  return assembly_;
}

inline G4ThreeVector TetrahedralMesh::GetTetPoint(G4int index_offset) {
  return G4ThreeVector(
      out_->pointlist[out_->tetrahedronlist[index_offset] * 3] * scale_ -
          offset_.x(),
      out_->pointlist[out_->tetrahedronlist[index_offset] * 3 + 1] * scale_ -
          offset_.y(),
      out_->pointlist[out_->tetrahedronlist[index_offset] * 3 + 2] * scale_ -
          offset_.z());
}
}
#endif

#define CADMeshLexerToken(name)                                                \
  static Token name##Token { #name }

#define CADMeshLexerStateDefinition(name)                                      \
  struct name##State : public State {                                          \
    State *operator()(Lexer *lexer) const;                                     \
  }

#define CADMeshLexerState(name) name##State::operator()(Lexer *lexer) const

#define ThisIsA(name) lexer->ThisIsA(name##Token)
#define StartOfA(name) lexer->StartOfA(name##Token)
#define EndOfA(name) lexer->EndOfA(name##Token)
#define MaybeEndOfA(name) lexer->MaybeEndOfA(name##Token)

#define Skip() lexer->Skip()

#define Next() lexer->Peek()
#define PrintNext() std::cout << lexer->Peek() << std::endl;

#define OneOf(possibles) lexer->OneOf(possibles)
#define NotOneOf(possibles) !OneOf(possibles)

#define ManyOf(possibles) lexer->ManyOf(possibles)
#define NotManyOf(possibles) !ManyOf(possibles)

#define Until(match) lexer->Until(match)

#define RestOfLine()                                                           \
  if (Until("\n\r"))                                                           \
  lexer->Backup()

#define MatchExactly(match) lexer->MatchExactly(match)
#define DoesNotMatchExactly(match) !MatchExactly(match)

#define OneDigit() lexer->OneDigit()
#define NotOneDigit() !OneDigit()

#define ManyDigits() lexer->ManyDigits()
#define NotManyDigits() !ManyDigits()

#define OneLetter() lexer->OneLetter()
#define NotOneLetter() !OneLetter()

#define ManyLetters() lexer->ManyLetters()
#define NotManyLetters() !ManyLetters()

#define ManyCharacters() lexer->ManyCharacters()
#define NotManyCharacters() !ManyCharacters()

#define Integer() lexer->Integer()
#define NotAnInteger() !Integer()

#define Float() lexer->Float()
#define NotAFloat() !Float()

#define Number() lexer->Number()
#define NotANumber() !Number()

#define SkipWhiteSpace() lexer->SkipWhiteSpace()
#define DidNotSkipWhiteSpace() !SkipWhiteSpace()

#define SkipLineBreak() lexer->SkipLineBreak()
#define DidNotSkipLineBreak() !SkipLineBreak()

#define SkipLineBreaks() lexer->SkipLineBreaks()
#define DidNotSkipLineBreaks() !SkipLineBreaks()

#define SkipLine() lexer->SkipLine()
#define DidNotSkipLine() !SkipLine()

#define AtEndOfLine() Next() == "\n" || Next() == "\r"

#define Error(message)                                                         \
  {                                                                            \
    lexer->Error(message);                                                     \
    return nullptr;                                                            \
  }

#define NextState(next) return new next##State()
#define TestState(next) lexer->TestState(new next##State())
#define TryState(next)                                                         \
  if (TestState(next))                                                         \
  NextState(next)
#define FinalState() return new __FinalState();

#define RunLexer(filepath, start) Lexer(filepath, new start##State).GetItems()

namespace CADMesh {

namespace File {

class STLReader : public Reader {
public:
  STLReader() : Reader("STLReader"){};

  G4bool Read(G4String filepath);
  G4bool CanRead(Type file_type);

protected:
  CADMeshLexerStateDefinition(StartSolid);
  CADMeshLexerStateDefinition(EndSolid);

  CADMeshLexerStateDefinition(StartFacet);
  CADMeshLexerStateDefinition(EndFacet);

  CADMeshLexerStateDefinition(StartVertices);
  CADMeshLexerStateDefinition(EndVertices);

  CADMeshLexerStateDefinition(Vertex);

  CADMeshLexerStateDefinition(ThreeVector);

  std::shared_ptr<Mesh> ParseMesh(Items items);
  G4TriangularFacet *ParseFacet(Items items);
  G4TriangularFacet *ParseVertices(Items items);
  G4ThreeVector ParseThreeVector(Items items);
};
}
}

namespace CADMesh {

namespace File {

class OBJReader : public Reader {
public:
  OBJReader() : Reader("OBJReader"){};

  G4bool Read(G4String filepath);
  G4bool CanRead(Type file_type);

protected:
  CADMeshLexerStateDefinition(StartSolid);
  CADMeshLexerStateDefinition(EndSolid);

  CADMeshLexerStateDefinition(Ignore);
  CADMeshLexerStateDefinition(Vertex);
  CADMeshLexerStateDefinition(Facet);
  CADMeshLexerStateDefinition(Object);

  std::shared_ptr<Mesh> ParseMesh(Items items);
  G4ThreeVector ParseVertex(Items items);
  G4TriangularFacet *ParseFacet(Items items, G4bool quad);

private:
  Points vertices_;
};
}
}

namespace CADMesh {

namespace File {

CADMeshLexerToken(Header);
CADMeshLexerToken(Element);
CADMeshLexerToken(Property);

class PLYReader : public Reader {
public:
  PLYReader() : Reader("PLYReader"){};

  G4bool Read(G4String filepath);
  G4bool CanRead(Type file_type);

protected:
  CADMeshLexerStateDefinition(StartHeader);
  CADMeshLexerStateDefinition(EndHeader);

  CADMeshLexerStateDefinition(Element);
  CADMeshLexerStateDefinition(Property);
  CADMeshLexerStateDefinition(Ignore);

  CADMeshLexerStateDefinition(Vertex);
  CADMeshLexerStateDefinition(Facet);

  void ParseHeader(Items items);

  std::shared_ptr<Mesh> ParseMesh(Items vertex_items, Items face_items);
  G4ThreeVector ParseVertex(Items items);
  G4TriangularFacet *ParseFacet(Items items, Points vertices);

  size_t vertex_count_ = 0;
  size_t facet_count_ = 0;

  size_t x_index_ = 0;
  size_t y_index_ = 0;
  size_t z_index_ = 0;

  size_t facet_index_ = 0;
};
}
}

namespace CADMesh {

namespace File {

inline State *STLReader::CADMeshLexerState(StartSolid) {
  if (DoesNotMatchExactly("solid"))
    Error("STL files start with 'solid'. Make sure you are using an ASCII STL "
          "file.");

  SkipWhiteSpace();

  RestOfLine();

  StartOfA(Solid);

  SkipLineBreak();
  NextState(StartFacet);
}

inline State *STLReader::CADMeshLexerState(EndSolid) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("endsolid"))
    Error("STL files end with 'endsolid'.");

  Skip();
  EndOfA(Solid);

  FinalState();
}

inline State *STLReader::CADMeshLexerState(StartFacet) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("facet normal"))
    Error("Facets are indicated by the tag 'facet normal'.");

  SkipWhiteSpace();

  StartOfA(Facet);

  SkipLine();

  NextState(StartVertices);
}

inline State *STLReader::CADMeshLexerState(EndFacet) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("endfacet"))
    Error("The end of a facets is indicated by the tag 'endfacet'.");

  SkipWhiteSpace();
  SkipLineBreak();

  EndOfA(Facet);

  TryState(StartFacet);

  NextState(EndSolid);
}

inline State *STLReader::CADMeshLexerState(StartVertices) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("outer loop"))
    Error("The start of the vertices is indicated by the tag 'outer loop'.");

  SkipWhiteSpace();
  SkipLineBreak();

  StartOfA(Vertices);

  NextState(Vertex);
}

inline State *STLReader::CADMeshLexerState(EndVertices) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("endloop"))
    Error("The end of the vertices is indicated by the tag 'endloop'.");

  SkipWhiteSpace();
  SkipLineBreak();

  EndOfA(Vertices);

  NextState(EndFacet);
}

inline State *STLReader::CADMeshLexerState(Vertex) {
  SkipWhiteSpace();
  SkipLineBreaks();
  SkipWhiteSpace();

  if (DoesNotMatchExactly("vertex"))
    Error("A vertex is indicated by the tag 'vertex'.");

  SkipWhiteSpace();

  NextState(ThreeVector);
}

inline State *STLReader::CADMeshLexerState(ThreeVector) {
  SkipWhiteSpace();

  StartOfA(ThreeVector);

  if (NotANumber())
    Error("First number in three vector not found.");

  ThisIsA(Number);
  SkipWhiteSpace();

  if (NotANumber())
    Error("Second number in three vector not found.");

  ThisIsA(Number);
  SkipWhiteSpace();

  if (NotANumber())
    Error("Third number in three vector not found.");

  ThisIsA(Number);
  EndOfA(ThreeVector);

  SkipWhiteSpace();

  if (DidNotSkipLineBreak())
    Error("Expecting a new line at the end of a three vector.");

  TryState(StartVertices);

  TryState(Vertex);

  NextState(EndVertices);
}

inline G4bool STLReader::Read(G4String filepath) {
  auto items = RunLexer(filepath, StartSolid);

  if (items.size() == 0) {
    Exceptions::ParserError("STLReader::Read",
                            "The STL file appears to be empty.");
  }

  for (auto item : items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The mesh appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("STLReader::Read", error.str());
    }

    auto mesh = ParseMesh(item.children);

    auto name = G4String(item.value);
    AddMesh(Mesh::New(mesh, name));
  }

  return true;
}

inline G4bool STLReader::CanRead(Type file_type) { return (file_type == STL); }

inline std::shared_ptr<Mesh> STLReader::ParseMesh(Items items) {
  Triangles triangles;

  for (auto item : items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The facet appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("STLReader::Mesh", error.str());
    }

    triangles.push_back(ParseFacet(item.children));
  }

  return Mesh::New(triangles);
}

inline G4TriangularFacet *STLReader::ParseFacet(Items items) {
  Triangles triangles;

  for (auto item : items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The vertex appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("STLReader::ParseFacet", error.str());
    }

    triangles.push_back(ParseVertices(item.children));
  }

  if (triangles.size() != 1) {
    std::stringstream error;
    error << "STL files expect exactly 1 triangle per facet.";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("STLReader::ParseFacet", error.str());
  }

  return triangles[0];
}

inline G4TriangularFacet *STLReader::ParseVertices(Items items) {
  std::vector<G4ThreeVector> vertices;

  for (auto item : items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The vertex appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("STLReader::ParseVertices", error.str());
    }

    vertices.push_back(ParseThreeVector(item.children));
  }

  if (vertices.size() != 3) {
    std::stringstream error;
    error << "STL files expect exactly 3 vertices for a triangular facet. ";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("STLReader::ParseVertices", error.str());
  }

  return new G4TriangularFacet(vertices[0], vertices[1], vertices[2], ABSOLUTE);
}

inline G4ThreeVector STLReader::ParseThreeVector(Items items) {
  std::vector<double> numbers;

  for (auto item : items) {
    numbers.push_back((double)atof(item.value.c_str()));
  }

  if (numbers.size() != 3) {
    std::stringstream error;
    error << "Three vectors in STL files require exactly 3 numbers";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("STLReader::ParseThreeVector", error.str());
  }

  return G4ThreeVector(numbers[0], numbers[1], numbers[2]);
}
}
}

namespace CADMesh {

namespace File {

inline State *OBJReader::CADMeshLexerState(StartSolid) {
  StartOfA(Solid);

  TryState(Object);
  TryState(Vertex);
  TryState(Ignore);

  Error("Invalid element tag.");
}

inline State *OBJReader::CADMeshLexerState(EndSolid) {
  if (Next() != "")
    lexer->LastError();

  EndOfA(Solid);
  FinalState();
}

inline State *OBJReader::CADMeshLexerState(Ignore) {
  if (DidNotSkipLine())
    NextState(EndSolid);

  TryState(Object);
  TryState(Vertex);
  TryState(Facet);
  TryState(Ignore);

  NextState(EndSolid);
}

inline State *OBJReader::CADMeshLexerState(Vertex) {
  SkipLineBreaks();

  if (DoesNotMatchExactly("v "))
    Error("A vertex is indicated by the tag 'v'.");

  SkipWhiteSpace();
  StartOfA(Vertex);

  if (NotANumber())
    Error("First number in three vector not found.");

  ThisIsA(Number);
  SkipWhiteSpace();

  if (NotANumber())
    Error("Second number in three vector not found.");

  ThisIsA(Number);
  SkipWhiteSpace();

  if (NotANumber())
    Error("Third number in three vector not found.");

  ThisIsA(Number);

  EndOfA(Vertex);

  SkipLine();

  TryState(Vertex);
  TryState(Object);
  TryState(Facet);
  TryState(Ignore);

  NextState(EndSolid);
}

inline State *OBJReader::CADMeshLexerState(Facet) {
  SkipLineBreaks();

  if (DoesNotMatchExactly("f "))
    Error("A facet is indicated by the tag 'f'.");

  SkipWhiteSpace();
  StartOfA(Facet);

  if (NotANumber())
    Error("First number in three vector not found.");

  ThisIsA(Number);

  OneOf("/");
  Number();
  OneOf("/");
  Number();
  SkipWhiteSpace();

  if (NotANumber())
    Error("Second number in three vector not found.");

  ThisIsA(Number);

  OneOf("/");
  Number();
  OneOf("/");
  Number();
  SkipWhiteSpace();

  if (NotANumber())
    Error("Third number in three vector not found.");

  ThisIsA(Number);

  OneOf("/");
  Number();
  OneOf("/");
  Number();
  SkipWhiteSpace();

  if (Number())
    ThisIsA(Number);

  EndOfA(Facet);

  SkipLine();

  TryState(Facet);
  TryState(Vertex);
  TryState(Object);
  TryState(Ignore);

  NextState(EndSolid);
}

inline State *OBJReader::CADMeshLexerState(Object) {
  SkipLineBreaks();

  if (DoesNotMatchExactly("o "))
    Error("An object is indicated by the tag 'o'.");

  EndOfA(Solid);

  SkipWhiteSpace();
  StartOfA(Solid);

  ManyCharacters();
  ThisIsA(Word);
  SkipWhiteSpace();

  TryState(Vertex);
  TryState(Facet);
  TryState(Object);
  TryState(Ignore);

  NextState(EndSolid);
}

inline G4bool OBJReader::Read(G4String filepath) {
  auto items = RunLexer(filepath, StartSolid);

  if (items.size() == 0) {
    Exceptions::ParserError("OBJReader::Read",
                            "The OBJ file appears to be empty.");
  }

  for (auto item : items) {
    if (item.children.size() == 0) {
      continue;
    }

    auto mesh = ParseMesh(item.children);

    if (mesh->GetTriangles().size() == 0) {
      continue;
    }

    G4String name;

    if (item.children[0].token == WordToken) {
      name = item.children[0].value;
    }

    AddMesh(Mesh::New(mesh, name));
  }

  return true;
}

inline G4bool OBJReader::CanRead(Type file_type) { return (file_type == OBJ); }

inline std::shared_ptr<Mesh> OBJReader::ParseMesh(Items items) {
  Triangles facets;

  for (auto item : items) {
    if (item.token != VertexToken) {
      continue;
    }

    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The vertex appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("OBJReader::Mesh", error.str());
    }

    vertices_.push_back(ParseVertex(item.children));
  }

  for (auto item : items) {
    if (item.token != FacetToken) {
      continue;
    }

    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The facet appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("OBJReader::Mesh", error.str());
    }

    facets.push_back(ParseFacet(item.children, false));

    if (item.children.size() == 4) {
      facets.push_back(ParseFacet(item.children, true));
    }
  }

  return Mesh::New(facets);
}

inline G4ThreeVector OBJReader::ParseVertex(Items items) {
  std::vector<double> numbers;

  for (auto item : items) {
    numbers.push_back((double)atof(item.value.c_str()));
  }

  if (numbers.size() != 3) {
    std::stringstream error;
    error << "Three vectors in OBJ files require exactly 3 numbers";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("OBJReader::ParseThreeVector", error.str());
  }

  return G4ThreeVector(numbers[0], numbers[1], numbers[2]);
}

inline G4TriangularFacet *OBJReader::ParseFacet(Items items, G4bool quad) {
  std::vector<int> indices;

  for (auto item : items) {
    indices.push_back((int)atoi(item.value.c_str()));
  }

  if (indices.size() < 3) {
    std::stringstream error;
    error << "Facets in OBJ files require at least 3 indicies";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("OBJReader::ParseFacet", error.str());
  }

  if (quad && indices.size() != 4) {
    std::stringstream error;
    error << "Trying to triangle-ify a facet that isn't a quad";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("OBJReader::ParseFacet", error.str());
  }

  if (quad) {
    return new G4TriangularFacet(vertices_[indices[0] - 1],
                                 vertices_[indices[2] - 1],
                                 vertices_[indices[3] - 1], ABSOLUTE);
  }

  else {
    return new G4TriangularFacet(vertices_[indices[0] - 1],
                                 vertices_[indices[1] - 1],
                                 vertices_[indices[2] - 1], ABSOLUTE);
  }
}
}
}

namespace CADMesh {

namespace File {

inline State *PLYReader::CADMeshLexerState(StartHeader) {
  if (DoesNotMatchExactly("ply"))
    Error("PLY files start with 'ply'.");

  StartOfA(Header);

  SkipLine();

  TryState(Element);
  TryState(Ignore);

  Error("Invalid header tag.");
}

inline State *PLYReader::CADMeshLexerState(EndHeader) {
  if (DoesNotMatchExactly("end_header"))
    Error("PLY file headers end with 'end_header'.");

  MaybeEndOfA(Element);

  EndOfA(Header);
  FinalState();
}

inline State *PLYReader::CADMeshLexerState(Element) {
  if (DoesNotMatchExactly("element "))
    Error("An element is indicated by the tag 'element'.");

  MaybeEndOfA(Element);

  SkipWhiteSpace();
  StartOfA(Element);

  if (NotManyCharacters())
    Error("Element type not found.");

  ThisIsA(Word);
  SkipWhiteSpace();

  if (NotANumber())
    Error("Element count not found.");

  ThisIsA(Number);
  SkipLine();

  TryState(Property);
  TryState(Ignore);

  NextState(EndHeader);
}

inline State *PLYReader::CADMeshLexerState(Property) {
  if (DoesNotMatchExactly("property "))
    Error("An property is indicated by the tag 'property'.");

  SkipWhiteSpace();
  StartOfA(Property);

  if (NotManyCharacters())
    Error("Element type not found.");

  ThisIsA(Word);
  SkipWhiteSpace();

  RestOfLine();
  ThisIsA(Word);

  EndOfA(Property);

  SkipLineBreak();

  TryState(Property);
  TryState(Element);
  TryState(EndHeader);
  TryState(Ignore);

  NextState(EndHeader);
}

inline State *PLYReader::CADMeshLexerState(Ignore) {
  if (DidNotSkipLine())
    NextState(EndHeader);

  TryState(Element);
  TryState(Property);
  TryState(EndHeader);

  NextState(Ignore);
}

inline State *PLYReader::CADMeshLexerState(Vertex) {
  SkipLineBreaks();
  SkipWhiteSpace();
  SkipLineBreaks();

  StartOfA(Vertex);

  size_t i = 0;

  while (i < 32) {
    if (AtEndOfLine())
      break;

    SkipWhiteSpace();

    if (NotANumber())
      Error("Expecting only numbers in the vertex specification.");

    ThisIsA(Number);
    SkipWhiteSpace();

    i++;
  }

  EndOfA(Vertex);

  SkipLine();

  TryState(Vertex);

  FinalState();
}

inline State *PLYReader::CADMeshLexerState(Facet) {
  SkipLineBreaks();
  SkipWhiteSpace();
  SkipLineBreaks();

  StartOfA(Facet);

  size_t i = 0;

  while (i < 32) {
    if (AtEndOfLine())
      break;

    SkipWhiteSpace();

    if (NotANumber())
      Error("Expecting only numbers in the facet specification.");

    ThisIsA(Number);
    SkipWhiteSpace();

    i++;
  }

  EndOfA(Facet);

  SkipLine();

  TryState(Facet);

  FinalState();
}

inline G4bool PLYReader::Read(G4String filepath) {
  auto lexer = Lexer(filepath, new StartHeaderState);
  auto items = lexer.GetItems();

  if (items.size() == 0) {
    std::stringstream error;
    error << "The header appears to be empty.";

    Exceptions::ParserError("PLYReader::Read", error.str());
  }

  ParseHeader(items);

  lexer.Run(new VertexState, vertex_count_);
  auto vertex_items = lexer.GetItems();

  if (vertex_items.size() == 0) {
    Exceptions::ParserError("PLYReader::Read",
                            "The PLY file appears to have no vertices.");
  }

  if (vertex_items.size() != vertex_count_) {
    Exceptions::ParserError("PLYReader::Read",
                            "The PLY file appears to be missing vertices.");
  }

  lexer.Run(new FacetState, facet_count_);
  auto face_items = lexer.GetItems();

  if (face_items.size() == 0) {
    Exceptions::ParserError("PLYReader::Read",
                            "The PLY file appears to have no facets.");
  }

  if (face_items.size() != facet_count_) {
    Exceptions::ParserError("PLYReader::Read",
                            "The PLY file appears to be missing facets");
  }

  auto mesh = ParseMesh(vertex_items, face_items);
  AddMesh(Mesh::New(mesh));

  return true;
}

inline G4bool PLYReader::CanRead(Type file_type) { return (file_type == PLY); }

inline void PLYReader::ParseHeader(Items items) {
  if (items.size() != 1) {
    std::stringstream error;
    error << "The header appears to be invalid or missing."
          << "Error around line 1.";

    Exceptions::ParserError("PLYReader::ParseHeader", error.str());
  }

  for (auto item : items[0].children) {
    if (item.token == ElementToken) {
      if (item.children.size() < 2) {
        std::stringstream error;
        error << "Invalid element information in header. Expecting 'vertex' or "
                 "'face' and a number."
              << "Error around line " << item.line << ".";

        Exceptions::ParserError("PLYReader::ParseHeader", error.str());
      }

      if (item.children[0].token == WordToken &&
          item.children[1].token == NumberToken) {
        if (item.children[0].value == "vertex") {
          vertex_count_ = atoi(item.children[1].value.c_str());

          for (size_t i = 2; i < item.children.size(); i++) {
            auto property = item.children[i];

            if (property.children.size() > 1) {
              if (property.children[1].token == WordToken) {
                if (property.children[1].value == "x") {
                  x_index_ = i - 2;
                }

                if (property.children[1].value == "y") {
                  y_index_ = i - 2;
                }

                if (property.children[1].value == "z") {
                  z_index_ = i - 2;
                }
              }
            }
          }
        }

        else if (item.children[0].value == "face") {
          facet_count_ = atoi(item.children[1].value.c_str());

          for (size_t i = 2; i < item.children.size(); i++) {
            auto property = item.children[i];

            if (property.children.size() > 1) {
              if (property.children[1].token == WordToken) {
                if (property.children[1].value == "uchar int vertex_indices") {
                  facet_index_ = i - 2;
                }
              }
            }
          }
        }
      }
    }
  }

  if (vertex_count_ == 0) {
    std::stringstream error;
    error << "The number of vertices was not found in the header.";

    Exceptions::ParserError("PLYReader::ParseHeader", error.str());
  }

  if (facet_count_ == 0) {
    std::stringstream error;
    error << "The number of faces was not found in the header.";

    Exceptions::ParserError("PLYReader::ParseHeader", error.str());
  }

  if ((x_index_ == y_index_) || (y_index_ == z_index_) ||
      (x_index_ == z_index_)) {
    std::stringstream error;
    error << "The vertex x, y, z indices were not found in the header.";

    Exceptions::ParserError("PLYReader::ParseHeader", error.str());
  }
}

inline std::shared_ptr<Mesh> PLYReader::ParseMesh(Items vertex_items,
                                                  Items face_items) {
  Points vertices;
  Triangles facets;

  for (auto item : vertex_items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The vertex appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("PLYReader::ParseMesh", error.str());
    }

    if (item.token == VertexToken) {
      vertices.push_back(ParseVertex(item.children));
    }
  }

  for (auto item : face_items) {
    if (item.children.size() == 0) {
      std::stringstream error;
      error << "The facet appears to be empty."
            << "Error around line " << item.line << ".";

      Exceptions::ParserError("PLYReader::Mesh", error.str());
    }

    if (item.token == FacetToken) {
      facets.push_back(ParseFacet(item.children, vertices));
    }
  }

  return Mesh::New(facets);
}

inline G4ThreeVector PLYReader::ParseVertex(Items items) {
  std::vector<double> numbers;

  for (auto item : items) {
    numbers.push_back((double)atof(item.value.c_str()));
  }

  if (numbers.size() < 3) {
    std::stringstream error;
    error << "Vertices in PLY files require atleast 3 numbers. ";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("PLYReader::ParseVertex", error.str());
  }

  return G4ThreeVector(numbers[x_index_], numbers[y_index_], numbers[z_index_]);
}

inline G4TriangularFacet *PLYReader::ParseFacet(Items items, Points vertices) {
  std::vector<int> indices;

  for (auto item : items) {
    indices.push_back((int)atoi(item.value.c_str()));
  }

  if (indices.size() < 4) {
    std::stringstream error;
    error << "Facets in PLY files require 3 indicies";

    if (items.size() != 0) {
      error << "Error around line " << items[0].line << ".";
    }

    Exceptions::ParserError("PLYReader::ParseFacet", error.str());
  }

  return new G4TriangularFacet(vertices[indices[1 + facet_index_]],
                               vertices[indices[2 + facet_index_]],
                               vertices[indices[3 + facet_index_]], ABSOLUTE);
}
}
}

#ifdef USE_CADMESH_ASSIMP_READER

namespace CADMesh {

namespace File {

inline ASSIMPReader::ASSIMPReader() : Reader("ASSIMPReader") {
  importer_ = new Assimp::Importer();
}

inline ASSIMPReader::~ASSIMPReader() { delete importer_; }

inline G4bool ASSIMPReader::Read(G4String filepath) {
  auto scene = importer_->ReadFile(filepath.c_str(),
                                   aiProcess_Triangulate |
                                       aiProcess_JoinIdenticalVertices |
                                       aiProcess_CalcTangentSpace);

  if (!scene) {
    Exceptions::FileNotFound("ASSIMP::Read", filepath);
    return false;
  }

  for (unsigned int index = 0; index < scene->mNumMeshes; index++) {
    aiMesh *mesh = scene->mMeshes[index];
    auto name = mesh->mName.C_Str();

    Triangles triangles;

    for (unsigned int i = 0; i < mesh->mNumFaces; i++) {
      const aiFace &face = mesh->mFaces[i];

      G4ThreeVector a(mesh->mVertices[face.mIndices[0]].x,
                      mesh->mVertices[face.mIndices[0]].y,
                      mesh->mVertices[face.mIndices[0]].z);

      G4ThreeVector b(mesh->mVertices[face.mIndices[1]].x,
                      mesh->mVertices[face.mIndices[1]].y,
                      mesh->mVertices[face.mIndices[1]].z);

      G4ThreeVector c(mesh->mVertices[face.mIndices[2]].x,
                      mesh->mVertices[face.mIndices[2]].y,
                      mesh->mVertices[face.mIndices[2]].z);

      triangles.push_back(new G4TriangularFacet(a, b, c, ABSOLUTE));
    }

    AddMesh(Mesh::New(triangles, name));
  }

  return true;
}

inline G4bool ASSIMPReader::CanRead(Type /*file_type*/) { return true; }

std::shared_ptr<ASSIMPReader> ASSIMP() {
  return std::make_shared<ASSIMPReader>();
}
}
}
#endif

namespace CADMesh {

namespace File {

inline G4bool BuiltInReader::Read(G4String filepath) {
  File::Reader *reader = nullptr;

  auto type = TypeFromName(filepath);

  if (type == STL) {
    reader = new File::STLReader();
  }

  else if (type == OBJ) {
    reader = new File::OBJReader();
  }

  else if (type == PLY) {
    reader = new File::PLYReader();
  }

  else {
    Exceptions::ReaderCantReadError("BuildInReader::Read", type, filepath);
  }

  if (!reader->Read(filepath)) {
    return false;
  }

  SetMeshes(reader->GetMeshes());
  return true;
}

inline G4bool BuiltInReader::CanRead(Type type) {
  return type == STL || type == OBJ || type == PLY;
}

inline std::shared_ptr<BuiltInReader> BuiltIn() {
  return std::make_shared<BuiltInReader>();
}
}
}

"""

    # 将其写入头文件中
    if not construction_only:
        with open(include_folder / "CADMesh.hh", "w") as f:
            f.write(cad_mesh)


    # 最后复制 stl 文件，并生成 CMakeLists.txt 文件
    # 如果结构改变了，stl文件也可能会变，所以这一段保留下来，以便在每次生成代码时都能够正确地处理stl文件的路径问题
    # Old:如果STL文件以./开头，那么需要将这个前缀转换为yml文件所在的路径，以便能够正确地找到这些STL文件
    # 由于调整了STL文件路径的解析位置，这段代码暂时不再使用，并可能在未来被删除（当前版本1.2.1）
    # stl_files_new = set()
    # for stl_file in stl_files:
    #     if stl_file.startswith('./'):
    #         stl_file_new = str(Path(construct_file).parent / stl_file[2:])
    #         stl_files_new.add(stl_file_new)
    #     else:
    #         stl_files_new.add(stl_file)
    # stl_files = stl_files_new


    # Old: 将stl文件挪到项目文件夹中，并检查这些stl文件是否存在
    # for stl_file in stl_files:
    #     stl_file_path = Path(stl_file)
    #     if not stl_file_path.is_file():
    #         print(f"Warning: STL file {stl_file} does not exist. Please check the path and make sure the file is in the correct location.")
    #     shutil.copy(stl_file, project_folder / stl_file_path.name)



    # new: 在复制之前先把所有非ascii字符转换为ascii
    def sanitize_stl_to_ascii(src: Path, dst: Path, replacement: bytes = b"x") -> None:
        """
        读取 STL 文件的原始字节流，将所有非 ASCII 字节替换为指定字符后写入目标文件。
        这样可以避免编码识别失败，也能处理文件头中的中文。
        dst: 目标文件路径
        replacement: 用于替换非 ASCII 字节的字节序列，默认为 b"x"
        """
        data = src.read_bytes()
        # 仅保留标准 ASCII 范围字节：9  = \t, 10 = \n, 13 = \r, 32~126 = 可打印 ASCII
        sanitized = bytearray()
        for b in data:
            if b in (9, 10, 13) or 32 <= b <= 126: sanitized.append(b)
            else: sanitized.extend(replacement)
        dst.write_bytes(bytes(sanitized))


    yaml_dir = Path(construct_file).absolute().parent  # YAML 文件所在绝对目录
    stl_by_name = {}  # 用于检查 STL 文件名是否重复的字典，key 是 STL 文件名，value 是 STL 文件的绝对路径


    # 调整收集到的 STL 文件路径
    # 所有相对 STL 路径均以 YAML 所在目录为基准；
    # 生成工程时，检查源模型是否存在。并将 STL 文件挪到项目文件夹中
    for stl_file in stl_files:  # 对于收集到的每个 STL 文件（yml 文件中的原始记录）
        stl_file_path = Path(stl_file)  # 确保 stl_file_path 是 Path 对象
        if not stl_file_path.is_absolute():  # 如果 STL 文件路径不是绝对路径，则以 YAML 文件所在目录为基准
            stl_file_path = yaml_dir / stl_file_path
    
        previous = stl_by_name.get(stl_file_path.name)  # 如果已经有同名的 STL 文件，则 previous 是之前的 STL 文件路径，否则为 None
        if previous is not None and previous.resolve() != stl_file_path.resolve():
            print(f"Warning: STL file name conflict detected. "
                f"STL files {previous} and {stl_file_path} have the same output "
                f"filename {stl_file_path.name!r}. Now using the previous one. "
                f"Please rename one of the source files."
            )
        # 不添加到字典中
        else:  # 如果没有同名的 STL 文件，则将其添加到字典中，并进行检查和复制
            stl_by_name[stl_file_path.name] = stl_file_path

            if not stl_file_path.is_file():  # 如果 STL 文件不存在，则发出警告并跳过复制
                print(
                    f"Warning: STL file {stl_file_path} does not exist. "
                    "Please check the path and make sure the file is in the correct location."
                )
                continue

            dst_path = project_folder / stl_file_path.name  # 目标路径为项目文件夹下的 STL 文件名

            try:
                if (dst_path.exists() and stl_file_path.samefile(dst_path)):
                    print(f"Warning: STL file is already at the destination: "
                        f"{dst_path}. Skipping copy and sanitization.")
                    continue
                sanitize_stl_to_ascii(stl_file_path, dst_path)
                print(f"Sanitized and copied: {stl_file_path} -> {dst_path}")
            except Exception as e:
                print(f"Warning: Failed to sanitize {stl_file_path}: {e}")
                print(f"Attempting to copy without sanitization: {stl_file_path} -> {dst_path}")
                try:
                    shutil.copyfile(stl_file_path, dst_path)
                    print(f"Copied without sanitization: {stl_file_path} -> {dst_path}")
                except Exception as e2:
                    print(f"Error: Failed to copy {stl_file_path} to {dst_path}: {e2}")
                    print("This STL file will be skipped. It will still be included in the CMakeLists. " \
                    "Please check the file manually to solve the issue and try again. " \
                    "Maybe the STL file is not a valid ASCII STL file, is a binary file, or it is corrupted. \n" \
                    "Note: CADMesh Only supports ASCII STL files.")

    # 将 Path 对象的 STL 文件路径转换为集合，以便在后续生成 CMakeLists.txt 时使用
    stl_files = set(stl_by_name.values())





    cmakelists_code = f"""#----------------------------------------------------------------------------
# Setup the project
#
cmake_minimum_required(VERSION 3.16)
project({construct['projectname'] if construct['projectname'] else 'TestProject'})

option(WITH_GEANT4_UIVIS "Build example with Geant4 UI and Vis drivers" ON)
if(WITH_GEANT4_UIVIS)
  find_package(Geant4 REQUIRED ui_all vis_all)
else()
  find_package(Geant4 REQUIRED)
endif()
"""

    cmakelists_code += """
include(${Geant4_USE_FILE})
include_directories(${PROJECT_SOURCE_DIR}/include)

file(GLOB sources ${PROJECT_SOURCE_DIR}/src/*.cc)
file(GLOB headers ${PROJECT_SOURCE_DIR}/include/*.hh)
"""

    cmakelists_code += f"""
add_executable({construct['projectname'] if construct['projectname'] else 'TestProject'} main.cc {"${sources}"} {"${headers}"})
target_link_libraries({construct['projectname'] if construct['projectname'] else 'TestProject'} {"${Geant4_LIBRARIES}"})

set(SCRIPTS
    init_vis.mac
    vis.mac
    gui.mac
"""
    for stl_file in stl_files:
        stl_file_name = Path(stl_file).name
        cmakelists_code += f"    {stl_file_name}\n"

    cmakelists_code += """)
foreach(_script ${SCRIPTS})
  configure_file(
    ${PROJECT_SOURCE_DIR}/${_script}
    ${PROJECT_BINARY_DIR}/${_script}
    COPYONLY
    )
endforeach()
"""

    # 在结构改变时，stl文件可能会变，所以每次生成代码时都要重新生成CMakeLists.txt，以确保其中包含正确的stl文件列表
    with open(project_folder / 'CMakeLists.txt', 'w') as f:
        f.write(cmakelists_code)























    # 生成一个构建与运行的脚本
    # 脚本放在工程文件夹中，运行时先切换到脚本所在目录，保证下面的相对路径始终相对工程文件夹
    project_name = construct['projectname'] if construct['projectname'] else 'TestProject'
    project_folder_abs = project_folder.resolve()
    yml_rel_path = os.path.relpath(Path(construct_file).resolve(), project_folder_abs)  # yml文件相对于工程文件夹的路径
    yml2cc_rel_path = os.path.relpath(Path(__file__).resolve(), project_folder_abs)  # yml2cc.py相对于工程文件夹的路径
    build_script = f"""#!/bin/bash
set -e

cd "$(dirname "$0")"

YML_FILE={shlex.quote(yml_rel_path)}
YML2CC={shlex.quote(yml2cc_rel_path)}
PROJECT_NAME={shlex.quote(project_name)}

RECONSTRUCTION=0
CLEAR=0
for arg in "$@"; do
    case "$arg" in
        -r|--reconstruction) RECONSTRUCTION=1 ;;
        --clear) CLEAR=1 ;;
        -h|--help)
            echo "Usage: $0 [-r|--reconstruction] [--clear]"
            echo "  -r, --reconstruction  regenerate geometry from $YML_FILE before building and running"
            echo "      --clear           remove the existing build directory before building"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

if [ "$CLEAR" -eq 1 ]; then
    echo "Clearing build directory..."
    rm -rf build
fi

if [ "$RECONSTRUCTION" -eq 1 ]; then
    echo "Regenerating geometry from $YML_FILE..."
    python "$YML2CC" -f "$YML_FILE" -c
fi

mkdir -p build
cd build
cmake ..
make -j 8
QT_STYLE_OVERRIDE=Breeze ./"$PROJECT_NAME"
"""

    # 将其写入脚本文件中
    if not construction_only:
        with open(project_folder / "build_and_run.sh", "w") as f:
            f.write(build_script)

        # 给脚本添加执行权限
        os.chmod(project_folder / "build_and_run.sh", 0o755)














    # 收尾部分：在项目中生成第三方 LICENSE 与第三方声明
    # 本项目遵循单文件原则，许可文本直接内嵌于此，不依赖外部文件
    geant4_license = r"""Geant4 Software License
Version 1.0, 28 June 2006

Copyright (c) Copyright Holders of the Geant4 Collaboration, 1994-2006.
See http://cern.ch/geant4/license for details on the copyright holders.  All
rights not expressly granted under this license are reserved.

This software includes voluntary contributions made to Geant4.
See http://cern.ch/geant4 for more information on Geant4.

Installation, use, reproduction, display, modification and redistribution of
this software, with or without modification, in source and binary forms, are
permitted on a non-exclusive basis. Any exercise of rights by you under this
license is subject to the following conditions:

1. Redistributions of this software,  in whole or in part,  with  or without
   modification, must reproduce the above copyright notice and these license
   conditions  in  this  software,  the  user  documentation  and  any other
   materials provided with the redistributed software.

2. The user documentation,if any,included with a redistribution,must include
   the following notice:"This product includes software developed by Members
   of the Geant4 Collaboration ( http://cern.ch/geant4 )."
   If that  is  where  third-party  acknowledgments  normally  appear,  this
   acknowledgment  must  be  reproduced  in  the  modified  version  of this
   software itself.

3. The names "Geant4" and "The Geant4 toolkit" may not be used to endorse or
   promote software,or products derived therefrom, except with prior written
   permission  by  license@geant4.org.  If this software is redistributed in
   modified form,  the name  and  reference of  the modified version must be
   clearly distinguishable from that of this software.

4. You are under no obligation to provide anyone with  any  modifications of
   this software that you may develop,including but not limited to bug fixes,
   patches,  upgrades  or  other enhancements or derivatives of the features,
   functionality or performance of this software. However, if you publish or
   distribute your modifications without  contemporaneously  requiring users
   to enter into a separate written license agreement,  then  you are deemed
   to have granted all  Members  and all  Copyright Holders  of  the  Geant4
   Collaboration  a license to your  modifications,  including modifications
   protected by any patent owned by you,under the conditions of this license.

5. You may not include  this  software in  whole or in part in any patent or
   patent  application  in  respect  of  any  modification  of this software
   developed by you.


6. DISCLAIMER

 THIS SOFTWARE IS PROVIDED BY THE MEMBERS AND COPYRIGHT HOLDERS OF THE GEANT4
 COLLABORATION AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
 INCLUDING,  BUT NOT LIMITED TO,  IMPLIED WARRANTIES OF  MERCHANTABILITY,  OF
 SATISFACTORY QUALITY,  AND FITNESS  FOR  A  PARTICULAR PURPOSE  OR  USE  ARE
 DISCLAIMED. THE MEMBERS OF THE GEANT4 COLLABORATION AND CONTRIBUTORS MAKE NO
 REPRESENTATION THAT THE SOFTWARE AND MODIFICATIONS THEREOF,WILL NOT INFRINGE
 ANY PATENT, COPYRIGHT, TRADE SECRET OR OTHER PROPRIETARY RIGHT.

7. LIMITATION OF LIABILITY

 THE  MEMBERS  AND  COPYRIGHT   HOLDERS  OF  THE   GEANT4  COLLABORATION  AND
 CONTRIBUTORS SHALL HAVE NO LIABILITY FOR DIRECT,INDIRECT,SPECIAL, INCIDENTAL,
 CONSEQUENTIAL,  EXEMPLARY,  OR PUNITIVE DAMAGES  OF  ANY CHARACTER INCLUDING,
 WITHOUT LIMITATION, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES, LOSS OF USE,
 DATA OR PROFITS,  OR BUSINESS INTERRUPTION, HOWEVER CAUSED AND ON ANY THEORY
 OF CONTRACT,  WARRANTY, TORT  (INCLUDING NEGLIGENCE),  PRODUCT LIABILITY  OR
 OTHERWISE,  ARISING IN  ANY WAY  OUT OF THE USE  OF  THIS SOFTWARE,  EVEN IF
 ADVISED OF THE POSSIBILITY OF SUCH DAMAGES.

8. This license  shall terminate with immediate effect and without notice if
   you  fail  to  comply with any  of  the terms of this license,  or if you
   institute litigation against any Member or Copyright Holder of the Geant4
   Collaboration with regard to this software."""

    cadmesh_license = r"""The MIT License (MIT)

Copyright (c) 2011-2020 Christopher M. Poole <mail@christopherpoole.net>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE."""

    third_party_notices = r"""
# Third-Party Software Notices

yml2cc incorporates portions of third-party software. The MIT License applicable to the original yml2cc code does not supersede the licenses of these components.

## Geant4

- Project: https://geant4.org/
- Source: https://github.com/Geant4/geant4
- License: Geant4 Software License, Version 1.0
- Copyright: Copyright Holders of the Geant4 Collaboration

Portions of the C++ application templates, initialization code, detector construction code, and associated project files embedded in yml2cc are derived from Geant4 examples and have been adapted for automatic project generation.

This product includes software developed by Members of the Geant4 Collaboration (http://cern.ch/geant4).

The original copyright notices are retained. The full license is provided in `licenses/Geant4.txt`.

## CADMesh

- Project: https://github.com/christopherpoole/CADMesh
- License: MIT License
- Copyright: 2011–2020 Christopher M. Poole

yml2cc incorporates the single-header distribution of CADMesh and generates `CADMesh.hh` in the output Geant4 project.

The original copyright and license notices are retained in the embedded source code. The corresponding license is provided in `licenses/CADMesh.txt`.

## Generated Projects

Third-party source code included in projects generated by yml2cc remains subject to its original license terms.

Users retain the rights they hold in their own geometry definitions, simulation code, and other original contributions.
"""

    license_target = project_folder / "licenses"

    license_target.mkdir(exist_ok=True)

    with open(license_target / "Geant4.txt", "w") as f:
        f.write(geant4_license)

    with open(license_target / "CADMesh.txt", "w") as f:
        f.write(cadmesh_license)

    with open(project_folder / "THIRD_PARTY_NOTICES.md", "w") as f:
        f.write(third_party_notices)
































# 当直接运行文件时的入口
if __name__ == "__main__":
    import argparse
    # 如果存在-f参数，则使用该参数指定的文件路径，否则使用默认路径.
    parser = argparse.ArgumentParser()
    parser.add_argument("-f", "--file", required=False, help="Input YAML file to process. If not provided, the script will look for all the .yml files in the current directory.")
    parser.add_argument("-c", "--construction-only", required=False, action="store_true", help="Only generate the construction code. It could be used to update the detector construction in the existing project without changing the file structure or other codes.")
    args = parser.parse_args()
    if args.file:
        generate_code_all(construct_file=Path(args.file), construction_only=args.construction_only)
    else:
        # 检查当前目录下是否存在.yml文件，如果存在则使用它，否则提示用户提供一个文件路径.
        yaml_files = list(Path(".").glob("*.yml"))
        if yaml_files:
            for yaml_file in yaml_files:
                print(f"Processing {yaml_file}...")
                generate_code_all(construct_file=yaml_file, construction_only=args.construction_only)
        else:
            print("Error: No .yml file input or found in the current directory.")
