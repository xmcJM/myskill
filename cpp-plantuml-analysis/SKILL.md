---
name: cpp-plantuml-analysis
description: Analyze C/C++ code and generate PlantUML class/sequence diagrams with Chinese markdown by default. Trigger when users ask to analyze code, explain code, generate sequence diagrams, or generate class diagrams. Accept either a folder path or a single source file path; for a single file, analyze directly. Focus on C/C++ source/header formats, exclude build artifacts and third-party components by default, and support recursive interface-level call analysis.
---

# Cpp Plantuml Analysis

## 使用此技能的时机（必须触发）

当用户表达以下任一意图时，调用此技能：

- 分析代码
- 生成时序图
- 生成类图
- 解释代码用途或流程
- 帮助理解项目结构或调用关系
- 生成代码文档/知识库文档

可直接匹配的典型表达：

- “分析这段代码”
- “生成时序图”
- “生成类图”
- “解释这个代码是做什么的”
- “帮我理解这个项目”
- “生成代码文档”
- “画一下代码的调用流程”
- “看看这个类的继承关系”

## 输入与扫描规则

- 输入可以是单个 C/C++ 文件，也可以是目录。
- 输入为单文件时，直接分析该文件，不进行目录级扩展。
- 输入为目录时，递归扫描以下文件类型：`.c/.cc/.cpp/.cxx/.h/.hh/.hpp/.hxx/.ipp`。
- 默认排除编译产物与第三方目录（如 `build/out/bin/obj/generated/third_party/vendor` 等）。
- 仅在用户明确要求时，使用 `--include-third-party` 放开第三方/构建目录。
- 支持 `--exclude-dirs` 追加排除目录名。

## 输出规范

### 文件命名

- 输入单个文件 `{filename}.h/cpp`：
  - 输出：`code_analysis_{filename}.md`
- 输入目录 `{dirname}`：
  - 输出：`code_analysis_{dirname}.md`

### 输出位置

- 默认输出到 `~/skill-doc`。
- 若目录不存在，先创建 `~/skill-doc`。
- 用户可通过 `-o` 或 `--output` 指定输出：
  - 指定目录：输出到该目录并使用默认命名。
  - 指定文件：按指定文件名输出。
- 示例：`-o ~/skill-doc/`

## 分析与生成流程

1. 校验输入路径是否存在。
2. 扫描目标中的 C/C++ 文件（遵循默认排除规则）。
3. 解析类/结构体关系、关键接口签名（返回类型+参数），并提取关键调用链信息。
4. 识别关键接口（入口接口、关键中间接口、关键分支接口）以及关键代码（关键分支、关键数据结构填充、关键状态变更、关键协议/消息处理代码）。
5. 生成 PlantUML 类图与关键流程时序图。
6. 当用户要求接口级分析时，使用 `--focus` + `--max-recursion-depth` 递归展开调用链。
7. 生成 Markdown 文档（中文默认）并写入输出路径。

## 命令用法

基础分析：

```bash
mkdir -p ~/skill-doc
python3 scripts/generate_cpp_uml_doc.py \
  --root <file_or_dir> \
  --lang zh \
  -o ~/skill-doc/
```

指定输出目录或文件：

```bash
python3 scripts/generate_cpp_uml_doc.py \
  --root <file_or_dir> \
  --lang zh \
  -o ~/skill-doc/
```

接口递归分析：

```bash
python3 scripts/generate_cpp_uml_doc.py \
  --root <file_or_dir> \
  --lang zh \
  -o ~/skill-doc/ \
  --focus <FuncOrClassMethodName> \
  --max-recursion-depth 6
```

## 调用案例

### 案例1：分析单个文件

用户输入：

```text
分析 /path/to/my_class.cpp，生成时序图和类图
```

执行步骤：

1. 读取 `/path/to/my_class.cpp`
2. 解析代码结构
3. 生成类图 PlantUML
4. 生成时序图 PlantUML
5. 输出 `code_analysis_my_class.md`
6. 默认写入 `~/skill-doc/code_analysis_my_class.md`

### 案例2：分析项目目录

用户输入：

```text
分析 /path/to/project/src 目录
```

执行步骤：

1. 扫描目录中所有 `.c/.cpp/.h/.hpp` 文件
2. 建立跨文件的类和函数关系
3. 生成完整类图（含主要类关系）
4. 生成关键流程时序图
5. 输出 `code_analysis_src.md`
6. 默认写入 `~/skill-doc/code_analysis_src.md`

### 案例3：指定输出路径

用户输入：

```text
生成 mycode.cpp 的文档，输出到 ~/skill-doc/ 目录
```

执行步骤：

1. 分析文件
2. 创建输出目录（如需要）
3. 输出到 `~/skill-doc/code_analysis_mycode.md`

## 文档结构要求

生成文档必须包含以下核心内容：

1. 类图
2. 时序图
3. 关键接口说明
4. 关键代码说明
5. 代码流程说明
6. 附录
   - 6.1 文件列表（列出分析的所有文件）
   - 6.2 依赖关系（使用目录树风格展示模块依赖，类似 `hccl-profiling-doc` 结构）

