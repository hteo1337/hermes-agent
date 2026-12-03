#!/bin/bash
set -euo pipefail
exec /bin/bash "$(dirname "$0")/run_fixture.sh" standalone
