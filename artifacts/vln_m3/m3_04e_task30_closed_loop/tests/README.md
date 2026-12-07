# M3-04E tests

Command:
  cd dimos && PYTHONPATH=<worktree>/dimos \\
    <dimos-venv>/bin/python -m pytest \\
    dimos/navigation/experimental/active_vln/test_task30_closed_loop.py -q

Result: 13 passed (see pytest_m3_04e.log).

Coverage: exact task30 prompt/user assembly, stored-trace token counts
245/366, full history, strict action space and no truncation, budget,
STOP success rule, blocked-action preservation, stale observation,
and exact NE/SR/STOP-SR/OSR/SPL/nDTW/TL reproduction of the stored
task30 sample.
