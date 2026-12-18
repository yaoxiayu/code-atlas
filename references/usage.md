# 调用方式与边界

运行需 Python 3.10+。从项目目录以外启动脚本，推荐 `python -I` 隔离工作目录与用户 Python 路径。脚本本身只依赖 Python 标准库。传入已有的、可信任的解析器可执行文件和编译器模块。工具不自动安装依赖，也不加载项目的应用入口。

## 扫描

```sh
python -I scripts/atlas.py scan /work/shop --out /maps/shop
python -I scripts/atlas.py scan /work/shop --out /maps/shop --php /opt/php/bin/php --node /opt/node/bin/node --typescript /opt/tools/typescript/lib/typescript.js
```

- `--php` 默认从 PATH 找 php，适配器运行 php -n，需内建 PhpToken。基于 PHP 词法标记定位方法，识别部分 ThinkPHP 风格注册、继承、new、静态调用、简单变量和 Db 表引用。多命名空间文件、分组 use、trait、容器依赖及链式构造可能需要手工确认。
- `--typescript` 使用已安装、可信的 TypeScript 5.x 编译器文件绝对路径。Node 的 require 会执行编译器模块，勿指向待审项目的任意脚本。可在可信工具目录用 `node -p "require.resolve('typescript')"` 查找路径。支持 .js、.jsx、.mjs、.cjs、.ts、.tsx 与 Vue 的 script 区块。常见命名导入和相对路径可追踪，模板事件、隐式自动导入、动态 URL、别名重写和组件运行时绑定要另查。
- Python 用 ast 处理 def、类、相对导入和简单调用。SQL 提取常见 CREATE TABLE 的字段、主键和外键，不连接数据库。表名重复时优先使用唯一的 install.sql 定义。表声明数可包含升级脚本，不等于实际数据表数。
- 默认忽略隐藏目录、依赖、编译产物、临时和部分敏感文件。不会自动解析 .gitignore。可重复指定 `--exclude` 加入文件或目录的精确名称，例如 `--exclude backups --exclude customer`。不跟随源码目录中的文件符号链接。单文件默认上限 2048 KiB，用 `--max-kb` 修改。编码为 UTF-8。
- `--route-list 'portal/staff=app/dict/actions.php'` 适用于 PHP 字面量元组表，例如 `['get', 'orders', $c . 'sales\\Orders@lists', 'staff']`，其中 `$c = self::C` 对应当前文件的字符串常量。可重复指定。只有核对实际挂载前缀后才使用。该边指向最终处理器，中间网关、权限和上下文切换需要人工补看。动态 Route::rule 仍会在警告中列出。
- 同目录重复扫描会重新计算文件哈希，复用未变文件的解析结果，全量重建关联以剔除失效边。每次刷新都要传入相同的语言、路由和排除选项。移动项目、切换解析器或需要排查缓存时，用新目录或 `--fresh`。一个目录同时只运行一次扫描。完整扫描结束并验证返回码后再读索引。

## 查询

```sh
python -I scripts/atlas.py search "订单" --out /maps/shop --limit 8
python -I scripts/atlas.py search "POST" --out /maps/shop --kind route
python -I scripts/atlas.py trace "src/checkout.py#submit" --out /maps/shop --depth 3 --limit 30 --mermaid
python -I scripts/atlas.py impact "src/checkout.py#submit" --out /maps/shop --depth 2
```

符号 ID 由项目相对路径、# 和具名定义组成。重名时再带行号。用查到的实际 ID，不猜路径。查询输出是 JSON 或 JSONL；Mermaid 输出可放到 Markdown 的 mermaid 代码块。反向查找时图中的箭头仍从调用方指向被调用方。截断的结果用更大的 limit 复查。动态调用未解析时，使用项目自带的源码搜索和框架注册信息交叉验证。

## 文件说明

- atlas.json 含版本、文件哈希、统计、适配配置和 warning。
- files.jsonl 列出各文件的哈希、符号和已解析的上游及下游文件。
- symbols.jsonl 每行一个符号，含 id、kind、file、line、end、name 及可选 note、flags、tables。
- edges.jsonl 每行一条有向边，包含 src、dst 和 kind。call 为调用，import 为已匹配的跨文件调用，http 为请求，route 为路由，factory 为底层服务转发，table 为表引用。
- relations.jsonl 每行一条表关联。evidence 为 declared 时源自 SQL 外键声明，candidate 表示按字段及表名推断。ER 图的基数仅示意，未校验唯一性、可空性或真实数据。
- reviews.json 是用户或 AI 在输出目录中维护的业务说明。扫描读取它并核对来源文件，格式见 [业务说明与证据](flows.md)。
- cache.json 保存规范化的单文件解析结果，仅供本机刷新。索引包含标识符、部分注释、路径、表名和请求路径，可能带内部信息。使用专用本机目录保存，共享前自行核对。
## 关联测试与数据库

```sh
python -I scripts/atlas.py explain "src/checkout.py#submit" --out /maps/shop
python -I scripts/atlas.py tests "src/checkout.py#submit" --out /maps/shop --depth 3
python -I scripts/atlas.py er orders --out /maps/shop
python -I scripts/atlas.py er orders --out /maps/shop --infer --limit 20
```

支持 Python 的 test_ 函数、常见 JS test/it 用例、PHP 测试类的 test 方法和 $tests['名称'] 赋值的函数。测试查询沿反向静态调用关系找候选，保留一条最短路径，默认两层。仅在目标本身是数据表时沿表引用查找。未匹配不代表没有测试。helper 表示可识别的 PHP 简单工厂函数。

ER 默认展示直接关联的显式外键；表名重复时可传完整符号 ID，规范定义优先匹配唯一的 install.sql。候选推断仅针对常见 *_id、单列主键及相近表名。不会把候选边加入调用影响图。SQL 方言、ALTER 语句和多态关系需要额外核对。
