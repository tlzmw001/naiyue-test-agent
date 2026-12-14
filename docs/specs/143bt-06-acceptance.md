# 143BT-S6 · 综合验收、兼容与文档

[总 Spec](143bt-model-settings.md) · S1 至 S5 接线后执行。验收合同与执行记录分列于下。不得写入日常配置、使用真实历史作为测试输入、部署、发布或变更真实云任务。

### 设计阶段的基线 · 2026-12-12

基线 `3ff4f12`，未实现新接口。在隔离临时目录用示例域名和合成凭证调用现有 parse_model_configuration 与 CloudModels。文件内 Anthropic 地址会报 unknown field base_url，改走旧 upstreams 后保留根路径前缀，路由为 v1/messages，公开 profile 不含地址和 Key。未访问真实供应商。

```sh
.venv/bin/python -m pytest -q tests/cloud/test_model_configuration.py tests/cloud/test_model_providers.py tests/test_service_lazy_application.py
```

本轮运行结果 `27 passed in 6.41s`。仅证明旧链路基线，下面的 B01–B12 均待实现后验收。

### S1–S4 实施验证 · 2026-12-12

用真实本机服务和模拟 Ollama 上游走回环 HTTP。无配置时读到 missing，保存前测试只发一条短消息，测试后文件仍不存在。保存时上游调用数保持 1，打开的服务立即读到新目录，原保存回执可以查回。云端使用受控模拟上游验证 Runner 经正式中继到 Anthropic 前缀，部署验证和主界面验收仍归 S6。

后端八分片与最终专项合并去重后 7,572 项通过，失败、错误与跳过均为 0。最终专项 252 项通过。前端 705 项通过，TypeScript/Vite 构建成功。macOS ARM64 wheel 完成 Twine 严格检查及隔离安装验证。[后端分片与本机回环](../../build/spec143bt-final.9VQaszqj/) · [隔离安装报告](../../build/spec143bt-wheel.6wZ1dFp7/install.json)。源代码当前路径为 application/model_settings，依照仓库模块所有权把草稿、文件写入及异步测试放在同一领域目录。连接临时客户端跳过对话请求观测，按普通模型客户端的网络和资源生命周期关闭。

## 1. 验收矩阵

| 编号 | 前置和动作 | 必须观察的结果 |
| --- | --- | --- |
| B01 | 空临时目录，正常启动 Web，直接从齿轮新增连接及首个模型 | 无项目或无会话可进入，第一次保存创建 v1 文件及默认模型，当前页立即能发消息。重启仍能读取 |
| B02 | 载入包含原四种 kind 的旧文件，含显式 0、false、缺省、推理回落、缓存、中文 ID 和不同模型名 | UI 只显示三种类型，打开关闭不改文件。只改一项后逐字段对比无关内容和顺序，敏感比较只输出通过与否 |
| B03 | 服务通过 --config 指向临时自选文件。两个项目与同服务 CLI 都已打开，修改共用 ID 的上游名 | 仅启动文件变化。保存无网络请求，下一次各入口的真实适配器请求到模拟上游 B。会话 ID、草稿和历史保留。原客户端关闭 |
| B04 | 两模型共享一连接。换 Key，随后只给一个模型换新连接，再改旧连接地址 | 显示实际影响列表，第一次两者按新 Key 请求，第二次互相独立。改址未给新 Key 时测试与保存均拒绝，旧 Key 向新地址发送数为零 |
| B05 | 分别测试两种 OpenAI 协议、Anthropic 默认与自定义、Ollama。模型名正确、地址错误、认证失败、429、超时、重定向、输出截断 | 正确路径、单次发送、按 S4 分类。无误判通过、无重试、无测试内容进入对话。测试未保存草稿后正式请求仍走旧配置 |
| B06 | 忙碌的另一项目、后台记忆占用、准备间隙新运行、两个标签页同版保存、文件被手工替换 | 409 类别正确。保留原有效目录，不覆盖外部变化。任务结束后可重试，冲突先重读 |
| B07 | 注入准备失败、无写权限、临时写满、文件替换失败、取消和旧客户端关闭失败 | 确认发布前原文件及目录不变，临时件收尾。发布后仅清理失败不回滚。目录同步告警不伪装完全成功 |
| B08 | 相同请求重放、异参、丢响应、关窗口、换服务实例、回执提前淘汰 | 同一受保护请求只执行一次，结果按 action 和实例隔离。客户端不会自动重发。未知提示不冒充失败或成功 |
| B09 | 移动端窄屏、折叠侧栏、键盘操作、长输入、保存后列表重读失败、原项目慢响应后到 | 设置能到达，动作和反馈可见，旧响应不覆盖新列表，缓存清理和云任务选择器无回归 |
| B10 | Coordinator 临时配置含原生上游与新 Anthropic 地址，Runner 走正式中继访问 mock | 真实上游地址和 Key 不出 Coordinator 私域。验证路径和最终认证头。双填、缺项、多项启动拒绝。任务不允许覆写目的地 |
| B11 | 云端只轮换 Key、同一 Anthropic 地址在两种来源之间搬迁、真实目标改为另一地址 | 前两者 profile_id 一致。后一项变化，旧代受 model_profile_changed 保护，新代按新策略启动。无云配置行为保持原状 |
| B12 | 损坏文件、重复键、伪造请求头、缺实例、恶意字段、跨源、修改路径和超大请求 | 不可绕过验证、读取秘密或部分覆盖文件。检查错误响应、日志、回执、浏览器存储与诊断中无密钥和上游响应正文 |

