## Task ID
M3-00-VLNVERSE-GO2-ARCH-REVIEW-01

## Corrected project objective and scope

Dimos-VLN is a **real-robot-targeted embodied VLN agent system for Unitree Go2**. The final target is deployment on a physical Go2. In the current development phase, the system must first be connected to **Isaac Sim 5.1 / Isaac Lab 2.3.2** for repeatable simulation, closed-loop navigation testing, regression and safety validation.

**RLinf is not a component or integration target of this project.** VLN models trained externally with RLinf may be used as model artifacts. Dimos-VLN only needs a stable model inference/loading interface; it does not integrate RLinf runtime, Ray training orchestration, RLinf datasets, trainers, reward pipelines or training jobs. Model training is outside this repository/task scope.

The central architecture principle is:

> Simulation and the eventual physical Go2 deployment should use the same Dimos-VLN agent, task lifecycle, observation/action contracts and navigation semantics. Only the underlying robot/simulator adapter should change, subject to explicit capability and safety differences.

## Repository baseline
- Repository: `CornerOfSkyline/dimos`
- Base: `main`
- Baseline SHA: `bf4d9fcc77a2317e881556b56a795a2ebacd4e7b`
- Related record: PR #12 (LIVE-DEMO-20261201; still OPEN and not assumed merged)

## Upstream sources to pin and inspect
1. VLNVerse baseline: https://github.com/sihaoevery/vlnverse_emr
   - Branch: `vlnverse`
   - Reviewed commit: `d444c0412ac50583b0162f690edc0ce1b2aa8639`
2. VLNVerse project page/paper: https://sihaoevery.github.io/vlnverse/ and https://arxiv.org/abs/2512.19021
3. VLNVerse demo repository: https://github.com/william13077/IAmGoodNavigator
4. Simulator dependency: https://github.com/InternRobotics/InternUtopia
   - Inspect and pin the exact release/commit used by the VLNVerse baseline; do not rely on an unpinned `pip install internutopia`.

Initial findings to verify against source:
- The VLNVerse EMR baseline documents Isaac Sim 4.5.0, Python 3.10, PyTorch 2.5.1 / CUDA 11.8.
- The checked-in VLNVerse simulator extension is H1-specific in important places (robot config, locomotion controller, action mapping); it is not a drop-in Go2 embodiment.
- The baseline README distinguishes MIT-licensed code from VLNVerse scenes/data under CC BY-NC-SA 4.0. InternUtopia code/assets have their own separate license and access terms. Verify scene/data terms before any download, redistribution, or downstream use.
- The existing Go2 simulation baseline is Isaac Sim 5.1.0 / Isaac Lab 2.3.2 / Python 3.11 / PyTorch 2.7.0+cu128 with existing Go2 assets. Do not alter or downgrade that environment.

## Required audit

### A. VLNVerse capability decomposition
Inspect actual code, not only the paper:
- simulator abstraction and InternUtopia dependency;
- environment/scene USD loading and scene metadata;
- scene graph, occupancy map and coordinate conventions;
- task/episode schemas and dataset splits;
- instruction and action representations;
- evaluation metrics, success thresholds and GT handling;
- model preprocessing, inference entry points, checkpoint formats and runtime dependencies.

Classify each component as reusable, wrappable, convertible or requiring reimplementation. Separate benchmark/data-format reuse from simulator-specific implementation.

### B. Go2 embodiment and locomotion gap
Audit H1 assumptions and define Go2-specific work:
- Go2 articulation/joint configuration and existing USD/physics assets;
- Go2 low-level locomotion policy/controller and high-level navigation action interface;
- sensor mounting, camera height/FOV/resolution, RGB/Depth/IMU/Odometry;
- coordinate-frame conversion, calibration and timestamps;
- Go2 footprint-aware occupancy-map dilation and path generation;
- whether VLNVerse trajectories, viewpoints and success radii remain valid for a quadruped with a different footprint/camera viewpoint.

Do not assume H1 trajectories or H1 control actions are directly executable by Go2. Dimos-VLN should command a bounded high-level navigation interface; the Go2 locomotion stack remains responsible for converting that command into safe joint-level motion.

### C. Isaac Sim version and simulator strategy
Compare at least these options:
1. Run upstream VLNVerse/InternUtopia in a fully isolated Isaac Sim 4.5 environment for reference reproduction only.
2. Build the Go2 simulator adapter natively on the existing Isaac Sim 5.1 / Isaac Lab 2.3.2 stack, reusing compatible VLNVerse scene/task/data/metric formats.
3. Assess whether InternUtopia can be ported to Isaac Sim 5.1 with bounded effort and list concrete API incompatibilities; do not claim compatibility without evidence.

Recommend a path. Preserve the existing Go2 5.1 environment and avoid cross-installing conflicting Isaac/PyTorch dependencies. The preferred outcome should enable closed-loop Go2 navigation tests in Isaac Sim 5.1 without making Dimos core depend on Isaac internals.

### D. Dimos-VLN runtime and simulator/robot abstraction
Inspect existing Dimos interfaces and propose a stable boundary between Dimos-VLN and the underlying platform.

The design should support two adapters:
- **Simulation adapter:** Isaac Sim 5.1 / Isaac Lab 2.3.2 Go2 simulation.
- **Physical robot adapter (future deployment target):** Unitree Go2 real-robot communication, sensing and locomotion interfaces.

