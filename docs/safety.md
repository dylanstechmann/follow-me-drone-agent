# Safety plan (draft)

Nothing in this project may fly until every item below is checked off.

1. Simulation: the follow logic runs in PX4 or ArduPilot SITL with no real hardware attached. **Met only for one pinned, synthetic ArduPilot Copter SITL run** (2026-12-11); no PX4 or other version.
2. Geofence: a hard boundary and altitude cap, enforced by the autopilot, not by this code alone. **Met only for the two synthetic pinned SITL fence scenarios** (2026-12-11): a configured 30 m Copter circle fence and a 12 m maximum-altitude cap were each breached while the software supervisor envelope was out of range; the autopilot drove RTL and each breach cleared on return/descent. No hardware fence or flight exists.
3. Kill path: a manual override that always wins, tested in SITL and on the bench. **Software-only SITL evidence now exists for autopilot owned RC-loss and GCS-loss failsafes with `ARMING_CHECK` enabled and RTL configured** (2026-12-11, two additive pinned-SITL scenarios; checked arming is rejected while each failsafe is active and accepted after it clears). Still open: a real receiver, a bench kill, hardware, hardware-in-the-loop, and human review. The software supervisor's own kill path was already exercised in SITL.
4. Bystanders: no flights over people, roads, or the skate area. Respect local drone rules and no-fly zones. No flights on FAU property without FAU's approval, and check controlled airspace first (see [privacy-and-rules.md](privacy-and-rules.md)).
5. Consent: the rider agrees to being tracked and filmed. Footage stays on the owner's device unless the rider agrees otherwise.
6. Review: a human reviews every hardware-facing change before flight.
