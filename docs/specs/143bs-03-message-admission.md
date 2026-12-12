# Spec143BS S3 同一条消息只接收一次

[总设计](143bs-request-receipts.md) · 在同一次迁移中准备主消息和会话创建所需的数据 · 本片不打开回收

## 1. 把三个问题分开

假设用户在会话 S 发送“检查登录接口”，这次点击的编号为 A。服务为它创建运行 R。

| 问题 | 能回答它的事实 | 不能据此推断 |
|---|---|---|
| 收过 A 吗 | 在 S 中查到 A 的接收记录，指纹一致，绑定 R | 模型一定成功、工具一定完成 |
| 还能看 R 的实时进度吗 | 原 scope 的 RunDelivery 仍持有 R，且属于 S | S 最新一次运行一定就是 R |
| 最后保存了什么 | 会话状态、正式历史和检查点 | 历史里搜不到那句话就能再发 A |

A 超时重试必须继续用 A。用户明确再发一次同样的话，分配 B。两个操作的文字相同也能分别执行。禁止按文本、时间、最新运行或最后一条消息猜测。

## 2. 先固定现状

```text
conversationSubmit → WebApi.start → POST /sessions/S/runs
  → WebService.start → _session_status → delivery.start_receipt
  → 校验 pending_input_ids → RunAPI.prepare_input → HumanMessage(id=A)
  → RunDelivery._launch → pending_receipts / active_by_session → _produce
  → RunAPI.start → _execute → SessionService.arun → _admit → arun
      observation.start → DeliveredRun.observe → _ready → job.started → 202
      SessionPersistence.start → SessionRepo.mark_running → 准备资源 → 模型及工具
      必要保存 → RunUnitOfWork.finish_run → 历史和状态
```

- [Web 发送](../../frontend/src/conversationSubmit.ts) 只在有附件时冻结提交内容。纯文本调用 api.start 时没有传原 ID，再次手动提交可能生成新 UUID。成功后首次 GET run 失败也会进入相同的异常处理。
- [运行登记](../../naiyue_test_agent/application/sessions/session_execution.py) 在 observation.start 之后。[DeliveredRun](../../naiyue_test_agent/web/delivered_run.py) 收到首个事件即可调度 _ready。[应用运行入口](../../naiyue_test_agent/application/sessions/run_api.py) 最终返回要等整个运行结束。两者之间缺少“这条消息已经绑定运行”的明确通知。
- [mark_running](../../naiyue_test_agent/storage/sessions.py) 只更新当前会话，下一轮覆盖 run_id。HumanMessage.id 已可用于对照，但历史写入晚、可压缩、可重新生成，也没有原请求指纹。不能用两者拼出可靠接收记录。

红灯实验用事件卡住 mark_running。首个观察事件已经到达时，断言 HTTP 仍未成功，模型调用数为零。放行事务后阻塞模型，断言 HTTP 已返回、接收记录可查。再放行模型验证最终保存。两个等待点均须有超时保护和 finally 清理。

## 3. 客户端保留同一次点击的身份

### 3.1 Web

在 [conversationSubmit.ts](../../frontend/src/conversationSubmit.ts)、[useComposerImages.ts](../../frontend/src/useComposerImages.ts)、[imageTypes.ts](../../frontend/src/imageTypes.ts) 及[原输入框](../../frontend/src/components/Composer.tsx)上扩展现有“核对原请求”。复用已有草稿归属和冻结能力，纯文本用空图片集合。不要再建一套离线发件箱。

