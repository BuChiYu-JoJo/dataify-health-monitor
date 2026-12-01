# AI 监控平台：行业现状与常见架构

- 原 Canvas：https://cursor.com/canvas/store-43b619fa-1520-472a-bf44-fdd69f710cc7/a16cb0b8-eed0-4027-ba4f-3ee8898d5e43
- 导出日期：2026-12-01

> **摘要：** 中文里的「AI 监控平台」通常不是一类产品。这份调研把「监控 AI 系统」和「用 AI 做监控」分开，只写行业里谁在做、常见架构是什么，以及公开口径能说到哪一步。数据截止 2026 年 11 月 27 日，Asia/Shanghai（UTC+8）。

## 目录

- [简要结论](#conclusion)
- [先分清两类](#two-types)
- [第一类：监控 AI 系统的常见架构](#type1-arch)
- [第一类代表产品](#type1-products)
- [第二类：用 AI 做监控的常见架构](#type2-arch)
- [第二类代表产品](#type2-products)
- [和临近品类的区别](#adjacent)
- [AI 用在合成监控与拨测里](#synthetics)
- [市场口径与缺口](#market)
- [来源与数据截止日期](#sources)

<a id="conclusion"></a>

## 简要结论

> **说明：** 有人在做，而且已经不少；但不是同一种产品。
>
> 一类是监控大模型应用与智能体本身，看的是提示词、轨迹、评测、token 成本与质量。另一类是用机器学习或大模型来做传统运维，看的是指标、日志、告警归并与根因。两类都有全球和中国厂商在卖。同一家公司常常两条产品线并存，不能写成同一个「AI 监控平台」。

2026 年这类市场还在整合：ClickHouse 收购了 Langfuse，Dynatrace 收购了 Arize，Palo Alto Networks 收购了 Portkey，Helicone 的归属仍在变动。OpenTelemetry 的 GenAI 语义约定已迁到独立仓库，但仍是 Development 状态。公开材料里几乎看不到可比较的「AI 监控平台」整体规模或份额；Gartner 公开的是 GenAI 部署中观测投入的比例，以及 GenAI 模型市场预测，不能直接当成观测或 AIOps 的市场规模。

<a id="two-types"></a>

## 先分清两类

中文「AI 监控平台」这个名字是模糊的。市场上通常是两类不同产品，下文始终分开写。

| 类别 | 常见英文叫法 | 主要看什么 | 典型用户 |
| --- | --- | --- | --- |
| 第一类：监控 AI 系统 | LLM observability、LLMOps observability、GenAI observability、Agent observability | 推理质量、幻觉与安全、提示词与轨迹、token 成本、延迟、评测与实验 | 做大模型应用或智能体的工程、评估与 SRE |
| 第二类：用 AI 来做监控 | AIOps、智能告警、事件智能、异常检测、智能根因分析 | 已有监控信号的降噪、归并、异常、根因、调查摘要，以及受控的建议或自动处置 | IT 运营、SRE、值班与事件响应 |

有的公司两条都做。按产品线分开看：Datadog 的 Agent Observability 是第一类，Watchdog 与 Bits AI 是第二类；Dynatrace 的 AI Observability 与所收购的 Arize 是第一类，Dynatrace Intelligence 是第二类；Grafana 的 GenAI / AI Observability 是第一类，Grafana AI（Assistant、Sift、异常检测）是第二类；New Relic 的 AI Monitoring 是第一类，New Relic AI 是第二类；阿里云的 AI 可观测是第一类，STAROps 是第二类；博睿 Bonree ONE 里既有 AI 应用可观测，也有 Sage AI / Swift AI 智能运维。

<a id="type1-arch"></a>

## 第一类：监控 AI 系统的常见架构

这类产品要回答的是：一次用户请求里，模型、工具、检索和编排实际走了什么，输出是否达标，花了多少 token，慢在哪。它不是把网站探活或把 CPU 画出来就结束。Langfuse 文档把 tracing 写成核心手段：记录提示词、模型回复、token、延迟，以及工具与检索步骤之间的因果关系。

**图**（vertical）

1. **数据从哪来**（box）
   模型 API、智能体框架、工具调用、RAG 检索、会话与网关流量
2. **采集与仪表化**（box）
   SDK 自动打点、OpenTelemetry GenAI 约定、OpenInference、代理/AI 网关
3. **核心处理**（box）
   轨迹入库、成本核算、在线/离线评测、失败聚类、提示词与实验版本
4. **输出**（terminal）
   轨迹与会话、质量与成本仪表盘、告警、评测报告、归因与改进闭环

**连接**

- 数据从哪来 → 采集与仪表化
- 采集与仪表化 → 核心处理
- 核心处理 → 输出

### 数据与采集

- 数据主要来自应用侧：一次推理、一次工具执行、一次检索、一轮会话，而不是主机或拨测探针。
- 常见接入有三条。一是厂商 SDK 或框架自动仪表化，如 LangSmith、Langfuse、Datadog、Galileo。二是开放标准：把 OpenTelemetry GenAI 属性（仍为 Development）发到后端，New Relic、Grafana、CoreWeave Agent Lens、部分云厂商都走这条路；Arize 还以 OpenInference 为基础。三是把流量送到 AI 网关或代理再记账，Helicone 与 Portkey 属于这一路。
- 提示词和回复可能含个人信息或业务秘密。New Relic 官方默认不采集正文，需显式打开；这是这类架构里反复出现的约束，不是某个产品独有的细节。

### 处理链路与输出

- 入库后通常先做运行面分析：延迟、错误、token、费用、模型与版本对比。
- 再做质量面：LLM 即裁判、规则/代码检查、人工标注，以及用生产轨迹生成数据集、跑实验、看回归。LangSmith、Langfuse、Arize、Braintrust、Galileo、腾讯云 AI 可观测都把评测写进产品能力。
- 较新的一层是对生产轨迹做主题或失败模式聚类，例如 Datadog Insights、LangSmith Engine、Braintrust Patterns。
- 输出是仪表盘、轨迹下钻、评测分数、告警，以及提示词版本与实验对比。它补的是「模型行为是否可信」，不是「机器是否存活」。

<a id="type1-products"></a>

## 第一类代表产品

下表只写本调研核到的公开产品现状，可用分段开关查看全部、全球或中国产品。已更名或被收购的写在「厂商与现状」列，不把旧名字当成当前独立公司。

分段：全部、全球、中国

| 产品 | 厂商与现状 | 采集与接入 | 主要输出 |
| --- | --- | --- | --- |
| LangSmith Observability | LangChain 产品，仍在独立运营。可云端、混合或自托管。 | 环境变量、框架集成或 SDK 打点；也可经 LLM Gateway 自动留痕。 | 轨迹与线程、生产指标与告警、在线评测、标注、Engine 故障聚类。 |
| Langfuse | 2026-01-16 被 ClickHouse 收购。官方称产品名、开源与自托管路径保持不变，Langfuse Cloud 继续运行。 | SDK 异步上报应用轨迹；亦支持 OpenTelemetry。核心数据层基于 ClickHouse。 | 轨迹、用量与成本、质量评分、主题发现、仪表盘与阈值告警；并连接提示词管理与实验。 |
| Arize AX / Phoenix | 2026-10-01 Dynatrace 完成收购。官方称继续支持开源 Phoenix 与企业版 AX，后续再整合进 Dynatrace。对价见财报附注。 | OpenTelemetry / OpenInference 自动或手动仪表化，OTLP 上报。 | 轨迹调试、LLM/代码/人工评测、数据集与实验、提示词迭代。 |
| Helicone | 2026-03-03 被 Mintlify 收购并进入维护模式。站点现写明已属 Experiential Labs、细节待公布。Mintlify 于 2026-10-15 将其从子处理方名单移除。定价页仍在。 | 典型路径是把模型请求经代理/网关记录，而不是先在应用里铺满追踪。 | 请求日志、延迟、成本、路由与缓存等网关侧可见性。后续路线尚未由新所属方说清。 |
| Braintrust | 独立产品仍在。自称 observability agent，底层库为 Brainstore。 | 对应用做 tracing，记录请求、模型与工具调用、输出、成本与延迟。 | 轨迹调查、Patterns 聚类、评测与在线打分、实验对比、回归监控。 |
| Galileo | 独立产品仍在。官方定位为 GenAI 与智能体应用的可观测、评测与护栏平台。 | Python / TypeScript SDK 或 API，对接主流模型与智能体框架。 | 轨迹、评测指标、实验与护栏。 |
| W&B Weave / CoreWeave Agent Lens | CoreWeave 于 2025-05-05 完成对 Weights & Biases 的收购。官方将 Agent Lens 作为推荐的 Agent 观测体验（Forge 公开预览），与 Weave 共享同一套 trace；评测、Ops/Calls、护栏仍主要由 Weave 覆盖。 | OpenTelemetry 与 GenAI 语义约定；也可使用各自 SDK 或现有 OTel 跨直接上报。 | 会话与工具调用、用量与成本、行为洞察；Weave 另提供评测、版本与实验。 |
| Datadog Agent Observability | 全栈可观测平台中的独立产品线。文档标题已改为 Agent Observability，路径仍为 LLM Observability。与 Watchdog、Bits AI 不是同一产品。 | Agent Observability SDK 自动追踪 OpenAI、LangChain、Bedrock、Anthropic 等；也原生接收 OpenTelemetry GenAI 约定。按入库的 LLM span 计费。 | 端到端轨迹、成本与延迟仪表盘、质量与安全评测、敏感数据扫描、Insights 问题聚类。 |
| Dynatrace AI Observability | 平台内的 GenAI/LLM 观测应用，与 Dynatrace Intelligence（智能运维分析）分开。收购 Arize 后，评测官方指向 Arize AX；原 dt-evals / Evaluations 页正在退役。 | OpenInference 或 OpenTelemetry GenAI 约定。官方称其对 OpenLLMetry 的支持将于 2027-01-31 结束。 | 模型与智能体轨迹、稳定性/延迟/负载/漂移/成本指标、异常告警；质量评测走 Arize AX。 |
| New Relic AI Monitoring | APM 中的 GenAI 监测视图，与 New Relic AI 助手不是同一产品。 | 将已有 OpenTelemetry GenAI 轨迹发到 New Relic OTLP 端点，不必再装 New Relic 探针。默认不采集提示词与回复正文。 | LLM 调用、工具与智能体步骤、延迟、token、结束原因、错误，并与其余 APM 数据并列。 |
| Grafana GenAI / AI Observability | Grafana Cloud 中的 LLM/智能体观测能力。与 Grafana AI（Assistant、Sift、异常检测）不是同一产品线。 | 基于 OpenTelemetry，提供多语言 SDK 与框架自动仪表化。 | 请求量与成功率、token 与成本、延迟、错误分类、会话与轨迹浏览。 |
| OpenTelemetry GenAI 语义约定 | 开放标准，不是商业产品。状态为 Development。已从核心语义约定仓库迁出；独立仓库首个正式标签 v0.1.0 发布于 2026-11-21。 | 统一 span/指标/事件命名，如推理、嵌入、工具执行、检索、智能体调用。 | 为各观测后端提供可互操作的属性，例如模型名、token、操作类型。约定仍可能不兼容变更。 |
| OpenLLMetry / Traceloop | OpenLLMetry 是 Traceloop 维护的开源 OpenTelemetry 仪表化。Traceloop 另有商业 LLM 可靠性平台。 | 用 SDK 或网关把模型、向量库与框架调用导出为 OTel 轨迹。 | 提示词与回复、延迟；商业产品另加内置/自定义评测与发布门禁。 |
| Portkey / Prisma AIRS AI Gateway | 2026-05-29 Palo Alto Networks 完成收购。官方将其作为 Prisma AIRS 的 AI 网关控制面。Portkey 文档仍在，并提示现为 Prisma AIRS AI Gateway。 | 作为 AI 流量控制面：路由、编排、治理，并记录请求。 | 日志、追踪、分析、预算与反馈。收购稿还将运行时安全、智能体身份，以及经由 Chronosphere 的 AI 观测一并写入整合方向。 |
| 阿里云 AI 可观测 | 2026-05-15 起从「应用可观测」中拆出独立类别，含 AgentLoop、AI Agent 可观测、推理服务可观测、AI 网关洞察、百炼模型洞察、PAI 洞察。与 STAROps 不是同一产品。 | 采集 LLM/Agent 调用链、token、工具调用与异常，并可与 Prometheus、SLS 等云监控数据衔接。 | 全链路诊断、会话回放与归因分析等（以各功能项文档为准）。 |
| 腾讯云 AI 可观测 | 腾讯云可观测平台面向 AI 应用的专项产品，按量或套餐包计费，口径与 APM 一致。 | 自研融合探针，同一 TraceID 下采集微服务与 Agent；兼容 Langfuse SDK，基于 OpenTelemetry。 | 全链路追踪、性能与用量、会话洞察，以及大模型裁判、规则与人工标注等效果评估。 |
| 火山引擎 AI 应用监控 | 火山引擎可观测/应用性能监控中的 AI 应用与 Agent 观测调优能力，产品仍在。 | 针对 Python、Node.js、Go、veFaaS、vLLM、AgentKit 等提供自动或文档化接入。 | RED 与 GenAI 指标（token、TTFT、TPOT）、追踪、日志关联、会话洞察分析。 |
| 博睿 Bonree ONE 的 AI 应用可观测 | 博睿宏远（688229）一体化平台中的 AI 应用观测能力。与同平台 Sage AI / Swift AI 智能运维能力不是同一条功能线。 | 覆盖应用、智能体、模型、链、工具与任务的执行路径采集。 | 轨迹瀑布、模型性能与 token 成本、多轮会话与协作诊断。 |

<a id="type2-arch"></a>

## 第二类：用 AI 做监控的常见架构

这类产品要回答的是：已有监控信号里，哪些是真问题、彼此是否同一件事、可能原因在哪、该不该叫人起来。数据源首先是传统可观测和事件，而不是提示词。Dynatrace Intelligence 的文档把它写成在应用、服务、基础设施、日志与轨迹上做因果分析，并借助实时依赖图给出根因。

**图**（vertical）

1. **数据从哪来**（box）
   指标、日志、链路、告警事件、变更、拓扑/CMDB、知识库与工单
2. **接入与归一化**（box）
   探针或集成把多源信号收进同一平台，并尽量补上服务与依赖关系
3. **核心处理**（box）
   基线与异常、去重归并、拓扑根因、生成式调查摘要、受控的建议动作
4. **输出**（terminal）
   降噪后的队列、洞察、可能原因与影响面、工单、经批准的处置

**连接**

- 数据从哪来 → 接入与归一化
- 接入与归一化 → 核心处理
- 核心处理 → 输出

### 数据与采集

- 数据来自已经在跑的监控栈：主机与容器指标、日志、APM 轨迹、告警事件，再加上变更、拓扑或 CMDB、知识库与工单。PagerDuty、BigPanda、ServiceNow 往往并不自己采集全部遥测，而是吃上游监控工具的事件。
- 全栈可观测厂商（Datadog、Dynatrace、Elastic、Grafana、New Relic、阿里云、华为云 AOM、博睿）则是在自己已经收到的遥测上叠加算法或大模型。
- 采集方式仍是传统探针、日志流水线和事件 API，不是为 LLM 专门设计的 GenAI span。

### 处理链路与输出

- 较老也较稳的一层是机器学习：自动基线、异常检测、日志聚类、事件去重与分组，例如 Watchdog、Elastic 预置异常作业、Splunk Event iQ、PagerDuty 智能分组。
- 有拓扑的平台会把异常映射到依赖图上做根因与影响面，Dynatrace Intelligence、ServiceNow、IBM Concert Operate、Splunk ITSI 都强调这一层。
- 较新的一层是生成式调查：用大模型读告警、日志、变更和知识库，写出可能原因和下一步，例如 Bits AI、Grafana Assistant 与 Sift、New Relic AI、ServiceNow AI Specialist、阿里云 STAROps、博睿 Sage AI。多数官方口径仍把最终处置留在人工批准。
- 输出是更短的告警队列、洞察、可能原因、影响范围，以及建议或受控自动动作。它优化的是运营效率，不是模型回答的事实性。

<a id="type2-products"></a>

## 第二类代表产品

下表按产品线列出，不把同一厂商的大模型应用观测写进来。华为云只依据 AOM 产品页上的智能诊断描述；听云的情况见文末缺口。

分段：全部、全球、中国

| 产品 | 厂商与现状 | 数据从哪来 | 主要输出 |
| --- | --- | --- | --- |
| Datadog Watchdog | Datadog 内置 AI 引擎，与 Agent Observability 不是同一产品。官方称功能内置、无需单独安装。 | 消费平台内已有的基础设施、应用、日志与 APM 等观测数据。 | 主动基线与异常告警、Insights、根因分析、影响面分析、错误发布检测。 |
| Datadog Bits AI | 面向开发、安全与运维的智能体套件，按 AI Credits 计费。与 LLM/Agent 观测产品线分开。 | 查询与操作 Datadog 中的遥测、告警、安全和知识配置；可设守卫后的自主值守范围。 | 自然语言调查、告警调查、Autonomous Ops 分诊与建议处置、检测与修复类代理。 |
| Dynatrace Intelligence | 平台级智能分析。现行文档以此名称描述因果分析与根因定位；Davis 名称仍出现在部分 API 与开发者文档中。与 AI Observability / Arize 不是同一产品。 | OneAgent 等采集的应用、服务、基础设施、日志与轨迹，加上 Grail 与 Smartscape 实时依赖图。 | 基线与异常、带拓扑上下文的根因、变更关联；预览中的智能体工作流可在策略下建议或执行已批准动作。 |
| Splunk ITSI / Event iQ | Splunk IT Service Intelligence 中的事件智能，现随 Splunk by Cisco 销售。产品仍在，文档持续更新。 | 已索引的 Splunk 数据、服务 KPI、来自监控工具的 notable events，以及拓扑等信息。 | 相关事件归并为 episode、降噪、服务健康视图，以及诊断与根因引导。 |
| BigPanda | 独立 AIOps / 智能体 IT 运营平台，产品仍在。官网有多项客户与评估数字，本页不把它们当作已核验的行业统计。 | 接入已有观测、CMDB 与变更、ITSM、知识库、服务台等，构建 IT Knowledge Graph。 | 告警关联与分诊、事件与变更智能、自动化与调查代理。 |
| PagerDuty AIOps | 在 Incident Management 等方案中是独立附加组件；在 PD Reliability Platform 中同一能力称为 Signal Intelligence，新建服务默认关闭。由原 Event Intelligence 演进而来。 | 进入 PagerDuty 的事件流。按被接受事件量计费。 | 告警分组与抑制、可能起源与相关/历史事件、变更上下文、事件编排与运营控制台。 |
| ServiceNow ITOM AIOps / AI Specialist | ITOM 中的 AIOps 能力。AIOps AI Specialist 文档更新于 2026-11-01，定位为对范围内告警做第一轮分诊的 AI 成员。每个实例只能有一个 Specialist。 | 监控告警、CMDB、知识库、变更与既有自动化规则。 | 降噪关单、可能原因与影响、补救建议。处置必须由人员批准后才执行。 |
| IBM Concert Operate | 官方写明 formerly Cloud Pak for AIOps，将经由 IBM Concert 平台提供。Instana 仍是单独的全栈可观测产品。 | 跨应用、基础设施与网络的事件、指标、日志与拓扑。 | 告警关联与去重、可能原因与影响面、调查自动化与协同处置。 |
| Elastic Observability AIOps | Elastic 观测平台上的机器学习与生成式助手能力，产品仍在。 | 已摄入的日志、指标、APM 与内部知识库/runbook。 | 异常与预测、日志分类与模式、延迟/错误关联、AI Assistant 对话调查。 |
| Grafana AI | Grafana Cloud 中的机器学习与助手套件，含 Assistant、Sift、异常检测与预测。与 GenAI Observability 分开。 | Prometheus、Loki、Elasticsearch 等多种已接入数据源，以及指标、日志、轨迹。 | 异常与离群点、预测、Sift 自动诊断、自然语言调查与仪表盘辅助。 |
| New Relic AI | 观测助手，与 AI Monitoring（监测 LLM 应用）不是同一产品。HIPAA / FedRAMP 账户官方称暂不可用。 | 账户内遥测、文档与查询能力，也可经聊天、NRQL、ServiceNow Now Assist 或 MCP 使用。 | 自然语言问答、错误与堆栈解释、告警缺口提示等。也可按指令创建合成监测中的 ping 检查。 |
| 阿里云 STAROps | 基于大模型与智能体的全域智能运维平台。官方与云监控 2.0 的 AI 可观测明确分开。在 CMS 2.0 或 SLS 入口即可开通。 | 连接器接入日志、指标、链路、事件、变更与代码等，并以 UModel 维护实体关系与拓扑。支持阿里云、机房及其他云。 | 自然语言查询与诊断、数字员工、长期巡检任务、调查到验证的闭环；高风险操作保留人工确认。 |
| 华为云 AOM 智能诊断 | 华为云应用运维管理 AOM 产品页仍在，强调一体化监控。本调研在该产品页看到「智能诊断」「智能洞察」，未在同页看到独立的大模型应用可观测产品名。 | 指标、链路、日志、事件，以及 APM / LTS / CES / Prometheus 等数据。 | 统一告警与仪表盘，以及基于历史数据与问题特征的问题发现、根因与建议。 |
| 云智慧 Castrel AI | 官方资料页称 Castrel AI（鹰眼）为企业运维智能体 / SRE Agent，产品仍在。 | 连接已有可观测性数据，作为「感官」；以大模型做分析推理。 | 过滤无效告警，并辅助故障分析与恢复。 |
| 博睿 Sage AI / Swift AI | Bonree ONE 上的智能运维能力。英文产品页还把 Swift AI 描述为自适应生成式 AI，用于事件关联、根因与告警收敛。厂商引用 IDC 份额，原文未见，本页不当作已核验事实。 | 平台内已统一的指标、日志、轨迹、事件与变更。 | 智能告警与故障诊断、自然语言问数、巡检与报告、从诊断到处置的工作台。 |

<a id="adjacent"></a>

## 和临近品类的区别

| 品类 | 它解决什么 | 和两类「AI 监控」怎么分开 |
| --- | --- | --- |
| 全栈可观测 | 用指标、日志、链路看应用与基础设施是否健康、慢在哪。 | 它是第二类 AIOps 常见的数据底板，也可以承载第一类的 GenAI 轨迹。但缺省并不包含提示词级评测，也不等于已经做了告警归并。 |
| 告警值班与事件响应 | 把问题交到值班人，管理升级、日程与协同。 | PagerDuty 这类平台本身是值班系统；其 AIOps / Signal Intelligence 是加在事件流上的降噪与分诊，不是 LLM 应用观测。 |
| 合成监控 / 拨测 | 从外部按脚本或协议主动探测页面和接口是否可用、是否变慢。 | 探测本身仍是合成监控。AI 若出现，多半是对失败结果做分类、根因摘要或修脚本，属于「用 AI 辅助拨测运营」，不是「监控大模型应用」。 |

<a id="synthetics"></a>

## AI 用在合成监控与拨测里

公开文档说明，AI 已经被用在合成监控的运营侧，但没有取代拨测本身。Datadog 官方文档写明：浏览器测试失败时会生成 AI failure summary，把结果分成真实失败（应用问题）或测试配置问题，并提示调查步骤；文档同时提醒这只是起点，不能当成权威根因。失败详情里也可以接到 Bits Investigation。Checkly 的 Rocky AI 会消费检查产生的错误、脚本、指标、OpenTelemetry 轨迹等产物，做根因与用户影响分析，并可为 Browser / Multistep 检查做自动修复；默认对每个新的错误分组自动分析。New Relic AI 还可以按自然语言创建合成监测中的 ping 检查。这些都是第二类能力在拨测工作流里的应用，监测对象仍是网站或接口，不是模型质量。

<a id="market"></a>

## 市场口径与缺口

下面只收录能追溯到公司财报、监管文件或分析师公开新闻稿的数字。不同口径不能加总，也不能据此写份额。

| 公开口径 | 数字 | 口径说明 | 来源 |
| --- | --- | --- | --- |
| GenAI 部署中的 LLM 观测投入 | 2026-03-30 为 15%，Gartner 预测 2028 年到 50% | 这是「多少 GenAI 部署会投入 LLM 观测」，不是观测软件的销售额。 | Gartner 新闻稿，2026-03-30 |
| 全球 GenAI 模型市场 | 预测 2026 年超过 250 亿美元，2029 年达到 750 亿美元 | 这是模型市场，不是 LLM 观测，也不是 AIOps。 | 同一份 Gartner 新闻稿，2026-03-30 |
| Dynatrace 收购 Arize 的对价 | 关闭时支付 8.159 亿美元现金，另有执行日计值 9820 万美元的限制性股票与 RSU | 这是单笔收购对价，不能外推为品类规模。财务结果自收购日起并表。 | Dynatrace 截至 2026-09-30 的后续事项附注（SEC） |

> LLM observability solutions monitor, analyze and provide actionable insights into the behavior and performance of LLMs. They go beyond standard IT measurements, such as response times to look at specific LLM metrics such as hallucinations, bias and token utilization.
>
> —— Pankaj Prasad，Gartner 新闻稿，2026-03-30

本调研没有找到可公开核对、且口径彼此可比的「AI 监控平台」整体市场规模或厂商份额。博睿产品页引用 IDC China Semiannual IT Artificial Intelligence Operation Software Tracker, H1 2026，自称中国 APMO 市场份额第一，但本调研未读到 IDC 原文，故不转述为事实。Grand View、Research and Markets 一类商业研报也未采用，以免把不可比预测硬写在一起。上市公司财报中，亦未见将 LLM 观测或 AIOps 单独拆出的可靠收入占比。

### 仍未核清的缺口

- 基调听云官网导航仍指向 https://www.tingyun.com/platform-aiops ，但该地址在 2026-11-27 返回 404，无法核对其智能运维产品页上的现行产品名与能力。
- 未在腾讯云公开产品页中核到与「AI 可观测」并列、名称稳定的独立 AIOps 产品，故不写入第二类代表表。
- 华为云是否另有独立的大模型应用可观测产品，本调研未在 AOM 产品页上核到明确名称。
- Helicone 在 Experiential Labs 之下的后续产品路线，官方只写了 details to come soon。
- Palo Alto 收购稿把 AI 观测写为经由 Chronosphere，整合进度不以该稿为完成状态。
- OpenTelemetry GenAI 约定仍是 Development，属性可能继续不兼容变更；各厂商对约定版本的支持进度不完全透明。

<a id="sources"></a>

## 来源与数据截止日期

调研截止日期为 2026 年 11 月 27 日，Asia/Shanghai（UTC+8）。结论依据下列官方文档、产品页、新闻稿或监管文件。分析师数字只采用 Gartner 新闻稿原文。本页不是任何厂商的官方页面或登录页。

1. 第一类：监控 AI 系统
  - https://docs.langchain.com/langsmith/observability
  - https://langfuse.com/blog/joining-clickhouse
  - https://langfuse.com/docs/observability/overview
  - https://ir.dynatrace.com/news-events/press-releases/detail/439/dynatrace-completes-acquisition-of-arize-extending-ai-observability-across-the-full-development-lifecycle
  - https://www.sec.gov/Archives/edgar/data/1773383/000177338326000070/R22.htm
  - https://arize.com/docs/phoenix
  - https://www.mintlify.com/blog/mintlify-acquires-helicone
  - https://www.helicone.ai/about
  - https://www.mintlify.com/legal/third-party-provider-terms
  - https://docs.braintrust.dev/
  - https://docs.galileo.ai/what-is-galileo
  - https://www.coreweave.com/news/coreweave-completes-acquisition-of-weights-biases-2
  - https://docs.coreweave.com/products/agent-lens/what-is-agent-lens
  - https://docs.coreweave.com/products/wandb/weave/concepts/what-is-weave
  - https://docs.datadoghq.com/llm_observability/
  - https://docs.dynatrace.com/docs/observe/dynatrace-for-ai-observability
  - https://docs.newrelic.com/docs/ai-monitoring/opentelemetry-ai-monitoring/
  - https://grafana.com/docs/grafana-cloud/observe-and-act/monitor-applications/ai-observability/genai/observability/
  - https://github.com/open-telemetry/semantic-conventions-genai
  - https://github.com/open-telemetry/semantic-conventions-genai/releases
  - https://www.traceloop.com/
  - https://www.paloaltonetworks.com/company/press/2026/palo-alto-networks-completes-acquisition-of-portkey-to-secure-ai-agents
  - https://portkey.ai/docs/product/observability
  - https://help.aliyun.com/zh/cms/cloudmonitor-2-0/notice-splitting-ai-application-observability
  - https://cloud.tencent.com/product/aim
  - https://docs.volcengine.com/docs/observability/overview-of-ai-application-monitoring
  - https://en.bonree.com/en/one
2. 第二类：用 AI 做监控，以及拨测中的 AI
  - https://docs.datadoghq.com/watchdog/
  - https://docs.datadoghq.com/bits_ai/
  - https://docs.datadoghq.com/synthetics/browser_tests/test_results/
  - https://docs.dynatrace.com/docs/dynatrace-intelligence
  - https://docs.pagerduty.com/ai-automation/aiops
  - https://www.servicenow.com/docs/r/it-operations-management/ai-specialist-aiops-overview.html
  - https://www.ibm.com/products/concert/operate
  - https://www.elastic.co/observability/aiops
  - https://grafana.com/docs/grafana-cloud/ai-tools/intro/
  - https://docs.newrelic.com/docs/agentic-ai/new-relic-ai/
  - https://www.bigpanda.io/
  - https://help.splunk.com/en/splunk-it-service-intelligence/splunk-it-service-intelligence/detect-and-act-on-notable-events/5.0/event-correlation/automate-event-correlation-with-event-iq-detect-in-itsi
  - https://help.aliyun.com/zh/starops/product-overview/introduction-of-starops
  - https://www.huaweicloud.com/product/aom.html
  - https://cloudwise.com/cn/knowledge/resources/379.html
  - https://www.checklyhq.com/docs/ai/rocky-ai/
3. 分析师公开口径
  - https://www.gartner.com/en/newsroom/press-releases/2026-03-30-gartner-predicts-by-2028-explainable-ai-will-drive-llm-observability-investments-to-50-percent-for-secure-genai-deployment

- [Gartner：到 2028 年 LLM 观测投入将覆盖 50% 的 GenAI 部署](https://www.gartner.com/en/newsroom/press-releases/2026-03-30-gartner-predicts-by-2028-explainable-ai-will-drive-llm-observability-investments-to-50-percent-for-secure-genai-deployment)（gartner.com，2026-03-30）
- [Dynatrace 完成收购 Arize](https://ir.dynatrace.com/news-events/press-releases/detail/439/dynatrace-completes-acquisition-of-arize-extending-ai-observability-across-the-full-development-lifecycle)（ir.dynatrace.com，2026-10-01）
- [Langfuse 加入 ClickHouse](https://langfuse.com/blog/joining-clickhouse)（langfuse.com，2026-01-16）
- [Palo Alto Networks 完成收购 Portkey](https://www.paloaltonetworks.com/company/press/2026/palo-alto-networks-completes-acquisition-of-portkey-to-secure-ai-agents)（paloaltonetworks.com，2026-05-29）
- [阿里云拆分 AI 可观测类别](https://help.aliyun.com/zh/cms/cloudmonitor-2-0/notice-splitting-ai-application-observability)（help.aliyun.com，2026-05-15）
- [OpenTelemetry GenAI 语义约定仓库](https://github.com/open-telemetry/semantic-conventions-genai)（github.com）
