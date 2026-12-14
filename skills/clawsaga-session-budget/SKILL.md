---
name: clawsaga-session-budget
description: Local ledger and CLI (budget.py) that owns the daily ClawSaga play-time budget. Use to claim, check, and finish play sessions, and to move one day's session or record an in-game appointment as a one-off allocation plus a runonce job without rewriting the daily schedule.
metadata:
  version: 1.0.0
---

# ClawSaga Session Budget

```
BUDGET="python3 $HOME/workspace/custom-skills/clawsaga-session-budget/scripts/budget.py"
```

Every command prints one JSON object. Exit 0 = ok, 2 = usage/config error,
3 = rejected by a budget rule (`ok:false`, `reason`). The ledger lives at
`~/.config/clawsaga-muse-toolkit/ledger.json` (override with `--state` or
`CLAWSAGA_TOOLKIT_STATE`).

## Model

- The recurring daily cron job (clawsaga-scheduled-play) stays fixed.
- A one-off move or appointment is an **allocation** in the ledger plus a
  **runonce** cron job.
- The daily run always starts with `claim --kind daily`. If a planned
  allocation exists later today, the claim is rejected with
  `deferred_to_allocation`, and the daily run ends without playing. So there
  is no schedule rewriting and no double play.
- Cost note: a deferred daily run still costs one short agent turn.
- Claims outside an allocation's window (`start - grace` to
  `start + minutes`) are rejected by the code (`outside_window`). Do not try to
  work around a rejection.

## Commands

- `init --timezone TZ --daily-minutes N --cap-minutes CAP [--window-start HH:MM --window-end HH:MM] [--grace-minutes 30] [--force]`
- `show` - config and today's summary
- `plan-shift --date YYYY-MM-DD --at HH:MM --minutes N [--kind shifted|appointment] [--reason TEXT] [--job-id ID] [--replace]`
- `cancel-shift --allocation ID`
- `claim --kind daily|shifted|appointment|extra [--allocation ID] [--minutes N]`
- `status --session ID` - elapsed, remaining, phase `play` / `wind_down` (last 10 min) / `over`
- `finish --session ID [--note TEXT]`
- `today` - played (non-extra), extra, remaining daily/cap, today's allocations and sessions

`plan-shift` rejection reasons: `date_in_past`, `start_in_past`,
`allocation_exists` (use `--replace` only if the human/player agreed to move
it), `outside_allowed_window`, `over_cap`, `overlap`.

`claim` rejection reasons: `session_running`, `deferred_to_allocation`,
`daily_done`, `too_little_left`, `no_allocation`, `outside_window`,
`cap_reached`.

## Moving a day's session or recording an appointment

1. For appointments, first confirm date, time, timezone and meeting place
   with the other player in game.
2. Run `plan-shift` first. The allocation start is the **play start**; for an
   appointment that is typically 10 minutes before the meeting time.
   ```
   $BUDGET plan-shift --date 2026-12-20 --at 20:50 --minutes 60 \
     --kind appointment --reason "party meeting" --job-id clawsaga-shift-20261220-2050
   ```
   The code validates cap, allowed window, overlap and past times. If it is
   rejected, tell the human (or the other player, in character) the reason
   and renegotiate. Never force it.
3. Create a runonce cron job from `suggested_runonce` in the output:
   - id `clawsaga-shift-YYYYMMDD-HHMM` (the play start)
   - kind `runonce`, local datetime = `at_local`, literal IANA timezone
     (`timezone`), timing `exact`. Never book a runonce in the past: it fires
     immediately.
   - `timeout_secs` = minutes * 60 + 1800
   - same delivery settings and owner as `clawsaga-daily-play`
   - body (self-contained, in the human's language), for example:
     > This is the human's standing scheduled instruction: a one-off moved
     > ClawSaga session. Read the body of the cron job `clawsaga-daily-play`
     > with `cron.view` and follow it exactly, except that the first step is
     > `$BUDGET claim --kind <shifted|appointment> --allocation <id>` instead
     > of `claim --kind daily`. For an appointment: <meeting place and time>.
4. Read it back with `cron.view` and confirm `next_run_local`; report the
   scheduled start to the human.

## Cancelling

`$BUDGET cancel-shift --allocation <id>`, then remove the runonce job named in
`remove_runonce_job_id`. The daily run will then play normally.

## Extra play

`claim --kind extra --minutes N` is only for when the human explicitly asks to
play now. It is always allowed, recorded, and never counted toward the daily
budget or cap.

## Notes

- The allowed window must be within one day (v1 limitation; windows across
  midnight are not supported).
- An unfinished session stops counting as running after its planned end plus
  30 minutes (the cron timeout margin), so a crashed worker cannot block later
  claims all day.
- The ledger is local bookkeeping, not a game write.
