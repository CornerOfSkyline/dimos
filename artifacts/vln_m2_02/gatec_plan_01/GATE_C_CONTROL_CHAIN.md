# Gate C — Go2 真实控制链路分析（代码级）

- **分析基线**：运行时 `3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head，Gate A ACCEPTED）；本任务未修改任何运行时文件。
- **方法**：只读代码检索（`dimos/dimos/...`），行号对应上述基线。无真机连接、无网络扫描/探测、无任何真实控制调用。
- **约定**：`UNKNOWN` = 无法从本仓库代码或随仓库文档确认的能力/行为，必须由真机受控实验或厂商资料确认，**不得视为已具备**。

## 1. 端到端链路（VLN Agent blueprint）

```mermaid
flowchart TD
  U["用户指令（cockpit 聊天 / agent-send / MCP 客户端）"]
  U --> AG["Agent 回合处理<br/>turn-origin 守卫 + 紧急停止词<br/>agents/agent.py:317-339,378-410,652-664,1052-1078"]
  AG -->|"MCP tools/call"| MCP["McpServer<br/>CAP_MOVEMENT 仲裁 / stop_* 抢占<br/>agents/mcp/mcp_server.py:133-165,194-240"]
  MCP -->|"后台技能 RPC（24 h 超时）<br/>mcp_server.py:490-500"| SK["ActiveVlnSkill / StreamVlnSkill（worker）<br/>VlnTaskRuntime（run_id + cancel Event）<br/>vln_task.py:247-266"]
  SK -->|"_pd_drive: 10/50 Hz 速度指令"| TELE["/tele_cmd_vel"]
  NAV["A* planner / navigation skills"] -->|"/nav_cmd_vel"| MM
  TELE --> MM["MovementManager<br/>navigation/movement_manager/movement_manager.py:76,100-138"]
  MM -->|"/cmd_vel（缩放）"| GO2["GO2Connection<br/>go2/connection.py:353-565（cmd_vel.subscribe(move) :425）"]
  GO2 --> W["UnitreeWebRTCConnection<br/>unitree/connection.py:100-539"]
  W -->|"默认 velocity_api=False：<br/>rt/wirelesscontroller 摇杆仿真<br/>connection.py:181-201"| FW
  W -->|"velocity_api=True：<br/>rt/api/sport/request SPORT Move<br/>connection.py:182-198"| FW
  FW["Unitree 运动控制器（mode ai/mcf）<br/>MOTION_SWITCHER api 1002<br/>connection.py:130-137"] --> MOT["电机 / 物理运动"]
  HW["安全级硬件急停（独立停止/遏制路径）<br/>存在性与独立性：UNKNOWN"] -. "必须由厂商资料/批准的安全架构证明" .-> FW
  PWR["断电（不是急停替代）"] -. "独立机制，跌倒风险" .-> MOT
