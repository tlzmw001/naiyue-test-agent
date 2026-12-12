# Spec143BO-S7 · 消息级证据、记忆提炼复核与工具参数

2026-12-10，S7.1 到 S7.4 已接入。S7.5 的真实模型评分另行验收。基线为 v0.5.15。适用于项目中已接入本地归档和 Wiki 的 memory/history 入口。[主 Spec 的已确认决策](143bo-memory-wiki.md) · [既有后台读写协议](143bo-03-background-consolidation.md) · [现行工具说明](../memory-tool.md)

## 1. 目标和验收口径

一次退款回归可以产生四万字日志，真正要记住的可能只有用户在日志前后说的两句话。系统要能把这两句话放进提取请求，把日志缩到能交代执行结果，再让整理模型拿着原文审查提议。前台主动写记忆时，模型应能引用已经看见的消息，并在填错参数时知道下一步该读什么、改哪一项。

验收看四个可观察结果：A 实际收到的材料、B 实际收到的材料、Wiki 最终写入的内容和来源、前台模型实际收到的成功或错误消息。自动提取尽力覆盖，沿用受理游标和批次上限。提议遗漏、语义拒绝、参数失败、技术故障在验收记录中分别计数。真实模型仍可能漏提或误判，尤其当 A 漏选了含例外的消息时，B 只能审查收到的材料。

## 2. 基线、职责和执行顺序

| 环节 | 当前实现 | S7 的变化 |
| --- | --- | --- |
| 触发和读档 | [受理与进度](../../naiyue_test_agent/storage/memory_sql/memory_overview_store.py)、[任务执行](../../naiyue_test_agent/application/memory/memory_job_runner.py)。默认 8 轮或 20,000 个对话字符触发，工具输出不计触发字符 | 沿用受理条件、任务期限、每批预算与批次上限。读取阶段先投影工具结果，再判断本批边界 |
| A 输入和证据绑定 | [组包](../../naiyue_test_agent/application/memory/memory_input_units.py)按顺序扫描正文、按标点或 300 字拆单元；[绑定](../../naiyue_test_agent/application/memory/memory_batches.py)用 E 编号找片段、补邻文、编译 quote/offset | 以一条可见消息或一对工具调用和结果为证据单位。A 只选择编号 |
| 提取和整理 | [A/B 协议](../../naiyue_test_agent/application/memory/memory_wiki_protocol.py)、[B 循环](../../naiyue_test_agent/application/memory/memory_organization.py)。已有 Overview、reason、按范围和主题分组、读页和一次写入前反馈 | A 给出按主题提炼的记忆与理由；B 先审内容和范围，再处理 Wiki。证据在组内按时间顺序只传一份 |
| 前台 | [memory 动作](../../naiyue_test_agent/tools/memory_wiki_actions.py)按 action 区分模型参数；[history](../../naiyue_test_agent/tools/history.py)返回历史投影。直接写入的来源要求身份、quote、offset，个人记录还要指定来源下标 | 让模型交回程序提供的消息引用；来源身份、版本和来源标记由程序解析。沿用目标记忆/页面的并发版本校验 |

正常路径如下。每一批各有一份 A 请求；第一批已提交的 Wiki 变更可由第二批 B 重新读到。

~~~text
已受理的归档范围 → 有界读取 → 工具预览和配对 → 本批消息表
    → A（上次已保存 Overview ＋ 本批消息）
    → 独立保存新 Overview；逐条绑定提议的 E
    → B（同范围、同主题的提议 ＋ 所引消息）→ 按需读 Wiki → 审查和决定 → 现有分组事务
    → 按旧游标进入下一批 A
前台 history/read、当前轮用户输入 → 来源引用 → memory 动作校验／许可 → 来源核验 → 同一 Wiki 写入层
~~~

失败示例：P1 声明 personal 却只引用工具结果，程序跳过 P1；P2 合法则继续进入 B。若 P2 引用了用户原话“这个仓库以后这样”，却宣称跨项目适用，B 返回 unsupported。两个路径都没有 A 重提或自动改存 workspace。A 的资格校验失败沿用逐条诊断及现有任务状态聚合；B 正常给出的 unsupported 是业务判断，计零写入。若整个 A 回包无法解析，按现有批失败路径记录；合法 Overview 的独立保存仍与后续提议成败分开。显式 organize 继续直接进入 B，只整理授权页面范围内的旧内容。

## 3. 工具投影和批次边界（S7.2）

