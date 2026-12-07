# DECISIONS.md — architecture & engineering decision index

Numbering: DEC-NNN. Status: ACCEPTED (user/merge-backed) | PROPOSED (awaiting
review) | SUPERSEDED (by DEC-xxx). Sources cited are verifiable (commits,
artifact docs).

---

## DEC-001 — VLN micro-actions bypass the A* planner (PD velocity homing on tele_cmd_vel)

- **Background**: A* arrival tolerances (0.2 m / 15°) swallow VLN step sizes
  (25 cm / 15°) — planner accepts goals before motion occurs.
- **Chosen**: direct PD velocity controller (`_pd_drive`) on `tele_cmd_vel`,
  official StreamVLN deployment gains; `drive_hz=50` in sim.
- **Alternatives**: planner goals (rejected — tolerance collision); planner
  re-tuning (rejected — changes shared navigation behavior).
- **Basis**: `artifacts/vln_m0/call_chain.md` + live measurements (relay-osc
  at 10 Hz).
- **Impact**: all VLN skills' execution layer; kept opt-in-compatible.
- **Status**: ACCEPTED (M0 merged).

## DEC-002 — one runtime per VLN skill, private cancel event per run (M1 task lifecycle)

- **Background**: stop could not reliably target one run; stale policy answers
  could drive the robot.
- **Chosen**: `VlnTaskRuntime` with unique `run_id` + per-handle `threading.Event`;
  states/reasons taxonomy; single live run per skill.
- **Alternatives**: shared global stop flag (rejected — cross-run aliasing).
- **Basis**: M1-01 reports + tests.
- **Impact**: both VLN skills; all stop paths.
- **Status**: ACCEPTED (M1-01 merged).

## DEC-003 — product-turn motion guard + arming ledger + cancellation epoch (M1-01B auth stack)

- **Background**: a tool result's image triggered duplicate `active_vln`;
  tool results must never mint motion authority.
- **Chosen**: `_turn_origin` guard (TOOL_RESULT turns refuse motion-start
  tools), arming ledger written only after skill-confirmed arming, STOP-RACE
  epoch invalidating in-flight answers, agent_send self-authorization refusal.
- **Alternatives**: trust LLM politeness (rejected); queue-level gating only
  (insufficient).
- **Basis**: M1-01B series evidence (duplicate-run incident rebuilt).
- **Impact**: `dimos/agents/agent.py` auth layer — immutable without
  architecture review.
- **Status**: ACCEPTED (M1-01B series merged; FINAL-GATE + STOP-RACE closed).

## DEC-004 — M2 execution adapter as opt-in supervised mode (default legacy)

- **Chosen**: `execution_mode: legacy|supervised` (default legacy) — zero
  behavior change until opted in; safety pre-check with honest NO_DATA/STALE/
  UNVERIFIABLE semantics; structured `VlnActionResult` + feedback bridge.
- **Basis**: M2-01/M2-02 reports; default-off verified by regression anchors.
- **Impact**: both VLN skills (shared adapter).
- **Status**: ACCEPTED (M2 merged).

## DEC-005 — bounded recovery by budget folding, never tool-starting (M2-02)

- **Chosen**: `RecoverySupervisor` folds results into budgets (blocked/safety/
  no-progress/time), emits advice Dispositions; HALT lands through the existing
  runtime. Anchor+ratchet motion-progress detection (GATE fix). Authorization
  boundary AST-locked (no motion/MCP surface).
- **Basis**: M2-02 + GATE + RC reports.
- **Status**: ACCEPTED (M2 merged).

## DEC-006 — mission planning as an experimental pure library (M2-03)

- **Chosen**: `mission_planner.py` (MissionPlanner/SkillSelector/capability
  table) — endpoint-free, capability-free, advice-only; identity-bound
  adjudication (run/call dual identity, RC); no Agent production-path wiring.
- **Basis**: M2-03 series + merge audits.
- **Status**: ACCEPTED (M2-03 merged; explicitly experimental).

## DEC-007 — task-level authorization is DESIGN-ONLY

- **Chosen**: whitelist + count/time/target budgets + M1 stop-semantics reuse
  is documented (`artifacts/vln_m2/m2_03/authorization_review.md`) and NOT
  implemented.
- **Basis**: M2-03 P3 conservative branch per task spec.
- **Status**: ACCEPTED (as a design gate) — implementation is PROPOSED and
  requires explicit authorization.

## DEC-008 — collaboration infrastructure lives at the fork root, not inside `dimos/`