## 2. 执行层次与证据

1. **确定性**　每个缺口先有失败用例。真实 v1 解析、适配器、临时目录和可控 HTTP 传输分别覆盖。对并发使用事件或屏障。保存必须验证变更前后的文件和下一请求目标，不只看返回状态。探测必须断言实际 HTTP 数量，不能只数 ainvoke。
2. **前端**　Vitest 覆盖状态和请求序列。新增 `frontend/e2e/model-settings.spec.ts` 跑 [Playwright 两个视口](../../frontend/playwright.config.ts)。另启隔离本机服务，用临时配置和正常认证验证至少 B01、B03、B05、B06、B08。仅使用拦截网页 API 的测试不得计入真实服务证据。
3. **云端**　先用现有 Coordinator / Runner 测试夹具和模拟上游跑 B10、B11，检查 bootstrap、grant、路径、头和代际。仅单元 mock 不能宣称公司网络已通。按需在有授权的独立环境验收真实中继，不能用本机测试按钮的结果替代。
4. **平台**　Windows 和 Linux 原生运行文件创建、替换、权限、占用、恢复及真实本机服务烟测。macOS 本机结果单独记录。原生环境缺失时列明未验项，交叉构建不代替运行。保存前后检查临时件、ACL 和权限边界，权限检查失败不得放宽断言。
5. **真实模型**　只在有可用授权和测试额度时用指定非生产连接，每个目标主动测试一次。记录平台、版本、协议、脱敏结果、耗时和尝试数。禁真实 Key 进入命令参数、仓库、测试快照、录屏、trace 或报告。未授权地址不发请求。真实模型能力、真实网络和确定性行为分别记录。
6. **故障与可观测性**　日志只记录安全阶段与原因类别。成功测试不能出现新会话、消息、用量、记忆或工具记录。监测异常不得覆盖必要保存失败。旧资源关闭诊断需断言存在。用伪造的唯一哨兵检查泄密，不对真实秘密打印差异。

## 3. 实现后的命令

以下为目标测试文件名，实施时按实际文件更新命令和计数。后端也可沿用仓库 CI 分片并核对全量覆盖。新候选产物选择未使用的输出目录。

