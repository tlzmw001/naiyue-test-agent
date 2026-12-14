# 143BT-S4 · 测试连接

[总 Spec](143bt-model-settings.md) · 依赖 [S2 草稿](143bt-02-edit-contract.md) 和 [S3 回执](143bt-03-save-and-apply.md)。按钮要回答「本机能否用当前草稿向这个模型发一个短请求并解析文本」。只有用户主动点击才执行，可能收费。

## 1. 触发与返回

- `POST /api/v1/models/config/test`。S2 请求体增加 `test_model_id`。保存前可测，允许首次缺文件时在内存合成完整第一条。当前会话使用哪一个模型不影响目标。编辑共享连接时只测用户选中的一条关联模型，不能遍历全连接，更不能回退到默认模型。
- 测试不改变文件、默认模型、已生效目录、工作区、会话、历史、审批、记忆与对话用量。不触发重新加载。它与保存独立，测试的失败或缺失都不能自动阻止用户保存一份校验合法的配置。服务端仍对保存重新执行全部必需检查。
- 认证、版本、输入、关联和凭证错误沿用 S2/S3 的 4xx，且目标发送数为零。测试流程正常完成返回 200。业务结果用 outcome 区分，不能把 HTTP 200 直接当作测试通过。示例数字只描述类型。

```json
{
  "request_id":"00000000-0000-4000-8000-000000000002",
  "outcome":"passed",
  "reason":"text_received",
  "elapsed_ms":842
}
```

耗时由单调时钟测量，从测试开始准备到取得结果或错误，单位毫秒。仅返回本次请求 ID、状态、白名单原因和耗时。不得包含真实模型输出、请求体、密钥、供应商错误、URL、HTTP 头或用户历史。UI 用本地草稿显示目标，回执查询沿 S3。无网络失败详情可用时展示受控的通用提示。

## 2. 最小请求的构造

`服务路由 → 应用 owner.operation → S2 校验同一份草稿 → 私有单模型配置 → 临时 ModelCatalog → 原生模型 ainvoke → 分类 → 关闭 → 受控结果`。

1. 短时间持 G5 获取一致的文件版本及候选。变更连接地址后旧 Key 不可用于探测。校验整份草稿后，只投影目标 entry、它的 provider 和目标默认 ID，在副本上执行下述限制。释放 G5 再准备和访问网络。无需取得 A1，无需中断正在运行的会话。保存或另一标签页后来更改目录，不允许在同次测试中改投新目标。
2. 沿 [原生构造路径](../../naiyue_test_agent/model_access/__init__.py) 解析副本、创建单模型并 [prepare_async_clients](../../naiyue_test_agent/model_access/catalog_lifecycle.py)，使用本机 settings.model_network 的网络、代理、证书与 no_proxy 规则，保留 kind、协议、上游模型名、模型默认推理档位与相关请求扩展。对本次临时实例关闭本地回答缓存，不借用活动实例，不写入生产回调。禁止编辑操作直接构建 HTTP 请求代替生产适配器。
3. 探测预算建议在本机 [ServiceOptions](../../naiyue_test_agent/service/settings.py) 集中给正数默认值 `model_test_timeout_seconds=30`、`model_test_output_tokens=128`。不新增模型配置项或前端必填项。总请求等待上限取测试时间与该模型 timeout_seconds 的较小值，构造临时客户端时同步下调 SDK 超时。输出上限取测试额度与模型 max_output_tokens 的较小值，用 `bind_model_output_limit` 适配各协议。上述数值是产品建议，保留配置覆盖和小预算测试，不修改原模型的容量和压缩设置。
4. 非 Ollama 在临时构造 SDK **之前**令 sdk_max_retries 为 0。Ollama 不传此字段。所有临时 HTTP 客户端禁跟随重定向，确保每个测试最多发出一次供应商 HTTP 请求。特别检查 Ollama 的底层客户端，它不与另外两个适配器共用 http_options 分支。采用临时客户端自己的请求前检查，限制预期方法、地址和一次发送；发现额外目标或第二次发送在传输前终止。不得改全局环境、生产客户端、通用重试参数或安装全局 monkeypatch。
5. 用 asyncio.timeout 限制模型等待，只执行一次 `ainvoke([HumanMessage("Reply briefly with OK.")])`，不拼装业务系统提示、消息历史、图片、工具、项目路径、RAG、上下文压缩或记忆。不建 create_agent、checkpoint 或任务。不允许前端传入自定义测试文本。禁止在测试路径保存提示词和结果或向外部追踪系统记录负载。
6. 通过 [异步资源收尾](../../naiyue_test_agent/agent_runtime/async_utils.py) 对准备失败、SDK 拒绝、超时、调用取消、成功均回收临时目录和已拥有的客户端，finally 等待关闭。已开始的阻塞 IO 与清理可能使页面总等待超过网络预算。清理失败记录独立安全诊断，不能覆盖已知测试结果。浏览器断开不等于服务端取消，不承诺停止供应商计费。测试出站后不再尝试其他地址、档位或协议。

