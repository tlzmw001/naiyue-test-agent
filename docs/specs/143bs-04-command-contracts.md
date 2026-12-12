# Spec143BS S4 逐项决定旧答复能否删除

[总设计](143bs-request-receipts.md) · 本片核对每个消费者，实际回收在 S5 开启

## 1. 判断规则

先问两件事。删掉完整答复后，能不能判断它做过了？原调用方还要拿到哪些数据才能继续？例如提交消息要知道原运行编号，停止要取回尚未处理的输入，清理磁盘文件要查原清理报告。这三种结果不能一起删。

下表是 [create_service_app](../../naiyue_test_agent/service/app.py) 注册到本机 `/api/v1` 的 35 个非只读方法和路径，含握手。GET、HEAD、OPTIONS 及其他协议不进入本表。

- **可回收** 只指满足本片条件的成功响应。结算不明、缺少必要接收关系、结果超帧、依赖仍未切换的情况继续保护。只核对原操作的结果和明确执行前拒绝按 S5 释放。例外为 prepare 的成功 200，它提供本次完整会话视图，即使无需写入也按短期快照处理。
- **保留** 沿用目前的结果与生命周期。成功写入后不能因为当前值相同就重放命令。即使首次设置是 A，用户后来已经设置 B，执行旧命令会覆盖 B。
- **控制** 按 [S1](143bs-01-control.md) 的独立容量和目标生命周期。**旁路** 仅指不保留普通命令回执，原认证与协议检查继续生效。
- 业务成功标记由服务端相应分支给出。一个方法和路径可以承载多种操作。不要仅凭 HTTP 2xx、URL 后缀或一段客户端 JSON 判断可回收。未列新命令运行时默认保留，路由清单测试须报出差异。

## 2. 全局和项目相关的 14 项

| 方法 | 路径 | 决策 | 合同或保留原因 |
|---|---|---|---|
| POST | `/api/v1/handshake` | 旁路 | 仅校验并返回实例与协议信息，保留现有例外 |
| POST | `/api/v1/shutdown` | 控制 | 实例只请求一次退出，不占用普通历史 |
| POST | `/api/v1/models/refresh` | 保留 | 会重新加载配置，当前模型列表不能证明旧请求已完成 |
| POST | `/api/v1/projects/reconcile` | 保留 | 可能推进一项或多项待完成操作 |
| POST | `/api/v1/projects/local` | 保留 | 登记或选择项目，重试可能继续执行项目操作 |
| POST | `/api/v1/projects/create` | 保留 | 可能创建目录和 Git 仓库，不能再次建目录 |
| PATCH | `/api/v1/projects/{project_id}` | 保留 | 旧名称不能覆盖新名称 |
| DELETE | `/api/v1/projects/{project_id}` | 保留 | 移除前先关闭宿主，重试不得影响新宿主 |
| POST | `/api/v1/projects/{project_id}/relocate` | 保留 | 目录信任和预期根绑定原操作，不能以当前根重做 |
| POST | `/api/v1/projects/{project_id}/close` | 保留 | 旧关闭不得关闭后来重新打开的项目 |
| POST | `/api/v1/maintenance/cache-cleanup` | 保留 | 断线恢复需查原请求运行中或最终清理报告，适用更严格实例检查 |
| POST | `/api/v1/temporary` | 保留 | 原票据及根目录归属不能重新生成，独立 ticket 上限 |
| DELETE | `/api/v1/temporary/{identity}` | 保留 | 保留关闭结果，范围内其他命令按现有销毁协议结算 |
| POST | `/api/v1/terminal/prepare` | 保留 | 项目选择可能触发登记及信任流程，和会话准备分开 |

## 3. 作用范围内的 21 项

