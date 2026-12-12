# Spec143BS S2 打开会话与断线重连

[总设计](143bs-request-receipts.md) · 先减少重复准备，再用 S5 释放已完成的快照

## 1. 用户路径

用户在 A、B 两个已有会话间切换，再重新连接运行 R。聊天记录、待审批、模型设置、草稿、工具状态和分页应与原来一致。服务没有重启且会话已经准备好时，这些读取不再增加命令回执。

现行路径有两条。

```text
useConversation.selectSession → api.prepare
subscribeRun(resynchronize 或 attempt > 0)
  → synchronize → refreshSession(..., true) → api.prepare
  → api.run(runId) → api.events(runId, last_sequence)
```

[api.prepare](../../frontend/src/api.ts) 每次 POST 都会分配一个 ID。[WebService.prepare](../../naiyue_test_agent/web/service.py) 调用 [SessionAPI.prepare](../../naiyue_test_agent/application/sessions/api.py)，再取得完整 SessionView。[SessionPersistence.aprepare](../../naiyue_test_agent/application/sessions/session_persistence.py) 在 history_lock 内按需恢复、同步档案、设置准备状态和补标题，不能直接改成 GET。

## 2. 保持 HTTP 形状

| 接口 | 职责 |
|---|---|
| GET `/api/v1/scopes/{scope_id}/sessions/{session_id}` | 取得当前 SessionView，不为此次读取恢复执行器、写历史、生成标题或调用模型 |
| POST 同路径 `/prepare` | 仅在需要准备时调用。首次成功仍返回完整 SessionView，保留现有 CLI 和旧页面兼容性 |
| GET `/runs/{run_id}` 与 `/events?after=…` | 运行和增量事件的原查询方式。检查 scope、sid、rid 和序号，继续使用现有重连上限 |
| POST `/sessions/{session_id}/recover` | 恢复有明确 checkpoint 和用户动作的会话。不能作为 GET 失败的通用重试 |

后两行是范围内后缀。项目选择使用的 `/api/v1/terminal/prepare` 会进行项目准入或登记，完全保留。

### 2.1 前端判定顺序

优先在现有 [useConversation](../../frontend/src/useConversation.ts) 的读取入口收敛重复分支。该文件已接近 500 行，需要拆出时仅拆共用的会话读取逻辑，不引入第二套会话状态。

1. 选择会话时记录 scope、sid、selectionGeneration、当前控制和审批版本。先 GET。返回后检查 AbortSignal 与目标代次，旧请求不能触发 prepare、recover、更新当前会话或清除另一份草稿。
2. 若 live 正在运行、busy 或已有活动 run，使用当前视图并按原规则订阅。若 `history_ready=true`，使用现有历史。运行中可能出现 `history_ready=false`，不可单独据此准备。禁止仅因 `can_run=false` 发起准备，模型失效、执行目录不可用、审批或人工复核都可能造成这个值。
3. 普通选择时，无活动运行且返回明确的 `recovery.kind=unavailable`、`reason=session_not_prepared` 时，调用一次 POST prepare。原来的只读旧库不进这条路径。兼容旧视图中缺少可选字段，缺字段本身不触发循环。遇到明确阻断、未确认保存、人工复核时按原提示显示，不自动恢复执行。若显式准备已失败，执行器可能已经安装，下一次 GET 可能只有 history_ready=false 而没有原 reason。保留原目标的“重试加载”操作，核实仍是该会话且允许准备后，用户可明确重试一次。禁止以 false 为唯一依据自动写入。
4. 收到准备结果后再次核对代次并调用原 applySession/history.synchronize。只有原选择会话流程按现有 actions 和 checkpoint 判断是否恢复中断或待审批。切换、取消、迟到结果继续由现有选择代次与订阅控制器隔离。GET 失败不兜底写请求。
5. [断流重连](../../frontend/src/runSubscription.ts) 只读原会话及原 run。重建已有视图后从该 run 的 last_sequence 继续。遇到 `resync_required` 重新读快照，run 已不可查则停止旧订阅、读取会话历史并提示。不得启动另一个 run、重发原输入或跟随错误的 latest。实例已变化按现有错误中止。
6. 单独检查恢复失败、重新生成成功和失败后的 `api.prepare` 调用。已有业务写入完成且历史已同步时用 GET。确需同步未物化档案时保留一次显式准备，并给对应测试。不得全局文本替换。普通状态轮询仍只读。CLI 的 [chat.py](../../naiyue_test_agent/cli/chat.py) 已有先读再按条件准备的路径，保持旧会话回退和执行目录判断。

### 2.2 服务端让重复准备安全

从缓存中删除原编号后，服务无法区分旧 POST 和第一次 POST。统一把 prepare 定义为**确保当前会话的历史已准备，返回当前视图**。不为每次打开会话登记防重编号，也不能仅凭旧 ID 证明曾经准备成功。

