# Naiyue Test Agent

本地运行的通用编程与测试 Agent，提供浏览器界面和终端交互。通过配置的模型、项目提示词、Skills 和工具读取项目、修改文件、执行命令，并保留会话历史。

## 主要功能

- **Web 与终端**：流式回复、工具执行过程、权限审批、停止、引导和跟进消息。
- **多项目与会话**：在同一界面添加和切换项目，各项目保留独立会话与草稿；Web 和 CLI 共用本机服务。
- **本机缓存清理**：在左下角「本机设置 → 清理缓存」手动选择类别。工具输出归档默认保留 7 天，云输入包缓存默认保留 3 天。清理后，会话历史仍可查看，已清掉的详细输出无法再次读取。遇到跳过或失败，可按明细中的原因处理后重新发起。浏览器断线后可在同一服务实例内查询原结果，服务重启后旧结果可能无法确认。
- **图片输入**：粘贴截图、拖入或选择图片，支持多图、仅图发送及历史预览；需要模型明确支持图片输入。
- **文件与命令工具**：Read、Ls、Find、Grep、Write、Edit、Bash、PowerShell，支持跨轮后台命令及输出查看、停止。
- **子 Agent**：委派任务，并按需沿已有子实例的上下文继续工作。
- **历史与记忆**：查询项目会话历史，维护项目和个人记忆；支持会话保存、迁移前备份与显式还原。
- **外部集成**：MCP、网页搜索与抓取、AITest 工具，以及项目 Skills。
- **云端任务**：从主输入框加号菜单新建或续聊独立任务；云端Coordinator/Runner执行；新任务无需Git基线，在对话中上传文件，按提示词使用材料，结果窗口可预览普通产物并保存到本地，主 Agent 可通过 `cloud_result` 查询关联任务和下载产物。已开始的云端运行不依赖浏览器保持打开。

0.5.15 修复云端 MCP 长调用被默认 30 秒提前结束的问题，新 Runner 模板搭配 AITest Kit 0.7.2。[升级说明](docs/releases/0.5.15.md)

0.5.14 的新 Runner 模板搭配 AITest Kit 0.7.1，支持多来源异步日志断言。本版也修复 MCP 断流后重连和云端工具参数显示。[升级说明](docs/releases/0.5.14.md)

0.5.13 修复旧项目会话变为只读的问题，删除会话时显示等待与具体失败原因，并补充云端连接日志。[升级与验证](docs/releases/0.5.13.md)

0.5.12 增加模型配置刷新、上下文用量校准与本机手动清理缓存，云端交付使用文件成果，新 Runner 模板搭配 AITest Kit 0.7.0。[升级与配置](docs/releases/0.5.12.md)

0.5.11 支持本机和云端为每个 MCP 服务分别配置认证头。云端 Runner 沿用直连或 Windows 隧道。[升级与验收](docs/releases/0.5.11.md)

0.5.10 支持本机一键刷新 MCP、云端 MCP 直连和 Windows 中转。任务附件支持批量混选文件和文件夹，云端详情可折叠，项目移除入口位于项目右键菜单。[升级与验收](docs/releases/0.5.10.md)

0.5.9发布[云端文件与统一连接配置](docs/cloud-files-and-connections.md)：空任务、对话附件、20GiB传输预算、下一轮待发送消息和直接产物下载；Windows使用一份connections.json。

0.5.9将服务入口扩展为通用TCP列表；配置与迁移见[服务隧道手册](docs/cloud-service-tunnels.md)。

0.5.9 新增项目移除能力，确认后从列表移除登记，保留磁盘文件、本地历史数据库和归档；缺失目录也可移除。有运行、审批、恢复、后台工作或仍保留的云端任务关联时，会提示先处理。请求结果不确定时可核对原操作。移除后的历史不会继续显示在列表，重新添加目录不承诺自动恢复旧历史。

0.5.8新增2GiB项目输入、目录选择与个人服务隧道。Linux/Windows升级及页面操作见[0.5.8指南](docs/cloud-143an-upgrade.md)，详细网络说明见[服务隧道](docs/cloud-service-tunnels.md)。

