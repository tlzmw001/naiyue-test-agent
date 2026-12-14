# 143BT-S3 · 保存并应用、并发和结果核对

[总 Spec](143bt-model-settings.md) · 依赖 [S2](143bt-02-edit-contract.md)。目标是浏览器一次保存，文件和运行目录均生效。S4 复用本片的命令安全与核对规则。

## 1. 路由合同

下表相对 `/api/v1`。新增配置路由走服务级客户端，不带 scope。旧接口保留 HTTP 形状及当前调用者兼容性。

| 方法与路径 | 用途 | 结果 |
| --- | --- | --- |
| GET /models/config | 读 S2 脱敏快照 | ready / missing |
| POST /models/config/save | S2 请求结构，禁止 test_model_id | 200，`{request_id,revision,applied:true,warning?}`，新 revision 基于落盘字节 |
| POST /models/config/test | [S4](143bt-04-connection-test.md) 单模型测试 | 200，受控的测试结果 |
| GET /models/config/requests/{action}/{request_id} | action 只接受 save、test，按原目标查回执 | 200 running / finished；404 无法确认 |
| POST /models/refresh | 手工加载服务端文件，继续使用原接口和响应 | 成功返回既有模型选项。忙碌 409，无效 422，不写文件 |
| GET /scopes/{scope}/models | 已生效的选择器数据 | 沿用原有列表，不增加地址或密钥 |

### 认证与回执

- [BrowserBoundary](../../naiyue_test_agent/service/browser.py) 通用逻辑只在有实例头时核对。新 config 路由整段参照 [cache_cleanup](../../naiyue_test_agent/service/cache_cleanup.py) 维护接口，在命中回执前强制 Host、Bearer、实例头和 [Origin 规则](../../naiyue_test_agent/web/auth.py)，业务路由再次校验。实例缺失或变化拒绝。不能借重放绕过授权。不接受额外 query、图片或自选请求头转发。
- [IdempotentCommands](../../naiyue_test_agent/service/receipts.py) 保留原来的认证、请求尺寸、UUID、内容指纹、在途共享和容量预留。两条新增 POST 校验规范小写请求 ID 且头体相同，在计算指纹前拒绝重复 JSON 键。只为两个精确路径增加 `target=(method,path)`，操作名在服务端映射，不接收任意查找路径。不能在缓存里存明文请求、验证异常或可恢复密钥的对象。
- 在途或回执仍在时，同 ID 同参数共享原结果，异体、异目标返回 `request_id_conflict`。现有作用域的 `_recoverable_status` 不会自动覆盖新路径；显式令这两条命令的**已确定完成**结果进入现有可回收集合，包括外部测试拒绝或超时的已知本地终态。明确执行前拒绝按 rejected 释放。提交结果不明沿原保护策略，绝不能把未知标为未执行。其他业务的策略保持不变。
- 查询先 expire，再按目标 lookup。进行中返回 `{state:"running",request_id}`，完成返回 `{state:"finished",request_id,http_status,result}` 或 error，嵌套原受控内容。不存在、目标不匹配、已淘汰统一 `404 model_config_request_not_found`。禁止重新执行、等待供应商或返回原始请求。继续用 [143BS](143bs-request-receipts.md) 的 TTL 和容量回收，允许提前淘汰。只保证回执存在时的重放语义，不能保证跨重启、过期或跨服务实例恰好一次。
- 页面断线只查询同一实例下的原操作。没拿到确认时，提示「无法确认保存结果，请重新读取配置」或「无法确认测试结果，请勿重复点击，原请求可能已计费」。不自动重新 POST，重读到新版也不能据此归因于本次保存。手动从文件加载保持既有接口，无新查询路由。成功结果尽量小，在有副作用之前确认能放入帧预算。

S2 的读取类错误中，损坏内容用 422，IO、权限或非常规文件用 `503 model_config_unreadable`。文件快照或成功回执超预算用 `503 model_config_too_large`。必须以候选的脱敏 GET 快照也能放入预算作为保存条件，避免保存后无法再用界面读取。请求体超限由现有中间件返回 413。

## 2. 保存的正常调用链

以把 `main` 的上游名从 A 改成 B 为例，已经存在的会话仍选择 `main`。