### 关键接口说明

- 必须列出主入口接口、关键中间接口、关键分支接口。
- 每个关键接口默认按以下格式展开，不要只写自由描述：

##### `函数名或方法签名`

函数原型

`ReturnType func(Type1 arg1, Type2 arg2)`

参数说明

参数名 | 类型 | 输入/输出 | 说明
--- | --- | --- | ---
arg1 | Type1 | 输入/输出 | [参数用途说明]
arg2 | Type2 | 输入/输出 | [参数用途说明]

返回值

返回值 | 说明
--- | ---
HCCL_SUCCESS | [成功含义]
HCCL_E_xxx | [失败含义]

实现位置

- 源码位置：`/path/to/file:line`
- 内部实现：`/path/to/file:line`，如没有内外两层实现可省略

接口作用

- [该接口在整体流程中的职责]

调用关系

- 上游接口：[调用它的关键接口]
- 下游接口：[它调用的关键接口]

- 如果接口带回调参数或本质上是回调注册接口，额外补充：

Callback类型定义

```cpp
typedef int32_t(*Callback)(uint64_t dataPtr, int32_t dataSize);
```

回调函数说明

参数名 | 类型 | 说明
--- | --- | ---
dataPtr | uint64_t | [回调请求数据指针说明]
dataSize | int32_t | [回调请求数据大小说明]

返回值 | 说明
--- | ---
[回调返回值] | [回调返回值语义]

- 如果不是回调函数、接口中没有回调参数，禁止输出 `Callback类型定义` 和 `回调函数说明`
- `输入/输出` 列必须明确标记为 `输入`、`输出` 或 `输入/输出`
- `实现位置` 优先给出精确到行号的源码位置；如果存在包装层和内部实现层，二者都写
- `返回值` 部分优先列出真实代码里的成功码和关键失败码，不能只写笼统描述
- 接口作用和调用关系仍然必须保留，不能因为套用了模板而丢掉流程语义

### 关键代码说明

- 必须结合源码解释关键代码，而不是只给自然语言概括。
- 至少覆盖以下类型中的一种，若存在则应优先覆盖：
  - 关键分支判断
  - 关键状态更新
  - 关键数据结构填充
  - 关键协议或消息收发
  - 关键资源初始化与释放
- 关键代码说明应包含：
  - 代码所在函数/文件
  - 代码片段或伪代码摘要
  - 这段代码为什么关键
  - 它对后续流程或状态的影响
- 当用户要求“继续下钻”“仔细分析”“只看某场景”时，关键代码说明应进一步细化到具体分支和具体字段变化。

### 时序图细化规则

- 当用户要求“继续下钻”“细化时序图”“把某一步展开”时，默认应在已有主流程时序图基础上继续细化，不要单独新开一张并列时序图。
- 优先使用同一张 PlantUML 时序图中的 `group`、`alt`、`opt`、`note`、自调用消息等语法，把关键分支、关键字段更新、关键消息格式并入原图。
- 只有在以下情况才允许拆成多张时序图：
  - 用户明确要求拆图
  - 单图已经过长且会明显影响可读性
  - 细化内容属于完全不同的独立子流程，而不是主流程中的某一步展开
- 如果拆图，必须先在文档中说明拆图原因；否则默认保持一张主流程图并在原图中展开细节。

## 内容约束

- 文档用于帮助他人理解现有代码并沉淀知识库。
- 不输出对代码质量的主观意见。
- 不输出“关键设计点评”或重构建议。
- 重点是客观呈现结构、调用流程、关键接口和关键代码信息。
- 依赖关系章节使用树形文本块展示，不使用表格。
- 涉及流程分析时，不能只给调用链名称，必须把关键接口与关键代码落到具体函数或代码片段层面。
- 涉及条件分支时，应明确说明分支成立条件，以及当前分析只覆盖哪些分支。

## 注意事项

### 解析限制

- 复杂宏：可能无法完全解析。
- 模板：C++ 模板的完整分析可能受限。
- 预处理指令：`#ifdef` 等条件编译会影响分析完整性。

### 最佳实践

1. 分析前先确认用户输入路径存在。
2. 大型项目优先生成关键路径图，避免时序图过长。
3. 图表过于复杂时，优先保留主干关系，简化次要边。
4. 单接口分析优先配合 `--focus` 递归展开。
5. 如果用户关注某个函数流程，除调用链外，应补充该函数涉及的关键接口和关键代码。
6. 如果用户限定某个设备类型、宏分支或运行场景，应在文档中明确写出分析范围，并只展开对应分支的关键接口和关键代码。
7. 如果用户是在现有主流程上继续下钻，优先细化原有时序图，而不是额外再开一个“细化图”。

### 错误处理

- 文件不存在：提示用户检查路径。
- 目录为空：提示没有可分析的 C/C++ 文件。
- 解析失败：跳过异常文件并继续，最后说明跳过项。

## 资源映射

- `scripts/generate_cpp_uml_doc.py`：主分析与文档生成脚本。
- `references/report-template.md`：报告结构模板。
- `references/plantuml-guidelines.md`：PlantUML 表达规范。
