# M3-04E1 tests

## Forensics suite (DimOS venv, CPU only)

Command:
  PYTHONPATH=dimos:artifacts/vln_m3/m3_04e1_forensics/tools \
    dimos/.venv/bin/python -m pytest \
    artifacts/vln_m3/m3_04e1_forensics/tests/test_forensics.py -q

Result: 14 passed (`pytest_forensics.log`).

## USD rebuild suite (Isaac env, pxr only, no Kit/CUDA)

Command (PXRDIR = omni.usd.libs extcache; LD_LIBRARY_PATH set):
  PYTHONPATH="$PXRDIR:dimos:tools" \
    /home/zjf/miniforge3/envs/vln_isaac51/bin/python -m pytest \
    artifacts/vln_m3/m3_04e1_forensics/tests/test_usd_rebuild.py -q

Result: 1 passed (`pytest_usd.log`).
