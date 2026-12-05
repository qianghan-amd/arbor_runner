#!/bin/bash
# arbor-ci-01: install the scheduler poll and the CPU test service from this checkout (plan v3 P7, P7b). Idempotent.
# Run as azureuser (sudo) from a checkout of arbor-ab-system:  sudo bash deploy/arbor-ci-01/install.sh
# Assumes P1-P4 done (accounts arborci/arbortest, /srv on the data disks, keys); see README.md here.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# CPU tests (arbortest): scripts, config, ssh for the read-only Arbor deploy key, git identity for the tests that commit
install -d -o arbortest -g arbortest -m 750 /srv/arbor-test/bin /srv/arbor-test/ssh /srv/arbor-test/state /srv/arbor-test/out /srv/arbor-test/cache /srv/arbor-test/work
install -o root -g arbortest -m 755 "$here/ci-test.sh" "$here/test_poll.py" /srv/arbor-test/bin/
if [ -f /home/arbortest/.ssh/id_github_arbor ] && [ ! -f /srv/arbor-test/ssh/id_github_arbor ]; then
    install -o arbortest -g arbortest -m 600 /home/arbortest/.ssh/id_github_arbor /srv/arbor-test/ssh/id_github_arbor
fi
cat > /srv/arbor-test/ssh/config <<C
Host github.com
  User git
  IdentityFile /srv/arbor-test/ssh/id_github_arbor
  IdentitiesOnly yes
  UserKnownHostsFile /srv/arbor-test/ssh/known_hosts
  StrictHostKeyChecking accept-new
  BatchMode yes
C
chown arbortest:arbortest /srv/arbor-test/ssh/config && chmod 600 /srv/arbor-test/ssh/config
printf '[user]\n\tname = checks\n\temail = checks@example.invalid\n[init]\n\tdefaultBranch = main\n' > /srv/arbor-test/gitconfig
chown arbortest:arbortest /srv/arbor-test/gitconfig
install -d -m 755 /etc/arbor-ci
[ -f /etc/arbor-ci/test-sources.json ] || install -m 644 "$here/test-sources.json" /etc/arbor-ci/test-sources.json
# scheduler (arborci)
install -d -o arborci -g arborci -m 750 /srv/arbor-ci/bin
install -o root -g arborci -m 755 "$here/sched_poll.py" /srv/arbor-ci/bin/
# units
install -m 644 "$here"/systemd/*.service "$here"/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now arbor-test.timer arbor-poll.timer
systemctl list-timers 'arbor-*' --no-pager