```sh
.venv/bin/python -m pytest -q tests/test_model_settings.py tests/test_service_model_settings.py tests/test_model_connection_test.py
.venv/bin/python -m pytest -q tests/test_model_access.py tests/test_model_config_permissions.py tests/test_model_streaming_controls.py tests/test_service_lazy_application.py tests/test_service_protocol.py tests/test_service_receipts.py tests/test_service_cache_cleanup.py
.venv/bin/python -m pytest -q tests/cloud/test_model_configuration.py tests/cloud/test_model_providers.py tests/cloud/test_model_proxy.py tests/cloud/test_model_lifetime.py tests/cloud/test_model_streaming.py
npm --prefix frontend test -- --run
npm --prefix frontend run build
npm --prefix frontend run test:browser -- model-settings.spec.ts
.venv/bin/python -m pytest -q tests
git diff --check
```

按[构建指南](../releasing.md)调用 `scripts.build_release`、严格 wheel 检查和同平台 `scripts.verify_wheel_install`。核对打包的 Web 资源包含新入口。任何构建失败先修复；不能用静态检查替代构建。平台与真实模型缺项保留为明确待验收项。

## 4. 迁移和手册

- 更新 [README](../../README.md)、[Web 说明](../web-chat.md)、[模型示例说明](../examples/models.example.json) 的说明入口与 [143BR](143br-model-config-refresh.md) 版本边界，讲清三类 UI、旧文件兼容、测试计费、占用提示、失败重读、手改刷新入口以及旧版不能读取新 Anthropic 自定义地址。示例文件无需包含真实连接；未授权不修改实际环境配置。
- 同步 [云端模型](../cloud-models.md)、[云端启动](../cloud-startup-and-configuration.md)、[双机指南](../cloud-s091-windows-and-linux.md)、[配置全表](../examples/full/cloud-configuration-reference.md)。给出 S1 两种写法、冲突诊断、升级顺序、同策略换 Key 和变更地址后旧任务处理。先升级读取新字段的服务，再使用新格式。本机和云端变更各自管理。
- 搜索旧入口、回调、样式和测试。原刷新 POST、选择器 GET、CLI 读取、清理缓存与云任务选择器仍有消费者。删除已被设置窗口替代的左上角刷新按钮和专用透传，迁移保留行为断言，检查没有遗漏旧入口或重复发布逻辑。
- 完成时在 [handoff](../handoff.md) 顶部记录实际切片、命令、结果、报告路径和唯一下一步。结果表按 B01–B12 标记已验、受阻或未跑。此次 Spec 不包含实际发布、云端重启或部署授权。

## 5. 实际验收结果

2026-12-13。模型配置代码使用当前工作区候选版本。所有测试只使用隔离文件、合成 Key 与可控上游。