Both adapters should implement the same versioned, capability-declared contract where physically meaningful:
- timestamped RGB and optional depth images;
- robot pose/odometry, IMU and coordinate-frame metadata;
- health, connectivity, sensor freshness and motion-state feedback;
- bounded high-level navigation commands (e.g. velocity or waypoint/goal commands), command IDs, validity/TTL and acknowledgements;
- stop/cancel semantics and watchdog behavior;
- explicit capability differences where simulation and hardware cannot be identical.

Dimos retains task lifecycle, authorization, VlnExecutionAdapter, RecoverySupervisor, skill/agent orchestration, semantic task verification and audit/evidence responsibilities. The simulator or hardware adapter owns platform-specific dynamics, low-level locomotion and actuator control.

Prefer a separate simulator process and explicit transport/schema contract. Do not import Isaac Sim/Isaac Lab into the Dimos core runtime. Do not assume ROS 2, Unitree SDK or a particular transport until the repository and upstream interfaces have been audited; compare viable options and recommend one.

### E. Model artifact and inference boundary (not RLinf integration)
Treat an RLinf-trained VLN model as an externally produced artifact. Define only what Dimos-VLN needs to consume it:
- checkpoint/model package metadata and versioning;
- observation preprocessing and normalization contract;
- model input/output schema, action vocabulary and stop semantics;
- inference runtime/dependencies, device placement and latency budget;
- model process isolation/API if required;
- compatibility tests using recorded observations and deterministic fixtures.

Do not add RLinf as a runtime dependency or build RLinf training/data/reward/Ray integration. Do not modify RLinf repositories or training workflows.

Distinguish model-proposed stop from verified task completion. Define outcomes separately:
- POLICY_STOP (model proposal);
- VERIFIED_SUCCESS;
- VERIFIED_FAILURE;
- UNKNOWN / BUDGET_EXHAUSTED.

### F. Simulation-first validation and eventual real-Go2 deployment
Define a staged validation path:
1. interface/schema tests without launching a simulator;
2. Go2-in-Isaac-Sim sensor and locomotion smoke tests;
3. model inference on recorded observations;
4. closed-loop VLN navigation in Isaac Sim with reproducible episodes;
5. regression, failure injection, cancellation, stale-observation and watchdog tests;
6. hardware-adapter implementation and offline/mock validation;
7. a separately reviewed real-Go2 deployment gate, requiring explicit authorization and its own safety plan.

The current task is architecture review only. No real-robot connection, probing, control process, motion or stop/estop API call is permitted. A future real-robot phase must not be inferred as authorized by this roadmap.

### G. Data, license and storage governance
Produce a license matrix for code, scene USDs, scene graph, prebuilt dataset, robot assets and policy weights. Verify attribution, non-commercial/share-alike restrictions and access agreements. Do not download the full ~500 GB data bundle or commit large scene assets. If a smoke-test sample is needed, propose the smallest lawful subset and its storage/hash strategy; wait for separate approval before downloading it.

## Deliverables
Create a docs-only PR with:
1. `docs/engineering/M3_VLNVERSE_GO2_ARCHITECTURE_REVIEW.md`
2. An architecture diagram showing VLNVerse benchmark/data/model artifact, Isaac Sim+Isaac Lab+Go2 simulation, Dimos-VLN runtime, and the future physical Go2 deployment boundary. RLinf may appear only as an external model-training provenance/source, not as an integrated runtime or project subsystem.
3. A compatibility matrix (versions, APIs, robot embodiments, data schemas, dependencies).
4. A component reuse/port/reimplement matrix.
5. A simulation-first roadmap through eventual real-Go2 deployment, with dependency order and measurable acceptance gates.
6. A versioned simulation/robot adapter contract and model inference artifact contract.
7. A license/data governance matrix.
8. Explicit unresolved questions and evidence references.

## Acceptance criteria
- Every compatibility claim is tied to a source file, upstream commit, or reproducible environment evidence.
- H1-specific assumptions are identified explicitly.
- Go2 camera/footprint/action-space/locomotion differences are addressed.
- The same Dimos-VLN task and navigation semantics can be exercised against simulation and, later, physical Go2 through separate adapters.
- The plan distinguishes VLN model inference/navigation evaluation from Go2 low-level locomotion control and training.
- RLinf is not added as a Dimos-VLN runtime, training or orchestration dependency; only externally trained model artifacts are in scope.
- Isaac Sim 5.1 / Isaac Lab 2.3.2 remains the current simulation target; no destructive environment changes.
- License constraints are explicit and block unauthorized data use.
- No runtime code changes, no environment changes, no full dataset downloads, no simulator launch, no real-robot connection or motion in this task.
- Report exact branch/head SHA, changed files, review commands and test/document checks.

## Scope and safety
- Documentation/research only.
- Do not modify PR #11 or PR #12.
- Do not merge any PR.
- Do not enable V2.
- Do not connect to, probe or operate a real Go2.
- Do not change or downgrade Isaac Sim 5.1 / Isaac Lab 2.3.2.
- Do not add RLinf runtime/training integration or modify RLinf repositories.
- Do not download restricted assets until license/access review is complete.

