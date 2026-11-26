# VLN-M2-01 现有架构审查（current_architecture.md）

基线：`main @ 6748b3113180c25a4f963e5a929f5a1bee0b9bc5`（分支 `task/vln-m2-01-brain-cerebellum-adapter`）
全部结论基于本基线源码；行号为该提交下的实际位置。M0 证据（`artifacts/vln_m0/`）引用处均已复核原始 JSON。

---

## A. 实际调用链（从自然语言到轮子）

### A.1 自然语言如何进入 Agent
- cockpit 聊天/`dimos agent-send` → `/human_input` 传输 → `Agent._on_human_input`（`agent.py:569+`）：
  - 紧急停止词表命中 → **输入线程直接 `_interrupt_movement_skills()`**（`agent.py:279-301`，逐个 stop 工具发 MCP 调用，不排队）；
  - 否则入队 `USER_COMMAND` HumanMessage（M1 消息分类）。
- Agent 单线程循环 `_thread_loop → _process_message`：TOOL_RESULT 存活门控/年龄门控（M1-01B/M1-GATE）→ `_turn_origin` 标记（M1 授权各层）→ `state_graph.stream()`（LangChain create_agent）。

### A.2 Agent 如何选择 VLN Skill
- LangChain executor 发起 tool call → `Agent.call_tool`（langchain 工具包装，`agent.py:530+`）→ `_begin_tool_invocation`（存活戳）→ `_mcp_tool_call`（**M1 全部门控在此**：产物回合运动拒绝、agent_send 拒绝、武装参数剥离、确认后账本、停止清除、epoch）→ HTTP JSON-RPC `tools/call` → McpServer(:9990) → 能力仲裁（CAP_MOVEMENT，`capabilities.py`）→ forkserver worker 内 `@skill` 方法（`active_vln` / `stream_vln`，均为 `lifecycle="background"`）。
- 工具发现：`_fetch_tools` 从 `tools/list` `_meta`（`dimos/uses`+`dimos/lifecycle`）构建运动分类注册表。

### A.3 VLN 如何获得图像
- MuJoCo 子进程（`mujoco_process.py`）20 FPS 渲染 head_camera → 共享内存 → `MujocoConnection.video_stream()` → GO2Connection 发布 `color_image`（`connection.py:416-420`）→ 两个技能 `start()` 时订阅 `self.color_image.subscribe(self._on_color_image)`（`skill.py:331/303`）→ `_latest_image`（最新帧覆盖）。
- odom 同链：mujoco 写 shm → `odom_stream()` → `odom` topic → `_latest_odom`。
- StreamVLN 上传 BGR JPEG（`_image_to_bgr_jpeg`，M0-02 修正的字节序）；ActiveVLN 传 RGB data-url（80k 像素预算）。

### A.4 模型输出如何解析
- ActiveVLN：`_chat`（vllm :8003）→ `_parse_actions`（文本→(id,magnitude)，clamp 至官方上限）→ `_coalesce`（同向合并、无损拆分 100→75+25、保序）。
- StreamVLN：`_post_frame_recorded` →（服务器 :5801）原始 action id 数组 → `_parse_server_actions`（id 空间 0/1/2/3，越界 ValueError 拒绝）→ `_coalesce`。每轮一个批次、整批全执行（服务器内部每应答前进 4 步，截断会失同步）。

### A.5 动作如何转换为运动指令（**本轮核心**）
每个 coalesce 后动作：
1. `_relative_goal(pose, forward_m, degrees)`（`active_vln/skill.py:273+`）——基于当前 odom 的**增量目标位姿**；
2. `_pd_drive`（`skill.py:604+`）——PD 速度回归（官方 StreamVLN 部署的 pid_controller 常数，kp/kd、限幅 max_v=0.5/max_w=1.2、done 阈 0.05m/3°、`drive_hz=50`（仿真必需，实测 10Hz 下环形振荡）、受阻检测 stuck_m=0.03/stuck_s=3）；
3. 发布在 **`tele_cmd_vel`**（技能 `Out[Twist]`，`skill.py:311`）→ `MovementManager._on_teleop`（`movement_manager.py:135-150`）：teleop 优先 + **每次发布都 `_cancel_goal()`** → `cmd_vel` → `GO2Connection.cmd_vel` 订阅（`connection.py:420`）→ `connection.move(twist)` → `MujocoConnection` shm → 物理推进。

