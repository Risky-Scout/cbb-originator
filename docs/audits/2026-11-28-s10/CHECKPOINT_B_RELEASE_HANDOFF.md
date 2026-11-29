# S10 final release handoff

**Release: `25b3a72210c3313c5a10b764279e37e6c02db3f1`** on `release/s10-checkpoint-b-20261129`. Production CI 46313267880 passed; shadow CI 46313294965 passed.
Tree sums: `candidate_25b3a72210c3313c5a10b764279e37e6c02db3f1.sha256sums` (1,094 files; file sha256 `520214df…`).
Deploy 25b3a72 itself: later docs-only commits change the tree. The Droplet is untouched: live `7d160b1`, rollback `9f65e7f`.

## What ships (vs live 7d160b1)

| Component | State | Evidence |
|---|---|---|
| Hash-free role rank (train = serve) | ON | Checkpoint A Gate 2 |
| B1 minutes law (replaces PS2) | ON | Checkpoint A |
| D5 NB dispersion REB ×2.0; AST, FG3M, STL, BLK ×1.5 | ON | Gate 5 `results/ckb_gate5_report_prodvec.json` |
| INELIGIBLE → P(play) 0; ROSTER_COVERAGE_RISK disposition | ON | Gate 3 |
| GTD −0.86 | SHADOW only (`p_play_shadow_s10`) | owner decision |
| Game model **1.3.0**: γ = 0 in official means; γ 0.3 logged as `shadow_exp_home` / `shadow_exp_away` | ON | `results/ckb_gate6_gamma_est.json` |
| Hourly run-scratch retention (2 h) | ON | from `5732b2a` |
| STATE_VERSION_PACK / STATE_MATERIALIZED (lossless lzma of old state versions) | ON | `tests/test_state_pack.py`; Droplet verification 2026-11-29: 291 of 291 eligible versions round-trip byte-exact to the manifest sha256, 0 failures; 4,858,482,688 B allocated → 828,962,396 B (≈ 4.03 GB reclaimable after activation) |

Engine `JM1_FINAL+RA2V1[AST,FG3M,STL,REB]+D5+PTSC1[0]+TOVT1+DEV1+CTX1+PI2+B1#866789e4cfa9`. The CTX1 ledger rebuilds once
(pre-context tag `f37981890ea0`). `cbb_platform/stage3` is unchanged.

## Parameter dispositions

| Parameter | Disposition |
|---|---|
| Rating hyperparameters tau_days / lam_off / lam_def / lam_pace | VALIDATED as sealed. A 75-config grid on 2024+2025 selected tau 100 / lam 5 / pace 2 (objective −0.06%); on 2026-27 (986 games) margin CRPS −0.0020 [−0.0043, +0.0002], total −0.0006 [−0.0035, +0.0021] → not adopted |
| Preseason prior / carry 0.6 / 0.6 | TP1P sealed (1.2.0 work), unchanged |
| HCA, pace, league level | fitted natively each day by the point-in-time ridge (`game.ratings.fit`) |
| Variance / covariance law | sealed; Gate 6 refit not adopted (margin better, totals worse, tau at bound) |
| Endgame / OT | Stage 06 sealed artifact, unchanged |
| γ (availability → game mean) | ELIMINATED from official means: −0.24 [−1.96, 0.95] on 432 live games / 84 team-games with news. **Defect fixed:** 1.2.0 applied 0.3 to official means while documenting it as SHADOW |
| β | 0 (walk-forward selected 2024-25, confirmed 2025-26); non-zero fails closed |
| Gate 4 return-from-absence / replacement | REJECTED (pre-registered rule) |

## Guarded activation (run only on owner approval)

From the Mac:

```
S=25b3a72210c3313c5a10b764279e37e6c02db3f1
git archive $S | gzip -1 | ssh root@143.198.43.248 "mkdir /opt/sports-models/cbb-originator/releases/$S.tmp && tar -xz -C /opt/sports-models/cbb-originator/releases/$S.tmp"
scp docs/audits/2026-11-28-s10/candidate_$S.sha256sums root@143.198.43.248:/root/
```

On the Droplet (root):