参考 [单次请求预算脚本](../../scripts/provider_acceptance_budget.py) 的发送计数，产品代码不得依赖 scripts 或 [会运行完整 Agent 的探针](../../scripts/probe_async_model.py)。实际验证固定本仓 langchain 1.4.2、langchain-openai 1.6.6、langchain-anthropic 1.7.5、langchain-ollama 1.1.0 的行为。参考 [LangChain 模型](https://docs.langchain.com/oss/python/langchain/models)、[ChatAnthropic](https://docs.langchain.com/oss/python/integrations/chat/anthropic)、[ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai)、[ChatOllama](https://docs.langchain.com/oss/python/integrations/chat/ollama)。

## 3. 判据与提示

使用 [normalize_stop_reason](../../naiyue_test_agent/model_access/stop_reason.py)、[classify_model_failure](../../naiyue_test_agent/model_access/errors.py) 和受控状态码。异常分类失败时只降级提示，不能让上游自由文本进入响应。按以下优先级判定。

| 证据 | outcome / reason | 界面 |
| --- | --- | --- |
| 无有效客户端、网络受限、超时、重定向、401/403、404、429、5xx、参数或响应解析错误 | failed / 下列固定原因 | 测试失败，指出下一步 |
| SDK 返回明确失败状态、拒答或 stop reason 为 error | failed / response_error | 收到服务响应，但本次生成失败 |
| 有工具调用、无效工具参数、只有推理、文本为空、输出截断 | inconclusive / unexpected_tool、no_text 或 length | 收到响应，未能确认完整文本输出 |
| 仅一次实际 HTTP 发送，适配器产出 AIMessage，正常结束且有可见非空文本 | passed / text_received | 文本请求成功，附耗时 |
| 其他结束状态或无法确定是否收到有效终态 | inconclusive / unknown_stop | 收到响应，未确认正常结束 |

使用消息的可见文本提取，不对内容做逐字 OK 比对。模型上限很低或默认推理较强时可能耗尽输出额度，显示“未确认”，不自动提高预算。一次通过仅验证所测连接、模型和协议的一次短文本调用，不代表图片、工具、流式、长上下文或云端网络均可用。

| 原因码 | 推荐提示 |
| --- | --- |
| authentication_failed / permission_denied | 核对密钥或模型使用权限 |
| not_found / bad_request | 核对服务根地址、接口协议、模型名和参数 |
| limit_unspecified | 检查额度或限流状态，稍后手动测试 |
| timeout / connection_error / redirect_rejected | 检查地址、代理和响应时间。重定向时填写最终受信根地址 |
| server_error / response_error / unclassified | 服务暂时异常或返回格式不符，核对供应商状态和协议 |

## 4. 接线与测试

- 在 `service/model_settings.py` 接 S3 的 request_id、版本和状态核对，应用层挑选测试目标，新增 `application/model_settings/connection_test.py` 负责临时客户端、一次性调用和结果分类。只在发现现有生命周期接线不能传递限制时调整 catalog_lifecycle。禁引入第二个正式模型注册表。
- 先写 `tests/test_model_connection_test.py` 与服务专项。复用 [HTTP 测试辅助](../../tests/http_observation_helpers.py) 及 [边界测试](../../tests/test_bounded_model_probes.py) 覆盖 httpx、httpx2 和 Ollama 的真实适配器到模拟上游。Responses 正例明确提供纯文本响应，另造工具调用反例。
- 测试 Chat、Responses、Anthropic 默认及自定义前缀、Ollama。逐条断言 URL、POST、认证、模型、原生输出上限、无历史工具和实际发送计数。模拟 307/308、401、403、404、429、503、连接断开、内容格式错误、无文本、仅推理、超时与资源回收。用事件屏障覆盖重放、并发保存与关服。保存不发包，测试不落盘，失败不破坏在线实例。日志、回执、追踪、对话用量和 browser storage 均检查敏感哨兵值。