- **Background**: upstream `dimos/.github/` already has its own templates and
  workflows; this fork needs VLN-engineering ones without touching upstream
  files.
- **Chosen**: fork-root `AGENTS.md`/`CLAUDE.md`, `.github/ISSUE_TEMPLATE/*`
  (new, project-scoped), `.github/workflows/agent-check.yml` (new, minimal),
  `scripts/collaboration/`, `docs/engineering/`, `artifacts/collaboration/`.
  Upstream `dimos/AGENTS.md` remains untouched (referenced, not duplicated).
- **Alternatives**: edit `dimos/` files (rejected — diverges from upstream,
  invites conflicts); duplicate upstream content (rejected — two sources of
  truth).
- **Basis**: VLN-COLLAB-00 task spec (§三.3 复用, §七, §九, §十一).
- **Impact**: repository layout only; no DimOS runtime behavior.
- **Status**: ACCEPTED (this task; pending Gate Review for merge).

## DEC-009 — GitHub Issues currently disabled on the fork

- **Fact**: `has_issues: false` (verified via API). Issue-based workflow is
  blocked until the user enables it.
- **Chosen**: scripts degrade gracefully (`--allow-no-issues` diagnostics),
  templates land ready-to-use, status flows recorded in PROJECT_STATE.md.
- **Status**: ACCEPTED (as an environment fact + workaround); user action
  requested (enable Issues in repo settings).

## DEC-010 — agent prompts must be medium-aware, not per-script patches

- **Background**: the default `SYSTEM_PROMPT` tells the model "users hear you
  through speakers... use `speak` to communicate". On any stack without
  TTS (every cockpit session on this box) qwen3-vl then puts all tokens in
  thinking and answers with empty content — the cockpit shows nothing
  (observed 2026-12-01 on the habitat stack; reproduced directly against the
  model API). Every working launch script today patches the prompt
  text-first by hand; a newly composed stack silently inherits the broken
  default.
- **Chosen**: treat the prompt as part of the blueprint chain's contract:
  a cockpit-composed stack carries a text-first prompt (chat panel medium)
  automatically; a TTS-configured stack may carry the speaker prompt. The
  ack-turn suppression rule ("reply Observing until the artefact lands")
  rides the same default. Implementation is a proposed M2-04 item.
- **Alternatives**: keep per-script overrides (rejected — the habitat stack
  already demonstrated the failure mode); auto-detect TTS presence
  (possible refinement, still needs the text-first default for chat).
- **Basis**: LIVE-DEMO-20261201 §1.4, §3 (defect 2 in the integration list).
- **Impact**: agent behavior in chat-only mediums; no runtime/skill changes.
- **Status**: PROPOSED (this is a direction the plan now carries; the
  implementation task requires the normal issue flow).

## DEC-011 — Habitat is the VLN policy bench; bench wiring stays outside dimos until promoted

- **Background**: the 2026-12-01 control experiment (identical policy,
  identical serving endpoint, photorealistic HM3D scene instead of MuJoCo)
  showed the MuJoCo motion pathology (circling, stalls) is a domain gap:
  the same policy walked a purposeful 6.57 m corridor on HM3D. Semantic
  arrival still failed in both domains, separating the two layers cleanly
  (PROJECT_STATE issue #2).
- **Chosen**: (a) VLN policy evaluation and future semantic-closure work run
  on Habitat (photorealistic, the R2R training domain); MuJoCo office is a
  stress domain. (b) The working bench exists today as one-off wiring in
  `habitat_vln_test/` (bridges + blueprints + sitecustomize injection +
  conda habitat-sim 0.3.1 + HM3D data) — deliberately outside the dimos
  package until an official task promotes it (blueprint with the
  Odometry→PoseStamped bridge, ObserveSkill, click-z fix, embodiment
  pricing revisit).
- **Alternatives**: keep evaluating policies on MuJoCo only (rejected —
  domain gap confounds every policy-level conclusion); promote the bench
  wiring immediately by hand (rejected — collaboration protocol: changes
  land through the issue/PR flow with review).
- **Basis**: `artifacts/vln_m2_02/live_demo_20261201/`,
  `artifacts/vln_m2_02/habitat_vln_20261201/`, LIVE-DEMO-20261201 §2–§3.
- **Impact**: where VLN policy work happens; no dimos runtime changes yet.
- **Status**: PROPOSED (bench selection is a working agreement; promotion
  to in-tree blueprints requires the normal task flow).