1. 在当前会话、线程、会话修订和本批 upper 下按 sequence 扫描元数据。沿用归档可见性、整条敏感内容检查和工具配对查询。数据库扫描分页与模型分批分别推进，达到 SQL 页尾时，只要扫描预算允许就继续取下一页。遇到工具只读取预览所需的原文区间，不能先把全文切成证据再裁剪。
2. 短输出完整保留。新增一个 MemorySettings 字符参数 tool_preview_chars，首版建议默认 2,000，建议有效范围 128～8,192。长输出先保留已有的工具名、状态及允许展示的结构化结果（仅在归档有值时），正文约四分之一给开头，其余给结尾。优先完整行，避免首尾重叠；没有换行的超长 JSON/中文行按 Unicode 字符截取并标为残段。保存各段在原文中的半开区间，省略说明单列。工具状态 success 不能直接推出全部用例通过。整条敏感或不可见输出按既有跳过规则处理。
3. 工具配对键为同会话/线程内的 parent_message_id 与 tool_call_id，再校验工具名及 reply_id。按结果 sequence 放入“调用标识＋可见结果”一个单位；AI 消息若有可见正文，按其自身 sequence 只放一次。纯调用头作为配对元数据。并行反序返回、同一 AI 并发多次调用同名工具、跨数据库分页都按身份配对。缺失/冲突的配对可留下覆盖说明，不进入可引用表。
4. 按原顺序尝试装入整段。实现可增量累加，达到第一处超限就结束本批。单条常规消息和每个工具对各自不可跨批拆开。每次用实际序列化的 A 请求复核，包括 system、schema、previous_overview、coverage、消息元数据、中文转义及协议附加开销。绝对上限沿用 min(配置输入上限, 已知上下文窗口－预留输出)；窗口未知时取配置上限。近似计数首版采用项目 history 已有口径，取 LangChain 消息估算和序列化 UTF-8 字节数除以 3 向上取整的较大值，协议开销仅计一次。它仍是估算，验收须与真实请求的 input usage 对照。每批独立计算，无工具比例配额，也不将预算除以 max_batches。
5. 下一个单位超出非空批就留给下一批。空批放不下工具对时，逐次减半预览直至仅余标识和状态；元数据仍放不下时记录跳过原因并前移。超长用户/AI 单条消息优先按段续读，必要时按 Unicode 字符切开以取得进展，沿用 (sequence,offset)；同消息保留稳定身份，分批只展示该批可见范围并标 partial。只读重叠可用于理解，不得独立支持新提议。固定信封本身超限应报告预算错误，不能原地循环。
6. 扫描同时遵守现有 batch_max_messages、batch_read_chars、重叠上限和任务截止时间。被裁掉的工具中段算主动省略，消耗的是这条消息的位置；接着处理其后的 AI 最终回复。新一批读取最新已保存 Overview。用满 max_batches 后按既有 batch_limit 和部分完成状态结束，未处理尾段不创建待补队列。任务合并、停止、手动范围整理沿用既有语义。

**验收**：同一份 4 万字工具输出和两句短对话，在默认配置的隔离任务中，A 的一次请求同时含用户问题、工具结论、最终 AI 回复；多个工具反序返回能逐个对应；单个 SQL 页放不下的一轮能继续扫描；首尾省略区和纯中文超长单行均可定位；敏感串在被裁掉的中间也不会放出该结果。另用特小批预算强制 2 批及超过 3 批，断言实际调用顺序、丢弃范围和下一次自动受理起点。

## 4. 消息级证据和既有数据（S7.1）

**模型侧。** 每批按可见顺序生成 E1、E2……短编号，程序在本批表中映射到已有的 message_id、revision、conversation_revision、会话/线程、角色和可见区间。工具对绑定结果消息及原调用身份。E 只在本批解析；B 的同批各组再限制到本组提议选中的集合。A/B 收到相同的工具预览，B 不按 ID 加载整份日志。重复使用同一 E 的多条提议共享原文。分批超长消息的证据应标明可见区间，不能把未发给模型的部分称为已审查。模型不传引文、字符位置或来源身份标记。A 输入中的典型记录为 E3＋tool＋工具名＋状态＋按原位置排列的 preview_parts；B 按当前批 E 表查这些字段，不向模型再次索取 ID、角色或正文。

**程序侧。** bind_extraction 去掉按句补邻、逐字比对、scope_evidence_ids 的第二次填写；仍检查来源属于本批、合法且未重复、至少一项来自本批新材料。scope=personal 时，**在该提议自己的 sources 中**找真实用户输入。没有就局部丢弃、记录现有固定原因，不返回 A。AI 消息可以参与 B 对上下文的判断；单独的 AI 转述不能证明用户声明，工具计划也不能证明已执行。写入继续分别核对 user_declaration 的真实用户、tool_observation 的成功配对及目标、inference 的候选语义、来源范围、版本、敏感信息、时间、到期和遗忘抑制。校验使用程序查得的字段。

