#!/bin/zsh
# TRAIN selection grid (sequential, one process): gamma x kappa x wR on 1000 seeded F2025 games
W=data/qa/large/stage09_work; P=docs/audits/2026-11-28-stage9
for g in 0 1; do for k in 0.5 1 2; do for wr in emp 1 0.1; do
  PYTHONPATH=.:$P/scripts OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 nice -n 10 data/qa/large/stage09_research_venv/bin/python -W error::RuntimeWarning \
    $P/scripts/s9_eval.py select $W/s9_rows.parquet $W/s9_pA.parquet $P/results/s9_hookB.json $P/results/s9_hookC.json \
    cbb_platform/prod/minutes_state_qmap.json data/qa/large/stage08_mirror/models/2026-11-27/jm1_structural.json \
    $W/select_g${g}_k${k}_w${wr}.parquet 1000 $g $k $wr | tail -1
done; done; done
