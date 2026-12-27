#!/usr/bin/env bash
# Run only the offline comparator; route its validated result via GITHUB_OUTPUT.
set -euo pipefail

mode="${MODE:?}"
rm -f -- sentinel.json
set +e
case "$mode" in
  history)
    read -r -a runs <<< "${HISTORY_RUNS:?}"
    drift-sentinel history --anchors "${ANCHORS:?}" --runs "${runs[@]}" --json | tee sentinel.json
    statuses=("${PIPESTATUS[@]}")
    ;;
  check)
    drift-sentinel check --anchors "${ANCHORS:?}" --baseline "${BASELINE:?}" --current "${CURRENT:?}" --json | tee sentinel.json
    statuses=("${PIPESTATUS[@]}")
    ;;
  *)
    echo "::error::Unsupported sentinel mode." >&2
    exit 1
    ;;
esac
set -e
comparator_code=${statuses[0]}
capture_code=${statuses[1]}
code=1
verdict=ERROR
if [ "$capture_code" != 0 ]; then
  echo "::error::Failed to capture comparator output." >&2
elif [ "$comparator_code" = 1 ]; then
  echo "::error::Comparator configuration or I/O error." >&2
elif [[ "$comparator_code" =~ ^(0|2|3)$ ]]; then
  if verdict="$(python "$(dirname "${BASH_SOURCE[0]}")/validate-weekly-receipt.py" "$mode" "$comparator_code" sentinel.json)"; then
    code=$comparator_code
  else
    verdict=ERROR
    echo "::error::Invalid or conflicting comparator receipt." >&2
  fi
else
  echo "::error::Unexpected comparator exit: $comparator_code." >&2
fi
printf 'comparator_exit=%s\ncapture_exit=%s\nexit_code=%s\nverdict=%s\n' \
  "$comparator_code" "$capture_code" "$code" "$verdict" >> "${GITHUB_OUTPUT:?}"
