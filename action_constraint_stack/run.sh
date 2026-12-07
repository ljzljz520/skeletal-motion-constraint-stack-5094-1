#!/usr/bin/env bash
# Convenience launcher. Uses only the Python standard library.
set -euo pipefail
cd "$(dirname "$0")"

if [ "${1:-}" = "--headless" ]; then
  python3 -I -c "
import sys; sys.path.insert(0, '.')
from acs.main import main
main(['--headless'])
"
  echo "报告: $(pwd)/reports/headless_report.html"
else
  python3 -I -c "
import sys; sys.path.insert(0, '.')
from acs.main import main
main(sys.argv[1:])
" "$@"
fi