| 方法 | 路径 | 决策 | 合同或保留原因 |
|---|---|---|---|
| POST | `/api/v1/scopes/{scope_id}/mcp/refresh` | 保留 | 连接和工具发现可能再次发生 |
| POST | `/api/v1/scopes/{scope_id}/sessions` | 可回收 | 仅 201 已把创建编号和指纹写入原会话行，按 §4.1 |
| PUT | `/api/v1/scopes/{scope_id}/session-order` | 保留 | 旧排序不能覆盖后来顺序 |
| PATCH | `/api/v1/scopes/{scope_id}/sessions/{session_id}/presentation` | 保留 | 标题、置顶可能再次变动 |
| DELETE | `/api/v1/scopes/{scope_id}/sessions/{session_id}` | 保留 | 原结果证明删除已完成，查不到会话不能当成删除成功 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/prepare` | 可回收 | 仅 S2 已验证重复准备安全的 200，未命中按当前同步状态处理 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/regenerate` | 可回收 | 仅能核对原 regeneration_action 的 200，按 §4.2 |
| PATCH | `/api/v1/scopes/{scope_id}/sessions/{session_id}/model` | 保留 | 会切换模型并影响思考设置 |
| PATCH | `/api/v1/scopes/{scope_id}/sessions/{session_id}/thinking` | 保留 | 级别取决于原模型，不能覆盖后来选择 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/compact` | 保留 | 压缩可调用模型并写检查点，当前上下文不能证明该次压缩 |
| PATCH | `/api/v1/scopes/{scope_id}/sessions/{session_id}/tools` | 保留 | 当前工具名单不能证明原请求或替代原结果 |
| PATCH | `/api/v1/scopes/{scope_id}/sessions/{session_id}/permission-mode` | 保留 | 重放旧配置可能改变现有授权 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/runs` | 可回收 | 仅 S3 完成登记且确认 R 的 202 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/approvals` | 保留 | 根任务恢复与活动子任务审批都有副作用，不能重放决定 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/approvals/stop` | 控制 | 按原批次核对收尾运行，不重复恢复 |
| POST | `/api/v1/scopes/{scope_id}/sessions/{session_id}/recover` | 保留 | 依赖指定 checkpoint、恢复动作与原历史 |
| POST | `/api/v1/scopes/{scope_id}/runs/{run_id}/controls` | 分支 | stop 走控制。steering 和 follow_up 满足 §4.3 后仅成功 202 可回收 |
| POST | `/api/v1/scopes/{scope_id}/background-tasks/{task_id}/stop` | 保留 | 后台进程独立，不享用运行停止名额 |
| DELETE | `/api/v1/scopes/{scope_id}/sessions/{session_id}/pending-inputs/{message_id}` | 保留 | 缺失可能来自已消费、替换或删除，不能再次删除 |
| POST | `/api/v1/scopes/{scope_id}/terminal/outputs/preview` | 保留 | 生成一次性 confirmation_id，需关联原计划 |
| POST | `/api/v1/scopes/{scope_id}/terminal/outputs/clear` | 保留 | 取走确认后开始实际清理，不能再次执行 |

## 4. 可回收前必须接通的业务判断

### 4.1 创建会话

[创建路由](../../naiyue_test_agent/web/routes.py) → WebService.create_session → SessionAPI.create 或 create_workspace → SessionService._create_session → [SessionRepo.create](../../naiyue_test_agent/storage/sessions.py)。返回 201 只有 session_id。前端 [useSessionCreation](../../frontend/src/useSessionCreation.ts) 先用原 requestId 确认创建，再使用 sid 取视图和配置。CLI 同样依赖 sid。

#### 写入与判断顺序

1. 请求头使用原 X-Request-ID，ModelInput 仍只接收 model_id。沿 [S3](143bs-03-message-admission.md) 传入经过认证的创建编号和原 POST 指纹。通过 [SessionAPI](../../naiyue_test_agent/application/sessions/api.py) 的内部路径到 [SessionService._create_session](../../naiyue_test_agent/application/sessions/session_service.py)。没有 HTTP 身份的调用继续使用原公开签名和空字段。
2. 先鉴权、核对范围和库绑定。按 create_request_id 查原库的部分唯一索引。命中且指纹一致、会话仍可访问，返回原 `201 {"session_id":S}`。异参返回 409 request_id_conflict。查询失败返回 503 request_result_unconfirmed。核对先于加载新模型、分配 sid、注册执行器、写入或调整排序。用户后来改过模型时也按创建时的原指纹核对。
3. 只有普通 POST 确认未命中才进入首次创建。[Database.transaction](../../naiyue_test_agent/storage/database.py) 的写事务使用 BEGIN IMMEDIATE。事务内复查，原会话和两列同一条 INSERT，一起提交。并发输家只回读获胜行或返回冲突，回收自己临时注册的对象，不能删除获胜者。禁止替换已有行。[write_one](../../naiyue_test_agent/storage/queries.py) 会包装 SQLite 异常，不能把任意 session_save_unconfirmed 当成重复创建成功。
4. 事务返回不明时用同库新读取核对，不生成第二个 sid。未确认时不发首条消息。缓存中的 201 也要按其原 sid 复核目标。删除成功后不得返回已删 sid，缓存仍命中时返回 404 session_not_found，原缓存按正常期限释放。删除事务回滚时保留原关联。
5. **会话已删除且创建答复也已回收**时，服务无法区分“第一次请求没送到”和“创建过又被删除”。允许同编号、同参数的 POST 通过正常校验后创建新会话，分配新 sid。旧会话的消息、运行、权限决定不会恢复。无需保存已删除会话的创建编号，也不新增查询接口。