**核对结论（任务书要求特别核对项）：属实。** VLN 微动作**完全绕过** A* 局部规划与代价地图：
- 技能对 `_navigation: NavigationInterfaceSpec` **只调用 `cancel_goal()`**（active_vln skill.py:357/463、stream_vln 208/290——grep 全量核实），从不 `set_goal`；
- 骑的是 teleop 通道，MovementManager 的 teleop 语义会**主动取消**任何进行中的 A* 目标；
- 代价地图（CostMapper→`global_costmap`）在 VLN 执行路径上**零消费者**（仅 A* 用）。
- 原因（skill docstring + M0 证据）：A* 到达容差 `_goal_tolerance=0.2m / _rotation_tolerance=15°`（`global_planner.py:67-68`）≥ VLN 步长，规划器会在实际位移发生前判定"到达"。

### A.6 哪些模块实际参与运动控制
| 实际参与 | 角色 |
|---|---|
| `ActiveVlnSkill`/`StreamVlnSkill`（`_pd_drive`） | 唯一的 VLN 运动决策+执行器 |
| `MovementManager` | teleop/nav 合流 + 优先级 + teleop 即取消 nav 目标 |
| `GO2Connection`/`MujocoConnection` | cmd_vel → 硬件/shm |
| `VlnTaskRuntime` | 任务状态机（M1） |
| Agent 门控层 | 授权/停止（M1） |

### A.7 已有但**未参与** VLN 运动的模块
- `ReplanningAStarPlanner`（含 GlobalPlanner/LocalPlanner/min_cost_astar）——在栈里实例化着（smart unit_go2 组合），但 VLN 从未 set_goal；
- `CostMapper`（height_cost 代价图）与 `PGOVoxelMapper`（global_map）——链路存在，无 VLN 消费者；
- `controllers.py` PController/PdController + `local_planner.py` 轨迹跟踪——仅服务于 A*；
- Go2 内建 `obstacle_avoidance` 标志（`connection.py:78`）——真机 WebRTC 语义；**仿真连接无对应实现**（grep 核实 mujoco_connection 无该处理），sim 里 cmd_vel 直达物理。

### A.8 停止指令如何传递（M1 已验证，此处只列链路）
`stop_active_vln`/`stop_stream_vln` skill 或紧急停止词 → `runtime.request_cancel()`（当前 handle 专属 Event）→ run 循环顶部 + **每个 PD 周期内**（`_cancelled()`）→ 零 twist → `stop_tool` 释放 CAP_MOVEMENT；同时 `_navigation.cancel_goal()`。Agent 输入线程的紧急路径直接发 stop MCP（绕过队列）。

### A.9 执行结果如何反馈给 Agent
- 动作级：**仅 bool**（`_run_action`/`_execute` 返回值；"did not complete" 只进日志）——无结构化误差/原因。
- 任务级：技能返回字符串（"Policy said stop." 等）→ ToolMessage → LLM；`get_vln_task_status` JSON（state/stage/termination_reason/stale_s）。
- 数据级（M1-02A，可选开启）：episode events.jsonl 增量记录观察/推理/解析/执行/终态——**但记录是观测性产物，不参与控制回路**。

### A.10 仿真数据通道盘点（§三.A.12）
| 通道 | 生产者 | 频率/形状 | 消费者 |
|---|---|---|---|
| `color_image` | mujoco shm head_camera 20FPS（VIDEO_FPS=20, `constants.py:32`）BGR | Image 848×480 级 | VLN 技能、observe、spatial |
| `lidar`（PointCloud2） | mujoco 3×深度相机渲染（LIDAR_FPS=**2**）→ depth_image_to_point_cloud | PointCloud2 | PGOVoxelMapper（→global_map） |
| `odom` | mujoco shm | PoseStamped（world frame） | 技能 PD、规划器、costmap |
| `global_map` | PGOVoxelMapper(emit_every=5) | PointCloud2 | CostMapper |
| `global_costmap` | CostMapper（height_cost，res 0.05） | OccupancyGrid（ts/frame_id） | A* only（DEBUG_NAVIGATION 才外发 navigation_costmap） |
| `tele_cmd_vel`/`nav_cmd_vel`/`cmd_vel` | 见 A.5 | Twist | MovementManager → connection |