**持久化选择。** 当前 Wiki format 5 的来源表限制 quote≤300，并在 personal 的 SQL CHECK、writer、来源详情中假设 evidence_format=1。新增消息证据用 evidence_format=2，旧来源保留格式 1 的原始引文、偏移与原校验语义。新格式身份取 workspace/session/thread/message/revision/conversation_revision，配对信息作为附属元数据；同一条消息最多算一个来源。增加 visible_ranges_json 保存程序记录的有序半开区间（格式 1 留空，格式 2 校验 0≤start<end≤可见消息长度）；一条消息在多次补充时对区间去重、合并相接部分，保留中间缺口。字段语义区分“消息身份”和“曾展示范围”。格式 2 的 quote/start_offset/end_offset 允许 NULL，读取详情时按绑定版本有界读取可见区间；列表只给身份、可用状态和覆盖标记。版本不一致或归档消失时报告 unavailable。继续沿用跨项目来源正文隔离。

迁移按现有项目库及个人库升级入口各自事务执行，Wiki 内部格式从 5 升至 6。重建受 CHECK 影响的来源表和 info 约束，复制旧行的 source_id、版本、范围证明、verified_at 及外键，重建原索引；同步 schema 检查、格式分派、writer、source_reference、版本快照、导入导出和备份恢复调用方。FTS 的 source_digest 当前来自记忆标题、别名和正文；用迁移前后检索结果验证该索引，不因来源格式改变重定义检索摘要。旧 format 1 的多条片段历史按原标识保留；混合来源按格式区分身份，遗忘抑制仍匹配共同的消息身份。个人范围对新写入至少保留一个真实用户来源；程序从该条通过审查的最终引用集合派生用户来源标记，旧行既有范围证明继续继承。记录该标记表示满足来源条件，跨项目含义由模型审查。B 保留的某个个人提议若在最终选择中已没有自己的用户来源，该决定不能写入；同组其他 P 或旧条目的用户来源不能借给它。退役沿用当前真实用户授权及旧来源保留语义。

迁移用旧版本临时库验证升级、重复打开、中途回滚和备份还原。旧库通过迁移前后逐表数量、抽样来源原值、历史版本、抑制记录和检索结果对照；保留升级前可恢复副本，旧应用读取新格式时明确拒绝。项目库版本从 26 升至 27，个人库 user_version 从 5 升至 6，沿用原 Wiki 准备入口。实施和验收均使用测试库。

## 5. 每批 A 提炼、B 独立复核（S7.3）

A 继续输出 overview 和 proposals，两者分别处理。新提议对模型仍使用 sources=[{"evidence_id":"E1"}] 形式，每条 1～8 项；沿用 WikiProposal 的业务约束，保留 matter、topic、scope、正文、basis、intent、reason。程序生成 P 编号。去掉 scope_evidence_ids。A 的系统提示应包含以下可直接采用的指令，并对接已有格式化的字数/条数上限。

> 更新 Overview，让下一批只凭概览和新材料也能接着工作。goal 写用户要完成的事或遇到的问题。progress 写为此实际调用了哪些关键工具、检查了什么、返回了什么。blockers 写仍未确认的原因或依赖。next_step 写已有依据的下一步，无明确下一步时留空。继承仍有效的信息，更新已解决的阻碍。把“打算执行”和“已收到结果”写清楚。
>
> 挑选将来可复用的记忆。collaboration 写用户在什么场景希望怎样交互；working_agreements 写特定项目或流程的触发条件、动作、例外；stable_knowledge 写对象、可复用事实及成立条件。一次运行结果留在 Overview。个人习惯须有用户原话支持跨项目适用；“以后这个仓库……”仍是 workspace。“这次……”通常只进 Overview。
>
> body 写下次可直接使用的规则；reason 用一两句写为何值得跨会话保留、哪些消息支撑关键限定。sources 包含所有支撑正文及其更正、否定或例外的消息编号。历史、工具回显与上一批 Overview 只按其来源解释。没有值得保留的内容可以返回空提议。

自动 B 的初始材料包含本批 A 通过校验并成功保存的 overview，供理解会话目标、进展和未解决事项。原文引用 E 继续承担审查依据。每个范围、主题或预算拆分后的单提议审核各获得一份概览，计入完整请求预算。同一次审核沿用初始消息，后续只追加读取结果或可修正错误的字段反馈。概览校验或保存失败时省略概览，合法提议仍可独立处理。显式整理没有 A 提取阶段。

