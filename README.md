# TripKit · 智能旅行规划与文旅管理平台

[在线体验](https://tripkit.icu/) · [AI 旅行规划](https://tripkit.icu/travel/create) · [探索目的地](https://tripkit.icu/destinations) · [攻略广场](https://tripkit.icu/guides)

TripKit 是一个前后端分离的旅行服务项目，将目的地与景点资料、AI 行程规划、旅行攻略社区和文旅运营管理整合到同一个平台。旅行者可以从城市景点中寻找灵感，生成并编辑行程，再将攻略提交审核后分享。地方管理员维护本市景点与公告，系统管理员负责账号权限、城市授权和平台配置。

![TripKit 首页，包含旅行规划入口与目的地灵感](images/home.png)

## 项目功能

| 模块 | 已实现的功能 |
| --- | --- |
| 目的地探索 | 按城市、省份和地区检索，浏览城市景点、图片、门票、开放时间、地址及相关攻略，进入地图或发起旅行规划。 |
| AI 旅行规划 | 输入目的地、出发城市、日期、天数、人数、预算和偏好，查看多智能体执行进度，获取每日安排、路线、餐饮住宿建议和预算明细。 |
| 个人旅行空间 | 管理自己的攻略、编辑日程、保存与导出行程，查看审核反馈，管理收藏、浏览历史、个人资料和旅行偏好。 |
| 攻略社区 | 编写或导入旅行攻略，关联平台景点，保存草稿并提交审核。公开攻略支持搜索、来源筛选、热度排序、点赞、收藏和评论。 |
| 地方文旅管理 | 维护授权城市景点，使用地图定位与 Agent 自动采集，发布本地推荐和公告，审核攻略及游客补充内容，查看景点统计和运行记录。 |
| 平台管理 | 管理用户与角色、城市及地区管理员授权，设置规划参数，处理删除审批并查看操作日志。 |
| 数据可视化 | 首页汇总旅行数据，后台展示旅游热度地图、景点排名、游客来源、实时旅游动态和趋势图。 |

## 旅行者端

### 探索城市与景点

目的地目录提供搜索和地区筛选，城市详情汇总当地景点与公开攻略。景点卡片展示实景图片、分类、门票、开放时间和地址，详情提供坐标、联系电话及地图入口，可继续进入旅行规划。

![目的地目录，支持搜索城市和按地区筛选](images/destinations.png)

<details>
<summary>查看城市与景点详情页</summary>

![北京城市详情与景点资料卡片](images/city-detail.png)

</details>

### 生成、编辑与保存行程

旅行者填写出行条件后，平台创建规划任务，通过 SSE 展示执行进度。Agent 汇总景点、交通、天气、餐饮和住宿资料，产出逐日行程及费用。用户可以调整安排、编辑景点顺序、保存攻略或导出 HTML 攻略文件。

![Agent 生成的逐日攻略，包含景点图片、停留时间和参考费用](images/generated-guide.png)

<details>
<summary>查看需求表单与路线地图</summary>

![旅行规划需求表单](images/travel-planner.png)

![行程地图中的停靠点与线路资料状态](images/guide-route.png)

</details>

「我的攻略」统一显示草稿、审核中、已公开和已退回的内容。用户可以查看审核意见后修改并再次提交，也可从公开详情继续阅读与互动。

### 分享旅行攻略

社区支持直接编写旅行手记，也支持导入 UTF-8 的 TXT、Markdown 和平台结构化行程 JSON。投稿时选择目的地并关联平台景点，保存为个人草稿后可提交地区审核。审核通过的内容进入攻略广场，其他旅行者可搜索、阅读、点赞、收藏和评论。

![旅行攻略投稿编辑页，包含文件导入、城市选择与关联景点](images/community-editor.png)

```mermaid
flowchart LR
    Write["AI 生成或手动投稿"] --> Draft["个人草稿"]
    Draft --> Pending["提交地区审核"]
    Pending -->|通过| Public["攻略广场公开展示"]
    Pending -->|退回| Edit["查看意见并修改"]
    Edit --> Pending
    Public --> Interaction["阅读、点赞、收藏与评论"]
```

## 管理端与文旅运营

### 城市景点资源管理

地方管理员在授权城市内维护景点名称、分类、封面、地址、开放时间、门票、电话和坐标。手动录入时可通过地图工具定位，自动采集时可提交主题和新增数量上限。列表提供搜索、资料完整度和门票筛选，并显示知识索引状态。

![地方管理员的景点资源库，包含资料完整度、筛选和索引状态](images/admin-attractions.png)

后台还提供本地推荐与公告、攻略及游客补充内容审核、智能体运行记录和删除申请等模块。系统管理员可以管理城市目录、分配地区管理员、维护用户角色、调整生成开关与执行参数，并查询操作日志。

### 可视化运营大屏

数据大屏将浏览、收藏、攻略生成和导航行为汇总为旅游热度，展示城市分布、景点排名、游客来源、景点类型及变化趋势。管理员可按时间、地区、类型和热度筛选，并点击地图查看区域景点明细。地区权限同时约束可查看的业务明细。

![旅游热度可视化大屏，包含地图、排名、来源分布和趋势](images/analytics.png)

### 角色与权限

| 角色 | 使用范围 |
| --- | --- |
| 游客 | 浏览首页、目的地、景点和已审核的公开攻略。 |
| 普通用户 | 使用 AI 规划，管理自己的攻略、收藏、历史和偏好，投稿并参与社区互动。 |
| 地方管理员 | 管理授权城市的景点和内容，审核当地攻略，查看地区统计与 Agent 运行记录。 |
| 系统管理员 | 管理用户、角色、权限、城市授权、平台配置、删除审批和操作日志。 |

前端依据权限显示菜单，后端在请求和工具执行时校验登录会话、账号状态、操作权限与资源所属城市。平台支持按角色组合权限。

## Agent 与知识检索

### 旅行规划工作流

主智能体通过 LangGraph 协调目的地、行程交通和旅行服务三个子智能体，按数据依赖并行取数，完成审核后生成攻略。

```mermaid
flowchart TD
    Input["出行需求"] --> Check{"条件完整且一致？"}
    Check -->|待补充| Clarify["等待用户澄清"]
    Clarify --> Check
    Check -->|已完整| Master["主智能体调度"]
    Master --> Destination["目的地 · 景点证据与天气"]
    Destination --> Transit["行程交通 · 城际交通与路线"]
    Destination --> Service["旅行服务 · 住宿预查"]
    Transit --> Schedule["编排每日行程"]
    Service --> Schedule
    Schedule --> Budget["餐饮查询与预算账本"]
    Budget --> Audit{"风险复查、规则与语义审核"}
    Audit -->|局部返工| Master
    Audit -->|通过| Save["按需确认并保存攻略"]
```

| 子智能体 | 主要职责 |
| --- | --- |
| 主智能体 | 归一化需求、识别缺项与冲突，分派任务、确定修订范围，协调审核、确认与交付。 |
| 目的地 | 从同城景点知识库检索候选，补查地图 POI、天气和可用公告，保留来源及适用日期。 |
| 行程交通 | 查询车站、车次与地图线路，结合开放时间、停留时长和路段方向编排与优化日程。 |
| 旅行服务 | 查询住宿和沿途餐饮，按人数、日期及最终路线汇总门票、交通、住宿、餐饮和预留费用。 |

每个任务使用角色允许的工具集合，并受调用次数和时间预算约束。工具结果记录来源、获取时间和状态。证据缺失时按策略补查或使用标明假设的估算，未知票价显示为待核实。程序检查时间窗和费用账本，语义审核检查需求匹配与行程衔接，发现问题后可针对相关阶段或日期返工。

运行事件与检查点支持断线补读、澄清后继续和任务恢复。最终攻略草稿、成功状态与结果事件通过同一数据库事务保存。

### 景点采集与向量索引

采集 Agent 将管理员需求拆为关键词，从配置的地图、搜索和公开资料来源发现候选。入库前核对同城 POI、坐标、原文摘录和图片来源，再检查城市权限及已有记录。新增景点建立文字与图片索引，页面分别显示两类向量的完成情况，并支持重试失败步骤。

景点知识存储在 PostgreSQL，pgvector 提供文字和图片向量检索。规划阶段结合城市范围及相关度取回资料，生成结果保留引用和信息状态。

<details>
<summary>查看实际采集回执与索引进度</summary>

![景点采集历史任务，包含新增景点、来源和文字图片向量入库计数](images/scenic-collection.png)

</details>

### 管理助手

管理助手把自然语言管理指令转为结构化工具调用，例如查询本市资料缺失的景点。后端根据当前账号开放工具，并在执行时核对城市范围与操作权限，页面展示步骤、业务回执及失败原因。

<details>
<summary>查看管理助手界面</summary>

![管理助手的自然语言指令输入界面](images/admin-assistant.png)

</details>

## 技术架构

```mermaid
flowchart LR
    Browser["Vue 3 / TypeScript 前端"] --> API["FastAPI 业务接口"]
    API --> Access["会话、RBAC 与城市权限"]
    API --> Business["目的地、攻略、社区与管理服务"]
    API --> Agent["LangGraph 智能体运行服务"]
    Business --> DB[("PostgreSQL / pgvector")]
    Agent --> DB
    Agent --> Model["聊天模型与向量模型"]
    Agent --> Tools["地图、天气、交通及资料检索工具"]
    Business --> Redis[("Redis 热度缓存")]
    API --> Events["SSE 进度与实时数据"]
    Events --> Browser
```

| 层次 | 技术与用途 |
| --- | --- |
| 前端 | Vue 3、TypeScript、Vite、Vue Router、Pinia、Axios，提供旅行者页面和后台工作台。 |
| 图表与地图 | ECharts 绘制统计图表，高德地图相关接口提供地点、坐标和路线能力。 |
| 后端 | FastAPI、Pydantic、SQLAlchemy、psycopg，承载业务接口、权限和持久化。 |
| 智能体 | LangGraph、LangChain 模型适配、MCP 工具接入，执行结构化任务并保存检查点。 |
| 数据与检索 | PostgreSQL、pgvector，保存业务数据、资料来源、运行事件及向量索引。Redis 缓存热度数据。 |
| 部署 | Docker Compose 编排数据库、Redis、后端及 Nginx 前端服务，Caddy 提供域名与 TLS 入口。 |

## 目录与代码入口

```text
TripKit/
├── frontend/
│   ├── src/views/         # 首页、目的地、规划、社区和后台页面
│   ├── src/components/    # 地图、攻略编辑器及管理工作台组件
│   └── deploy/            # Nginx 配置
├── backend/
│   ├── app/api/v1/        # 业务与 Agent 接口
│   ├── app/agents/        # 工作流、子智能体、工具、状态与记忆
│   ├── app/services/      # 采集、索引、社区、统计等业务服务
│   ├── app/models/        # 数据模型
│   ├── scripts/           # 启动及初始化脚本
│   └── .env.example       # 配置模板
├── images/                # README 项目截图
├── deploy/                # Caddy 配置
└── compose.yaml           # 容器编排
```

页面入口见 [前端路由](frontend/src/router/index.ts)，接口装配见 [后端应用](backend/app/main.py)，角色与权限见 [RBAC](backend/app/rbac.py)。Agent 实现可从 [主图](backend/app/agents/graph/__init__.py)、[运行服务](backend/app/services/agent_service.py)、[工具注册表](backend/app/agents/tools/tool_registry.py) 和 [景点采集服务](backend/app/services/scenic_collection.py) 开始阅读。

## 本地运行

### 安装与配置

准备 Python 3.12、Node.js 22，以及启用 `vector` 扩展的 PostgreSQL 数据库。以下命令在 Windows PowerShell 的项目根目录执行。

```powershell
git clone https://github.com/ningchujin-del/TripKit.git
cd TripKit
py -3.12 -m venv .\backend\venv
.\backend\venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
npm --prefix frontend ci
Copy-Item .\backend\.env.example .\backend\.env
```

在本地 `backend/.env` 中填写数据库连接与所需服务参数。可按需接入外部工具。

| 配置组 | 主要变量及用途 |
| --- | --- |
| 数据库与模型 | `DATABASE_URL`、`BASE_URL`、`API_KEY`、`BASE_MODEL`，用于业务存储与聊天模型调用。 |
| 地图 | `AMAP_MAPS_API_KEY`，用于地点和路线查询。JS 地图可配置 `AMAP_JS_API_KEY` 与 `AMAP_JS_SECURITY_CODE`。 |
| 知识检索 | `EMBEDDING_*` 与 `VL_EMBEDDING_*`，用于文字和图片向量服务。 |
| 天气与出行 | `WEATHER_FORECAST_MCP_*`、`RAIL_12306_MCP_*`、`MEITUAN_HOTEL_MCP_*` 等，对应工具的连接与鉴权。 |
| 缓存 | `REDIS_URL`，用于旅游热度缓存。 |

完整变量与说明见 [配置模板](backend/.env.example)。接口实际可用情况决定相应的查询结果，缺失或过期的数据会在行程中标注。

### 初始化账号并启动

数据库预先创建并启用 pgvector 后，可运行引导脚本建立表结构、权限目录和系统管理员。先在当前终端设置 `DEPLOY_IMPORT_DATA=false`、`BOOTSTRAP_ADMIN_USER` 和 `BOOTSTRAP_ADMIN_PASSWORD`，管理员初始密码至少 16 个字符，然后执行以下命令。

```powershell
.\backend\venv\Scripts\python.exe .\backend\scripts\deploy_bootstrap.py

# 终端 1，启动 API
.\backend\venv\Scripts\python.exe .\backend\scripts\run_server.py

# 终端 2，启动前端
npm --prefix frontend run dev
```

打开 [本地首页](http://localhost:5173/)。前端将 `/api` 请求代理到本机 8000 端口。初次使用可按「系统管理员分配城市与地方管理员 → 地方管理员维护景点 → 普通用户生成攻略 → 提交审核并公开」体验完整流程。

### 构建与部署

```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

容器部署入口为 [Compose 编排](compose.yaml)，前后端分别使用 [后端 Dockerfile](backend/Dockerfile) 和 [前端 Dockerfile](frontend/Dockerfile)。部署时需准备 Compose 使用的根目录 `.env`、外部网络 `tripkit_app`，并为 Caddy 服务准备编排中指定的 `tripkit-tls:release` 镜像及域名配置。TLS 入口配置见 [Caddyfile](deploy/Caddyfile)。

仓库提供源码、配置模板和项目截图。实际部署参数、模型凭据、数据库内容、缓存与日志保存在运行环境中。