**关键事实**：可靠的障碍观测通道**结构上存在**（lidar 2FPS→PGO→costmap），但（a）2Hz 深度渲染低频；（b）VLN 执行路径完全不读；（c）costmap 的新鲜度/延迟在本栈从未测量。

---

## B. 小脑能力表（现状盘点）

> "是否已接入 VLN"按**执行路径实际是否使用**判定，接口存在≠能力接入。

| 能力 | 现有模块 | 输入 | 输出 | 是否已接入 VLN | 主要缺口 |
|---|---|---|---|---|---|
| 局部规划 | ReplanningAStarPlanner（GlobalPlanner+min_cost_astar；`global_planner.py:370-372` 梯度代价图+A*） | goal_request(PoseStamped)、global_costmap、odom | path、nav_cmd_vel、goal_reached | **否**（仅 cancel_goal） | 到达容差 0.2m/15° 吞噬 25cm/15° 微动作；规划循环面向米级目标 |
| 避障 | A* 在代价图上取无碰路径；Go2 内建 obstacle_avoidance（仅真机 WebRTC） | global_costmap（PGO global_map ← lidar） | 无碰 path / 真机内建避障 | **否** | 仿真无反应式避障层；costmap 2Hz 源+未测延迟；VLN 的 PD 是盲驱（stuck=受阻的唯一信号） |
| 轨迹跟踪 | local_planner.py（lookahead/carrot）+ controllers.py（PController/PdController，控制频率 20Hz 级） | path+odom | nav_cmd_vel | **否** | VLN 用自己的目标点回归（_pd_drive），无路径跟踪、无横向修正 |
| 速度控制 | MovementManager（teleop 优先、1s 冷却、缩放）→ cmd_vel → connection.move | tele/nav_cmd_vel | cmd_vel | **是**（共享底层通道） | teleop 每次发布即取消 nav 目标（设计语义，但意味着 VLN 与 A* 互斥运行） |
| 运动状态反馈 | odom topic（VLN 技能已订阅做 PD 闭环） | shm seq | PoseStamped | **部分**（PD 用，但无每动作结构化结果） | 动作结果只有 bool；无位置/航向误差、无失败原因（M2 适配器要补的正是这个） |
| 受阻检测 | ① `_pd_drive` stuck 启发（stuck_m=0.03/stuck_s=3）② 规划器 PositionTracker（8s 窗/0.4 阈，`global_planner.py:97-101`） | odom 差分 | ①break+False（→下一轮观察）②规划器恢复 | **仅 ①**（VLN 自带，粗糙：无障碍识别、无方向信息） | ②不可用于 VLN（未走规划器）；无"哪类受阻"分类 |
| 停止与取消 | runtime.request_cancel（M1，handle 级 Event）+ MovementManager stop_movement + Agent 紧急停止线程 + stop skills | Event/Bool/词表 | 零 twist、CAP 释放、CANCELLED | **是**（M1 全链验证） | ——（无缺口；stop 响应实测过） |

---

## C. 现有微动作执行问题分析（源码+M0 实测）

### C.1 25cm 前进 vs 规划器容差 0.2m —— 结构性冲突
`global_planner.py:67` `_goal_tolerance=0.2`：距目标 ≤0.2m 即判"到达"。25cm 目标从发出起就在容差边缘；机器人刚动几厘米即满足 → **"完成"时实际位移 ≈5-8cm**。且规划器带 replan_goal_tolerance=0.5 的重规划迟滞、面向米级语义。**结论：把 25cm 动作直接交给现有 A* 不是"接入小脑"，是制造欠执行。**（M0 记录里该冲突是改用 PD 的根因；本设计不能走回头路。）

