# PyPI 发行指南

0.5.7起正式云端任务替代旧sandbox/envd链。本文末尾旧envd离线镜像段落保留历史发行边界，不作为0.5.7产物要求；本版使用同源Agent wheel、Kit、Runner模板构建材料与云端发行索引。

## 云端附加包（0.5.7起）

在已通过同提交CI的干净worktree中，用`scripts.build_cloud_acceptance`读取CI原始四平台wheel和锁定Kit，生成统一ZIP及校验。`scripts.cloud_release_manifest`使用同组wheel、Kit、锁文件与经核验的固定基础镜像digest生成发行JSON/index；它们及引用文件一起上传Release。不得把本机旧候选改名当作正式CI产物。

CI的Windows wheel可含CRLF，其他平台为LF。附加包沿标准`inspect_release`合同，仅对Python源码比较统一换行符；manifest显式记录`python_newlines=lf`，安装核验按相同规则计算。wheel、ZIP及其他资产的原始字节SHA仍严格比较，不重写CI wheel。无此标记的历史候选仍按原始字节验证。跨平台差异可接受，任何实际代码变化仍拒绝。

发行项目：`naiyue-test-agent`；安装命令：`nyt`；首版：`0.1.0`；许可证：MIT。

## 一次性配置 PyPI

1. 登录现有 [PyPI 账号](https://pypi.org/account/login/)。可复用 aitest-kit 的维护账号。
2. 在 Account settings 确认邮箱已验证、双因素认证可用，妥善保存恢复方式。
3. 打开 [Publishing](https://pypi.org/manage/account/publishing/)。在 **Add a new pending publisher** 中选择 GitHub，填写：

|字段|值|
|---|---|
|PyPI Project Name|`naiyue-test-agent`|
|Owner|`tlzmw001`|
|Repository name|`naiyue-test-agent`|
|Workflow name|`publish.yml`|
|Environment name|`pypi`|

Workflow name 填文件名，不是界面显示名 Publish，也不填 `.github/workflows/` 前缀。发布器记录的工作流和 environment 必须与仓库一致。

4. 点击 Add，确认记录存在。Pending Publisher 不预占名称；首次上传成功后创建项目并转为正式发布器。

后续由 GitHub OIDC 发布，不需要在 GitHub Secrets 填 PyPI 密码或长期 Token。每次发版不需要重新登录。若项目已存在且归当前账号管理，应从项目 Manage → Publishing 添加普通 Trusted Publisher。

官方说明：[首次创建项目](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)、[使用发布器](https://docs.pypi.org/trusted-publishers/using-a-publisher/)。

## 一次性核对 GitHub

- 仓库：`tlzmw001/naiyue-test-agent`，Actions 已启用。
- Environment 名称为 `pypi`。可从 Settings → Environments 预先创建；工作流首次引用不存在的环境时 GitHub 也会创建。
- 若设置 deployment branches/tags，允许对应的 `v*` 标签。自动发布不要求配置每次人工批准；是否增加环境审批由维护者决定。
- 只有 publish job 有 `id-token: write`。构建和测试任务只读仓库，候选发现与跨运行下载使用 `actions: read`；PR 不触发上传。
- OIDC 上传 job 直接定义在 `publish.yml`；被它调用的 CI 工作流不作为 PyPI 信任身份。

## 本地构建候选 wheel

需要 Python、Node.js/npm 以及构建工具；这些是维护端需求。安装用户无需 Node/npm/Rust。

```bash
python -m pip install build==1.3.0 twine==6.2.0
npm --prefix frontend ci
npm --prefix frontend test -- --run
npm --prefix frontend run build
python -m scripts.build_release --target macos-arm64 --output build/candidate
python -m scripts.verify_wheel_install --wheel-dir build/candidate --output build/install-smoke.json
```

目标名：`macos-arm64`、`linux-x86_64`、`linux-arm64`、`windows-x86_64`。同平台安装测试必须在对应 OS/架构运行；交叉构建与归档检查不能代替运行验证。已存在的同名产物不会被覆盖，需要选择新的候选目录。

构建器只从 `release/native-tools.json` 指定的上游资产下载，校验固定 SHA-256；在全新暂存树复制 Python、前端和许可证；成品检查按白名单拒绝额外文件。Linux 原生资源检查静态 ELF，macOS 从 Mach-O 最低系统版本生成标签；平台 wheel 不绑定 CPython ABI。

源码开发仍可以使用原 requirements 清单和 `python -m` 入口。直接在未准备资源的源码目录运行通用 wheel 构建会拒绝缺失资源；发行构建统一使用上述脚本。首版仅上传已验证的平台 wheel，源码在 GitHub，暂不上传 sdist。

## 每次发版

1. 核对工作区、变更范围和目标提交。其他会话仍在改代码时，候选包仅作探针；等改动稳定后统一验证。四份 wheel 的 Python/前端指纹必须一致。
2. 修改唯一 Python 版本事实 `naiyue_test_agent.__version__`；pyproject 从该值读取版本。前端 package.json 是独立构建项目的版本，不作为 Python 发布版本来源。
3. 跑全部测试、前端构建与安装 smoke，提交并确认主分支 CI 成功。
4. 在确认的提交上创建并推送对应标签，例如 `v0.1.0`。此步骤会正式上传 PyPI，须核对授权、提交和产物后执行。
5. Publish 自动调用 CI：先校验标签与源码版本。如果同一完整提交 SHA 已有本仓库 main push 的成功 CI，且 `release-candidate` 未过期，则下载那次已验收的产物；清单身份、运行 ID、版本、精确文件集合、逐文件 SHA-256、四目标与应用源码指纹全部再次核验后上传。没有可复用候选时，仍完整运行后端测试、前端测试/构建与四平台安装 smoke。查询/校验失败明确阻断，不采纳其他提交或 PR/fork 的产物。
6. 发布后的四平台 job 查询 PyPI 元数据、核对发行文件 SHA-256、下载正式文件，并通过普通 PyPI 安装再次验证产品链路。

日常 CI 将全部后端测试按文件稳定分为两片并行执行，各片使用 pytest `-x`，全部通过时覆盖完整 tests。每片的 JUnit 随成功/失败上传；`complete` 只有在两片与全部平台成功后生成 `release-candidate/manifest.json` 和 `wheels/`。候选清单绑定仓库、提交、验收运行、版本及每个 wheel 的目标/哈希。重复发布准备可复用同提交产物，新提交仍完整检查，不能为了命中复用而移动已有标签。具体设计见 [Spec131](specs/131-ci-shards-and-release-reuse.md)。

Windows x64 和 Linux x64 在各自的 wheel 任务中运行 AITest 日志断言，专项失败会阻断 `complete`。验收用候选 Agent wheel 和锁定的 Kit wheel，走 `aitest_kit` 工具验证多来源断言、超时和恢复，JUnit 保存在 `aitest-assertions-*`。[验收范围](specs/0.5.14-aitest-integration.md)

CI 安装 smoke 使用全新 venv、临时 home/workspace/SQLite、源码外 cwd 和移除系统工具的 PATH。验证命令、包内 rg/fd、生产 Find/Grep、前端/API、审批恢复、SQLite 重开与 CLI；使用确定性模型，模型网络请求为零。报告作为 Actions artifact 保存，不进入产品包。安装检查现在要求本包及全部依赖均以wheel安装
（`--only-binary=:all:`），不允许CI预装编译器掩盖用户机器缺少二进制依赖的问题。

MCP专项通过原安装worker的必经路径运行，复用离线模型与checkout中的
`tests/mcp_discovery_fixture.py`，不引入pytest到安装环境。检查禁用路径零MCP IO、
只读list零工具调用、运行中新增/选用/审批、根与子实例复用、普通失败与结果未知、
停用旧待审、TTL重建及冷历史零重放，报告写入`install.mcp`。任一断言失败均阻断
安装检查，原生工具/Web/CLI/内置工具检查保持。

2026-10-20用户确认取消Intel macOS，当前发行矩阵仅保留上述四目标；
`release/native-tools.json`同时决定构建目标、CI安装和发布后安装范围。完整发行
检查要求恰好包含这四个不同目标，拒绝额外旧Intel包、缺包及重复包，并继续检查
版本与应用源码指纹一致。既有依赖版本保持；历史已发布的Intel文件不受影响。
四目标二进制标签解析、本机macARM安装与MCP主链已验证，Linux双架构及Windows
原机结果待本批提交的CI。详见[08交付记录](specs/117-08-mcp-delivery-verification.md)。

## 失败处理

- 测试/构建/安装失败：先修复并重新验证，不跳过门禁。
- PyPI `invalid-publisher`：核对 owner、repository、workflow 文件名和 environment。
- 标签和包版本不一致：修正发版目标，不让工作流猜版本或修改源码。
- 上传后安装验证失败：保留已上传事实及日志，先定位，不自动重打标签或重传不同文件。
- PyPI 不允许覆盖已用文件名；修复通常使用新版本。索引传播延迟可以等待后重新执行安装验证，不以重新发布处理。

本地检查与远端 CI、上传成功与公开安装成功分别是独立证据。尚未执行相应阶段时，不宣称已发布或已验证全部系统。

## 执行端离线镜像附件

执行端和完整Agent分别安装在容器/控制端的独立环境，不向同一site-packages混装。envd 构建版本来自 `release/envd.json` 的 `version`，独立于 Agent `__version__`；执行源码或锁定依赖变化时须更新该版本与哈希，只有Agent源码变化时保持不变。构建新执行端时使用 `scripts.build_envd --target linux-x86_64 --tag v执行端版本 --output 新目录`，再用 `scripts.build_sandbox_image` 选择已核对的构建context、基础镜像、独立tag和报告路径；镜像构建入口拒绝完整Agent wheel，不放宽主包门禁。只升级Agent且现有envd协议及所需能力兼容时，继续使用已发布镜像，不制作新附件。

新执行端离线交付须从其已确定的发行源码构建，沿标准Dockerfile准备全部执行依赖。镜像另按 `release/sandbox-image.json` 下载并校验固定的 AITest Kit 基础 wheel；这是镜像工具依赖，不加入 envd wheel 的依赖清单。用构建机支持的 `docker image save --platform linux/amd64` 导出；核对legacy manifest.json、仅一平台、config身份和gzip层后重导入，并在非root/只读/禁网/限额容器运行版本化 `sandbox/check_runtime.py --aitest-version 0.6.0` 及正式Docker探针。新Docker或旧seccomp预检不能替代公司原机验收。

发布镜像ZIP放在build产物目录，仓库仅提交 `release/offline/版本-linux-amd64.json`、使用说明和下载链接，避免普通Git的单文件上限及历史体积增长。ZIP包括镜像tar、同源compatibility.py、限定原daemon/镜像身份的check.sh、manifest、SHA256SUMS与README；先验证ZIP和各文件SHA，再作为对应版本GitHub Release附件上传ZIP/外部SHA文件，下载回读比较SHA。不要覆盖未知旧附件或以旧版本镜像改名交付。

PyPI发布只上传完整Agent的四平台wheel；执行端wheel和离线镜像属于单独构建/附件，不混入release-candidate的四目标集合。配置说明指向对应版本和附件，保留未验证的公司环境/网络/密码边界。
