#!/bin/sh
# usage: run_crosshair.sh <func> <len> <alpha-tag> <timeout_s>   (run from worktree root on M1)
F=$1; L=$2; T=$4
case $3 in
  small) AL='ab./-_:#[\'"'"'' ;;
  path) AL='ab./_-' ;;
  *) AL="" ;;
esac
mkdir -p out
export PYTHONPATH=src:tests/property INV2_PA_LEN=$L
[ -n "$AL" ] && export INV2_PA_ALPHA="$AL"
perl -e 'alarm shift; exec @ARGV' $((T+120)) nice -n 10 ~/lab-cw/inv1207/vcw/bin/python -m crosshair check \
  --analysis_kind=asserts --report_all --report_verbose --per_condition_timeout $T \
  crosshair_inv2_pa.$F > out/ch_${F}_L${L}_$3_T$T.txt 2>&1
echo "exit=$? $F L=$L $3 T=$T" >> out/ch_${F}_L${L}_$3_T$T.txt
tail -3 out/ch_${F}_L${L}_$3_T$T.txt