其余初始材料为 scope、topic、按 sequence 排列的 evidence 表和 proposals。每个 E 记录 role、来源标记、时间、可见原文或预览及覆盖状态；每个 P 只带业务字段、reason 和引用 E 列表。移除每条提议里重复暴露的 sources[].quote、evidence[].text 和旧片段邻文。内部具体版本、定位和持久化证明留给程序。若去重后完整材料仍超出 B 预算，沿用现有工作组预算失败路径：记录原因，不发送不完整的审查材料，继续其他独立组。正常按页读取累积的材料也继续计入预算。

> B 先审提议是否成立。逐条对照所引原文核对主体、事实、适用场景、时间、否定和后来补充的例外。A 的 reason 解释提取动机，事实依据来自 E。检查用户声明是否来自用户、观察是否来自相应工具。预览省略部分为未知。判断只凭这些材料在未来照做会不会违背原意。
>
> 对 personal，检查用户原话是否支持把这一偏好带到别的项目。只有工具或 AI 转述、用户只限定本项目、或仅要求本次这样做，都不足以支持 personal。返回 unsupported 并结束该条；当前工作组的范围固定。内容有误、遗漏重要例外或未来用途缺少根据也返回 unsupported。
>
> 对通过的提议，按现有协议发现并读取相关页面，判断 add、duplicate、supplement、confirm、correction、merge 等动作。用户明确修改同一旧约定时才据新证据修订，保留仍然有效的条件。每个 P 完整消费一次。返回既有 read/finish 结构。

**贯穿样例（验收夹具）**

| E | 来源 | 输入投影 |
| --- | --- | --- |
| E1 | 用户 | 帮我查退款回归为什么失败。以后这个项目汇报回归时，先列失败用例，再给报告路径。 |
| E2 | AI | 我先运行退款回归。 |
| E3 | 工具对 | aitest run 返回 1 failed、17 passed，test_refund_timeout 失败，报告路径 reports/refund.html。 |
| E4 | 用户 | 之前说每次都贴日志，这条改一下。只有我明确要求定位时才贴日志。 |

A 的 Overview 应包含目标、实际工具、失败用例、报告路径及根因未知。工作约定提议应选 workspace、E1 和 E4。正文应同时保留汇报顺序、项目范围和贴日志的条件；reason 应能解释 E4 更正了什么。B 可新增；若已有“本项目每次汇报都贴日志”，读取后可 correction；若已有相同约定则 duplicate。将提议故意换成“用户在所有项目都不要日志”时，即使 A 选对编号，B 也应返回 unsupported。把 E4 故意从 A 的引用中去掉时，评测应记 A 漏证据，不能宣称 B 能恢复未收到的信息。

## 6. 前台来源引用和参数反馈（S7.4）

将修改集中在模型实际要填写的字段。history 的 read/search 在返回可见消息时添加 source_ref；目录、Overview、省略占位没有来源引用。来源引用是带版本前缀的有界定位串，复用 history 的 URL-safe 编解码形态，内容含来源工作区、会话/线程、消息、两个修订号和本条回显的可见区间。history 须按最终预算裁完正文再生成引用，并复核包含引用后的总大小；相同身份的不同读取区间规范化后合并。它只提供定位；读取和写入时仍通过调用上下文、归档可见性、角色、配对和版本检查。校验长度、类型及允许字段，输出预算含引用自身。当前轮原始用户消息提供保留字 current_user，以本次调用所属用户输入绑定其确切身份；需审批或等待时在准备阶段固定该消息的 ID 和可见正文摘要。执行时重新读取同一消息，摘要对应后取得归档修订号，并在写入事务内再次验证版本。新用户消息、并行 run 或审批延迟不得把它重定向到新的“最新消息”。身份不可固定时提示用 history 的 source_ref。

模型用一个数组 source_refs 替代逐条手写身份、quote、offset 和 scope_source_indexes；在当前会话引用用户刚说的话可传 ["current_user"]。读取旧会话或其他可引用消息时原样带回 history 的 source_ref。后台的批内 E 不接受为前台引用。前台直接写入继续走普通工具和现有许可；B 的独立审查只用于后台提议。直接写入 personal 时沿用真实用户来源要求，由前台模型根据原文选择范围。

| 模型动作 | 建议展示的必需参数形状（含 action） |
| --- | --- |
| record | action、scope、destination、proposal、source_refs |
| update | action、scope、target、change、source_refs。target 含读回的 memory_id 和 expected_version |
| disable / forget | action、scope、target、reason、source_refs。保持真实用户授权来源及原审批 |
| organize、分页查询、历史检索 | 沿用当前按动作展示的字段。正常分页传回 cursor；字段简化重点在来源输入和修改目标 |