1. 先由 [useSessionCreation](../../frontend/src/useSessionCreation.ts) 按 [S4 创建合同](143bs-04-command-contracts.md#41-创建会话) 完成创建与必要设置。创建、配置、首条消息分别使用各自 ID。创建失联且没有 sid 时，等用户再次发送才重试原创建请求。已有 sid 时只重试详情读取或未完成的设置。读到会话视图后迁移草稿，必要设置确认后才为主消息生成一次 UUID，同时用于请求头和请求体。已发出的主消息只能按下文在原会话核对，不能借创建新会话重发。
2. 冻结当时的服务实例、scope、sid、操作类型、控制目标 rid、实际合并的正文、草稿版本、原会话 revision、图片顺序和内容、待替换输入 ID 及实际发出的可选字段。保留缺省与显式空值的区别。不得用后来切换的会话、模型、活动运行或已编辑内容重组。只在当前页面内存中保留，沿用图片限制，不存浏览器持久存储。
3. 对已有 sid 的主消息和发给指定运行的输入，未确认时防止双击。网络断开、未知 5xx、响应无法解析等情况，保留原请求及后来编辑的草稿。只有用户明确点击“核对原请求”才可在原实例、原目标重送原封请求。若第一次根本没到服务，此操作可能首次提交，界面文案须说明。自动重连只读。
4. 收到有效确认就立即记录 sid、rid 或队列确认，结束此次提交。只清理本次已发内容和对应图片，不覆盖后写的草稿。首次 GET run、SSE 或列表刷新失败，下一次仅重读原 run 及会话。不能从读取失败回到发送分支。
5. 只有能确认原提交未被接收的执行前拒绝才可解除冻结、保留输入供修改。再次核对时的网络、容量或图片预检失败不能证明首次提交未执行。已确认但详情过期时不提供自动重发，重读原会话并提示用户核对。冲突不得换 ID 自动绕过。切换会话要隔离未确认项，服务实例改变或页面重载后不承诺恢复内存请求，不自动重发。
6. [ProjectWorkspace](../../frontend/src/ProjectWorkspace.tsx) 已为已访问的项目分别保留固定的 [WebApi](../../frontend/src/api.ts) 和控制器。沿用这层隔离，不另建跨项目重试队列。调用重试前核对原实例、scope 与实际 API 实例一致，显式传回冻结的 request_id。三个地方都要拦截错投，分别为选择新项目时、等待创建或设置后、真正发请求前。若当前目标与原目标不同，保留原草稿，提示切回原项目核对，不对新项目发送任何旧请求。

### 3.2 CLI 和旧客户端

[terminal_client.py](../../naiyue_test_agent/cli/terminal_client.py) 保留写一次、按原 run 只读重连的策略。核对 [chat.py](../../naiyue_test_agent/cli/chat.py) 在引导、跟进被明确拒绝后转主消息的分支。只有原先允许且确知未接收的情况才能走该分支。已接收、结果过期、状态未知以及 404 都不允许自动改成新消息。打印安全提示，不回显正文和凭据。

固定命令发出时的 scope、sid、rid。现有控制请求的两次 active_run 查询可能落在不同轮次，[S4 §4.3](143bs-04-command-contracts.md#43-引导与跟进) 约束实际目标。旧客户端若自行生成新 UUID，服务无法知道两次点击是否同一意图，不提供按内容去重。跨项目换目标且原缓存已淘汰时不能依赖服务拦截。

## 4. 主消息的接收事实

### 4.1 拟保存的最小数据

在已拥有 S 的项目或聊天 SQLite 库中，建议随会话增加 `naiyue_message_admissions`。每次实际接收的主消息一行。无新数据库、无第二份聊天正文、无 HTTP headers 或响应体。

| 列 | 约束和来源 |
|---|---|
| `session_id TEXT` | 非空，原有会话身份，按当前 scope 的库访问 |
| `request_id TEXT` | 非空，服务验过的规范 UUID，与 session_id 组成主键 |
| `fingerprint BLOB` | 非空，现有 HTTP SHA-256 的 32 字节值，保持 method、path、query、规范 JSON 的计算规则 |
| `run_id TEXT` | 非空，本次实际准入的运行编号。仅接收事实，不随运行状态变化 |

表的用途限定为主消息，操作类型由表本身确定。无需逐事件更新或存运行终态。按主键等值查，使用参数绑定。一条消息的记录与原会话同寿命。分页、压缩、重试模型、重新生成、切换 thread、清空 HTTP 缓存都不能删除。会话正式删除时由 [RunUnitOfWork.delete](../../naiyue_test_agent/storage/unit_of_work.py) 同事务移除。复制或分叉到新会话不继承原请求身份。现有备份按原备份生命周期管理。

**同次迁移为 S4 准备创建字段。** 在现有 naiyue_sessions 上增加以下内部字段。这样每个会话只带一对创建信息，不保存每次重试或失败的历史。

| 结构 | 要求 |
|---|---|
| `create_request_id TEXT` | 创建时的规范 UUID。此前的会话及没有本机 HTTP 身份的创建入口保留 NULL |
| `create_fingerprint BLOB` | 创建时的原指纹，32 字节。与创建编号同时为空或同时有效。之后修改模型、标题等均不更新两列 |
| 部分唯一索引 | `UNIQUE (create_request_id) WHERE create_request_id IS NOT NULL`，限持有当前会话的库。校验原 scope、绑定和可见性，即使数据库被误绑定也不能返回别处的 sid |

创建和主消息的键空间分开。每个项目及普通聊天的库各自查找，不扫描项目目录，不在注册库或服务内存建立备用索引。按原创建或消息动作的真实发生次数计算磁盘增量。删除记录后 SQLite 可复用空间，不能据此承诺文件立即缩小。

**避免对外暴露新字段。** [SessionRepo.list_sessions](../../naiyue_test_agent/storage/sessions.py) 有 SELECT *，经 [legacy_sessions](../../naiyue_test_agent/application/conversation/legacy_history.py) 进入[终端旧库路由](../../naiyue_test_agent/service/legacy_history.py)。在对外投影处列出原有字段。复核 [HostManager 的列表读取](../../naiyue_test_agent/application/projects/host_manager.py)、[侧栏的字段筛选](../../naiyue_test_agent/service/navigation.py) 和其他取整行、导出或序列化路径。普通会话列表、详情、CLI、事件、日志和模型消息均不能出现创建编号或指纹，不能让二进制列造成 JSON 序列化失败。原有请求头及 HumanMessage.id 用途保持。

### 4.2 参数和事务

- [IdempotentCommands](../../naiyue_test_agent/service/receipts.py) 完成认证和规范化后，将已验证的 A 与指纹放入本次 ASGI request.state。共享路由只读服务端产生的数据，校验与 MessageInput 一致。显式传入本次内部启动及持久化链，禁止使用客户端提供的哈希、全局当前请求或模型消息元数据。旧独立 Web、直接应用调用、定时作业等缺少该身份的入口保持原行为，不得因此标记为可回收。
- 优先沿用已有 WebService → RunDelivery → RunAPI 的私有执行入口、prepared admission 和单次 run 对象。公开的 RunAPI.start 签名保持，现有调用和带身份的内部调用汇入同一 _execute。不要复制 _admit、创建第二个运行或为单个确认引入通用事件总线。
- 在 [SessionPersistence.start](../../naiyue_test_agent/application/sessions/session_persistence.py) 原 S2 短锁下保留执行权，释放锁后进入存储。登记同一事务内插入 A → R 并执行现有 mark_running 更新，二者同时提交或同时回滚。数据库唯一约束最后防并发。禁止 INSERT OR REPLACE。发生唯一冲突必须读取原行、核验指纹，不能修改原运行或进入模型。仅识别对应唯一约束，不能吞掉其他存储错误。
- 每次外层未命中，在核对目标会话和权限后，先按 (S, A) 查接收记录，再决定能否按新请求处理。查重须早于内层容量、busy、revision、模型可用性拒绝、pending IDs 校验、图片解码和二次准入。命中且指纹一致走下表，异参冲突。查库失败与确实无行必须区分。外层不提供“这个 ID 曾被淘汰”的标志。当前库结构完整、原会话存在、确实无记录且无受阻或旧历史冲突时，才走新提交的正常校验。并发同键由外层 Task 和 W1 下的 pending 合并，最终由事务防止竞态。
- 启动任务只持有一次性接收通知，随 job 创建，绑定本次实际 run。建议由 arun 在 await 持久化成功后、准备资源前直接通知所属 job。保留观察事件的先后顺序。_ready 只有收到接收确认且对应运行视图已识别同一个 R 时才能发布成功、写内层成功结果、解除 job.started。任意先后、迟到和重复通知都只登记一次。无身份路径不等待该通知。回调只传身份和结算结果，不做 IO。
- 所有原先 _ready 的成功、except、finally 路径都经过相同判定。事务失败要结算等待者，撤销本次 active 与 pending，清理订阅，不允许首个事件制造假 202。事务已提交后观察丢失保留接收事实，沿用 `run_observation_unavailable` 和现有降级策略，不阻止业务收尾。若提交结果不明，先读原行核对，无法查明则保护原 ID 并结束本次等待，禁止重新执行。
- 专测“事务已提交，驱动返回时抛错”。现在 start 异常时清理 _active，而 afinish 发现执行权不在就会跳过保存。在解除本任务的持有关系前复查 A 和会话状态。查到已提交且仍是本次 R，由原任务保持持有关系，进入失败收尾，不启动模型、不返回假 202。确认回滚才释放本次占用。无法判定则标记会话受阻，进入现有恢复流程，不能放行下一轮覆盖。
- 首事件可以晚于 run_started 或永久丢失。producer 结束时任一必要信号仍缺失，必须结算一次失败并移除本任务的 pending。无观察时相同 ID 仍得到可重复的 503。异常或终态之后到达的通知不得重新注册、覆盖原结果或留下永不完成的 future。
- 仅首次接收该提交的执行者负责确认消费相应 pending_input_ids，重查不得第二次移除。原有 [WebService.start](../../naiyue_test_agent/web/service.py) 在 delivery.start 返回后才逐项移除，要把首次接收与重查分开。移除失败保留接收事实，报告核对需求并刷新待处理输入，不能反向认定模型没有启动。

### 4.3 重查和失败合同

先按 [S5](143bs-05-cache-and-acceptance.md) 校验权限、实例和仍在窗口中的请求。以下仅讨论主消息原目标，缓存未命中时按原会话查询。异步返回后复核宿主和会话仍有效。

| 此刻已知情况 | 返回和副作用 |
|---|---|
| 首次请求仍在执行 HTTP 接收 | 等待原 producer，不新增预留、不重复准入 |
| 原完整成功响应仍有效 | 保留原 202 和 R。若之后 GET R 已为 404，转只读历史 |
| 外层未命中，(S, A) 的指纹不一致 | 409 `request_id_conflict`，不覆盖旧行、不进入模型 |
| 外层未命中，A 绑定 R，R 的原视图仍可读 | 重新构造原形状的 202，仅返回 sid 和原 rid，运行中或已结束均可 |
| A 已接收，原 R 无法再订阅 | 拟返回 409 `request_result_expired`，页面提示“这条消息已接收，实时记录已过期，请查看会话历史”。不返回缺 run_id 的成功 |
| 会话已删除或目标无权访问 | 沿用 404 或原权限错误，禁止读取旧消息、附件和运行 |
| 接收状态无法核对 | 拟返回 503 `request_result_unconfirmed`。原记录或受阻状态保持，客户端保留请求，禁止静默重新执行 |
| 确定未接收且没有业务副作用 | 沿用参数、容量、busy 等错误，归还本次预留。核对请求在查库前被拒绝时，首次提交仍可能已接收 |
| 接收后模型、工具、终态保存或通知失败 | 保持原运行状态、错误、恢复和人工复核规则。A 始终是已接收 |

`request_result_expired` 和 `request_result_unconfirmed` 是建议新增的错误码。同步 [Web 错误映射](../../frontend/src/api.ts)、[CLI 错误解析](../../naiyue_test_agent/service/client.py) 和协议文档。不得用 `stale_run` 或 `session_busy` 表示已接收。未知错误仍按原保护策略处理。

### 4.4 升级、重启与锁

1. [基础版本](../../naiyue_test_agent/storage/backup_schema.py) 当前为 25，支持至 27，26 和 27 已用于按需 Wiki 升级。建议以一个组件版本标记 v1 覆盖接收表、会话两列及部分唯一索引，同一次事务内完成，不能在 S4 再迁移一次。不能直接把主版本写成 28 或触发无关记忆迁移。实施时确认组件标记和旧程序兼容策略。
2. 在 [initialize_store](../../naiyue_test_agent/storage/migrations.py) 统一处理新库、旧库和内存库。既有库完全没有该组件时先按原所有权与快照协议做一次可验证备份，已有同次升级备份则复用。即使主版本未变化也要覆盖，目标版本不得小于源版本。组件只存在部分表、列、索引或标记，结构不符或出现未来组件版本时均停止写入，不能当成空表重建。备份失败不变更库。同步 [快照校验](../../naiyue_test_agent/storage/backup_schema.py)、[恢复入口](../../naiyue_test_agent/storage/restore.py) 和数据库打开路径。
3. 不猜测升级前的消息指纹。若历史已有同 ID 但没有可验证接收事实，遇到可识别冲突时拒绝并提示核对。旧实例的全部 ID 无法补齐。重启后原客户端先重新握手、读历史，不自动重发。新登记的 A 在持久库原会话内仍阻止重复执行。内存库、旧备份恢复、跨项目和跨实例不扩展为全局承诺。
4. 新增的接收路径不持 W1 等待 SQLite、模型或 job.started。不在 W3 或 S2 下回调取其他锁。不在数据库事务内发事件、发网络请求。按 [锁表](../lock-hierarchy.md) 复核 W1、W2、W3、S1、S2 及应用准入锁。只有本任务仍拥有该键时才清理，避免旧回调清掉后来的任务。

## 5. 验收清单

| 测试组 | 必须同时断言 |
|---|---|
| 并发与掉线 | 同 ID 并发 20 次，中间断开第一个等待者，只有一个 R、一条接收记录、一次模型及一次可计数工具动作。不同 ID 同文可在前次结束后再执行 |
| 时序与故障 | 分别卡住事务、首事件和模型。注入回滚、提交返回不明、掉全部事件、必要保存失败。没有假确认、重复动作或悬挂的等待者 |
| 原消息 | 文字、图片、待替换项、旧 revision、换模型、R 后又出现 R2、结束后重查。业务重查优先，不重复图片处理或删除，始终不误认 R2 |
| 生命周期 | 视图淘汰、压缩、重新生成、删会话、重开磁盘库、不同 scope、旧备份、临时范围销毁。检查库内关联、原 ID 和权限边界 |
| 迁移 | 新库及旧版夹具、25/26/27、重复打开、只有半套结构、备份失败、回滚和恢复，验证原 Wiki 版本与历史保持，内存库不创建磁盘备份 |
| 客户端 | 断在 POST 前、已提交但收不到响应、202 后 GET 失败、重连、换会话、新草稿、实例变化、CLI 引导回退。切换项目后原请求不得发往新项目，检查 method、URL、实例头、ID、请求体和次数 |
| 存储归属 | 普通聊天与两个项目各用独立临时库，检查原库命中、其他库不被打开。重试不增加行数，删除失败两类数据一起回滚。旧库列表对外字段不变，响应不含原始摘要 |
| 实际缓存失效 | 用可控时钟或容量压力让外层键真正消失，清掉内层成功副本，再重试同 ID 和同会话异参。仅依靠业务行仍能认出旧运行和冲突 |

扩展 `tests/test_web_delivery.py`、`test_web_image_inputs.py`、`test_observation_isolation.py`、`test_web_session_management.py`、`test_storage_migrations.py`、`test_storage_backup_validation.py`、`test_terminal_failure_boundaries.py`。前端扩展 `image-submit-recovery.test.tsx`、`session-creation.test.tsx`、`cross-session-concurrency.test.tsx`，将纯文本和图片分别列为用例。S3 可用直接查询接收事实和模拟丢弃原响应测试，本片不提前启用线上淘汰。
