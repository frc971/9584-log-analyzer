# Findings log

What we saw, what we changed, and whether it worked. Newest first. The agent reads this before
diagnosing, so write entries a future student can understand without having been there.

Template:

```
## YYYY-MM-DD <event> <match/session>: <short title>
- Saw: <symptom + key numbers + signal names>
- Cause: <confirmed / suspected>
- Changed: <hardware or code change, commit if code>
- Result: <what the next log showed>
```

## 2026-12-08 mttd q68 (and q8-q57 replayed): pose jumps are recoveries after blind stretches
- Saw: q68 fused pose off the field 32% of enabled time, 14 m past the far wall by 253.4 s; the
  camera gave an estimate within the last second for only 7% of the match, with gaps of 21-35 s,
  and never reported a tag beyond 1.7 m. During the 35 s blind stretch a drive stator was over
  60 A in half the loops (pushing). Every jump > 0.5 m was the estimator snapping back to a good
  estimate. The field-center bad solve was accepted whenever the gyro was within 15 deg of 0
  (304.97 s: 2.4 m and 1.3 m jumps). Limelight temperature/FPS are not in 2026 logs; latency held
  at 47-59 ms all match, so overheating is unlikely.
- Cause: camera range/placement (confirmed from the log, physical cause not yet found) plus wheel
  slip while pushing; the 2026 code also re-applied each estimate every loop and had no field-center
  rule on the path it actually used.
- Changed: nothing on the 2026 robot (season over). Skeleton robot: `OdometryTrust` (pushing and
  skidding grow a suspected odometry error that sets the state std dev) and `VisionFilter` recovery
  rules (`ACCEPTED_UNCERTAIN_ODOMETRY`, `ACCEPTED_RECOVERY`), PR on frc971/9584-skeleton-robot.
- Result: `tools/localization_replay.py` on q8-q68: the skeleton's plain 1.0 m single-tag cap was
  worse than the 2026 code on every match; the prototype matched or beat 2026 on every match
  (90th-percentile residual on arrival q19 3.5 -> 0.5 m, q68 1.8 -> 0.4 m, q8 1.9 -> 0.8 m).
  Not yet run on a robot. Physical check still owed: can the Limelight see a tag at 4-5 m?

## 2026-11-08 mttd q68: rotation drift while playing defense
- Saw: unwanted rotation split ~50/50 CW/CCW; module furthest off target at drift onset was usually
  BackRight (40%), then BackLeft; 2/3 of translation time pinned/pushing; heading-hold 35% wrong way.
- Cause: contact + rear steering lag + weak heading-hold, not a single module.
- Changed: nothing (season over). Suggested: steer stator limit 40 -> 60 A; retune heading-hold.
- Result: open.

## 2026-11-08 mttd q57: brownout, 22 comms drops
- Saw: roboRIO browned out, battery low 6.07 V with 26.5 s below 7 V; current normal for a qual (typical
  106 A, others 92-104 A) but battery-path resistance 0.024 ohm, highest of the event (other quals
  0.017-0.019; q19, the other near-brownout, 0.022). 22 comms drops ~5-6 s apart during the match,
  the first ones at 10-11 V, so the battery did not cause them.
- Cause: brownout unknown; resistance points at a weak battery or a battery-path connection (which
  battery was used is not recorded). Comms drops unknown: on the field, so not a tether cable. They
  have the same ~6 s rhythm as the 11-08 practice drops.
- Changed: unknown. Result: q68 had 1 comms drop and stayed above 7.4 V.

## 2026-11-08 mttd practice: 86 comms drops; Limelight reboots
- Saw: `CommsDisableCount` 86, ~6 s apart, battery ~11.6 V and ~20 A at each drop; Limelight NT
  client disconnected twice (~9 s) while the DS stayed connected.
- Cause: broken tether ethernet cables, between the pit laptop and the robot (confirmed: people
  were holding the cables to keep them connected).
- Changed: used the one cable that still worked (a short one) for the rest of the event. No cable
  inside the robot was changed.