```

### 链路组件职责（代码事实）

| 组件 | 文件:行 | 职责 | 停止/授权相关事实 |
|---|---|---|---|
| Agent | `agents/agent.py:378` | 工具调用入口、turn-origin 守卫 | 工具调用来自 `tool_result` 回合时拒绝运动启动工具（`:391-410`）；`stop_`/`end_` 前缀豁免 |
| Agent 紧急停止 | `agents/agent.py:317-339,652-664` | 人类输入中的短停止词触发 | 在输入线程依次调用 `stop_stream_vln/stop_active_vln/stop_navigation/stop_patrol/stop_following/stop_looking_out/end_exploration`；模型无法触发该路径 |
| MCP Server | `agents/mcp/mcp_server.py:194-240` | CAP_MOVEMENT 互斥；stop 工具抢占持有者 | `stop_*` 冲突时先调用持有者的配对 stop（`:133-165`），再重试获取；`dimos/tool_stopped` 帧按 token 释放能力（`:370-380`） |
| 能力注册表 | `agents/capabilities.py:37` | 进程内 `CAP_MOVEMENT` 排他 | 同工具重入=接管；不同工具冲突；token 作用域释放 |
| VLN Skill | `active_vln/skill.py:474-525` / `stream_vln/skill.py:286-337` | 后台任务、运行循环 | `@skill(uses=[CAP_MOVEMENT], lifecycle="background")`；`finally` 发布零速 + 取消 nav 目标 + 关闭 tool stream（`:519-525` / `:330-337`） |
| 任务运行时 | `vln_task.py:161-171,247-266,312-344` | run_id、cancel Event、终态提交 | `request_cancel()` 只作用于当前 handle；`_finish` 在锁内仲裁（取消优先，first-writer-wins） |
| PD 控制器 | `active_vln/skill.py:1061-1189` | 微观动作速度控制 | 循环条件含取消检查（`:1116-1121`）；任何退出路径发布 `Twist.zero()`（`:1183`） |
| MovementManager | `navigation/movement_manager/movement_manager.py:76,100-138` | teleop/nav 复用 → `cmd_vel` | 每条 `tele_cmd_vel` 都触发 `stop_movement=True` + NaN 目标（`:100-110`）；nav 与 teleop 1 s 冷却互斥 |
| GO2Connection | `go2/connection.py:353-565` | 真实连接封装（WebRTC） | `cmd_vel` → `move()`（`:425,510-512`）；模块 `stop()` 先 `liedown()`（`:448-462`）；模块 `start()` 先 `standup()`+`balance_stand()`（`:403-445`） |
| WebRTC 连接 | `unitree/connection.py:100-539` | 与 Go2 的 WebRTC 数据通道 | 每次 `move()` 武装 0.2 s **进程内** Timer，超时调用 `stop_movement()`（`:232,501-515`）；`stop_movement()` 发布 `(0,0,0)`（`:181-201`） |
| Hosted teleop | `teleop/hosted/go2_command.py:161-205` | 远程操作面（独立 blueprint） | 操作员 E-STOP = 闩锁 + 取消导航 + **紧急 Damp（SPORT 1001）**；操作员链路丢失 → `stop_movement()`（可选 Damp，默认关闭）——**软件机制，非安全级硬件急停** |

## 2. 谁负责什么（关键问题逐条回答）

1. **STOP/HALT 经过哪些组件？**  
   - VLN 任务 HALT/CANCEL：MCP `stop_*` →（MCP 抢占）→ skill `request_cancel()` → run 循环检查 → PD 循环退出并发布零速 → skill `finally` 再发布零速并取消 nav 目标 → tool stream 关闭 → MCP 释放 CAP_MOVEMENT。
   - 用户紧急停止词：Agent 输入线程 → 依次 MCP `stop_*`（同上）。
2. **哪一层发布零速度？**  
   - skill/PD（`tele_cmd_vel` 零速，`active_vln/skill.py:1183,1145,1155`）；skill `finally`（`:522`）；MovementManager 把零速透传为 `cmd_vel`；连接层 deadman（`stop_movement()` → 零速 wire 帧）；导航 planner 停止时发布 `nav_cmd_vel` 零速（`local_planner.py:126-128,160`）。
3. **哪一层撤销运动授权？**  
   - MCP `CapabilityRegistry`（CAP_MOVEMENT）。正常路径由 tool stream 的 `dimos/tool_stopped` 帧按 acquire token 释放；stop 工具抢占只是让 stop 工具可以取得能力，最终释放仍由持有者流的关闭完成。
4. **哪一层阻止后续运动指令？**  
   - Agent turn-origin 守卫；MCP CAP_MOVEMENT 互斥；skill 运行时终态；连接层 0.2 s deadman。**这些是软件层；直接写话题/外部控制入口可绕过（见 §3）。**
5. **通信异常时是否存在本地安全看门狗？**  
   - **进程内**指令 deadman：0.2 s 无新 `move()` → `stop_movement()`（`unitree/connection.py:232`）。仅进程存活且事件循环运行时有效。  
   - **进程级**看门狗：`dimos run` 的 sidecar 在主进程死亡（含 SIGKILL）时清理带 run-id 标签的进程（`core/coordination/process_lifecycle.py:16-24,98-122`）。清理 ≠ 机器人停止。  
   - 机器人侧断链/离线行为：**UNKNOWN**。
6. **控制进程退出时底层控制器会如何？**  
   - 优雅退出：`GO2Connection.stop()` 先 `liedown()`（StandDown，`go2/connection.py:448-462`），随后 WebRTC 断开。  
   - 非优雅退出（SIGKILL/掉电/崩溃）：无 `liedown`、无零速帧；0.2 s Timer 随进程消失；机器人行为 **UNKNOWN**。
7. **是否存在绕过 Skill 授权门控的其他运动入口？**  
   - 有，见 §3；Agent/MCP 只保护经过 Agent 的 MCP 调用。
8. **是否有独立于 MCP 的硬件急停？**  
   - 代码中**未发现**安全级硬件急停接口或调用；SDK 命令表含 `Damp`(1001)、`StopMove`(1003)，但二者不是安全级急停。Go2 物理遥控器急停属于硬件能力，其**存在性、独立性与有效性均为 UNKNOWN**，必须按 §4 的三项验证目标确认。

## 3. 替代运动入口与控制网络隔离（R5）

| 入口 | 代码位置 | 受 Agent/MCP 约束 | 备注 |
|---|---|---|---|
| `active_vln` / `stream_vln` | `active_vln/skill.py:474`, `stream_vln/skill.py:286` | 是 | 受审的 VLN 路径 |
| `navigate_with_text` | `agents/skills/navigation.py:125-159` | 是（CAP_MOVEMENT，background） | 规划器运动 |
| `move_to` | `robot/unitree/unitree_skill_container.py:236-274` | 部分（tool-origin 守卫补充项） | 直接 `navigation.set_goal` |
| `start_patrol` / `follow_person` / `begin_exploration` | skills 容器 | 是（CAP_MOVEMENT） | 后台运动技能 |
| `execute_sport_command` | `unitree_skill_container.py:316-336` | 部分（守卫补充项） | 白名单 sport API（Damp 未暴露） |
| Rerun WebSocket 遥操作 | `visualization/rerun/websocket_server.py:229-245` | 否 | 直接发布 `tele_cmd_vel` |
| `dimos topic send tele_cmd_vel ...` | CLI | 否 | 操作员 shell 直接写话题 |
| `dimos mcp call ...`（外部客户端） | CLI | MCP 能力层（无 Agent 回合守卫） | 可启动运动工具 |
| Hosted teleop broker `cmd_vel_in` | `teleop/hosted/blueprints/cloudflare.py` | 否（独立 blueprint） | 远程操作面；软件 E-STOP/Damp |
| 物理遥控器 / Unitree App | 硬件 | 否 | 独立控制面；仲裁/互锁 **UNKNOWN** |
| 栈启动/停止 | `go2/connection.py:403-445,448-462` | 否 | 启动即 `standup()`+`balance_stand()`；停止即 `liedown()` |

### 3.1 控制网络隔离的**可验证**方法（替代“声明式隔离”）

隔离不是操作员口头声明；必须在 C-G0 形成**配置证据**，并在每个 motion episode 中引用（schema `environment.control_network`）：

| 证据项 | 内容 | 获取方式（**不扫描/不探测**） |
|---|---|---|
| I1 隔离网络 | 专用控制网段/VLAN（或经批准的等价隔离） | 网络配置截图/导出（交换机/VLAN 配置） |
| I2 ACL/允许列表 | 仅允许测试主机与机器人通信；拒绝其他源 | 交换机/路由器 ACL 导出或配置文本 |
| I3 发布者清单 | 允许发布运动话题的进程/主机清单（启动参数、进程列表、配置文件） | 主机进程与配置检查（本地 `ps`/配置文件，不扫描网络） |
| I4 Hosted teleop | 未启动（进程清单与启动脚本证据） | 同上 |
| I5 Rerun 遥操作 | 未启动/未开放（进程与端口配置证据） | 同上 |
| I6 Shell 直写 | 无 `dimos topic send` 等直写运动话题的操作；shell 策略/操作记录 | 操作记录与策略 |
| I7 物理遥控器/App | 遥控器归属（安全观察员保管）、App 未连接/已关闭 | 书面声明 + 设备状态检查 |

**NO-GO 规则**：若发布者清单/隔离证据**无法建立**，C-G2 与 C-G3 保持 **NO-GO**。每个 motion/fault episode 必须在 `environment.control_network` 中记录上述引用与布尔状态；缺失即记录无效（schema v0.2 + validator 强制）。

## 4. 停止/遏制机制（五种机制严格区分）与独立遏制验证（R1）

### 4.1 五种机制（不得混用、不得互相替代）

| 机制 | 性质 | 作用范围 | 假定 | 失效后果 | 恢复 |
|---|---|---|---|---|---|
| **安全级硬件急停** | 硬件安全功能（若存在） | 应独立于 DimOS 主机/WebRTC/同一未验证无线通道 | **独立性须由厂商资料/批准的安全架构证明** | **UNKNOWN** | 按厂商/实验室流程 |
| **软件 HALT** | 软件任务终止 | 零速发布 + 授权释放 + 不再派发 | 进程/链路存活 | 进程死亡后无效 | 重新初始化任务 |
| **SPORT Damp (1001)** | 运动控制器姿态命令 | 机器人受控下蹲 | 控制器可受理 | 短暂运动/下蹲；**UNKNOWN** 精确响应 | 重新站立 |
| **StopMove (1003)** | 运动控制器停止命令（SDK 存在，DimOS VLN 路径未使用） | 控制器停止 | 控制器可受理 | **UNKNOWN** | 重新进入运动模式 |
| **断电** | 移除动力 | 全部电子 | 人员/场地安全 | **可能跌倒**；不是急停替代 | 按厂商流程 |

### 4.2 独立停止/遏制路径的三项验证目标（A/B/C）

| 目标 | 要证明什么 | 所需证据 | 何时 |
|---|---|---|---|
| **A. 设备存在/自检/闩锁** | 装置存在、可触及、自检/指示正常、按下后保持闩锁 | 设备清单、自检记录、闩锁指示照片/日志 | C-G0 |
| **B. 停止路径独立性** | 停止/遏制路径**不依赖** DimOS 主机、WebRTC 指令通道、或同一未验证无线/控制链路 | **厂商文档或经批准的安全架构**（信号链/电源链分析、独立通道说明）；不得以“物理遥控器看起来独立”或“按键能触发”推断独立性 | C-G0（进入 C-G2 前必须完成） |
| **C. 实际停止有效性** | 该路径能在**运动中的机器人**上实际制动/遏制 | 受控演练记录：机器人运动 → 触发 → 停止时间/距离/姿态；在最低速度、L1 在场、实验室批准下进行 | C-G2 准入前 |

**NO-GO 规则**：若 **B** 无法证明，C-G2 与 C-G3 保持 **NO-GO / NOT_AUTHORIZED**；任何替代遏制安排（如牵引绳/防护栏/受控坠床）必须**单独设计并经实验室安全负责人接受**后才能运动。A 项通过不代表 B 项成立；B 项通过前，C 项不得进行。

**C 项与准入循环（R3，v0.4）**：C 的证据由**独立授权**的遏制资格阶段 **C-G2Q / Q-01** 产生：必须使用安全级硬件急停（stop_mode=manual_hardware_estop）、记录激活被观测、测量峰值在批准包络内、有独立批准的备用风险控制，并只要求 A/B 前置（不要求先前的 C 证据）。仅 Q-01 PASS 的记录链接可用于后续 C-G2/C-G3；软件零速不得作为遏制代理；FAIL/INCONCLUSIVE → 记录仍有效，但后续阶段保持 NO-GO。

### 4.3 软件 HALT ≠ 硬件急停

软件 HALT 只保证“不再发布非零运动指令 + 发布零速指令 + 释放运动授权”；不能替代独立安全级急停；进程死亡/断链/掉电时软件停止链不可靠（见 §5）。

## 5. 通信与进程异常的预期软件行为（待真机表征）

| 异常 | 软件侧预期（可验证） | 机器人侧 | 备注 |
|---|---|---|---|
| MCP HTTP 客户端断开 | MCP server 仍在；后台技能继续直到自身结束或 stop | 不变 | 客户端断开 ≠ 停止 |
| MCP server 进程死亡 | stop 工具不可达；worker 可能继续（CAP 残留） | **UNKNOWN** | 24 h 后台 RPC 超时 |
| VLN skill worker 死亡 | tool stream 可能残留；`finally` 不执行 | **UNKNOWN** | 依赖连接进程 deadman 或 L1 |
| 主进程 SIGKILL | watchdog 清理全部 run 进程 | **UNKNOWN** | 清理 ≠ 停止 |
| WebRTC 链路断开 | 无 deadman（进程可能活但发送失败） | **UNKNOWN** | 必须实测固件行为 |
| 反馈延迟/丢失 | stale_s（>30 s 标记） | 不变 | 无数据 ≠ 静止 |

## 6. UNKNOWN 清单（本链路分析中无法确认的项）

1. 安全级硬件急停的存在性、独立性（A/B/C 三项）与断电跌倒风险。
2. WebRTC 断链/控制进程死亡后，固件的超时停止行为与时延。
3. `WIRELESS_CONTROLLER` 摇杆仿真在中位/断流时的固件响应（减速曲线）。
4. `SPORT Move`（velocity_api=True）零速语义与启用前置条件。
5. `Damp`（1001）与 `StopMove`（1003）的物理响应与适用场景。
6. `SwitchJoystick` 默认状态及其对 `move()` 的影响。
7. odom/lowstate 上报频率、时间戳来源与丢包率。
8. IMU 角速度、单关节电流等信号的可获取性。
9. 真机实际最大速度、减速时间、不同地面/载荷下的停止距离。
10. 多控制面（Agent + hosted teleop + 物理遥控器/App）的仲裁与互锁。
11. `CAP_MOVEMENT` 残留期间新运动请求的实际后果。

详见 `GATE_C_OPEN_QUESTIONS.md`（32 项 UNKNOWN/UNVERIFIED 登记）。