[SessionPersistence.aprepare](../../naiyue_test_agent/application/sessions/session_persistence.py) 现在会收集历史、执行 save_chat_updates、设置 _prepared、补标题。[write_chat_updates](../../naiyue_test_agent/storage/chat_writes.py) 即使跳过正文相同的消息，仍可能将 naiyue_chat_sync.revision 加一。只把前端改为 GET 无法覆盖旧客户端直接调用 POST 的情况。

1. 在现有 history_lock 内复核会话、已准备状态和本次读取的线程。并发的第二个请求取得锁后必须重新判断。不要把“执行器已加载”“新会话可用”与“这个会话已经完成过必要同步”混为一谈。
2. 优先利用 [collect_chat_updates](../../naiyue_test_agent/application/conversation/chat_history.py) 已取得的主线程及关联子线程、各自最新 checkpoint 和 [chat_heads](../../naiyue_test_agent/storage/conversation.py) 记录。仅在已有有效 _prepared、线程和检查点一致、无待保存修复或待补标题、无受阻状态时，跳过恢复和重复写入，沿原 WebService.session 获取当前视图。无检查点的空新会话首次显式准备仍走原流程。不要新增按每次 POST 记录结果的字典。
3. 冷会话、恢复后线程或检查点变化、运行中有新的阶段历史、上次保存失败，继续使用原来的同步流程。在锁内固定本次快照，必要保存成功后再发布准备状态。失败清除本次无效准备状态，沿用公开错误与诊断。上次失败的同 ID 仍有受保护结果时，用户显式重试准备使用新 ID。已获得执行权的保存不受 HTTP 等待取消影响。
4. 运行期间的**自动重连**只读。直接调用的**显式准备**仍可保存本次已有的阶段历史，不能因 busy 一概跳过，也不能把模型或工具的执行包在历史锁里。最终保存继续沿同一把锁推进到更新的检查点。
5. 服务端没有满足上述条件前，S2 只切换读路径，S5 不能开启这一类回收。仅改本机 prepare 的必要判定，不能全局改变终态保存、恢复、重新生成等其他调用方的写入行为。

### 2.3 命中与未命中

- 仍保有原 Task 时，同 ID 同指纹等待原准备。成功响应在可用窗口内可重放，先核对原宿主、会话和访问权限。会话删除后返回 session_not_found，不能交还旧文字、附件、标题或工具状态。
- 过期或容量淘汰时，同时移除编号、指纹和响应。再次 POST 按 §2.2 处理，稳定状态只读，确需同步才写。此时按现行准入检查目标，可能按普通请求重新打开合法宿主。客户端的 GET 重连路径不得借此自动调用 POST。已撤销的临时范围、已移除项目和已删会话不得被重新创建。
- 准备中断、部分写入、超帧、结果不明继续保护。prepare 不触发另一次 Agent 运行，不自动选择审批或恢复操作。

## 3. 验收

| 场景 | 必查证据 |
|---|---|
| 已准备的长历史会话来回切换 20 次 | 表示选择的 20 次读取全为 GET，新增普通回执数和字节数均为 0。消息、分页、审批和草稿保持 |
| 重启后的冷会话 | 首次 GET 不加载会话、不写 DB，显式未准备后 POST 一次。成功后再次进入只读，无模型调用 |
| 正在运行、审批等待、历史恢复、手动复核、模型已删除、执行根失效 | 各自独立验证按钮、恢复选项和历史可见性。无隐式运行或无穷准备 |
| SSE 断开、游标过期、已结束、原运行已淘汰 | 重连请求序列与原 ID 可检查。事件不重复，原 run 查询不到不重发。活动会话不产生 prepare 回执 |
| 慢 A 后快 B、GET 后切走、准备中取消、审批版本更新 | A 的结果不污染 B，不触发迟到恢复。旧 HTTP 等待取消不能取消已接收的必要保存 |
| 过期、提前淘汰、不同 ID 并发显式准备 | S5 联验。稳定状态不重复恢复或保存，各线程 chat_heads.revision、history_version、标题和消息数不变。删除后 404，无旧内容 |
| 子线程变化、根线程变化、运行中手动同步 | 只在有需要时进入原保存流程。检查点可推进，终态仍能继续保存。检查真实提交次序和模型调用次数 |
| 冷准备失败后再次选择、等待中取消、准备与删除交错 | 失败不报告已就绪，显式重试可成功。取消等待不撤销写入，删除不能抢占正在准备的会话 |

后端保留 [test_history_preparation.py](../../tests/test_history_preparation.py) 的三个用例和 `test_restore_holds_ownership_until_session_install_before_deletion`。扩展 `tests/test_web_history_paging.py`、`test_web_boundaries.py`、`test_web_session_management.py`、`test_service_protocol.py`、`test_terminal_reconnect.py`。前端覆盖 `frontend/src/conversation-boundaries.test.tsx`、`remote-session.test.tsx`、`runSubscription.test.ts`、`cross-session-concurrency.test.tsx`。用请求序列、目标 ID 和实际数据验证，不能只断言页面没有报错。