1. 服务路由调用应用级保存入口。由 [ApplicationLifetime.operation](../../naiyue_test_agent/application/lifetime.py) 覆盖到清理结束。由 [DeferredModels](../../naiyue_test_agent/application/service_application.py) 持有发布权；读取、手工刷新、首次加载和保存使用同一个目录所有者。不要由路由直接操作 models.value 或在持锁时递归调用 refresh。
2. 取 G5。短取 A1，复用刷新时的 `admission.active_count()` 和 `background_busy()`，检查所有本机项目及普通会话。忙则返回 `409 model_config_refresh_busy`。释放 A1 后按 S2 读原件并核对版本，构建私有候选。文件已被改动或出现/消失则 `409 model_config_conflict`。
3. 从候选生成确定的 UTF-8 v1 JSON 字节，禁止 NaN，不写派生状态。使用该份字节解析、调用 `catalog_from_configuration`、`prepare_async_clients(network=settings.model_network)`。复用 refresh 对 enabled 且实际注册 memory 的模型、subagents 与 permissions.auto 所引用 ID 的校验以及 `install_model_usage_callback`。不调用模型，不启动 Agent，不改 settings.toml。首次加载、手工刷新和保存共用必要的准备、发布和失败收尾，不保留第二套发布分支。
4. 参考 [ServiceOwner.publish](../../naiyue_test_agent/service/ownership.py) 在相同目录以独占方式创建临时文件，写入、flush、fsync 并关闭句柄。阻塞准备走 [acquire_blocking / run_blocking](../../naiyue_test_agent/agent_runtime/async_utils.py)。与旧件最后一次比对版本，复核规范目标和文件类型。填充好的响应字段及候选均在提交前就绪。
5. 仍持 G5，取 A1 后再查占用。仅在均通过时对同目录临时文件执行 `os.replace`，成功后紧接着交换 `self.value`。两步之间无 await、回调、日志、序列化或用户逻辑。A1 内只允许此次短文件替换及指针交换，禁止构造客户端、网络、读大文件、刷盘、等待线程或关闭资源。替换失败不切目录。S3 同步更新[锁层级](../lock-hierarchy.md)的 G5 → A1 短区和文件操作说明，复核运行准入、后台任务与关服的反向路径。
6. 释放 A1。跟随现有平台能力同步目录，等待旧客户端关闭，再释放 G5。明确成功后浏览器重新 GET 编辑快照和活动工作区模型列表。旧会话下一次请求解析 `main` 会使用 B，不重建会话、不清空草稿。

**一致性边界**　服务内对同一 G5 的写入串行。手工编辑器、其他独立服务进程不受该锁控制。版本复查能发现已发生的变化，不能承诺外部写者在最后检查和替换之间绝无竞争。文件原子替换和内存交换没有跨进程事务。若替换后进程退出，重启从磁盘重新构建，客户端未取得确认时按未知处理。

## 3. 文件、取消与失败

- 写入只限启动时指定的目标。拒绝非常规对象、运行中被换成链接或父路径已改向的目标。缺省应用目录按已有启动逻辑创建；自选路径父目录不存在、权限不足、只读或被占用时明确失败，不换目录、不提权。保留既有“可读文件可加载”的行为。
- 临时件与正式件不得扩大凭证读取范围。POSIX 新建仅文件所有者可读写，旧件不放宽已有保护，不把无权写的旧文件通过替换绕开。Windows 验收关注目录继承、旧 ACL 与文件占用，不把 Unix mode 当作 Windows 权限保证。无法安全保持写入边界时拒绝并提供手工编辑入口。不得写含密钥的备份、日志或持久化请求体。
- 构造失败、引用缺失、临时写失败、版本变化、第二次忙碌或发布前取消，均不覆盖旧配置。等待已启动的工作结束，只关闭本次尚未发布的候选和清除本次临时件，原失败保留。构造或准备中途失败也需回收已经拥有的资源。
- 替换和发布后不可因客户端断线、旧目录关闭失败或后续读取失败而回滚。目录同步失败用 `warning=durability_unconfirmed` 提示已应用但持久性未确认。旧客户端关闭失败沿用安全诊断。取消清理走 await_settled，不能误关新目录。系统异常无法确认提交时返回 `503 request_result_unconfirmed`。
- 校验失败 422 指向字段。确定未落盘的保存错误 `model_config_write_failed` 返回 503 并保留草稿。已成功但列表读取失败只提供重读。所有失败只记录阶段和安全错误类别，禁止原请求、URL、Key、响应正文、字段值或异常 repr 进入日志。

## 4. 接线和红灯

修改 S2 的应用、路由、[service_application.py](../../naiyue_test_agent/application/service_application.py)、[browser.py](../../naiyue_test_agent/service/browser.py)、[receipts.py](../../naiyue_test_agent/service/receipts.py)。私有文件写入与策略合并若混杂，单独放 `application/model_settings/local_file.py`，不复制刷新入口。更新 [143BS 的命令表](143bs-04-command-contracts.md)，原 35 个命令的统计标注版本边界。

- 扩展 [test_service_lazy_application.py](../../tests/test_service_lazy_application.py)、[test_service_protocol.py](../../tests/test_service_protocol.py)、[test_service_receipts.py](../../tests/test_service_receipts.py) 以及 S2 专项。先证实旧接口无法保存，再验证首次建立、已有打开的多个作用域同 ID 改名、关闭旧客户端、保留默认与已有会话、重启重读。
- 采用事件屏障控制准备、最后复查、替换、清理。验证两人同版保存仅一人成功、保存与手工刷新相遇、准备期间开始运行或记忆任务、关服排空、断线后仍可核对、取消及故障注入。对磁盘字节、目录对象、实际下次调用参数及客户端释放各自断言。
- 对新命令验证缺少实例头、同 ID 异体、重复 JSON 键、超预算、TTL 与容量淘汰、错误操作查询、过期及重启后不自动提交、无密钥残留。重跑原缓存清理与停止命令的保护测试。
