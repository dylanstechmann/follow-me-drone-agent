# Safety plan (draft)

Nothing in this project may fly until every item below is checked off.

1. Simulation: the follow logic runs in PX4 or ArduPilot SITL with no real hardware attached. **Met only for one pinned, synthetic ArduPilot Copter SITL run** (2026-12-11); no PX4 or other version.
2. Geofence: a hard boundary and altitude cap, enforced by the autopilot, not by this code alone. **Met only for the synthetic pinned SITL fence scenario** (2026-12-11): a configured 30 m Copter circle fence breached and the autopilot drove RTL while the software supervisor envelope was out of range. The 30 m altitude-cap parameter was configured; the deliberately exercised breach was the radius. No hardware fence or flight exists.
3. Kill path: a manual override that always wins, tested in SITL and on the bench.
4. Bystanders: no flights over people, roads, or the skate area. Respect local drone rules and no-fly zones. No flights on FAU property without FAU's approval, and check controlled airspace first (see [privacy-and-rules.md](privacy-and-rules.md)).
5. Consent: the rider agrees to being tracked and filmed. Footage stays on the owner's device unless the rider agrees otherwise.
6. Review: a human reviews every hardware-facing change before flight.
