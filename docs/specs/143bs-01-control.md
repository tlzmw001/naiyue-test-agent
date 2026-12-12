# Spec143BS S1 让停止操作不依赖普通请求的剩余空间

[总设计](143bs-request-receipts.md) · 第一个可交付切片

## 1. 先用一个失败场景固定边界

用户有一个正在运行的任务，队列里还有未消费的文字和图片。普通响应只剩半个最大帧。此时新消息应该被拒绝，停止当前任务仍应成功，用户能看到未消费的输入。管理员随后执行 `nyt service stop`，服务进入现有收尾流程。收到停止确认与任务完成是两个时点。

现在 `cli/service.py:main` → `ServiceClient.connect` 握手成功 → POST shutdown → `CommandReceipts.execute` 拒绝，路由没机会调用 shutdown。运行控制还有 `RunDelivery.control → _cached` 第二个门槛。只改一个位置不能通过本片。

## 2. 红灯与诊断

在临时服务注入可计数的 shutdown 回调。分别用已完成且必须保留的回执、受事件阻塞的命令、独立缩小的 delivery 上限填满窗口。验证新普通请求无业务副作用，并先记录当前停服、停运行失败。不要对用户真实进程发停止命令。

保留 HTTP 409 和 `error.code=request_window_full`。拟新增可选 `error.reason`，只用小写字母与下划线。容量失败只说明本次尝试未获执行名额，不能证明以前的传输未被接收。查到旧结果、未知结果、权限失败都不能伪装成这个错误。

| reason | 何时产生 | 界面动作 |
|---|---|---|
| `service_count` | 外层已无可回收名额，条数不足 | 提示保留记录占满，核对现有任务后可正常关闭服务 |
| `service_bytes` | 条数足够，必要结果占用导致预留不下新帧 | 同上，说明是响应空间 |
| `in_flight` | 去掉在途占用后，条数和字节都能满足 | 提示有命令正在处理，稍后再试，保留草稿 |
| `delivery_count` | 内层独立检查拒绝新请求 | 提示当前项目或聊天范围的已保留记录已满 |
| `control_busy` | 独立控制名额暂时占用 | 等待当前控制确认，先读目标状态，不能重发消息 |
| `run_input_count` | [S4](143bs-04-command-contracts.md) 中本次运行接收的引导与跟进数量已达上限 | 保留草稿，提示本次运行暂不能追加，可停止或等结束后由用户决定是否发送。不得自动转为新主消息 |

按实际拒绝层返回，外层依次判断是否仅在途造成、数量、字节。`run_input_count` 只由本次运行的入队检查产生，`control_busy` 只描述当前有另一次停止在处理。未识别 reason 或旧版只返回 code 时给通用可操作提示。区分 `run_capacity_exceeded`、`session_busy`、`image_input_busy`、`temporary_window_full` 和 `output_confirmation_window_full`。

仅在拒绝时记录一次安全诊断。给出层、原因、已完成条数、在途条数、实际响应字节、预留字节、上限、当次回收数和受保护数。复用 `diagnostics.py:SafeDiagnosticFormatter` 与字段允许表，测试读取格式化输出，不能仅检查内存中的 LogRecord。不要记录原 URL、参数、正文、指纹、附件、凭据或完整标识。诊断失败不改变主结果。

## 3. 控制入口

### 3.1 正常退出

- 精确匹配 `POST /api/v1/shutdown`。保留 BrowserBoundary、认证、实例校验、关闭状态、UUID/正文一致性、帧限制及冲突校验。禁止前缀放行、跳过 FastAPI 依赖或由客户端自行声明控制权限。
- 在普通预算检查之前走服务实例唯一的退出状态。首次合法调用同步标记正在请求退出，再调用原 shutdown 回调。成功仅返回 `200 {"accepted":true}`。同一请求并发只触发一次，已进入 closing 仍沿用 `service_closing`。没有回调维持 `service_shutdown_unavailable`，失败不得返回成功。
- 不在路由里直接等待整个服务结束。沿 `ServiceServer.shutdown → ScopeServices.shutdown → _shutdown` 封口，关闭持有者、排空已接命令、释放发现记录和服务锁。验证直接 lifespan 退出和信号路径仍共享同一关闭任务。`nyt service stop` 仍只连接现有服务。

### 3.2 活动运行和暂停审批

仅以下请求使用独立控制容量。

| 方法和目标 | 必须保留的检查 | 原成功结果 |
|---|---|---|
| POST `/scopes/{scope_id}/runs/{run_id}/controls`，`kind=stop` | `ControlInput` 禁止附带输入，首次动作核对活动 run，子目标核对 agent_path、实际子实例和适用的审批批次 | 202，保留 `accepted/kind/retained/retained_inputs` |
| POST `/scopes/{scope_id}/sessions/{session_id}/approvals/stop` | `ApprovalStopInput`、原 session、origin_run_id、approval_batch_id、paused_root、人工复核限制 | 202，返回收尾运行的 session_id 和 run_id |

上表相对 `/api/v1`。普通审批、引导、跟进、后台 Shell 任务停止和各类资源释放都不获得这两个入口的特权。保留路由原校验。外层只据已认证的精确方法、路径、解析出的类型安排容量。非法形状不得占长期控制位。

