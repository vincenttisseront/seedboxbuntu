#!/usr/bin/env bash
# Tests sans Docker ni droits root : contrôles statiques, sauvegarde, alertes, catalogue et versions,
# rôles et règles Authelia, mise à jour N-1 -> N, durcissement, migration.
# Usage : tests/run.sh          (depuis la racine des sources)
set -u
cd "$(dirname "$0")/.."
unset HTTPS_PROXY HTTP_PROXY https_proxy http_proxy
fail=0
for t in static_check backup_test alerts_test catalog2_test roles_test upgrade_test appliance_test hardening_unit_test migrate_test offsite_test metrics_test cleanup_test gpu_test guests_test audit_test importer_test tokens_test observer_test ops_test ops2_test ops3_test lib_test care_test net_test shares_test media_test apppass_test aggregator_test publish_test bans_test subdomains_test qbitbind_test space_test retire_test seeddiag_test repoint_test autobrr_test seerrpub_test trackerlive_test push_test i18n_test a11y_test visual_test; do
  printf '%-24s' "$t"
  if out=$(timeout 300 python3 "tests/$t.py" 2>&1); then echo "OK   $(grep -E 'échecs|ECHECS|contrôles réussis' <<<"$out" | tail -1)"; else echo "ÉCHEC"; echo "$out" | tail -25; fail=1; fi
done
exit $fail