#### 首次发送失联后怎么重试

沿用 [WebApi.create 和 session](../../frontend/src/api.ts)。只有用户再次点击发送才继续创建流程。断线重连、切回项目、刷新列表、超时均不触发创建。下表中重试的前提是原实例、原范围和权限均核对通过。

| 客户端所处阶段 | 再次点击发送时的动作 | 预期结果 |
|---|---|---|
| 没拿到 sid，原请求仍在处理或原会话还在 | 用原 UUID、原模型和原请求体再发创建 POST | 同请求仍在途则等原任务。原会话还在就返回原 sid，即使答复已回收也不另建 |
| 没拿到 sid，另一端已删会话，创建答复仍有效 | 同样重试原 POST，服务复核缓存中的 sid | 返回 404 session_not_found，不返回失效的 201，本次不新建 |
| 没拿到 sid，答复已过期或提前淘汰，原库也查无记录 | 同样重试原 POST，按首次创建处理 | 可以得到全新的 sid。原请求从未送达时也走此分支 |
| 已拿到 sid，详情读取失败 | 只对该 sid 重试详情 GET | 不再创建。原会话已不存在时停止本次发送，保留草稿 |
| 已读到详情，部分设置未保存 | 在原 sid 上只继续尚未确认的设置 | 不重复创建，不覆盖用户后来修改的设置。设置确认后才允许发送首条消息 |

- [useSessionCreation.prepare](../../frontend/src/useSessionCreation.ts) 持有本次创建尝试。只在原实例、原范围核验通过，且原创建重试或原 sid 详情明确返回 `session_not_found` 时，按原会话已不可用处理。结束旧尝试，解除创建锁，保留草稿、附件和所选设置，提示“原会话不存在，再次发送将新建会话”。本次到此为止。用户下一次主动发送才分配新的创建 UUID。
- 普通 404、超时、冲突、查库失败、容量不足或访问受限都不能据此判定已删除。创建结果仍不明时保留原尝试，不换编号，不自动改投。切换目标后由 [useConversation](../../frontend/src/useConversation.ts) 和 [提交入口](../../frontend/src/conversationSubmit.ts) 按 [S3](143bs-03-message-admission.md) 隔离草稿。切回原草稿可以继续核对，进入菜单本身不触发创建或发送消息。
- 创建请求本身不提交消息。确认会话和必要设置之前，这份草稿触发的模型和工具调用均为 0。主消息一旦提交，失联重试只走 S3。CLI [chat_startup](../../naiyue_test_agent/cli/chat_startup.py) 保持创建只发一次，失联后通过原范围列表核对。
- 保留 [前端创建测试](../../frontend/src/session-creation.test.tsx) 对“丢失 201 后两次创建参数完全相同”和“已知 sid 后只创建一次”的断言。补测首次未送达、两端删除与回滚、删除后解锁、切换后返回原草稿、原实例失效及设置重试。后端覆盖同 ID 并发、异参、后改模型、缓存复核时删除和读库异常。按 [S5](143bs-05-cache-and-acceptance.md) 分别验证到期与提前回收。

### 4.2 重新生成

[WebService.regenerate](../../naiyue_test_agent/web/service.py) 先查 RunAPI.regeneration_action。[原表](../../naiyue_test_agent/storage/conversation_sql/reply_storage.py) 的主键为 (session_id, request_id)，原数据含 reply_id、revision、run_id、status。该表随会话删除，无需第二份服务层索引。

- 缓存存在时按原 HTTP 指纹核对。缓存未命中按授权后的原会话、请求编号和已存的 expected_reply_id、expected_conversation_revision 核对。原表没有完整 HTTP 指纹，不宣称仍检查无关 query 或跨操作冲突。已存在但业务参数不同返回 409 request_id_conflict。
- 有原运行视图时返回 200 及原 sid、rid。视图已经离开且没有同键正在登记的执行者时，保持现有 200 及 `session_id/status/replayed=true`。执行中合并等待。查库失败不能当作未找到。确实无行才检查当前 last_reply_id 和 revision 能否执行新的重新生成，过期目标拒绝。
- 只有原操作行已提交且指向实际动作时才允许释放对应成功响应。用例覆盖原回复已变化、原运行淘汰、准备失败、异参和断线，核对历史截断、生成子任务和写文件次数都没有增加。

