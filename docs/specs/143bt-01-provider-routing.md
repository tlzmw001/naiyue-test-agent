# 143BT-S1 · 三类连接、v1 文件与云端选址

[总 Spec](143bt-model-settings.md) · 前置为当前 v1。此片交付可独立验证的解析与路由，先不接浏览器。

## 1. 现状和改动点

- 本机 `load_model_catalog → read_model_configuration → parse_model_configuration → catalog_from_configuration → _build_model`。现有 [configuration.py](../../naiyue_test_agent/model_access/configuration.py) 对原生 OpenAI 和 Anthropic 只允许 kind 与 api_key。[模型构造](../../naiyue_test_agent/model_access/__init__.py) 已把可选地址传给 ChatAnthropic。只扩展 Anthropic 的文件白名单，保存逻辑不另写一套 SDK 构造。
- 云端 `nyt cloud serve → serve_cloud → open_cloud_runtime → CloudModels.__init__` 复用文件解析，现按 kind 要求所有原生 OpenAI / Anthropic 在 upstreams 中补齐地址。只改本机解析会让云端接受却忽略新地址。同时调整 [CloudModels](../../naiyue_test_agent/application/cloud/models.py) 的来源校验和路由构造。
- [RunnerModels](../../naiyue_test_agent/cloud_runner/models.py) 使用 `provider_connections` 补内部任务端点和短期令牌，再绑定每个模型的内部地址。这个受控入口与用户 JSON 的权限不同。保留该分支、任务 HTTP 和 [RunnerModelProfile](../../naiyue_test_agent/contracts/cloud_models.py) 只含 kind 的约束。

## 2. 唯一映射

界面和编辑 API 使用 `family`。文件与运行时保留 `kind`。后端按下表编码，读回依据文件 kind 还原 family。禁止把 family、has_key 或掩码写回文件。不引入 anthropic_compatible，不整体迁移旧配置。

| family | 本机编辑地址 | 落盘 kind | 每个模型的 api | 凭证 |
| --- | --- | --- | --- | --- |
| openai | 留空 | openai | chat_completions 或 responses，必选 | 必填 |
| openai | 自定义 HTTPS | openai_compatible | 同上 | 必填 |
| anthropic | 留空或自定义 HTTPS | anthropic | 省略，固定 Messages | 必填 |
| ollama | 必填 HTTP(S) | ollama | 省略，固定 Ollama | 禁止 api_key |

