# CoffeeOps 门店运营工作台

主要工作台是 **门店运营日历**。周排班、菜单、专席预约、制作台和替班协商共用日历数据库。总览还提供固定周协商演练、十店高峰调度和跨班表记录搜索。

## 本机启动

[下载项目 ZIP](https://github.com/aaa493/CoffeeOps_Integrated/archive/refs/heads/main.zip) 并解压，进入包含 `app.py` 的目录。也可以用 Git 下载：

```shell
git clone https://github.com/aaa493/CoffeeOps_Integrated.git
cd CoffeeOps_Integrated
```

使用带 sqlite3 的 Python 3.9 或更高版本。服务和测试只使用标准库，浏览器端使用原生 JavaScript。离线启动无需安装第三方包或配置 API Key。

```powershell
python app.py --offline
```

打开 [运营总览](http://127.0.0.1:8010/)。整合版默认使用 8010，三个原项目默认使用 8000。若通过环境变量或参数自定义了端口，请使用启动时显示的地址。按 Ctrl+C 结束服务。

下载包在 `data/` 中附带日历、固定周协商和十店调度三份 SQLite 数据库。默认启动会读取这些记录，后续操作保存在本机的同一份库里。若想使用全新的示例班表，可指定一个新目录，例如 `python app.py --offline --data-dir ./my-data`。若端口已被占用，可添加 `--port 0` 使用空闲端口。相对参数路径从命令所在目录解析。

在总览选一个班表，输入“林可周一早班请假”。缺信息时可继续补充，受理后点击“办理”查看候选人或审核方案。日历运营的“周一”指班表所选周，总览默认使用北京时间当前周；另外两个班表使用各自的固定演示周。员工数按班表档案统计，同名人员分别计数。

|工作台|业务入口与保留能力|
|---|---|
|门店运营日历 `/calendar/`|周排班、工资成本、应急审批、整班和分段替班；按日期预约 `/calendar/menu` 及制作队列 `/calendar/bar`|
|专席与替班协商 `/studio/`|逐人邀请、拒绝、还价、分段承诺和奖励；菜单 `/studio/menu` 与制作台 `/studio/bar` 使用同一份班表，支持预约改撤、远程核单与设备变更|
|十店高峰调度 `/coverage/`|逐段查看休息与交接、高峰配置和成本依据；确认替班报价或三资深组合，记录店长决定，查看规则和独立试算|

## 在日历中办理一份预约

1. 打开 [门店运营日历](http://127.0.0.1:8010/calendar/)，选门店与日期。“当日专席与预约”显示专席班次和已登记的订单。
2. 点击“打开菜单”。20 款饮品沿用原菜单，两款限定提供带制作人与完整时段的预约。选一个营业日，例如下周一，为禾岸咖啡预约上午的霁月桂香虹吸。保存回执上的预约码。
3. 打开“查看制作队列”。制作台支持核单、远程支援、设备切换、开工与出品。每个日历库使用一个两店共享的运营演示时钟，首次初始化为上海当天 08:30。筛选预约日期只切换视图；在制作台显式调整时钟可演练预约起点和结束时间。
4. 从日历提交当日请假。待处理的缺岗会影响可约时段，合资格人员确认替班后重新核算。歇店时段暂停接单，批准降级的时段按三兼职覆盖规则开放快取批次饮品。已受理的订单保留回执，制作条件变化时可查看原因、改约或取消。
5. 在请假分析中选择整班邀请，或展开“员工回复与分段接力”。录入拒绝原因或明确可接时段，例如“06:30 到 10:00”。承诺占用当周可用工时，全部缺口覆盖后一次写入班次、分人奖励及跨店备案。交接点须避开限定饮品制作时段。店长可在落班前释放承诺。

日历里的员工偏好、设备状态、预约和协商记录均属于日历库。旧 A 库中的预约只保存星期，继续从固定周演练查询和处理。日历库升级到版本 6 时补建专席和预约表，并给已有有效周补齐专席班次。新增两名专席的时薪留空，待补充实际费率。

## 可选模型与临时演示

需要云端抽取时，复制 `.env.example` 为 `.env`，填写 COFFEEOPS_MODEL、COFFEEOPS_API_BASE 和服务商所需的 COFFEEOPS_API_KEY，然后运行 `python app.py`。API_BASE 为兼容接口的基础地址，客户端追加 `/chat/completions`。默认基础地址为 `https://api.openai.com/v1`。启用模型会向配置的服务发送该班表员工姓名和本次请假对话，确认落班仍在本机事务内执行。

配置优先级为显式命令行参数、进程环境变量、项目 .env、内置默认值。`--offline` 强制使用本地解析。支持的端口、数据目录及日志等级见模板。HTTP 日志输出到标准错误，包含方法、路径和状态码。

```powershell
python app.py --demo --offline --port 8021 --ai-calls 100
```

演示模式为每个访客创建独立的十店班表，关闭服务后清理。分析额度为全场共用，支持离线练习。对外演示涉及 Secure Cookie，需由 HTTPS 反向代理转到回环端口。常规本地工作台面向受信用户。审批、奖金、工资和出品动作均为本地业务记录。

## 从旧工程导入数据

每条命令读取指定源库，在目标目录的临时副本上升级，通过 integrity_check 和 foreign_key_check 后发布到新文件。同名目标存在时会退出。可将三份旧库导入同一新目录，再用该目录启动。请使用停止写入的源库或一致性备份，目标文件系统需支持硬链接。

```powershell
python app.py --data-dir ./imported import-db studio ../a_CoffeeOps_AI/CoffeeOps_AI/coffeeops.sqlite3
python app.py --data-dir ./imported import-db calendar ../b_CoffeeOps_AI/coffeeops.sqlite3
python app.py --data-dir ./imported import-db coverage ../c_CoffeeOps_AI/coffeeops.sqlite3
python app.py --offline --data-dir ./imported
```

数据库内的 ID 和历史外键保持原有含义。跨班表引用使用 `(workspace, id)`。导入工具识别这次审查的三份旧库及其受支持结构，对无法识别的结构或超出支持范围的版本报错。源工程本机模型配置不会参与导入。

## 目录与调用关系

```text
app.py                   启动、配置解析、导入命令
coffeeops/
  server.py              静态资源、HTTP 路由、响应和异常映射
  workspaces.py          策略注册、初始化、总览只读查询
  commands.py            JSON 参数到业务命令的转换
  intake.py / leaves.py  请假意图校验、定位班次、事务内登记和复核
  counter_schema.py      菜单与制作台共享表定义
  database.py            SQLite 连接、事务、只读快照、通用查询
  config.py / model.py   环境配置与模型客户端
  weekday.py             固定周请假解析，按策略传入班段
  migration.py / demo.py 旧库导入及访客隔离
  studio/                接力、预约、资格与奖励
  calendar/              周计划、工资、应急审批、日期预约及分段接力
  coverage/              分段覆盖、团队规划与决策证据
web/                     运营总览、共享请求客户端和组件、三个工作台视图
tests/                   原有回归、HTTP 集成、模型协议、配置测试
scripts/smoke.py         真实进程启动与可选浏览器检查
docs/                    十店规则及本次验收记录
.env.example             本地配置模板
```

请求入口先校验 JSON 类型和长度。请假受理在数据库事务外解析消息，再在写事务中定位班次、登记申请并调用所属策略复核。确认、接力奖励、团队增援继续由领域层在事务内完成。总览依次读取各库一致性快照，各班表可独立写入；总览跨库没有全局时点一致性。

## 接口

|方法与路径|契约|
|---|---|
|GET `/api/overview`|返回各工作台人数、班次数和带 workspace 的请假索引。日历班次数按当前周，记录检索含历史|
|GET `/api/{workspace}/dashboard`|共有 staff、shifts、requests、audit；日历支持 date、history=1，十店额外返回 timeline、peaks，协商返回 segments|
|POST `/api/{workspace}/analyze`|传 message 或 messages（最多 8 轮，每条 600 字）；日历可附 date。返回 question 追问，或 results 数组|
|GET `/api/{workspace}/pending-case?id=1`|按当前班表复核并返回案件。页面可用 /{workspace}/#request-1 打开详情|
|POST `/api/{workspace}/confirm`|传 request_id、replacement。协商可带邀请区间 expected，覆盖可带 quote 复核报价|
|POST 专属动作|studio 支持 decline、counter、resume、review、menu、bar；calendar 支持 invite、decline、counter、release、review、cancel、reset-week、menu、bar；coverage 支持 confirm-team、manager-review|
|GET `/api/coverage/team-example`|独立临时班表上的三资深方案|

日历菜单以 date（YYYY-MM-DD）定位时段，菜单和制作台返回的订单同时含 date 和 day（周一为 0）。制作台 desk 按 store 和 date 取队列，顾客 lookup 通过 ticket 查询。calendar/dashboard 的 bookings 返回所选周订单。

POST 使用 application/json。错误以 HTTP 状态码和 `{"error":"原因"}` 返回。把“职位、工时、技能”和“确认依据”扩展在对应策略中；公共入口只承担消息、路由、鉴别班表和错误映射。新增策略时同步登记工作台、领域命令及其测试。

## 验证

```powershell
python -B -m unittest discover -s tests -v
python -B scripts/smoke.py
python -B scripts/smoke.py --browser chrome
```

前两项仅需 Python。第三项需 Chrome，也可将 --browser 指向 Chromium 或 Edge 可执行文件。测试和启动检查使用临时数据目录。详见 [验收记录](docs/验收记录.md)。

