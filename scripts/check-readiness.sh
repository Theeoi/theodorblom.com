#!/usr/bin/env bash
set -euo pipefail

url="${1:?Missing readiness URL}"
stage="${2:?Missing readiness stage}"
deploy_sha="${3:?Missing deployment commit SHA}"

for attempt in {1..10}; do
    if curl --fail --silent --show-error --max-time 2 "$url" >/dev/null 2>&1; then
        exit 0
    fi
    if [[ "$attempt" == 10 ]]; then
        echo "Deployment $deploy_sha failed: $stage readiness check timed out" >&2
        exit 1
    fi
    sleep 2
done