```
S=25b3a72210c3313c5a10b764279e37e6c02db3f1; T=/opt/sports-models/cbb-originator/releases/$S.tmp
A=/var/lib/sports-models/cbb-originator/audit/s10-20261129; install -d -o cbb-originator -g cbb-originator $A
(cd $T && find . -type f -print0 | sort -z | xargs -0 sha256sum) | LC_ALL=C sort -k2 > $A/candidate_$S.sha256sums
diff <(awk '{print $1}' /root/candidate_$S.sha256sums) <(awk '{print $1}' $A/candidate_$S.sha256sums) && echo TREE_MATCH
# pre-validate without swapping
(cd $T && find . -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 sha256sum) > $T.sha256sums
systemd-run --pipe --wait --collect -p EnvironmentFile=/etc/sports-models/cbb-originator.env $(cat /root/cbb-unit-env.args) \
  /usr/bin/env CBB_APP_ROOT=$T CBB_EXPECTED_COMMIT=$S $T/deploy/droplet/bin/cbb-originator-run preflight   # expect PREFLIGHT OK
rm $T.sha256sums; find $T -name '*.pyc' | wc -l                                                          # expect 0
# guarded swap = the proven W3c script with this release's identity
sed -e "s/^S=7d160b1c7c5a02db834793954924c4ff240a0690; EXPECT_CUR=9f65e7f9196c21a15811560d14c9974cb0bb2d7f/S=$S; EXPECT_CUR=7d160b1c7c5a02db834793954924c4ff240a0690/" \
    -e "s#audit/stage7-20261127#audit/s10-20261129#" -e "s#cbb-s7-deploy-w3c.state#cbb-s10-deploy.state#" \
    -e "s#cbb-s7-deploy.CANCEL#cbb-s10-deploy.CANCEL#" -e "s#/run/cbb-s7-deploy.lock#/run/cbb-s10-deploy.lock#" \
    /root/cbb-s7-deploy-w3c.sh > /root/cbb-s10-deploy.sh
grep -c "$S" /root/cbb-s10-deploy.sh; bash -n /root/cbb-s10-deploy.sh && echo SYNTAX_OK
systemd-run --unit=cbb-deploy-s10 --collect -p RuntimeMaxSec=3900 /bin/bash /root/cbb-s10-deploy.sh
cat /root/cbb-s10-deploy.state; tail -5 $A/deploy_receipt.jsonl                                          # expect DEPLOYED
```

The script holds the CBB writer lock non-blocking through the swap, unit install and preflight. Preflight runs as a fresh
unit with the env file and unit `Environment=`. Any preflight failure rolls back automatically to `7d160b1`. The script
also verifies the rollback tree and prunes `9f65e7f` (one active release plus one rollback).

Verify after activation: `readlink current` gives 25b3a72; `ROLLBACK_RELEASE` gives 7d160b1; the retention timer shows
hourly `:45`; the first tick finishes clean; the first scoring run logs the CTX1 rebuild and the engine id above; game rows
carry `model_version cbb-game-model-1.3.0` and `shadow_exp_home`.

The first hourly retention passes pack up to 400 old state versions each, one-time. The current version is never packed.

Rollback: `cd /opt/sports-models/cbb-originator && ln -sfn releases/7d160b1c7c5a02db834793954924c4ff240a0690 current.new && mv -T current.new current`.
Then restore `CBB_EXPECTED_COMMIT=7d160b1c7c5a02db834793954924c4ff240a0690` and run preflight as a fresh unit (as above).
7d160b1 cannot read packed versions. If any pack has run (`ls .../prod/state/versions/*/increment.duckdb.xz`), first
restore them byte-exact with the tested stdlib script `docs/audits/2026-11-28-s10/scripts/cbb_state_unpack.py`. Copy it to
`staging/tmp/` and run it as cbb-originator under the writer lock:
`systemd-run --uid=cbb-originator --gid=cbb-originator --pipe --wait --collect /usr/bin/flock -w 900 /var/lib/sports-models/cbb-originator/locks/cbb-originator.writer.lock /usr/bin/python3 -B -I /var/lib/sports-models/cbb-originator/staging/tmp/cbb_state_unpack.py /var/lib/sports-models/cbb-originator/prod/state`.
It stops on the first sha256 mismatch and leaves that version packed. Disk needed is about 6.3 GB.

Publication: WizardOfOdds stays disabled (preflight refuses any other value; `ACTIONABILITY_VALIDATED = False`).