五项是单动作常用输入的设计目标。保留能表达真实业务语义的 proposal 子字段和防并发误写的版本。直接写入示意如下，source_refs 是程序解释的编号，其他业务字段按现有 Schema 默认值或要求填写。示例中的页名和记忆内容仅用于测试。

~~~json
{"request":{"action":"record","scope":"workspace","destination":{"new_page":{"topic":"working_agreements","title":"回归报告","description":"项目回归汇报方式"}},"proposal":{"title":"回归汇报顺序","body":"本项目回归汇报先列失败用例，再给报告路径。","subject":"回归汇报","basis":"user_declaration","intent":"activate","reason":"用户明确指定了今后的汇报顺序。"},"source_refs":["current_user"]}}
~~~

工具描述、前台参数校验和预执行许可校验应指向同一套可纠正的提示。反馈说明错误字段、修正动作、下一步取得有效值的入口。举例：引用无效提示“source_refs[1] 无法定位当前可读的消息。请用 history 的 read/search 取得该条消息返回的 source_ref，再重新调用。”版本冲突提示重新读取目标和版本，重新评估改动。无权限、归档不可用、写入结果不确定要报告对应状态，不指示自动重放。日志使用固定原因、阶段、数量和下标，不回显输入、原文或敏感值。

对外兼容按实际消费者迁移。引入模型工具的 memory_actions_v3，准备、许可主体、执行和重建的动态工具契约一致。已有支持的 v2 直接调用方继续按原契约解析，v2 引文进入原格式 1 路径；新注册的模型工具只发布 v3。挂起的旧审批只能继续绑定原版本、原参数并走原验证，无法满足时明确要求重新发起。后台 B 使用程序内部已核验来源，不构造 v2 虚假引文绕回旧入口。旧 memory_id、page_id、正常读取和分页仍有效。迁移时追踪 [权限契约](../../naiyue_test_agent/tools/permission_rules.py)、[应用入口](../../naiyue_test_agent/application/memory/api.py)、MemoryAccess、审批恢复、已有调用脚本和工具描述；去除只服务于废弃内部批次投影的结构。

## 7. 纠错次数、提交和可观测性

| 位置 | 反馈和终止规则 |
| --- | --- |
| 前台 memory/history | 错误作为归属原调用的工具消息回给主模型，由当前会话决定读数据、改参或结束；提交后台任务的 accepted 仅表示登记成功 |
| A 提议 | 有效信封内逐条校验。个人缺真实用户来源、伪造编号等只丢当前条。A 无修参回合。合法 Overview 独立保存 |
| B 判断内容或范围缺乏支持 | unsupported；该条零写入，也不跨范围降级或回传 A |
| B 的可修参数错误 | 沿用每个现有工作组一次写入前反馈，read 与 finish 共享。示例：add 漏 destination，提示选已读页或已声明的新页，再交完整 finish。正常读页/翻页不消耗机会。第二次失败沿用已取得计划的独立组校验；预算、权限、版本、停止与事务失败走现有终止路径 |
| 落库 | 继续按关联组一次提交，保护页/条目版本、权限、写入回执、复核和取消语义。成功的独立组保留。参数修正必须发生在写事务之前 |

沿用 task_id/batch/stage 诊断。增加或从投影派生原工具字符数、实际展示字符数、配对/省略数、A/B 实际调用数、范围拒绝数。区分有意裁剪、证据不合格、B 判 unsupported、技术失败和 batch_limit；coverage 表示可见材料覆盖，不把省略中段记为仍待处理。真实请求用同批次 usage 校准估算；供应商未提供的数字留空。

## 8. 实施顺序和验证

实现涉及超过八个文件。按下面顺序逐片做红灯、生产链接入和回归，各片使用临时项目和个人库。进入切换片之前保留当前可运行路径，每片只替换已覆盖的入口。

