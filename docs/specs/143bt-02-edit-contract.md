# 143BT-S2 · 脱敏读取与候选配置

[总 Spec 与字段表](143bt-model-settings.md) · 依赖 [S1](143bt-01-provider-routing.md)。本片交付服务级 GET 与后端纯编辑逻辑，S3/S4 共用同一个候选生成入口。本片不写文件、不发模型请求。

## 1. 入口和读取

`ProjectWorkspace → WebApi.response(..., true) → BrowserBoundary → FastAPI access → 应用级模型配置操作 → 服务启动配置路径`。沿用 [ServiceOptions](../../naiyue_test_agent/service/settings.py) 确定的规范路径，不接收用户提交的路径、项目 ID 或会话 ID。使用 [open_service_application](../../naiyue_test_agent/application/service_application.py) 中现有的 DeferredModels 和 owner.operation。不要经 [ScopeServices.get](../../naiyue_test_agent/service/scopes.py) 打开项目、数据库或模型实例。无配置时也要能从设置入口创建第一条。

`GET /api/v1/models/config` 的读对象是磁盘快照。下面是从示例文件得到的响应形状，revision 由服务计算。

```json
{
  "state": "ready",
  "revision": "<opaque>",
  "default_model_id": "main",
  "providers": [
    {"id":"team","family":"openai","base_url":"https://gateway.example.invalid/v1","has_key":true}
  ],
  "models": [
    {"id":"main","entry":{"provider_id":"team","model":"model-a","api":"responses"}}
  ]
}
```

- 确认目标文件不存在时 200，`state=missing`，空数组、默认 ID 为 null，仍有缺失状态的 revision。已存在的空文件、重复键、损坏、非普通文件、读取失败或权限不足均不可当作 missing。分别返回安全码 `model_config_invalid`（422）、`model_config_unreadable`（读失败），只允许重新读取和手工修复。
- 版本以**同一次读取的原始字节**计算，缺失有独立标记。使用服务实例内随机密钥的 HMAC-SHA256，包含凭证变化，避免公开原文件指纹。只做相等比较，与实例绑定，不是访问凭证。不为每次打开缓存一份含密钥的副本。服务重启后重新读取。
- 使用现有 UTF-8、重复键检查与 parse_model_configuration。提供内部共用的字节解析入口，已有路径读取和编辑读取用同一套解析。严禁把解析后的 SDK 参数、缓存默认值、thinking_selection 或仅供 Runner 的 public_configuration 反向写回。
- 返回 provider 白名单和原始 v1 模型条目白名单。保留顺序、原始选项与嵌套层级，保留 false、0、空对象和省略的区别。只回传 has_key。不能把 provider 展开后再让前端删除密钥。GET 响应 no-store；响应超出现有服务帧预算时明确拒绝，不能截断目录后开放编辑。
- [现有会话模型列表](../../naiyue_test_agent/web/service.py) 继续服务选择器，显示的是已生效状态。编辑页注明「基于磁盘配置，保存会应用完整配置」。手改文件与运行目录可以不同，打开页面或读取不隐式发布。

## 2. 变更对象

保存和测试的请求体相同，测试另有 `test_model_id`。用现有约定的严格结构，拒绝额外字段、错误类型和重复键。以下为已有连接新增模型的完整示意。

```json
{
  "request_id": "00000000-0000-4000-8000-000000000001",
  "revision": "<opaque>",
  "change": {
    "model": {
      "op": "create",
      "id": "fast",
      "entry": {"provider_id":"team","model":"model-b","api":"chat_completions"}
    },
    "make_default": false
  }
}
```

| 字段 | 数据与边界 |
| --- | --- |
| request_id | 规范小写 UUID，与 X-Request-ID 相同。每次用户发起的新动作使用新编号 |
| revision | 打开或上次确认保存后重读取得，必须匹配当前文件 |
| change.model | 可省略。`{op:create或update, id, entry}`。entry 是目标模型的完整可编辑 v1 条目，保留原始未修改字段。仅替换该条，ID 为定位键 |
| change.provider | 可省略。`{op:create或update, id, family, base_url, api_key?}`。base_url 必传字符串或 null，api_key 为只写的新值。禁止 kind、has_key、任意 headers 和本机文件路径 |
| change.make_default | 布尔，可省略且默认 false。true 仅随目标模型操作使用，false 保留原默认。首个模型总为默认 |
| test_model_id | 仅测试时必填，指向本次草稿解析出的单个模型，不允许路径或 URL 代替模型引用 |

以下是首次新增一个 Anthropic 自定义连接并在保存前测试的请求结构。密钥位置为文档占位，真实界面只提交用户主动填写的值。保存时移除 test_model_id 并使用新的 request_id。两次操作都使用用户原本打开的文件版本，测试不生成新的文件版本。

