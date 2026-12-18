# Code Atlas

**v0.3.0**　一个可用 Git 安装的代码地图 Skill。对每个项目单独生成本地索引，支持按中文注释、方法、路由和表名查找代码，导出 Mermaid 上下游关系图。提供独立 CLI 和离线 HTML。

**首次安装** · 在 PowerShell、macOS 或 Linux 终端运行以下命令即可安装到 Codex 默认技能目录。需要 Git 和 Python 3.10+，其他语言的解析器按需配置。

```sh
git clone https://github.com/yaoxiayu/code-atlas.git "$HOME/.codex/skills/code-atlas"
```

重新打开 Codex，在项目里试一句话。

> 用 $code-atlas 分析我的项目。找出提交订单的入口，画出它调用的服务和数据表，标明文件、行号和还需要人工确认的地方。

## 0.3 新增功能

- 本地 Git 对比支持跨目录基线，追踪改动影响的路由、上游方法和建议测试；旧版已删除的测试单列。
- watch 可持续检查变动并按文件哈希更新地图。只读 MCP 服务提供 10 个工具，多个客户端可以共读快照。
- --learn 按来源和哈希合并知识，显式替换时保留历史。离线阅读器提供可点选的 SVG 上下游图、连线筛选与变更列表。

详见 [Git、监听、知识合并与 MCP 配置](references/operations.md)。MCP 是可选功能，默认不会修改其他应用的配置。

## 这一版能回答什么

| 你的问题 | 命令 |
|---|---|
| 这个方法做什么？ | `explain` 给出注释、读写线索、调用和异常码 |
| 修改它会影响哪里？ | `impact` 追溯上游，`tests` 列出关联测试和调用路径 |
| 表之间如何关联？ | `er` 输出局部 ER 图，可额外查看带标记的推断关系 |
| 哪条分支会退款？ | 由 AI 核对源码并编写说明，`flow` 生成业务图，源文件变化后提示复核 |

静态说明由工具在本地生成。业务说明由调用 Skill 的 AI 或项目维护者填写。无需额外模型密钥。详见 [业务说明示例](references/flows.md)。

## 安装一次，多个项目共用

首次安装到 Codex，在 Windows PowerShell 中运行以下命令。

```powershell
$source = 'https://github.com/yaoxiayu/code-atlas.git'
$base = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
git clone -- "$source" (Join-Path $base 'skills/code-atlas')
```

在 macOS 或 Linux 可用 `git clone https://github.com/yaoxiayu/code-atlas.git ~/.codex/skills/code-atlas`。若已设置 CODEX_HOME，改用对应目录。使用 ZIP 时，解压后确保 skills/code-atlas/SKILL.md 直接存在。已有同名目录时先核对来源，避免覆盖本地修改。

下次打开项目后，可以直接说 **用 $code-atlas 分析当前项目，画一张从下单到结算的调用图，并告诉我改分成会影响哪些页面**。

Git 安装的副本在技能目录执行 `git pull --ff-only` 可跟随上游更新。其他支持 SKILL.md 的工具可按其技能目录规则安装，也可单独使用命令行。

## 不依赖 AI 的快速体验

在仓库根目录运行，示例调用项目自带的 Python 解析器。

```sh
python -I scripts/atlas.py scan scripts --out ../atlas-demo
python -I scripts/atlas.py search graph --out ../atlas-demo
python -I scripts/atlas.py impact graph --out ../atlas-demo --mermaid
python -I -B -m unittest discover -s tests -v
```

查看输出目录中的 index.html。要完整解析示例中的 PHP、JS 和混合项目，请配置 PHP CLI 及 TypeScript 编译器，见 [解析器配置与命令](references/usage.md)。未配置的语言会显示警告。

运行完整测试时，设置 ATLAS_PHP 和 ATLAS_TYPESCRIPT 指向 PHP CLI 和 TypeScript 编译器文件，并在当前 Python 环境安装可选 MCP 依赖。缺少依赖时相关用例将自动跳过。

## 范围

工具只做本地静态分析，不启动目标业务、不上传源码。调用图适合定位文件，无法单独证明运行顺序、所有调用边或测试覆盖率。业务规则和流程图由 AI 依据索引再阅读实际代码。扫描结果含项目私有信息，请保存在仓库外。
