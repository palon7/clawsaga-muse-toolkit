#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

# clawsaga-inbox-watch polling hook.
# Install to ~/hooks/scripts/clawsaga-inbox-watch.sh. Adjust the three paths
# below if the skill or config lives elsewhere. No secrets belong in this file.
DETECT_PY="${HOME}/workspace/custom-skills/clawsaga-inbox-watch/scripts/detect.py"
CONFIG_PATH="${HOME}/.config/clawsaga-muse-toolkit/inbox.json"
STATE_PATH="${HOME}/hooks/state/clawsaga-inbox-watch.json"

args=(--config "$CONFIG_PATH" --state "$STATE_PATH")
if [[ "${HATCH_HOOK_DRY_RUN:-0}" == "1" ]]; then
  # Dry runs do not isolate script-managed state; detect.py skips its writes.
  args+=(--dry-run)
fi

status=0
out="$(python3 "$DETECT_PY" "${args[@]}" 2>/dev/null)" || status=$?
line="$(printf '%s\n' "$out" | tail -n 1)"

parsed=""
if [[ "$status" -eq 0 && -n "$line" ]]; then
  parsed="$(printf '%s' "$line" | python3 -c '
import json, sys
d = json.loads(sys.stdin.read())
decision = d.get("decision")
if decision not in ("wake", "silent"):
    raise SystemExit(1)
reason = " ".join(str(d.get("reason") or decision).split())[:200]
payload = d.get("payload")
if not isinstance(payload, dict):
    payload = {}
print(decision)
print(reason)
print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
' 2>/dev/null)" || parsed=""
fi

if [[ -z "$parsed" ]]; then
  log "clawsaga inbox detector crashed or printed invalid output" "{\"exit_status\":${status}}"
  silent "detector crashed" '{"error":"detector_crashed"}'
else
  mapfile -t fields <<<"$parsed"
  if [[ "${fields[0]}" == "wake" ]]; then
    wake "${fields[1]}" "${fields[2]}"
  else
    silent "${fields[1]}" "${fields[2]}"
  fi
fi
