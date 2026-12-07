# M3-04E2 tests

## New CPU-only suite

Command:
  cd dimos && PYTHONPATH=<worktree>/dimos \
    dimos/.venv/bin/python -m pytest \
    dimos/navigation/experimental/active_vln/test_m3_04e2_agent_supervised.py -q

Result: 18 passed (`pytest_m3_04e2.log`).

## Existing ActiveVLN regression

Command:
  cd dimos && PYTHONPATH=<worktree>/dimos \
    dimos/.venv/bin/python -m pytest \
    dimos/navigation/experimental/active_vln/test_flash_motion.py \
    dimos/navigation/experimental/active_vln/test_policy_adapter.py \
    dimos/navigation/experimental/active_vln/test_isaac_activevln_loop.py \
    dimos/navigation/experimental/active_vln/test_isaac_active_vln_skill.py \
    dimos/navigation/experimental/active_vln/test_task30_closed_loop.py -q

Result: 114 passed (`pytest_regression_activevln.log`).

## Runtime / Isaac observation regression

Command:
  cd dimos && PYTHONPATH=<worktree>/dimos \
    dimos/.venv/bin/python -m pytest \
    dimos/navigation/experimental/test_vln_task.py \
    dimos/navigation/experimental/test_recovery_supervisor.py \
    dimos/simulation/isaac_go2/test_observation.py -q

Result: 93 passed (`pytest_regression_runtime_isaac.log`).

The package test file is copied here for review; the executable copy is
`dimos/dimos/navigation/experimental/active_vln/test_m3_04e2_agent_supervised.py`.