- UI 空白地址传 null，保存省略 `base_url`。手写文件仍拒绝 null、空串、原生 openai 携带地址、openai_compatible 缺地址。SDK 默认地址可能受进程环境影响，界面只承诺「使用 SDK 默认地址」。
- 用户填的是服务根地址，可有前缀。自定义地址仅接受合法主机与端口，拒绝用户名、密码、查询、片段、反斜杠、控制字符、空白和路径中的独立点段。结合现有 `_base_url` 约束，新编辑入口对地址做明确检查。旧文件中不合新增编辑约束的地址不自动改写，不无提示重定向。不要按模型名猜 URL、自动补版本或切换协议。云端另按 [validate_model_upstream](../../naiyue_test_agent/contracts/cloud_models.py) 复核，包括原有 HTTP 限制。
- 本机选 Anthropic，配置的示意根为 `https://gateway.example.invalid/anthropic`，实际目标为该根下的 `/v1/messages`。接口路径只追加一次。填写服务商的根路径，避免重复输入完整请求路径。参考 [智谱 Claude API 兼容说明](https://docs.bigmodel.cn/cn/guide/develop/claude/introduction)。
- 保持 `schema_version=1`，读旧配置不改变内容。带新 Anthropic 地址的文件会被旧版解析器拒绝，降级时应先改回旧格式或让旧版本指向兼容文件。

## 3. 云端自定义地址

配置维护者在 Coordinator 私有目录配置。云端只读 `model_proxy.config_path` 指定的模型文件，不读取本机 Web 服务的默认路径。每个**有模型引用的连接**必须恰好有一个上游来源。

| 云端模型文件 | 原有 model_proxy.upstreams 对应 ID | 路由 |
| --- | --- | --- |
| openai | 必填 | 指定的上游根 + 模型协议路径 |
| openai_compatible | 禁填 | 文件 base_url + 模型协议路径 |
| anthropic 无地址 | 必填 | 旧上游根 + v1/messages |
| anthropic 有地址 | 禁填 | 文件 base_url + v1/messages |
| ollama | 禁填 | 文件 base_url + api/chat |

从 parsed.models 中每个模型的私有 provider 判断是否含 base_url，从 public_configuration.models 得到 provider_id。缺地址的已引用连接 ID 集合必须与 upstreams 的键集完全相同。多模型复用按连接去重。未引用 ID 不要求提供 upstream，额外提供也拒绝。禁止依据仅含 kind 的公共 provider 判断地址是否存在。

对重复来源，即使 URL 文本相同也在启动时拒绝，内部保留 `model_upstream_configuration` 可识别类别。向 [CLI](../../naiyue_test_agent/cli/cloud.py) 只映射已知的配置冲突为固定提示「同一连接的地址只能填写在模型文件或 upstreams 一处」，不回显原始异常。缺少、多余和无效地址保持可区分的测试断言，失败不得构造可用路由或发出请求。

正常示意，以下仅列同一个连接的配置差异，两个文件中的其余字段保持原值。

| 做法 | 模型文件 providers.team | 云端 model_proxy.upstreams |
| --- | --- | --- |
| 旧写法 | `{"kind":"anthropic","api_key":"<由维护者填写>"}` | `{"team":"https://gateway.example.invalid/anthropic"}` |
| 新写法 | `{"kind":"anthropic","api_key":"<由维护者填写>","base_url":"https://gateway.example.invalid/anthropic"}` | `{}` |

旧写法保留，私网 HTTP 继续遵循现有 upstream 校验。直接填写到模型文件的 Anthropic 地址仅支持 HTTPS。云端绝不在两处均空时回退 SDK 默认地址。

## 4. 数据流与生命周期

1. 对每个模型选出唯一地址，执行 validate_model_upstream，再构造 ModelRoute。保留 `chat/completions`、`responses`、`v1/messages`、`api/chat` 路径选择。Coordinator 不构造 SDK。
2. `profile_id = digest(configuration + policy)` 继续使用现有字段结构，configuration 为脱敏目录，policy 使用各模型规范化后的实际地址和路径。只换密钥、同一 Anthropic 根从 upstreams 搬到 base_url 或只差尾斜杠，标识不变。改变实际目标会改变整个目录的标识。
3. [bootstrap](../../naiyue_test_agent/application/cloud/runner_bootstrap.py) → RunnerModels → [任务路由](../../naiyue_test_agent/service/cloud/model_routes.py) → [ModelLease.prepare](../../naiyue_test_agent/application/cloud/model_relay.py)。Runner 只向固定任务端点发任务令牌。Coordinator 校验 task、generation、profile、模型、路径与请求体，按既有规则在最后一跳加真实凭证。Anthropic 使用 x-api-key。禁止重定向、任务覆盖地址或从浏览器传任意上游。
4. 沿用启动加载。在 Coordinator 重新启动后，只换 Key 时同策略使用新 Key。若策略改变，旧代的选型、续期或调用遇到 `model_profile_changed`，按[既有生命周期](../../naiyue_test_agent/application/cloud/lifecycle.py)确认旧环境停止后显式启动新一代。禁止为了配置变更自动停止任务或替换既有代次。无 model_proxy 时沿用现有等待模型行为。

## 5. 红灯与验收

- [test_model_access.py](../../tests/test_model_access.py) 新增本机 Anthropic 自定义地址能解析、实际构造并向 mock 的前缀路径发请求。覆盖默认与旧四种 kind、非法字段、缺 Key、HTTP 地址、重复键、SDK 不主动联网。新增 UI 映射往返在 S2 验。
- [test_model_configuration.py](../../tests/cloud/test_model_configuration.py) 先复现新写法不能启动。覆盖新旧混合、同连接两个模型、未引用连接、缺失/多余/双填、规范化后标识相等、只换密钥、改根导致旧代拒绝。保留 Runner 配置不含真实 Key、地址和本机路径的断言。
- [test_model_providers.py](../../tests/cloud/test_model_providers.py) 对照现有兼容 OpenAI 测试，验证原生 Anthropic 经内部 HTTP 到固定 HTTPS 前缀，认证头只在正确一跳出现。复跑 [代理](../../tests/cloud/test_model_proxy.py)、[生命周期](../../tests/cloud/test_model_lifetime.py) 和流式用例。失败含错误上游、路径、重定向及非法身份，向错误目标的发送数为零。
- 此片同时标注 [143R](143r-s05-model-relay.md) 的旧地址来源规则由本片替换，正式手册和发布前证据按 [S6](143bt-06-acceptance.md) 更新。
