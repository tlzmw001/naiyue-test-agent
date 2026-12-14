# Spec143BT · 模型配置、测试连接与云端自定义上游

2026-12-12，分片实现 Spec，产品代码基线 `3ff4f12`。已确认三类服务、连接复用、独立测试连接及本机保存生效。追加云端自定义地址。S1–S4 后端与 S5 配置窗口已接入。S6 的本机和隔离环境验收已执行，平台与真实供应商结果见[验收记录](143bt-06-acceptance.md#5-实际验收结果)。早期四项服务类型的交互原型只作布局参考。

## 0. 实施顺序

| 切片 | 交付结果 | 依赖 |
| --- | --- | --- |
| [S1 配置解析和云端路由](143bt-01-provider-routing.md) | 三种界面类型兼容四种存储值，Anthropic 自定义地址在本机和云端均可用，原有云端配置仍有效 | 现有 v1 |
| [S2 读取与编辑合同](143bt-02-edit-contract.md) | 本机无需先打开会话即可读取脱敏数据，新增、编辑和密钥复用生成同一份候选配置 | S1 |
| [S3 保存并应用](143bt-03-save-and-apply.md) | 服务端校验、原子写文件、热切换、忙碌与版本冲突、断线核对 | S2 |
| [S4 测试连接](143bt-04-connection-test.md) | 可测试未保存的模型或连接，最多发一次短文本请求，不改文件与当前模型 | S2、S3 的命令合同 |
| [S5 设置窗口与切换器](143bt-05-settings-ui.md) | 本机设置弹窗、条件表单、测试与保存、左上角精简、跨项目更新 | S1–S4 |
| [S6 验收与使用说明](143bt-06-acceptance.md) | 确定性回归、真实本机服务与浏览器、云端中继、平台验证和按条件执行的真实模型测试 | S1–S5 |

每片先给出失败测试与现有基线，再实现并核对实际调用方。分片不代表必须逐片发布。首片同时修改共用解析和云端选址，避免中间版本接受新地址却把请求发往旧地址。各片涉及文件为实施定位，优先扩展已有职责，不强制为每个数据类型建文件。

### 范围

| 入口 | 配置来源 | 谁能改变它 | 何时生效 |
| --- | --- | --- | --- |
| 本机 Web、同服务的 CLI | 服务启动时确定的 `models.json` 或 `--config` 指定文件 | 本机已认证设置窗口或文件编辑者 | 保存并应用成功后，下一次模型请求。手改文件需从文件重新加载 |
| 云端任务 | Coordinator 的 `model_proxy.config_path` 和 `model_proxy.upstreams` | 云端配置维护者 | 沿现有 Coordinator 加载和任务策略校验。更换地址需重新加载云端服务配置，旧任务不自动改道 |
| 左上角及云任务各自的选择器 | 各自目录允许的模型和推理档位 | 当前会话或任务用户 | 沿用现有会话、运行和任务约束，无写配置权限 |

云端也支持自定义地址。这里实现的是云端读取私有配置并路由，从本机弹窗保存或测试不会上传密钥、修改 Coordinator 文件或代替云端发请求。远程管理、云端在线换目录、模型删除、批量导入、自动拉取模型、后台探活均不在本次范围。

## 1. 用户如何操作

左下角「本机设置 → 模型配置」管理这台服务上各项目共用的模型。左上角只选当前会话的模型和推理强度。手改文件后用的「从文件重新加载」移到配置窗口。保留「清理缓存」入口。

- **新增模型**　选已有连接，填服务端模型名，确认接口协议。用模型名预填本机 ID，重名时要求另取 ID。需要另一套地址或密钥时，选择「新建连接」，在同一个表单里展开连接字段，和模型一起保存。首次无文件时直接进入此流程，第一条自动成为默认模型。
- **编辑模型**　左侧按连接分组列出模型，右侧直接编辑。桌面使用双栏，小屏先看列表，点选后进入单栏详情。对已保存的模型锁定本机 ID，避免旧会话、记忆任务和子 Agent 丢失引用。允许改上游名、协议和所用连接。切换连接或协议若会清除不兼容选项，列明选项并等用户确认。只在保存时改变文件。
- **编辑连接**　连接名称旁单独提供编辑入口，列出共用的模型。连接 ID 和类型固定。换地址或更新 Key 前明确提示影响范围。如果只改一个模型，可为它新建连接。切换到另一目标地址时必须重新提供密钥，禁止把旧密钥带给新地址。
- **切换模型**　保存后列表立即更新。设为默认只改变新会话的起始选择。已保存会话保留本机 ID、用户选择的档位和历史。同一 ID 改了地址或上游名，下一次使用此 ID 就走新配置。失效的档位沿用现有提示与改选流程。配置默认、具体推理档位和关闭推理是不同的选择。

例如，网关 A 上已有两个模型。只想增加一个同网关的 Chat 模型时，选 A、填上游名、选 Chat Completions 即可，无需再次输入密钥。如果同一家服务商的 Responses 与 Chat 接口使用不同 Base URL，应分别建立连接。模型级协议切换不会替换地址。

## 2. 字段与控件

以 [解析器](../../naiyue_test_agent/model_access/configuration.py)、[构造与能力合并](../../naiyue_test_agent/model_access/__init__.py)、[推理档位](../../naiyue_test_agent/model_access/thinking.py) 和 [提示缓存](../../naiyue_test_agent/model_access/prompt_cache.py) 为准。下表中的模型字段相对于 `models.<本机 ID>`。省略时展示继承值及其来源，未经用户编辑的字段保留原值或原来的缺省状态。数值单位明确标在输入框旁。

### 连接与通用设置

| 位置 | 现有字段 | 建议控件与规则 |
| --- | --- | --- |
| 文件 | `schema_version` | 程序维护，固定 1，不展示为输入项 |
| 模型列表 | `default_model_id` | 标记「默认」。可把任一模型设为新会话默认，不能取消到无默认 |
| 连接 | `providers` 的键、`kind` | 连接 ID、服务类型下拉。前端仅 OpenAI、Anthropic、Ollama，存储类型由后端根据类型和地址推导 |
| 连接 | `base_url`、`api_key` | 按下表显示。Key 只写，已有时显示「已配置 · 更换」，不回显任何字符 |
| 基础 | `models` 的键、`model` | 本机 ID 是选择器显示及引用的名字。上游模型名是实际请求发给服务商的字符串 |
| 基础 | `provider_id`、`api` | 连接下拉。仅 OpenAI 显示 Chat Completions / Responses 单选，必须明确选择 |
| 基础 | `profile.image_inputs` | 跟随适配器 / 支持 / 不支持。跟随时省略，可另显示当前识别结果。未声明不等于禁用 |
| 基础 | `context_window_tokens`、`max_output_tokens` | 正整数，默认 128000、16384 tokens。显示为可留空的建议值，不能当作上游真实能力 |
| 推理 | `thinking.supported_levels`、`thinking.default_level` | 档位多选，默认值单选「由模型决定」或已选档位。未配置时省略整个 thinking。旧配置有回落时分别显示声明值和实际值 |

| 连接类型 | 地址 | 密钥 | 模型协议 | 程序允许配置的推理档位 |
| --- | --- | --- | --- | --- |
| OpenAI | 可选 HTTPS，空用 SDK 默认 | 必填 | Chat / Responses | off、minimal、low、medium、high、xhigh、max |
| Anthropic | 可选 HTTPS，空用 SDK 默认 | 必填 | 固定 Messages | 上述集合去掉 minimal |
| Ollama | 必填 HTTP(S) | 不填 | 固定 Ollama | off、low、medium、high、max |

表格描述本机配置。云端的原生连接仍须有明确上游，见 S1。地址不含用户信息、查询串或片段。档位表是程序允许的范围，每个模型要按上游支持情况勾选。未配置推理时省略 `thinking`，显式 `model_default` 与 `off` 含义不同。旧配置若默认 medium、可用 low 和 high，现有解析会优先向上选择 high，编辑其他字段时应保留原始 medium。

### 高级设置，按当前协议展开

| 分组 | 字段 | 控件、缺省与限制 |
| --- | --- | --- |
| 请求 | `request.timeout_seconds` | 正数，60 秒。SDK 网络超时 |
| 请求 | `request.sdk_max_retries` | 非负整数，2 次。Ollama 隐藏 |
| 请求 | `request.stream_chunk_timeout_seconds` | OpenAI。异步相邻内容块等待秒数，留空跟随 SDK / 环境，0 关闭此限制 |
| 请求 | `request.tool_stream` | 仅 OpenAI 填写自定义地址且使用 Chat 时。未指定 / 开启 / 关闭 |
| 推理输出 | `request.reasoning_summary` | 仅 Responses。未指定 / auto / concise / detailed |
| 推理输出 | `profile.reasoning_output` | 仅 Chat。默认省略，兼容扩展可选 reasoning_content |
| 上下文压缩 | `compaction_reserve_tokens`、`compaction_keep_recent_tokens` | 正整数。默认分别取 16384、20000 与窗口四分之一向下取整中的较小值，下限 1 |
| 上下文压缩 | `compaction_summary_output_tokens` | 正整数，不超过预留和最大输出。默认取 2048、最大输出、预留的 80% 向下取整三者中最小值，下限 1 |
| 提示缓存 | `profile.prompt_cache` 或其中的 `protocol`、`retentions` | 默认不声明。配置时选协议和可用时长。OpenAI 支持 openai（in_memory、24h）或 openai_options（30m），Anthropic 支持 anthropic（5m、1h）。Ollama 隐藏 |
| 提示缓存 | `request.prompt_cache.retention` | 从已声明的可用时长中选一个或跟随默认。未启用能力时省略 request.prompt_cache |
| Wiki 页面维护 | `profile.memory_output` | text（默认）/ json_schema / function_calling。只用于显式整理指定 Wiki 页。当前自动提炼 A、审核 B 和正常聊天不使用此字段 |

不添加 display_name、temperature、top_p、自定义请求头或任意 JSON 输入框。模型网络代理、记忆与子 Agent 用哪个模型、自动审批用哪个模型、图片文件额度由 `settings.toml` 管理。此窗口不修改这些设置，也不改[云端独立模型目录](../../naiyue_test_agent/application/cloud/models.py)。[Wiki 任务分支](../../naiyue_test_agent/application/memory/memory_job_runner.py)与[显式页面整理](../../naiyue_test_agent/application/memory/memory_organization.py)。

## 3. 保存后怎样生效

**现有路径**　[左上角菜单](../../frontend/src/components/ModelMenu.tsx) → [生效目录重读](../../frontend/src/useConversationSync.ts) → [认证刷新接口](../../naiyue_test_agent/service/app.py) → [DeferredModels.refresh](../../naiyue_test_agent/application/service_application.py)。服务从启动时选定的文件重读，创建客户端，核对被引用的模型，检查占用，替换共享目录并回收旧客户端。[已有列表](../../naiyue_test_agent/web/service.py)只提供可选 ID、默认模型、有效档位、能力与图片额度，不足以还原可编辑配置。

**拟议路径**　由 [ProjectWorkspace](../../frontend/src/ProjectWorkspace.tsx) 持有一个窗口，从[本机设置](../../frontend/src/components/LocalSettingsMenu.tsx)打开。服务级接口独立于项目和会话，仍需现有认证和实例校验。编辑数据只投影必要字段、是否有密钥与版本标识，绝不返回原始文件。浏览器不能指定写入路径。配置使用原有本机文件，密钥不会因此加密，前端不把密钥存入历史、缓存、日志或浏览器本地存储。

1. 单次「保存并应用」提交版本及本次修改。服务端基于原始配置合并，构建候选目录，复用既有的子 Agent、启用的记忆模型和自动审批模型引用校验。准备客户端不会向供应商发测试消息。
2. 在同一保存操作内准备同目录临时文件，复核版本和占用，再原子替换文件并发布候选目录。准备阶段不占运行准入锁。实现前按[锁表](../lock-hierarchy.md)细化并发和取消边界。两个页面同时编辑时拒绝过期版本。外部编辑器不参与应用锁，最终核对与文件替换之间仍有竞争窗口。
3. 成功后触发已有 `naiyue:models-refreshed` 事件，活动项目重新读取，其他项目在激活时读取。其他标签页恢复焦点时重读。保留会话、草稿和已选档位。不要在前端先写文件再另发刷新请求。
4. 会话或记忆任务仍占用模型时，显示「任务运行中，配置尚未保存。结束后请再试。」保留表单，不落盘、不打断任务。校验、准备或替换失败时保留旧文件和旧目录，错误定位到字段。保存响应丢失时先核对版本，不能把结果未知写成失败。已经发布后，旧客户端关闭失败只记录诊断。

**测试连接**　用户主动点击后，后端使用当前草稿和所选模型向服务商发送一条固定短消息，可能产生费用。结果只对当时的草稿有效。测试成功不保存，失败也允许用户保存结构和引用合法的配置。保存、打开窗口和切换项目均不自动测试。测试时不发送实际会话或项目数据。

## 4. 交互参照

采用 [jcode](https://www.j-code.net/docs/overview/models) 的连接与模型分层、[ChatGPT 工作模式](https://help.openai.com/zh-hans-cn/articles/20001275-chatgpt-work-and-codex) 的按所选模型展示推理级别，以及 [ZCode 双栏设计](https://github.com/zai-org/ZCode/blob/a60ba6a7e5a06742270ca605f5d2cc2766afa7e1/docs/ui/settings-model-provider-two-column-layout.md) 的导航与详情分工。协议条件遵从本项目解析器。兼容网关可有标准协议之外的扩展，参考 [LangChain ChatOpenAI 接入范围](https://docs.langchain.com/oss/python/integrations/chat/openai)。

本地代码对照。Pi `a69bef789` 的 `packages/ai/src/models.ts` 从 `refresh` 经 `runProviderRefreshPhase` 到 `publishProviderModels`，分开读缓存与联网，发布核对代次。本项目沿用现有刷新事件和读取序号，不引入模型发现。AgentX `3fcfa0e` 的 `PortalLLMController → LLMAppService.updateProvider → LLMDomainService.updateProvider` 按用户查原连接再更新，模型有独立更新路径。本项目按本机服务和原连接 ID 取旧密钥，用省略字段表达保留，拒绝用掩码替代凭证。实际 SDK 依赖以 [requirements.txt](../../requirements.txt) 和 S4 的本地适配器测试为准。

## S1–S4 审查修复

- Ollama 客户端准备时删除 SDK 继承的环境认证头。Runner 仍由自己的请求钩子填写任务令牌。
- 本机新编辑与云端启动校验主机名和 HTTP URL。保存时若 SDK 准备阶段拒绝配置，返回受控错误并释放执行前拒绝的回执。
- 新填写的服务根地址去掉尾部斜杠。原样保留的本机旧地址按 SDK 的请求路径测试，避免对已有调用改址。
- Responses 测试识别适配器包装后的拒答。发布候选前的第二次磁盘版本核对在工作线程完成，运行准入区依旧负责最终检查和切换。
