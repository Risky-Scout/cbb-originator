#!/bin/zsh
# sequential: INNER then PROTECTED, then analyses
W=data/qa/large/stage09_work; P=docs/audits/2026-11-28-stage9
A=(${P}/results/s9_hookB.json ${P}/results/s9_hookC.json cbb_platform/prod/minutes_state_qmap.json data/qa/large/stage08_mirror/models/2026-11-27/jm1_structural.json)
PY="data/qa/large/stage09_research_venv/bin/python -W error::RuntimeWarning"
export PYTHONPATH=.:$P/scripts OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
nice -n 10 ${=PY} $P/scripts/s9_eval.py inner $W/s9_rows.parquet $W/s9_pA.parquet $A $W/inner_eval.parquet 0 0 0.5 emp | tail -1
nice -n 10 ${=PY} $P/scripts/s9_eval.py protected $W/s9_live_rows.parquet $W/s9_live_pA.parquet $A $W/protected_eval.parquet 0 0 0.5 emp | tail -1
.venv/bin/python -W error::RuntimeWarning $P/scripts/s9_analyze.py $W/inner_eval.parquet INNER_F2026 $P/results/inner_metrics.json > /dev/null
.venv/bin/python -W error::RuntimeWarning $P/scripts/s9_analyze.py $W/protected_eval.parquet PROTECTED_2026_27 $P/results/protected_metrics.json > /dev/null
${=PY} $P/scripts/s9_pts_zero.py $W/s9_rows.parquet $W/inner_eval.parquet data/qa/large/stage08_mirror/models/2026-11-27/jm1_structural.json $P/results/pts_zero_decomposition_inner.json > /dev/null
echo DONE