- Result: no more tether drops reported; q68 (on the field) had 1 brief drop.

## 2026-11-08 mttd q51 and blocks test: FrontLeft CANcoder magnet
- Saw: FrontLeft `Encoder/MagnetHealth` orange 0 s (morning) -> 16 s (blocks) -> 111 s (q51),
  mostly while disabled. On blocks FrontLeft tracked its target best of all modules (0.4 deg) yet
  the wheel was visibly off: the sensor, not the motor.
- Cause: loose encoder cap/mount.
- Changed: tightened the encoder cap screw; drivetrain felt solid again.
- Result: q68 still orange 17% of disabled time, 3% enabled. Magnet may still be off-center;
  hand-rotate check and recalibration recommended.

## 2026-11-08 mttd q51: intake jams, outtake taps too short
- Saw: 15 outtakes, typical 0.3 s; roller only reached ~1400 RPM backward; 10 of 15 while rollers
  were stopped (jam not at the roller).
- Changed: outtake minimum 0.75 s burst; rollers 98%, 50 A stator / 40 A supply (robot code a735091).
- Result: practice 11-08: outtakes >= 0.78 s reaching ~6000 RPM reverse; rollers free ~6000 RPM.

## 2026-11-07 mttd q38 / practice: intake blocked short of target
- Saw: q38 pivot stuck 29-64 deg for 28 s, then 94-99 deg (target 108) with the lift motor on its
  35 A limit; practice stopped at 81.5 deg every time; rollers stalled 74% of intake time.
  Pit test earlier reached 107.7 deg freely.
- Cause: physical obstruction (unidentified; not the extended hopper, since q51 deployed fully with
  the hopper extended).
- Changed: nothing deliberate. Result: q51 deployed to 107.7 deg every time.

## 2026-11-07 mttd q38: 17 s connection loss at end of match
- Saw: DS lost at 17 s left for ~20 s; robot code kept running; battery ~9 V; Limelight stayed
  connected to the roboRIO; robot was pushing (100-120 A) at the time.
- Cause: suspected radio after impact (power/ethernet). Not the 11-08 bad cables: those were
  tether cables, and on the field there is no tether.

## 2026-11-07 mttd q19 / practice: battery sag to 6.05 V
- Saw: voltage collapsed late in teleop at constant current; resistance fit rose 0.014 -> 0.035 ohm
  across sessions; BridgeBrownout/Undervoltage on all swerve motors.
- Cause: weak battery and/or battery-path connection (not confirmed which).
- Result: q51/q68 with better batteries stayed above 7.4 V.

## 2026-11-07 mttd q8: slow robot, CAN warnings
- Saw: BackLeft drive (CAN 5) `TxFailed` config at boot and not responding most of the match
  (robot drove on 3 motors); other drive motors on their 20 A supply limit 77% of teleop; full stick
  gave 1.4 m/s typical; Limelight bad solve (field center, 0 deg) caused a 5 m pose jump in auto.
- Changed: CAN 5 connection repaired by the team before q19 (it stayed connected from then on); drive supply 20 -> 35 A; slip current 70 A; vision heading filter
  (15 deg); config check skips devices that are off the bus (it was stalling loops 50 ms).
- Result: q19 typical speed 2.2 m/s (from 1.4); all devices connected; but battery sag (see q19).

## 2026-11-01 to 2026-11-07 shop and mttd practice: three swerve modules drop off CAN together
- Saw: FrontLeft, FrontRight and BackRight (all 9 devices) lost connection within 0.1 s of each other,
  while BackLeft only blipped: Nov 1 (25 s, 22 s), Nov 7 02:42 (8 s), mttd p8 (129 s, most of the
  match), Nov 7 15:48 practice (17 s). Battery 10-12 V at the drops; two happened while disabled.
- Cause: a loose screw on the CAN bus after the BackLeft module (confirmed by the team).
- Changed: tightened the screw.
- Result: no group drops in any later log (q8 onward). The report now reports devices that drop
  together as one finding.