### 4.3 引导与跟进

[RunDelivery.control](../../naiyue_test_agent/web/run_delivery.py) 对文字调用 steer 或 follow_up，对图片先在 W2 外准备，再进入 queue_input。[ControlQueue](../../naiyue_test_agent/application/sessions/session_controls.py) 另行分配 QueuedInput.id。队列消费后会变空，因此不能用“当前还排着什么”判断“过去接收过什么”。

#### 数据归属与容量

- 在 [ActiveRun](../../naiyue_test_agent/application/sessions/session_state.py) 上保存本次运行的已接收输入，拟用 `accepted_inputs[request_id] = fingerprint`。仅保存规范 UUID 和原始指纹，指纹已包含操作类型、目标、文字、图片和替换项。steering 与 follow_up 共用一份，不能通过换类型绕过冲突。不保存消息副本、HTTP Task、模型对象或原待处理图片。QueuedInput.id 与请求编号继续分开。
- **每个运行复用 WebSettings.max_receipts 作为条数上限**，默认 4,096，数值沿用，计数独立。在受控 Web 内部入口传入当前上限，首次接收时确定，禁止依赖来自客户端的上限。已接收键优先核对。满后仅拒绝本次运行的新增引导和跟进，返回 409 request_window_full 及 reason=run_input_count。停止、其他运行及原键核对不受此上限影响。不得先删除最早编号给新输入让位。
- 此处空间随**同时活跃的运行数及各自接收的数量**变化。一个很长的运行最多占用本运行的限额。关闭队列前后都不允许把旧键复制到历史运行、会话级集合、pending_images 或全局缓存以延长寿命。待发送输入本身的保留规则不变。

#### 实际接收顺序

1. 在 [RunAPI](../../naiyue_test_agent/application/sessions/run_api.py) 到 ControlQueue 的内部调用传入原目标 rid、请求编号、指纹和服务端上限。保留公开 steer、follow_up 和 queue_input 的直接应用调用。Web 文字和图片走相同的入队判定，不能只给图片传编号。
2. 取得目标视图，核对其仍属于原会话。图片解码、校验待替换项之前先查原运行接收信息。图片准备保持在 W2 外。获得 W2 后重新确认视图，实际入队时在 SessionRuntime.lock 下复核仍为原 ActiveRun 对象和 rid。不能把处理图片期间刚启动的新运行当成原目标。
3. 在同一运行锁内，先判旧键、再判 controls_open、steering_open 和限额。新请求先校验输入和替换项，再完成 [retain](../../naiyue_test_agent/application/sessions/pending_images.py)、对应队列 append、记录接收编号。将这三项视作一次状态变更，不能出现替换项已移除却既未入队又无记录的结果。可预期失败在变更前返回，异常中途失败须恢复本次变更或明确阻止原键重做并报告未确认。观察通知不能决定入队成功与否，锁内不做 IO。
4. 首次成功仍返回 202 及 accepted、kind、retained、retained_inputs。外层有完整响应时重放原响应。只有运行里的编号仍在但答复已回收时，相同指纹返回 409 request_result_expired 并提示“已接收，请核对当前队列和对话”。不同指纹返回 409 request_id_conflict。两个分支均不重复替换、入队或用现在的快照伪造原结果。
5. 消费、撤回、替换或停止时不提前删接收编号。close_control_window 先封口。[release_run](../../naiyue_test_agent/application/sessions/session_execution.py) 在原运行清理完成、即将解除持有时释放整个集合，覆盖成功、异常、取消和暂停等待审批的退出路径。审批恢复获得新的运行，不继承旧输入编号。HTTP 答复如尚有效，仍只按原目标重放至回收或视图失效。
6. 外层答复和活动记录均已消失时，只能确定旧运行不再接受输入。原视图仍在且已结束，沿用 stale_run，视图已淘汰返回 404 run_not_found。两者都不能证明原输入未接收。禁止再次入队、跟随最新 run 或转成主消息。

#### 消费者和回归

