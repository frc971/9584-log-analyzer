"""WPILib 2027 / AdvantageKit 27 logs, next to the same match in 2026 form. Synthetic; always runs:
    python -m unittest discover tests
"""

import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from match_report import run  # noqa: E402
from wpilog_writer import Writer  # noqa: E402

ROBOT = os.path.join(REPO, "robot", "2027.toml")
RO = "/RealOutputs/"
CLOCK = 10589888.25   # a 2027 robot's clock when the log starts


def _log(new, brownout=None):
    """4 s of auto and 10 s of teleop at 2.5 m/s in a 20 s log. new: 2027 names and clock."""
    w, t0 = Writer(), CLOCK if new else 0.0

    def put(name, type_name, t, value):
        w.put(name, type_name, t0 + t, value)

    ds = "/DriverStation/"
    for t, enabled, mode in ((0.0, False, "UNKNOWN"), (2.0, True, "AUTONOMOUS"), (6.0, False, "TELEOPERATED"),
                             (7.0, True, "TELEOPERATED"), (17.0, False, "TELEOPERATED")):
        put(ds + "Enabled", "boolean", t, enabled)
        if new:
            put(ds + "RobotMode", "string", t, mode)
        else:
            put(ds + "Autonomous", "boolean", t, mode == "AUTONOMOUS")
    put(ds + "DSAttached", "boolean", 0.0, True)
    stats = "/SystemStats/"
    if new:
        put(stats + "Faults/Brownout", "boolean", 0.0, False)
        put(stats + "FaultCounts/Brownout", "int64", 0.0, 3)   # from before this log
        if brownout == "fault":
            put(stats + "Faults/Brownout", "boolean", 9.0, True)
        if brownout == "count":
            put(stats + "FaultCounts/Brownout", "int64", 9.0, 4)
    else:
        put(stats + "BrownedOut", "boolean", 0.0, False)
        put(stats + "CommsDisableCount", "int64", 0.0, 0)
        if brownout:
            put(stats + "BrownedOut", "boolean", 9.0, True)
    put(RO + "BatteryVoltage", "double", 0.0, 12.5)
    put(RO + "Drive/Input/State", "string", 0.0, "DRIVING_WITH_MANUAL_ROTATION")
    put(RO + "Drive/Input/Rotation", "double", 0.0, 0.5)
    put(RO + "Drive/MeasuredSpeeds", "struct:ChassisVelocities" if new else "struct:ChassisSpeeds",
        0.0, (1.5, 2.0, 1.0))
    # Wheels at 45/135 deg patterns that turn the robot: enough for the heading-hold comparison.
    states = [(1.0, 2.356), (1.0, 0.785), (1.0, 3.927), (1.0, 5.498)]
    for name in ("TargetStates", "MeasuredStates"):
        put(RO + "Drive/" + name, "struct:SwerveModuleVelocity[]" if new else "struct:SwerveModuleState[]",
            0.0, states)
    put(RO + "Vision/CaptureTimestamps", "double[]", 8.0, [t0 + 7.95])
    put(RO + "BatteryVoltage", "double", 20.0, 12.6)
    return w


def _run(w, only=("timeline", "power", "comms", "drivetrain")):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "synthetic.wpilog")
        w.save(path)
        ctx, results = run(path, ROBOT, set(only))
    return (ctx, {f"{k}.{n}": v for k, res in results for n, v in res.metrics.items()},
            [(k, s, t) for k, res in results for s, t in res.findings],
            "\n".join(ln for _, res in results for ln in res.lines))


class Wpilib2027(unittest.TestCase):
    def test_same_match_gives_the_same_numbers_as_2026(self):
        _, old, _, _ = _run(_log(new=False))
        _, new, _, _ = _run(_log(new=True))
        self.assertEqual(old.pop("comms.comms_disables"), 0)   # 2027 cannot count these
        self.assertEqual(set(old), set(new))
        for k in old:
            self.assertAlmostEqual(old[k], new[k], places=3, msg=k)
        self.assertAlmostEqual(new["timeline.auto_enabled_s"], 4.0, places=3)
        self.assertAlmostEqual(new["timeline.teleop_enabled_s"], 10.0, places=3)
        self.assertAlmostEqual(new["drivetrain.speed_max_mps"], 2.5, places=3)
        self.assertEqual(new["drivetrain.heading_manual_wrong_way_pct"], 0)

    def test_times_count_from_the_start_of_the_log(self):
        ctx, _, _, lines = _run(_log(new=True))
        self.assertAlmostEqual(ctx.log.start_time, CLOCK, places=3)
        self.assertAlmostEqual(ctx.log.end_time, 20.0, places=3)
        self.assertAlmostEqual(ctx.enabled_windows[0][0], 2.0, places=3)
        self.assertIn("log length 20 s", lines)
        self.assertIn(f"{CLOCK:.1f} s", lines)

    def test_capture_timestamps_stay_comparable(self):
        for new in (False, True):
            ctx, _, _, _ = _run(_log(new))
            (t, captured), = ctx.log.out("Vision/CaptureTimestamps").changes()
            self.assertAlmostEqual(t - captured[0], 0.05, places=3)

    def test_2026_times_are_not_shifted(self):
        w = Writer()
        w.put("/DriverStation/Autonomous", "boolean", 5.0, False)
        w.put(RO + "BatteryVoltage", "double", 9.0, 12.0)
        ctx, _, _, lines = _run(w, ["timeline"])
        self.assertEqual((ctx.log.start_time, ctx.log.end_time), (0.0, 9.0))
        self.assertNotIn("robot's own clock", lines)

    def test_brownout(self):
        for how in ("fault", "count"):
            _, m, f, _ = _run(_log(new=True, brownout=how))
            self.assertEqual(m["power.browned_out"], 1, how)
            self.assertTrue(any(s == "problem" and "Systemcore browned out" in t for _, s, t in f), how)
        _, m, f, _ = _run(_log(new=False, brownout="fault"))
        self.assertTrue(any("roboRIO browned out" in t for _, _, t in f))

    def test_an_old_brownout_count_is_not_a_new_brownout(self):
        _, m, _, _ = _run(_log(new=True))
        self.assertEqual(m["power.browned_out"], 0)

    def test_missing_signals_are_not_reported_as_zero_problems(self):
        _, m, f, lines = _run(_log(new=True))
        self.assertNotIn("comms.comms_disables", m)
        self.assertIn("lost the Driver Station): not available", lines)
        self.assertFalse(any("No connection problems" in t for _, _, t in f))
        w = Writer()
        w.put("/DriverStation/Enabled", "boolean", 0.0, True)
        w.put(RO + "BatteryVoltage", "double", 0.0, 12.0)
        w.put(RO + "BatteryVoltage", "double", 5.0, 12.1)
        _, m, _, lines = _run(w)
        self.assertNotIn("power.browned_out", m)
        self.assertIn("Brownouts: not available", lines)
        self.assertIn("Driver Station connection: not available", lines)

    def test_long_driver_station_loss_is_still_found(self):
        w = _log(new=True)
        w.put("/DriverStation/DSAttached", "boolean", CLOCK + 9.0, False)
        w.put("/DriverStation/DSAttached", "boolean", CLOCK + 12.0, True)
        _, m, _, lines = _run(w)
        self.assertEqual(m["comms.ds_long_losses"], 1)
        self.assertIn("detached at 9.0 s for 3.0 s", lines)


if __name__ == "__main__":
    unittest.main()
