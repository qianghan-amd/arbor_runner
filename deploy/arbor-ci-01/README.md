# arbor-ci-01: the scheduler and CPU test server

Plan: master/reports/2026-12-05_arbor-ci-01_server_setup_plan_v3.html (Qiang approved 2026-12-05 20:49Z; D2-D8 = A).
Host `azureuser@10.255.36.131`, Ubuntu 24.04, 96 cores, no GPU. Two accounts, kept apart:

| Account | Does | Has |
|---|---|---|
| arborci | the scheduler: submit / poll / report runs on Crusoe (`arbor-poll.timer`, `sched_poll.py`) | the Crusoe ssh key (restricted `from="10.255.36.131"`), a read-only Arbor deploy key |
| arbortest | CPU tests of new commits (`arbor-test.timer`, `test_poll.py` -> `ci-test.sh`) | a read-only Arbor deploy key only: no cluster key, no sudo, no ssh login |

`ci-test.sh <src> <out> [base]` is the one test entrypoint: the timer calls it today, a GitHub Actions job on a
self-hosted runner (running as arbortest) calls the same script later (plan v3 section 8). A source in
`/etc/arbor-ci/test-sources.json` says `via: timer` or `via: actions`, so no commit is tested twice; both share
`/srv/arbor-test/run.lock`. A fork's pull request never reaches this machine.

`health.py` (`arbor-health.timer`, every 20 min, arborci) checks the login hosts, /shared_nfs free space, /srv use,
the last run of each timer and CPU tests that went from pass to fail; a level that changes is appended once to
`/srv/arbor-ci/alerts/alerts.jsonl` (so is a run that ends with a FAILED or CANCELLED cell). No Teams credential is on
this machine: an agent elsewhere reads that file and posts it (plan v3 P8, option B).

`sched_poll.py` follows only the runs marked `runs/<run_id>/.follow-here` (opt-in, one writer per run): whoever
submits a run on this machine writes that marker. Runs committed to the repo were submitted elsewhere and are never
touched.

Install or update (idempotent): `sudo bash deploy/arbor-ci-01/install.sh` from a checkout. Results:
`/srv/arbor-test/state/history.jsonl` (one line per tested head), `/srv/arbor-test/out/<source>/<sha12>/`
(`result.json`, `test.log`, kept 30 days). Logs: `journalctl -u arbor-test -u arbor-poll`.
