# M3-04C — real-indoor observation-state blocker

Status: **RESOURCE_BLOCKED** for B (6 real-indoor states) and C-real
(6 single-action requests on those states).

## What was checked

- `CornerOfSkyline/RLinf_VLNVerse_ActiveVLN` @ `652eaef…`: tree contains
  configs, prompt/parser, `task08_results.csv`, and the weights-freeze
  JSON only. No request images, no per-turn history, no trajectory files,
  no `runs/` directory (the documented `runs/...` paths are external and
  were not migrated).
- Local workspaces: no kujiale scene assets
  (`assets/vlnverse/scenes/kujiale_*`), no `runs/task08_*`, no
  `runs/task11_*`, no `navigation01`, no kujiale datasets.
- No official `R2R_VLNCE_v1-3_preprocessed` or Matterport3D scene data.
- The local `m3_00_sources/vlnverse_emr-…` checkout predates the
  TASK08/ActiveVLN configs and contains only an animated asset, not the
  kujiale scenes.
- The TASK08 summary confirms `save_request_images=True` was configured,
  but the saved outputs are not present on this machine.

## Impact

- B cannot select 2 forward + 2 turn + 2 genuine terminal states with the
  original images and chronological history.
- C-real cannot run the 6 single-action requests on those states.
- The terminal-state STOP question remains **UNVERIFIED**; the M3-04B-LIVE
  color-target runs never reached the goal, so their lack of STOP is not
  evidence of impaired stopping.
- No synthetic color-target data is substituted for the training-domain
  baseline, per the task rules.

## What would unblock it

Read-only access to the original VLNVerse run outputs (request images +
per-turn histories + trajectories) or a runnable kujiale/VLNVerse
environment with the same scenes and instructions. Downloading large new
scenes or building a new Habitat environment is out of scope for this
round.

No model requests were spent on B or C-real (0/6 and 0/6).
