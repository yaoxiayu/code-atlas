# Code Atlas 0.3 使用指引

## 对比提交

```sh
python -I scripts/atlas.py scan /work/shop --out /maps/shop --base HEAD --depth 4
python -I scripts/atlas.py changes --out /maps/shop --limit 10
```

以本地 Git 提交为基准，另一端始终是当前源码目录。HEAD 用于未提交改动，HEAD~1 用于比较最近一次提交前的版本，分支或标签也可以。工具通过 git ls-tree 和 git cat-file 读取基线，不执行 checkout、pull、提交或 Git 钩子。初次克隆或浅克隆没有对应提交时，先核对本地历史。

开发目录与 Git 仓库分开时，使用如下示例。把语言参数与原扫描参数一并传入。

```sh
python -I scripts/atlas.py scan /dev/shop --out /maps/shop --repo /git/platform --prefix modules/shop --base HEAD
```

- --prefix 是相对 Git 仓库根目录的路径。扫描同一仓库的子目录时默认自动计算。
- 比较范围受语言、扩展名、文件大小及排除设置限制。包含未跟踪但能扫描的源码，跳过常见构建目录，忽略文本 CRLF 差异。它不会自动加载 .gitignore。重命名按删除加新增处理。
- 输出目录里的 changes.json 含完整报告。changes.md 每类显示前 50 条。页面顶部点击 Git 对比展开各类前 10 条。命令行 changes 读取最后成功发布的快照；重新扫描时不带 --base 会清除本次对比。
- 变更符号取源码行范围的哈希，包含新增、删除、修改和重新关联。文件有变化但未定位到定义的部分需手工复查，尤其是 Vue 模板、配置对象和动态注册。单行多定义与嵌套函数可能同时命中。上游影响分别遍历新旧版本，返回一条最短证据路径；snapshot 标注路径来自 current 或 base。仅旧版存在的测试单列，测试改名也会产生旧名。候选不代表测试已执行。

## 连续刷新

```sh
python -I scripts/atlas.py watch /work/shop --out /maps/shop --base HEAD --interval 5
```

第一次立即扫描，之后按秒检查文件路径、大小、修改时间、说明内容和选定基线。变更后按哈希复用原解析结果并重新建立边。指定 --cycles 3 可在三轮检查后退出；默认在前台执行到 Ctrl+C。没有安装系统服务或仓库钩子。若外部工具保留修改时间和大小，手动再 scan 一次。PHP、TypeScript 和动态路由选项与首次扫描保持一致。

同目录写入通过系统文件锁互斥。请勿删除 .atlas-write.lock。首次扫描前指定一个空目录，出错时按提示修正后再执行。MCP 每次查询读取最后一份完成的 snapshot.json，HTML 则需在浏览器中刷新。

## 复用不同 AI 的说明

用 [流程模板](flows.md) 生成候选 JSON 数组，先核对源码行、实际业务规则、证据文件哈希。把候选暂存在地图目录外，避免覆盖现有的 reviews.json。

```sh
python -I scripts/atlas.py scan /work/shop --out /maps/shop --learn /notes/part.json --author Codex
python -I scripts/atlas.py scan /work/shop --out /maps/shop --learn /notes/recheck.json --author Reviewer --replace
```

不重名条目合并到 reviews.json，重复 ID 默认拒绝。--replace 是明确替换，原条目存入 review-history.jsonl。若候选中有过期哈希或无效步骤，放弃整批导入。旧说明与源码不再匹配时保留原文并在 atlas.json 的 stale 标注；复核后才能替换。作者由提交者填写，仅标记来源。哈希检验只说明依赖文件匹配，不验证业务结论。

## 只读 MCP

CLI 和离线界面无需 MCP 依赖。启用 MCP 时建议准备专用 Python 环境，在该环境安装 `python -m pip install -r requirements-mcp.txt`。本版用 Python 3.12 和 MCP Python SDK 2.3.0 测试。使用该环境的 Python 绝对路径。先完成一次新版扫描，再把以下进程配置交给支持 stdio 的客户端。各客户端配置文件格式可能不同。

```json
{
  "mcpServers": {
    "code-atlas-shop": {
      "command": "/tools/venv/bin/python",
      "args": ["-I", "-B", "-X", "utf8", "/tools/code-atlas/scripts/mcp_server.py", "--out", "/maps/shop"]
    }
  }
}
```

每个进程只绑定一个地图，启动时确认目录。多个项目用不同的名称、输出目录和进程。服务不开放网络端口，不向客户端暴露任意路径参数，不提供写入、扫描或执行代码的工具。多个客户端可分别启动服务读取同一份地图。服务进程会重新加载更新后的快照。如换成其他项目会拒绝读取，需先确认后重新启动。

| 工具 | 用途 |
|---|---|
| atlas_status | 先查版本、索引时间、警告与过期项 |
| atlas_search | 搜索术语或符号，取得稳定 ID |
| atlas_explain | 定位源码、引用表和异常 |
| atlas_trace、atlas_impact | 沿下游或上游查询，depth 范围 0–8 |
| atlas_tests | 查看测试候选的证据路径 |
| atlas_tables | 查表结构与关系，infer 默认关闭 |
| atlas_knowledge、atlas_flow | 查业务说明和版本匹配的步骤 |
| atlas_changes | 查看上次对比结果 |

带 limit 的工具范围为 1–50。索引里包含相对路径、方法、注释、测试标题和业务说明，可能含有内部资料。请只在合适的客户端和项目环境中使用。连接云端 AI 后，客户端可能把工具返回的结果发送给其模型。