- [CLI chat](../../naiyue_test_agent/cli/chat.py) 在引导与跟进分支先查 active_run，[terminal_client.control](../../naiyue_test_agent/cli/terminal_client.py) 会再次读取。固定第一次确定的 rid，传到构造 URL 的位置。首次尝试且明确未接收时才能沿原规则转主消息。已发出且结果不明、核对旧请求、结果过期、超限或 404 必须保留输入，不能仅按 stale_run 或 session_busy 判断是否自动重发。Web 的核对分支同样适用。
- 单次运行限额设为 2，分别接收一次 steering 和 follow_up。消费两项、回收其 HTTP 答复、再重试旧键，断言不增加第三项。同 ID 改内容或换类型拒绝，新键再次入队被拒绝，停止仍成功，运行释放时集合归零。新运行从零开始，旧 rid 不得影响它。
- 覆盖文字、图片、待替换项、入队后响应故障、观察故障、暂停审批、已结束、取消、连续多轮和图片准备期间停止再开新运行。检查 append 次数、原消息编号、待处理图片、模型轮次和 CLI 实际发出的 POST。扩展 `test_application_steering.py`、`test_application_follow_up.py`、`test_active_run_lifecycle.py`、`test_image_control_queue.py` 和 `test_terminal_failure_boundaries.py`。

### 4.4 不能误清的结果

- [缓存清理](../../naiyue_test_agent/service/cache_cleanup.py) 的 GET 按 `request_id + (POST, PATH)` 直接读 CommandReceipts.lookup 返回的 Task，检查 done 后取 result。[Web 恢复](../../frontend/src/useCacheCleanup.ts) 依赖同一实例内这份报告。保留 running、finished、原状态码及 result 或 error。若改变内部存储形状，同片迁移 lookup 和消费者。所有 HTTP 命中仍须经过 [BrowserBoundary](../../naiyue_test_agent/service/browser.py) 的 maintenance 实例检查。尝试用别的命令 ID 查询仍为 404。
- [项目操作](../../naiyue_test_agent/application/projects/service.py) 的 _retry 可能执行 resume。[移除项目](../../naiyue_test_agent/service/scopes.py) 在调用 remove 前会先关闭宿主。不能把现有写入口当作核对函数，不能因为已有 operation_id 就允许淘汰。
- [终端输出](../../naiyue_test_agent/service/terminal_sessions.py) 的 preview 写 output_plans，clear 会先取走计划。[临时范围](../../naiyue_test_agent/service/temporary.py) 有票据和租约。[终端准备](../../naiyue_test_agent/service/terminal.py) 调用选择流程。这些独立限制不随 HTTP 过期自动释放。
- 暂停审批与活动子审批依据原批次、原决定、记住权限及子任务身份处理。即使旧批次已不在当前视图，也不能判断曾同意还是拒绝。普通审批与手动压缩在本次版本中保留。

## 5. 两层收敛与测试

- 普通 HTTP 回执由 CommandReceipts 负责。RunDelivery 保留 active_by_session、pending_receipts、运行投影、事件流和仍无接替者的回执。主消息、重新生成和排队输入由接收记录、重新生成行和 ActiveRun 分别接管，HTTP 生产者完成接替后立即移除内层成功副本。按 session 或 run、请求 ID、操作及当前持有者精确移除，不能按新 run 覆盖旧 session 的所有记录。
- 内层 `_cached` 目前查重与容量判断在一起。拆开判定顺序。外层优先识别现存回执，未命中按 S5 先预留本次 HTTP 容量。内层先查现存任务和本对象业务事实，再检查新增动作额度。pending、受保护操作保持上限。禁止一边加 300 秒回收、另一边保留全部历史。禁止两个时钟各自决定同一条操作是否可再执行。
- run 被 _prune、session 被 forget_session、项目关闭或临时范围被销毁时，检查目标有效性、运行记录释放和 S5 的缓存索引清理。控制响应不能因外层仍有副本而把已删除的文字重新交给用户。旧独立入口没有上层接替时保留防重行为。
- 现有 `tests/test_web_boundaries.py::test_request_window_is_bounded_without_eviction_replays` 用上限 1 断言第二次被拒绝。先查它实际触发的层，再拆为“独占名额不能挤掉在途或受保护结果”和“有业务事实的成功命令可让位”。两组均保持原 ID 不重复执行、异参拒绝、模型调用次数和容量断言，不能只把旧 409 改成 202。
- 新增路由清单测试，以实际 app 注册的 method 和规范路径对照显式分类，核验 14 + 21 以及 controls 的三条分支。创建重试沿用原 POST 和会话详情 GET，分别核对请求次数。扩展 `test_web_regeneration.py`、`test_service_cache_cleanup.py`、`test_service_temporary.py`、`test_terminal_projects.py`、`test_web_delivery.py`、`test_web_concurrent_approvals.py` 等。保留项在 TTL 和压力后重查，断言写入、审批、清理、进程和项目操作的实际调用数均不增加。
