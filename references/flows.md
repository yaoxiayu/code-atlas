# 编写可复核的业务流程

## 先取证，再解释

1. 先用 search 选择完整符号 ID，读 explain 提供的文件、行号、调用方和下游。静态摘要来自注释、直接调用及写操作特征。对注释和实现不一致的地方，以当前实现为准，并标记差异。
2. 读取输入校验、业务条件、数据写入、事务提交和异常返回。按实际执行顺序列动作。多个入口共用方法时写清前提。对异步通知和外部回调明确区分发起与完成。
3. 用下面的命令获取模板，运行时把示例路径换成实际值。将条目合并到项目地图目录的 reviews.json 数组。先核对当前源文件与地图记录的 SHA-256 相同。为跨文件证据从 atlas.json 的 files 字段取哈希。不要把密钥、客户信息、整段源码和未经验证的结论写入说明。
4. 用原参数重新 scan。用 flow 和 tests 核对结果，分开报告已读代码、已运行测试和推断。流程至少画出主要决策，重要异常须有分支，循环要有退出条件。

```sh
python -I scripts/atlas.py explain 'src/checkout.py#submit' --out /maps/shop --template
python -I scripts/atlas.py scan /work/shop --out /maps/shop
python -I scripts/atlas.py flow 'src/checkout.py#submit' --out /maps/shop --mermaid
```

## 字段示例

以下是虚构例子。将示例哈希替换为实际模板中的值。数组位置从 0 开始。普通连线用空字符串作键，分支用简短条件作键，终点用空对象。

```json
[
  {
    "id": "src/checkout.py#submit",
    "summary": "提交前检查库存。库存不足返回提示，库存充足时进入写单流程。",
    "evidence": {"src/checkout.py": "从当前索引读取的完整SHA256"},
    "steps": [
      {"label": "核对库存", "file": "src/checkout.py", "line": 8, "next": {"充足": 1, "不足": 2}},
      {"label": "创建订单", "file": "src/checkout.py", "line": 11, "next": {}},
      {"label": "返回库存不足", "file": "src/checkout.py", "line": 9, "next": {}}
    ]
  }
]
```

只需要中文说明时 steps 可以为空数组。可用 --notes 显式指定其他位置的 JSON 文件。扫描时原文保留在输入文件，已过期条目不进入新地图，atlas.json 的 stale 会列出 ID。比较粒度是整份文件，同文件其他方法变化也会提示。没有列入 evidence 的依赖变化不会自动触发复核。未生成业务说明时只提供源码关联图，并说明深度和限制。
