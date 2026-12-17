# Workload schedules

A project's PMC (or a site admin) can schedule a workload on the project's page to run every day, or every week on one day, at a time in UTC. Members of the project see the schedules; only the PMC and site admins add, change, pause and delete them.

- **Who it runs as.** `schedule:<project>`, not the person who set it. Its runs show "Schedule" under By, and only the PMC and site admins open them, as with any run they didn't start.
- **Inputs.** Those set on the schedule; blank ones take the project's defaults, then the workload's. Fixed inputs come from the workload when it fires, so a site admin's change applies to the next run.
- **One run per slot.** Each API worker checks once a minute; the first to claim a slot starts it, the rest skip it.
- **A new or resumed schedule** waits for its next slot; it doesn't run one already past.
- **Skipped** (recorded under Last): the slot is more than `SCHEDULE_MAX_LATE_HOURS` late, say after downtime; the previous scheduled run is still going; or the workload is switched off.
- **Failed:** the inputs no longer fit the workload (that schedule only), or the workload is no longer published (the schedule is paused).
- **Deleted** with the workload: removing it from the page, dropping the project from its list, or unpublishing it.

| Setting | Default | |
|---|---|---|
| `WORKLOAD_SCHEDULES` | on | `false` stops firing; schedules are kept |
| `SCHEDULE_TICK_SECONDS` | `60` | how often each worker checks |
| `SCHEDULE_MAX_LATE_HOURS` | `6` | how late a slot may start |

API: `GET|POST /workloads/{id}/schedules?project=`, `PUT|DELETE /workloads/{id}/schedules/{scheduleId}`. Code: `services/schedule_service.py`.