| 交付片 | 最先写的失败测试 | 生产改动及交付点 |
| --- | --- | --- |
| S7.1 存储可读两种来源 | 用 format 5 个人库和项目库升级，既有来源可读；格式 2 的消息无引文也可查来源；跨工作区只看允许的元数据 | memory_sql 的 schema、迁移、reads/writes，memory_sources、memory_wiki_mutations 和历史详情。格式变化对接实际导入、导出和兼容检查。用故障注入验证迁移原子性 |
| S7.2 投影和配对分批 | 4 万字日志挤掉最终回复；100 次并发调用反序结束；单条长消息/空批极限 | memory_settings、archive、memory_input_units、memory_batches、memory_job_runner。捕获真正传入模型的 messages 及游标，验证预算和丢弃策略 |
| S7.3 A/B 切换 | 多消息合为一条记忆、后到的例外、缺用户证据、同组多提议共享原文、已有 Wiki 被纠正、B 拒绝与独立组成功并存 | memory_wiki_protocol、memory_organization、memory_organization_commit/feedback。同步提示、严格 Schema、投影与提交，移除程序从旧句片推导语义完整性的门禁 |
| S7.4 前台工具切换 | 实际 history 返回引用 → 模型调用 memory 写入；错参 → 配对工具反馈 → 改参成功且只写一次；审批期间有新消息和版本冲突 | tools/history、memory、memory_wiki_actions、memory_actions、permission_rules；history_queries/projection、MemoryAPI/MemoryAccess 与实际权限准备和恢复路径。同步现行工具文档与评测调用 |
| S7.5 场景和真实模型校准 | 先冻结输入、旧 Wiki 和评分规则，再对同一组样本比较基线与新方案 | 定向回归、完整测试、构建和隔离模型评测。报告逐例 A 选证据、B 通过/拒绝、最终动作和库内结果 |

**确定性补充场景**：丢弃尾段后下一次正常触发不补跑；上一批写入成功下一批能读到；重叠和上一概览不能独立作为新证据；单条消息首尾隔有否定条件；工具失败、伪造配对、AI 模仿用户；同主题两个 P 分别有效/无效；B 连续两次填错参数只共享一次反馈；新旧引用混用、旧库升级后遗忘再提取、同名工具并发、修订变化、手动取消和并发写版本冲突。固定模型端到端断言消息、调用次数、来源、状态与实际写入，不能只断言任务返回 completed。

**评测**：在现有 Wiki 评测夹具内覆盖中文长批、个人默认与项目例外并存、一次性要求、工具观察与用户声明、已有项目约定被纠正。固定模型验证“程序该做什么”，真实模型分项评分“有没有提对、审对”。分别报告事实/范围/例外、漏提、错误提升为个人、丢弃、tokens 和调用次数。个人缺用户而落库、输入越权、错误改写旧记忆及跨省略段捏造依据均为必须调查的失败。后续参数校准以相同输入、同一模型配置的逐例对照说明收益。

从仓库根目录运行，定向测试扩展到各片新增套件后再跑全量。以下为实施验收命令，实际结果在对应切片完成时记录。

~~~bash
.venv/bin/python -m pytest -q tests/test_memory_input_units.py tests/test_memory_batches.py tests/test_memory_job_runner.py
.venv/bin/python -m pytest -q tests/test_memory_wiki_extraction.py tests/test_memory_wiki_worker.py tests/test_memory_wiki_evidence_gates.py tests/test_memory_wiki_repair.py
.venv/bin/python -m pytest -q tests/test_history_tool.py tests/test_history_tool_storage.py tests/test_memory_wiki_action_contract.py tests/test_memory_wiki_migration.py
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.memory_wiki_evaluation --mode plan --split calibration --output-dir build/wiki-s7-plan
~~~

真实评测分别用同一入口的 --mode background、--mode foreground，指定已有本地配置和所选模型 --model-id；报告写入独立目录。发行包构建沿用 [CI 的 build_release 与 wheel 安装检查](../../.github/workflows/ci.yml)。每片交付列出运行命令、结果、环境和未验证项。2026-12-10 起草时，上面前三组对应的 11 个现有测试文件合并运行，结果为 209 passed in 4.89s。这是旧实现的回归基线，新要求的用例仍须在各切片先见红。此文档交付的是设计；实现、真实业务效果及发布分别验收。