```json
{
  "request_id": "00000000-0000-4000-8000-000000000002",
  "revision": "<opaque>",
  "test_model_id": "review",
  "change": {
    "provider": {
      "op": "create",
      "id": "team",
      "family": "anthropic",
      "base_url": "https://gateway.example.invalid/anthropic",
      "api_key": "<由用户填写>"
    },
    "model": {
      "op": "create",
      "id": "review",
      "entry": {"provider_id":"team","model":"model-c"}
    }
  }
}
```

**允许的组合**

1. 新增或编辑一个模型，选择已经存在的连接。模型不携带任何凭证。改默认时可提交未变动的模型条目加 make_default。
2. 新增或编辑一个模型并新建一个连接。连接 create 与模型的 provider_id 必须一致，同次提交。首次缺文件只允许同时创建两者，服务初始化 schema_version=1。
3. 单独编辑已有共享连接，固定 ID 和 family，使用所有关联模型的原条目校验。不存在只创建空连接的动作。禁止以编辑一个模型为名静默修改共用连接。
4. 测试已保存模型允许 `change={}`。保存不允许空 change。测试带模型编辑时目标必须是该模型，带共享连接编辑时目标必须引用该连接。无关联模型时不发起测试，仍可编辑既有连接。

## 3. 合并与错误

1. 校验服务实例和 revision。create 同 ID、update 不存在均拒绝。已有 ID 不重命名，无删除路径。非空 ID 依 v1，避免引入 CLI 脚本专用的字符限制。前端按精确字符串处理 ID，包括点号和中文。不能把 ID 当成对象路径。
2. 服务端用原连接的 ID、family、原地址确定能否沿用旧 Key。新建非 Ollama、填写地址、清空地址或更换地址都要求新 Key，地址保持不变且未提交 api_key 才可复用。以实际保存的地址文本比较，null 表示 SDK 默认。未提交和显式空值严格区分。拒绝全空白、null 和纯掩码。Ollama 从不接收密钥。更改模型引用到另一已有连接时只能使用该连接自己的凭证。
3. 在内存副本内替换被编辑条目。固定 family 的 OpenAI 在填写或清空地址时可改变存储 kind。若共享连接从兼容变原生，任何关联模型仍有 tool_stream（含 false）都拒绝，提示先在这些模型移除该选项或另建连接，不隐式批改。新建或改协议时的不兼容字段由 S5 提示确认后移除，后端收到不兼容数据仍拒绝。
4. 用 v1 解析器校验整个合并结果，产出私有原始对象和解析结果。保存再检查应用级引用，测试只为单个模型构造临时实例。结构不合法的共享配置不可用于测试。若首次配置遇到 settings.toml 引用其他不存在的模型，保存失败并指示外部引用来源，保留草稿；该场景需先备齐配置文件，不擅自修改 settings.toml。
5. 公开错误遵循 [WebError](../../naiyue_test_agent/web/errors.py) 的 `{"error":{"code":"model_config_invalid","reason":"provider_key_required"}}` 结构。reason 用固定小写下划线枚举，按 [ApiError](../../frontend/src/api.ts) 的 80 字符边界映射控件，含 `provider_url_invalid`、`provider_key_required`、`model_id_conflict`、`model_api_invalid`、`thinking_levels_invalid`、`compaction_limit_invalid`、`shared_tool_stream_conflict`、`referenced_model_missing`。未能定位时显示表单级提示。允许给 ModelConfigError 增加内部受控原因，保留已有错误文本合同；禁止在服务层解析任意异常字符串或回显输入值。

## 4. 改动位置和测试

- 修改 [configuration.py](../../naiyue_test_agent/model_access/configuration.py) 的公共读取内部实现。新增 `contracts/model_settings.py` 放严格输入、投影和固定错误，`application/model_settings/editor.py` 放版本、候选生成和私有快照，`service/model_settings.py` 放服务级路由，在 [app.py](../../naiyue_test_agent/service/app.py) 注册。与现有 WebService 的会话列表职责分离，避免给每个 scope 创建编辑器。鉴权要求从第一条 GET 起按 [S3](143bt-03-save-and-apply.md) 执行。
- 新增 `tests/test_model_settings.py` 与 `tests/test_service_model_settings.py`。先验证未接路由和新旧字段往返失败，再实现。覆盖默认路径与 --config、无配置直达、已有无效文件、重复键、中文和点号 ID、原始缺省、模型名重复但 ID 不同、旧档位回落无损、SDK 默认能力不落盘、变更 Key 使版本失效。
- 正反例覆盖三类映射、三个编辑组合、测试目标越界、换址复用、空密钥、只换 Key、Ollama 夹带 Key、版本过期、丢失实例头、跨源及敏感哨兵值未出现在回包或日志。GET 和纯合并均断言未构造模型、未联网、未落盘、未改运行目录。