1. 先检查同 ID 的原任务、回执或冲突。建议在现有 CommandReceipts 中单独允许 **一个在途停止命令**，预留最多一个现有最大帧。shutdown 独立，永不等待此位。仅防止普通流量饿死控制请求，不保证任意数量并发停止同时成功。
2. 内层在启动和控制两个入口明确传递已校验的停止语义。对新 stop 跳过普通历史上限，保留 W1/W2、重复请求检查、目标检查和应用层权限。暂停审批停止沿用现有 `_admit` 对 stop 的特殊准入，不能转成 approve。
3. 同 ID 正在执行时合并等待。停止命令结算后，移除服务层在途键及预留，只在下面的目标上保存首份结果和用于核对的请求编号、指纹。目标在就能按原请求核对，目标消失即释放。新的 ID 不能反复排空队列。不得把已结束目标的停止编号放入另一个全局集合。
4. 保留调用方断开后由 producer 完成的行为，关闭期间纳入 drain。失败先确认是否已动过队列，再区分拒绝和未确认。停止不等待图片预处理，不持 W2 进行图片 IO。控制名额、单次运行的输入上限和普通回执容量彼此独立。

### 3.3 目标如何接管结果

| 操作 | 结果归属和重查路径 | 终止条件 |
|---|---|---|
| 根停止 | 在对应 DeliveredRun 保存首次结果。W2 下先比原 ID 和指纹，再决定是否允许首次停止。先捕获未消费输入，再让停止状态对重复调用可见 | 运行结束后仍可核对，随该视图被 _prune、forget_session 或宿主关闭清除 |
| 子停止 | 按根 rid 和实际 agent_run_id 绑定到对应子实例的视图，保存首次结果，原批次存在时一起核对。不得只按可复用路径命中 | 同一子实例只存一份，子视图退出即删除。禁止保留独立的历史子实例索引 |
| 暂停审批停止 | 在 [WebService.stop_approval](../../naiyue_test_agent/web/service.py) 对应的 W1 分支先复核已有收尾记录，再看当前批次。使用 sid、origin_run_id、approval_batch_id 和原请求定位收尾运行，区分普通审批与审批停止 | 交给收尾运行视图，随其释放。批次失效后沿用 stale_approval，不能再恢复一次 |

- [ControlQueue.request_scope_stop](../../naiyue_test_agent/application/sessions/session_controls.py) 对已有停止请求可返回空列表，close_control_window 还会清停止标志。要从首份结果重放 retained 和 retained_inputs。Web 与 CLI 按原操作只消费一次。复用现有运行数据，避免把同一批文本放进多张表。目标已删除或运行视图消失返回原 404。审批停止若原批次已失效且视图不在，按上表拒绝。
- [ControlInput](../../naiyue_test_agent/web/schemas.py) 的子运行编号和批次现在都是可选项。[CLI](../../naiyue_test_agent/cli/cli_approval.py) 目前可以只传路径。新客户端应固定实际子实例和适用批次，核对时不得重新选择同路径的新实例。旧客户端缺少关联信息且无法唯一、安全地识别原目标时明确拒绝，不能推断为当前子任务。
- 在途位置释放前，原目标先接管结果。服务层跨项目冲突检查止于在途键释放，此后只查原目标。目标内相同 ID 异参仍拒绝。核对收尾运行只读本范围现有视图，不创建全局反向索引。被拒绝的无效停止不累计历史。
- 控制结果仍有帧限制。动作已发生但组装失败、超帧或响应丢失时，保护原停止事实及可用的首份数据。通过原公开错误和只读状态核对，不得假报未接收、截断后宣称全部取回或再次执行。暂停审批若启动结果未明且未生成可用视图，复用原会话受阻或人工复核状态阻止重复恢复，不能只靠丢掉等待任务解除阻断。

## 4. 改动位置与通过标准

- 服务端在 [receipts.py](../../naiyue_test_agent/service/receipts.py)、[app.py](../../naiyue_test_agent/service/app.py)、[run_delivery.py](../../naiyue_test_agent/web/run_delivery.py)、[delivered_run.py](../../naiyue_test_agent/web/delivered_run.py) 与现有停止路由接线。核对 [服务关闭顺序](../../naiyue_test_agent/service/scopes.py) 和 [锁表 W1–W3](../lock-hierarchy.md)。新增控制预留、作用域或嵌套时同片更新锁表，不能从 W3 回调 W1/W2。
- [WebApi.response 与 errorText](../../frontend/src/api.ts) 保留可选安全 reason，兼容现有仅传 code 的 ApiError。同步 `cacheCleanupApi.ts`、`components/CacheCleanupDialog.tsx`，不能让缓存清理操作被误认为清理 HTTP 回执。CLI 复用 [ServiceError.reason](../../naiyue_test_agent/service/client.py)，更新 `cli/chat.py`、`cli/cli_approval.py` 的“未接收”和“未知”分流。
- 红灯优先扩展 `tests/test_service_protocol.py`、`test_service_cli.py`、`test_service_tcp.py`、`test_web_concurrent_approvals.py`、`test_web_subagent_stop.py`、`test_web_image_limits.py` 和 `test_web_session_management.py`。双层同时满时测试根、子、暂停审批，错误 origin、过期批次、假 kind、同 ID 异参都要失败且无作用。关闭计数恰好一次，普通命令仍受限。
- Web 测试覆盖新旧错误信封、草稿保留、首份 retained 不重复追加。CLI 验证空闲停服不启动服务、活动 SSE 可正常排空、同实例退出回调和锁释放。反复停止多个不同目标，检查在途位每次结算后都归零。让运行视图实际淘汰，断言没有对应停止记录残留。单次运行的引导与跟进额度用尽后，根停止和审批停止仍可用。S1 不开启普通回执回收。