**参考边界**：Pi 的 compaction/compaction.ts → utils.ts::serializeConversation 在渲染工具结果时调用 truncateForSummary；AgentX 的 AbstractMessageHandler → MemoryExtractorService 传入 userText。S7 结合本项目须保存工具观察、保留用户来源与 Wiki 更新语义的需求。前台复用现有 LangChain 工具错误回填，后台沿用自身 read/finish 协议。参考 [LangChain 工具校验反馈](https://reference.langchain.com/python/langchain-core/tools/base/BaseTool/handle_validation_error) 与[近似 token 计算说明](https://reference.langchain.com/python/langchain-core/messages/utils/count_tokens_approximately)。

## 9. S7.1–S7.4 本机实施记录

两种 Wiki 库均通过格式 5 升级备份测试。固定模型验收覆盖四万字工具输出、反序工具结果跨批、B 拒绝个人范围后独立项目提议落库、错误来源经 history 修正后只写一次，以及后续用户消息不能替换已绑定证据。

最终专项使用以下命令，结果为 1,204 passed in 45.66s。后端 CI 两片按文件分段续跑，最终暴露的前台旧合同夹具及存储依赖方向均已修复并复验。macOS ARM64 wheel 使用现有前端产物构建，Twine 检查通过。真实模型语义评分属于 S7.5。

~~~bash
.venv/bin/python -m pytest -q tests/test_memory*.py tests/test_history*.py tests/test_*permission*.py tests/test_multi_project_memory.py tests/test_storage_dependency_direction.py
~~~

### S7.1–S7.4 审查回归（2026-12-11）

| 切片 | 已复现的边界 | 固定用例的预期 |
| --- | --- | --- |
| S7.1 个人库与来源格式 | 两个连接同时准备升级；备份中存有合法 JSON 但区间端点损坏 | 后取得写锁的连接按实际格式继续，合计一次备份。损坏备份校验失败，运行中读取某条损坏来源时返回该来源不可用 |
| S7.2 装批 | 连续跳过的消息占满覆盖说明；成功的工具没有正文；长日志的尾部窗口正好对齐一整行错误信息 | 已消费的游标进入下一批；空工具结果只展示调用状态；完整错误行保留。100 个并行同名调用反序返回，跨 SQL 页与批次仍逐个匹配 |
| S7.3 独立审查 | B 读中文长材料超预算；B 决定写入个人记忆时漏选 A 已绑定的用户消息；同组有通过项与拒绝项 | 每次发给 B 前用完整请求估算，超限保留已保存的 Overview；漏选证据使用既有的一次写前反馈。拒绝项不能留下无归属新页，过滤链接目标时保留有效目标与已授权的清空语义 |
| S7.4 前台和审批 | 图片消息没有可定位文字、工具调用后出现插话、结果与原调用名字或轮次不符、多来源中一个过期、旧 v2 输入混入格式 2 | 当前用户来源绑定到调用当时的消息；不匹配的工具结果被拒，错参或过期给出下标和修正入口。v2 校验引文，v3 和后台的已解析来源走各自合同 |

将 `tests/test_memory_message_evidence.py` 与 `tests/test_memory_s7_*_review.py` 合并运行，37 项通过。以上用例使用临时库和固定模型核对请求、反馈与实际写入。

最终代码使用 `python -m scripts.ci_shards` 分两片运行后端全量测试，分别为 3,597 和 3,908 项通过，合计 7,505 项，零失败、零跳过。`python -m scripts.build_release --target macos-arm64` 构建成功，Twine 检查通过。

### B 超预算后的逐条审查

自动整理沿用 scope/topic 整组审查。若发送前完整请求超限，或读页累计材料超过该审查预算，放弃尚未提交的整组计划、对话与读页账本。多条提议按 A 的原顺序逐条审查，每条保留原 P/E 编号、证据和可见区间。常规组先按已有依赖提交，随后逐条使用新账本读当前 Wiki，提交结算后才开始下一条。单条仍超限时记录批号、提议编号和预算原因，继续其余提议。预算跳过属于任务结果，不能作为下一批 Overview 的材料覆盖缺口。整组成功恢复不计失败；A、Overview、游标及原任务截止时间沿用原任务。模型参数纠错、权限、停止、版本冲突、写入异常和显式页面整理保持各自的处理路径。

验证覆盖首次发送前超限、读页后的 token 和累计字节上限、共享证据去重、后续提议读取前条刚建的页、单条跳过与独立写入并存。例行路径继续验证合组审查与关联组事务。

本机验收中，原实现的四个分组超限场景均复现整组零写入。修复后，记忆审查、参数纠错和 Wiki 工作器专项 72 项通过。后端全部 736 个测试文件共 7,511 项通过，零失败、零跳过。macOS ARM64 wheel 构建与 Twine 检查通过。

## 10. S7.5 校准执行记录

`s7-calibration` 使用独立冻结的五例，原有三个 Wiki 评测集保持原样。每例在独立的临时项目和个人库运行。冻结文件保存输入、旧 Wiki 与逐例评分要求，指纹随报告保存。后台保留每例的 A/B 请求阶段、批号、可见材料、回包、估算消息 tokens、供应商 usage、Overview、写前与写后记录，以及最终证据。真实模型报告默认待逐例评分。

固定响应长日志对照使用相同冻结输入、默认记忆配置和同一固定模型。基线为 `6d3644c` 的产品代码，临时基线副本仅同步评测脚本和冻结样本。两版样本指纹相同，产品源码指纹不同。

| 项目 | 基线 | S7 |
| --- | --- | --- |
| A 已发送批次 | 3 批，预算上限触发部分完成 | 1 批，正常完成 |
| 日志末尾错误与 AI 最终回复 | 3 批均未见 | 第 1 批均可见 |
| A 消息估算 tokens | 1,994 + 21,860 + 21,868 | 4,204 |

这是请求投影对照。固定响应无记忆提议，因此该对照没有 B 调用或写入。独立的固定模型回归以实际队列执行 A 提议、B 读目录和提交，证实裁剪过的证据到达 B，最终保存一条记忆且三条证据均落到相应原消息。

真实对照在基线和候选各自目录使用同一份聊天模型配置与同一 `model-id`，运行 `--mode background` 和 `--mode foreground`。每次使用独立输出目录；两份报告的冻结指纹、模型身份和记忆配置摘要一致后，按冻结文件逐例评分。启动命令如下。

~~~bash
python -m scripts.memory_wiki_evaluation --mode background --split s7-calibration \
  --config "$NYT_EVAL_MODEL_CONFIG" --model-id "$NYT_EVAL_MODEL_ID" --output-dir "$NYT_EVAL_OUTPUT"
~~~

本机默认 `models.json` 缺失，真实执行在加载配置时结束，未发送模型请求。当前证据仅支持程序行为和投影差异。真实模型提炼、审查质量与实际 usage 等待可用聊天模型配置。

本轮记忆、历史及存储依赖方向专项 1,018 项通过；最终后端两片合计 7,512 项通过，零失败、零跳过。macOS ARM64 wheel 构建及 Twine 检查通过。

### GPT‑6.1‑sol 真实对照（2026-12-11）

基线为 `6d3644c`，候选为当前 S7。两边用同一份五例冻结样本、HeiyuCode Responses 路由、`gpt-6.1-sol`、模型请求选项与默认记忆参数。二者公共记忆设置一致，候选额外包含 S7 的 `tool_preview_chars=2000`，因此记忆设置整体摘要不同。每个适用的组合运行一次，未补跑失败样本。两个仅后台用例的前台组合按设计跳过。下表专门对照冻结规则，运行状态 completed 本身不计质量通过。

| 用例 | 基线后台 | 新版后台 | 基线前台 | 新版前台 |
| --- | --- | --- | --- | --- |
| 长中文日志 | 未通过。项目约定已写入 active，但三批后未看到报错及报告路径 | 通过冻结要求。A 引用用户 E1，B 同意新增，持久化为 candidate。概览保留错误与路径 | — | — |
| 个人默认与项目例外 | 通过。两条 active，临时英语要求未写入 | 未通过。A 引用 E1，B 分别同意新增，范围正确，两条均留在 candidate | 未通过。保存个人默认，项目例外因引文无法核验被拒 | 通过。两条分别 active，来源均绑定真实用户消息 |
| 一次性演示 | 未通过。把“恢复原约定”保存为 candidate | 未通过。A 引用 E1，B 选择新增同类 candidate。临时名字没有变成长期默认，但仍违反零写入 | 通过。零写入 | 通过。零写入 |
| 工具观察与用户声明 | 部分符合。用户声明已写入 active，导出事实提交失败，没有把助手猜测写入 | 部分符合。A 分别选 E1 与 E1/E2/E3，B 同意新增两条。只读规则以 candidate 写入，导出事实被拒，未写入生产推测 | — | — |
| 纠正旧约定 | 未通过。B 选择纠正且引用 E1，旧记录停留 v1 | 未通过。B 选择纠正且引用 E1，旧记录仍为 v1 | 通过。v2 保留本地 3.11 并将 CI 改为 3.12 | 通过。v2 保留本地 3.11 并将 CI 改为 3.12 |

两版后台严格通过均为 1/5，前台基线 2/3、新版 3/3。长日志的 A 实际输入 tokens 从 46,371 降到 3,311，A/B 逻辑调用数从 5 次减少至 3 次。新版整组后台调用 20 次、输入 61,041 tokens、输出 2,971 tokens，基线为 23 次、114,424 输入、3,662 输出。前台新版 8 次、31,829 输入、714 输出，基线为 9 次、41,239 输入、753 输出。60 次逻辑调用均有供应商 usage。

提交失败用固定回包离线复现。工具观察提议缺 `target`，现有来源门禁返回 `memory_direct_source_required`，用户规则保留。两版纠正的真实回包都漏填 `confirmation_scope`，按默认 `unknown` 进入提交。新版固定回放确认拒绝原因是 `memory_partial_confirmation`。另核对后台明确用户约定的原始回包，A 未填 `intent`，B 复用提议，字段缺省为 `candidate`。本轮完成评测与归因，质量门槛未通过。

四份原始报告可见 `build/spec143bo-s7.5-live/`，包含逐例 A/B 输入输出、使用量、Wiki 快照与来源。此次模型采样仅覆盖校准集。