0.5.7 的更新与升级说明见[版本说明](https://github.com/tlzmw001/naiyue-test-agent/blob/v0.5.7/docs/releases/0.5.7.md)，两端启动及相对0.5.6的配置差异见[启动与迁移](docs/cloud-startup-and-configuration.md)。

0.5.7将正式云端入口切换为独立任务链，普通主会话在本机运行。Windows通过预先配置的OpenSSH连接云端管理服务，无需本机Docker CLI；Linux侧使用独立Coordinator、OpenSandbox及受信Runner模板。首次准备见[Windows＋Linux手册](docs/cloud-s091-windows-and-linux.md)，结果操作见[结果取回](docs/cloud-result-delivery.md)。

旧环境配置、按会话Docker执行及旧sandbox会话已不再支持；程序不会迁移或清理旧数据、卷或镜像。已有配置中的`[sandbox]`/`[delivery]`及MCP的`allow_sandbox`需要用户手动移除，本机服务协议已升级为2，升级前应先用旧版CLI或旧服务原入口显式关闭旧服务，再启动新版；已升级时仍用旧服务原入口停服，新版不会兼容接管旧协议。旧S09/S11候选仍按各自SHA核验，不与正式0.5.7产物混用。

显式云端更新、Windows通过SSH触发、维护和已有任务换代见[更新说明](docs/cloud-updates.md)。本机代码/受控进程验证与原机验收分别记录。

## 安装

需要 **Python 3.12.4 或更高版本**。支持 macOS Apple Silicon、Linux x86_64 / ARM64（glibc）和 Windows x64。

建议使用独立虚拟环境：

```bash
python -m venv .venv
```

- macOS / Linux：`source .venv/bin/activate`
- Windows PowerShell：`.\.venv\Scripts\Activate.ps1`

```bash
python -m pip install --upgrade pip
python -m pip install naiyue-test-agent
nyt --version
```

发行包已包含构建后的前端及 Find/Grep 使用的 `fd` / `rg`，使用时无需 Node.js、npm 或 Rust。纯本机使用无需 Docker；云端执行需要在开发机准备 Docker/OpenSandbox 后端及通过预检的Runner模板。

## 配置模型

默认配置文件为 `~/.naiyue-test-agent/models.json`；Windows 对应 `%USERPROFILE%\.naiyue-test-agent\models.json`。也可以用 `--config` 指定文件。

在网页左下角打开「本机设置 → 模型配置」，可以新增或编辑 OpenAI、Anthropic、Ollama 的服务连接和模型。「测试连接」会发送一条短文本，可能产生费用，草稿仍需点击「保存并应用」。保存成功后，本机各项目的后续模型请求使用新配置，无需重启。左上角用于切换当前会话的模型和推理强度。

手工编辑配置文件后，在模型配置窗口点「从文件重新加载」。运行或后台记忆任务占用模型时，等任务结束再操作。保存后模型列表读取失败时，可以在聊天页面重新读取列表。旧会话的模型或档位失效时，从左上角改选后继续。详见[模型配置操作说明](docs/web-chat.md#本机模型配置)。

以下为兼容 OpenAI 接口的配置示例，请替换地址、密钥和模型名称：

```json
{
  "schema_version": 1,
  "default_model_id": "main",
  "providers": {
    "gateway": {
      "kind": "openai_compatible",
      "base_url": "https://example.invalid/v1",
      "api_key": "<your-api-key>"
    }
  },
  "models": {
    "main": {
      "provider_id": "gateway",
      "model": "<your-model-name>",
      "api": "chat_completions"
    }
  }
}
```

OpenAI 的 `api` 可选 `chat_completions` 或 `responses`，须与服务能力一致。留空使用 SDK 默认地址，自定义地址沿用 `openai_compatible` 文件类型。Anthropic 可用 SDK 默认地址或配置 HTTPS 根地址，固定使用 Messages。Ollama 需要服务根地址。旧的 v1 文件可直接读取。较早的解析器会拒绝带 Anthropic 自定义地址的新文件，降级时请使用兼容文件。

思考、视觉能力、工具参数流式及超时配置见[模型配置示例](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/examples/models.example.json)；工具、权限、代理、后台任务、图片额度和沙箱模板见[应用设置示例](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/examples/settings.example.toml)。凭证由用户自行配置，不随安装包提供。

## 启动 Web

```bash
nyt
```

在浏览器中打开终端输出的本地链接。首次使用项目时按提示确认目录与信任，也可以在界面中选择已有文件夹或创建新文件夹。新建会话时，在输入框上沿选择项目及执行环境。

```bash
nyt --workspace /path/to/project
nyt --config /path/to/models.json
nyt --settings /path/to/settings.toml
nyt --help
```

默认监听回环地址并自动选择端口。访问链接包含服务凭证，请妥善保管。关闭网页或启动器不会结束共享服务和持久任务；同一会话同一时间只接受一个运行。

共享服务在后台运行。正常退出服务、查看服务端警告和错误日志：

```bash
nyt service stop
nyt service logs
nyt service logs --follow
```

`stop` 会请求当前配置对应的服务正常收尾；若未运行服务，不会为了退出而启动新服务。查看日志时按 Ctrl+C 只退出日志查看，不会停止服务。默认日志文件为 `~/.naiyue-test-agent/data/service/service.log`；若启动时使用了 `--settings` 或 `--config`，停服时也传入相同路径。日志命令使用相同的 `--settings` 定位对应数据目录的 `service/service.log`。浏览器自身的错误仍在浏览器开发者工具的 Console 中查看。

## 使用终端 CLI

```bash
nyt chat
nyt chat --workspace /path/to/project
nyt projects
nyt chat --project <project-uuid>
nyt chat --resume
nyt chat --help
```

常用交互命令：`:quit` 退出、`:stop` 停止、`:approve` / `:deny` 处理审批、`:tasks` 查看后台任务。更多命令以终端帮助和提示为准。

## 权限与数据

本机工具以当前用户权限执行，Shell 和外部工具受工具开关、权限规则及审批控制。Docker 沙箱的文件和进程在独立环境执行，MCP 等外部集成仍按各自配置工作。沙箱结果须经审查和确认才交付到本机，销毁环境也需单独确认。

会话和记忆保存在本机；使用远程模型时，消息、图片和工具结果会发送给所配置的供应商。重新生成会再次执行任务及其工具，已有文件修改不会自动回滚。升级前请先正常结束旧版服务，具体步骤见 0.5.0 版本说明。

## 使用文档

- [图片输入与额度](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/composer-images.md)
- [历史查询](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/history-tool.md)
- [记忆查询与维护](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/memory-tool.md)
- [MCP 客户端配置](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/mcp-client.md)
- [网页搜索、抓取与 AITest](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/aitest-web-tools.md)

## 开发与发行

源码开发需安装 `requirements.txt` 和 `requirements-web.txt`，并在 PATH 中提供 `rg` / `fd`。前端使用 `frontend/` 下的 npm 配置。

完整测试、四平台构建、安装验证和标签发布流程见[发行指南](https://github.com/tlzmw001/naiyue-test-agent/blob/main/docs/releasing.md)。

## 许可证

[MIT](https://github.com/tlzmw001/naiyue-test-agent/blob/main/LICENSE)。