| 编号 | 状态 | 实际证据 |
| --- | --- | --- |
| B01 | 已验 | 生产前端经真实本机服务，从无模型文件打开设置，探测一次且文件仍不存在。保存后发出首条消息。回环 Ollama 共收到一次探测和一次聊天请求。TCP 套件也验证服务重启后读取已保存模型。 |
| B02 | 已验 | 四种旧文件类型映射到三种界面类型。编辑单条保留其他条目、顺序、显式 0、false、缺省、推理回落和缓存声明。桌面及窄屏打开并关闭旧目录，观察到零写请求。 |
| B03 | 已验 | 自选配置路径、两个已打开的项目和现有终端连接通过真实 TCP 服务运行。保存零探测请求，后续请求都使用新上游模型名，原会话及历史仍可用。目录回收由保存生命周期专项覆盖。跨项目输入保留由浏览器场景验证。 |
| B04 | 已验 | 共享连接 Key 轮换后两个模型各自探测出站，拆分连接后分别使用正确目标和密钥。改址不补 Key 时，保存和测试均拒绝，文件字节不变，新增出站请求数为零。传输层由夹具记录。 |
| B05 | 已验（受控上游） | 覆盖 Chat Completions、Responses、Anthropic 默认及前缀、Ollama。验证 400、401、403、404、429、超时、重定向、截断与拒答，以及单次请求约束。真实 TCP 中未保存的探测未创建会话，下一次聊天仍使用旧配置。 |
| B06 | 已验 | 真实另一项目运行期间保存返回忙碌，文件不变，任务完成后才接受保存。并发同版提交仅一方成功，外部替换后拒绝旧版本。后台占用与准备阶段竞争由事件控制的专项验证。 |
| B07 | 已验（本机与注入故障） | 只读文件、暂存写满、准备失败、替换失败及发布前取消保留原目录或文件，核对临时文件清理。发布后目录同步和旧客户端关闭失败分别记录，候选生效且返回持久性告警。 |
| B08 | 已验 | 真实 TCP 断开后以原 ID 查询运行和终局结果，模拟上游只收到一次测试。重放、异参、动作隔离、重开及服务实例变化由服务和前端用例验证。提前淘汰由通用回执回归覆盖，前端以结果不可确认展示。 |
| B09 | 已验 | 桌面及窄屏构建页面验证设置入口、焦点返回、切项目草稿、保存后目录失败与手动重读。前端全量包含缓存清理和云任务选择回归。 |
| B10 | 已验（隔离中继） | Coordinator 与 Runner 夹具通过正式模型路由检查 bootstrap、路径、末跳认证、地址来源冲突与禁止任务覆盖。公司机连通性待实测。 |
| B11 | 已验（隔离中继） | 只换 Key 或在两个来源间搬移同一根地址时保持 profile ID。改变真实目标后旧代拒绝，生命周期测试验证显式开启新代。 |
| B12 | 已验（本机边界） | 拒绝坏文件、重复键、外部 Host/Origin、实例错配或缺失、路径字段和超大请求。非法请求无新文件或回执，连接测试结果与日志不包含合成敏感标记及上游错误正文。 |

### 运行记录

- 后端按现有 CI 脚本运行八个分片，使用项目固定版本的 `fd` 和 `rg`。合并最终模型设置专项的 JUnit 并按测试 ID 去重。当前收集的 7,600 项全部通过，失败、错误与跳过均为 0。两条测试的参数包含运行时生成的 UUID，核对覆盖时按参数类别归一化。初跑未将 `fd` 加入 PATH，搜索和工具用例失败，配置测跑目录后重新全量验证。
- `npm --prefix frontend test -- --run` 通过 716 项。TypeScript/Vite 构建通过，保留既有包大小提示。
- `READING_PROD=1 npm --prefix frontend run test:browser -- model-settings.spec.ts mobile-drawer.spec.ts theme-menu.spec.ts project-context-new-session.spec.ts` 通过 20 项，8 项按已有视口条件跳过。
- 云端模型专项 `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/cloud/test_model*.py` 通过 111 项。这些用例也计入后端全量。
- macOS ARM64 通过候选 wheel 构建、Twine 及隔离安装检查。Linux ARM64 在隔离 Ubuntu 虚拟机通过候选 wheel、Twine、同平台隔离安装检查及 13 条模型配置和 TCP 用例。两平台 wheel 的应用指纹一致，包内生产前端含模型设置和回执入口。
- 已接入 Windows x64 与 Linux x64 候选 wheel 的模型配置原生检查。当前环境只有 macOS 和 Linux ARM64 的执行记录，Windows x64 的 ACL、文件占用及真实服务结果，以及 Linux x64 原生结果待 CI。真实模型和公司 Coordinator 实网仍需独立环境及获准的测试连接。
- 已查下线入口。左上角的刷新按钮、样式及透传已移除。配置窗口拥有手工刷新，`POST /api/v1/models/refresh` 和模型目录 GET 仍有消费者。CLI 同服务读取、清理缓存和云端任务选择器继续使用各自的原有入口。

日志和候选包见 [S6 本机产物](../../build/spec143bt-s6.hTref3Sq/)。原生 CI 产物名为 `model-settings-<target>`。