### C.2 15° 转向 vs 旋转容差 15°
`_rotation_tolerance=radians(15)`：15° 转向目标在**零位移**时即已"到达"——执行量可为 0。规划器对 VLN 转向动作完全不可用。

### C.3 直接速度控制无避障
PD 是**开环盲驱**（对障碍而言）：无测距输入、无预检；受阻的唯一表现是 stuck 启发（命令了速度 3s 内地面位移 <3cm → 放弃）。真机版 Go2 内建 obstacle_avoidance 只在 WebRTC 连接生效；**仿真里 cmd_vel 直达物理**。危险窗口：25-75cm 步长 + 0.5m/s 限速下约 0.5-1.5s 全盲。

### C.4 运动偏差对 VLN 决策的影响（M0 basic_actions 实测，50Hz）
| 动作 | 请求 | 实测 | 偏差 |
|---|---|---|---|
| forward 0.25m | 25cm | 21.63cm | **欠 3.4cm**，且横漂航向 +2.57° |
| forward 0.50m | 50cm | 45.23cm | 欠 4.8cm，航向 -2.47° |
| left 15° | 15° | 12.29° | **欠 2.7°** |
| right 15° | -15° | -13.22° | 欠 1.8° |
- 欠执行系统性来源：`done_m=0.05`/`done_deg=3°` 完成阈（进入阈内即停）+ 减速段。
- 航向漂移 2-3°/步 随动作数累积：M1-02A 实测 episode 17 轮 45 动作、多次前进+左转混合——**航向误差直接影响下一轮视觉输入的朝向**，策略用视觉闭环吸收了它（这也是 VLN 能跑通的原因），代价是多余的重决策轮次。
- 10Hz 下的振荡失败（basic_actions_kp1：6 例仅 1 过）证明控制频率与 sim plant 增益（跟踪 2-5×命令速度）强相关——执行层参数与平台耦合，换平台需重整定（真机默认 10Hz）。

### C.5 速度跟踪误差/超时/受阻的现状态
- 跟踪：sim plant 2-5× 命令速率（M0 实测 0.75m/0.3s）；PD 用**测得速度**做阻尼（M0-02 修正）才稳定。
- 超时：`step_timeout=30s`（skill config）——单动作上限，超时=放弃→break→下轮观察；超时本身不区分"受阻"与"跟踪异常"。
- 受阻：stuck 启发 3s——**检测存在但分类缺失**（不知道是墙、桌腿还是打滑），且无预检（发生前不知）。

### C.6 连续小动作的效率
- 每步 0.3-0.5s 执行 + ~1.1s 推理（M1-02A 真实记录）；45 动作 ≈ 41s 总时长中执行约 1/3。
- coalesce 已优化批内合并（75cm 级），但跨轮无任何记忆/复用；策略欠执行的累积让"走到目标"需要更多轮次。
- 观察帧 20FPS 最新覆盖（无时间戳选择）——动作刚结束即取帧，画面可能仍是运动中的模糊帧（M0 未测，列入 V1 待查）。

### C.7 可行方案与适用条件
| 方案 | 适用条件 | 评估 |
|---|---|---|
| **方案1：微动作用 PD + 执行适配器包装**（本轮选择） | ≤75cm 步长（VLN 全部动作空间） | 保持位移语义精确到 done 阈；补上结构化反馈/预检/分类；不动 A* 容差 |
| 方案2：收紧 A* 容差后交给规划器 | 目标 ≥1m | 不可行于 VLN 步长（C.1/C.2）；且规划循环/重规划迟滞增加延迟；**>50cm 动作可评估**，但 coalesce 上限 75cm 仍低于规划器实用区间 |
| 方案3：costmap 可行性预检 + PD 执行 | costmap 新鲜可用（需测量） | 作为方案1 的安全子层（supervised 模式的核心增量） |
| 方案4：反应式避障层（深度/点云实时窗口） | lidar 2Hz 太慢做反应层；需要 20FPS 深度重定时 | 超出本轮"最小改造"；列为缺口，不做虚假承诺 |

**本轮取舍**：方案1+3。方案4 与平台级重构明确记为缺口，不虚构能力。
