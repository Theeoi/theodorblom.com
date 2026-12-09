#!/usr/bin/env bash
set -euo pipefail

url="${1:?Missing readiness URL}"
stage="${2:?Missing readiness stage}"
deploy_sha="${3:?Missing deployment commit SHA}"

for attempt in {1..10}; do
    if status=$(
        curl --silent --max-time 2 --output /dev/null --write-out '%{http_code}' "$url"
    ) &&
        [[ "$status" == 200 ]]; then
        exit 0
    fi
    if [[ "$attempt" == 10 ]]; then
        echo "Deployment $deploy_sha failed: $stage readiness check timed out" >&2
        exit 1
    fi
    sleep 2
done
