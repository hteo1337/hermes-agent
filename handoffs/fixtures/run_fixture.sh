#!/bin/bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd -P)
python=${TH12663_PYTHON:-"$repo/venv/bin/python"}
job=
fixture=0
cleanup() {
    if [[ -n "$job" && "$fixture" == 1 ]]; then
        if ! /bin/launchctl bootout "$job"; then
            if /bin/launchctl print "$job" >/dev/null 2>&1; then
                echo "Fixture cleanup failed for $job" >&2
                return 1
            fi
        fi
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ $(uname -s) != Darwin ]]; then
    echo "This fixture requires macOS." >&2
    exit 1
fi
cd "$repo"
if [[ $1 == launchd ]]; then
    label="ai.hermes.th12663.fixture.$(/usr/bin/uuidgen | tr '[:upper:]' '[:lower:]')"
    job="gui/$UID/$label"
else
    label=
fi
# The prepare step checks the caller's home before the clean environment replaces it.
scratch=$("$python" -I handoffs/fixtures/fixture.py prepare "$1" "$label")
echo "Fixture scratch: $scratch"
if [[ $1 == launchd ]]; then
    /usr/bin/plutil -lint "$scratch/job.plist"
    fixture=1
    /bin/launchctl bootstrap "gui/$UID" "$scratch/job.plist"
fi
"$python" -I handoffs/fixtures/fixture.py run "$1" "$label" "$scratch"
