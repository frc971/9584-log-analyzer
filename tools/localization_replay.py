"""Replay the whole localization (odometry + vision + Kalman update) from a log under different
rule sets, so a filter or trust change can be judged on real matches before it is deployed.

    python3 tools/localization_replay.py logs/q68.wpilog
    python3 tools/localization_replay.py logs/*_q*.wpilog           # one row per match
    python3 tools/localization_replay.py logs/q68.wpilog --events   # what the prototype accepted and why

Rule sets compared side by side:
  2026       what the 2026 robot ran at mttd (heading < 15 deg, no spin on single tag, the same
             estimate re-applied every loop until a new one arrived)
  skeleton   9584-skeleton-robot VisionFilter defaults: field-center, off-field, heading, spinning,
             too-far, and a 1.0 m cap on single-tag corrections
  prototype  skeleton + OdometryTrust (pushing/skidding grows an uncertainty that raises the
             estimator's state std dev and relaxes the cap) + consecutive-agreement recovery

How the replay works. The log has the FUSED pose (odometry already corrected by vision), not raw
odometry. Between vision updates the fused pose IS the odometry, so each loop's odometry step is
taken from the fused pose, except in loops where the robot applied an estimate: there the step is
rebuilt from the measured chassis speeds. (The 2026 code logged the pose read before the
correction, so the correction shows up one loop later; the replay accounts for that.) The replay integrates those steps itself, applies the
rule set's accepted estimates with WPILib's gain q/(q+sqrt(qr)), and compares. Limits: camera
latency is ignored (~50 ms), and the pose is seeded from the fused pose at auto start.

What to look at: off-field time and the residual of sane estimates when they arrive (how far the
replayed pose was from what the camera then said). Lower is better for both, as long as the
accepted counts show the rule set is not just swallowing bad solves.
"""

import argparse
import math
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from checks.common import Context, pct, wrap_deg  # noqa: E402
from checks.vision import estimates  # noqa: E402
from match_report import DEFAULT_ROBOT, load_robot  # noqa: E402
from wpilog import Log  # noqa: E402


def gain(state_std, vision_std):
    q, r = state_std * state_std, vision_std * vision_std
    return 0.0 if q == 0 else q / (q + math.sqrt(q * r))


def vision_std(tags, dist):
    """VisionStdDevs defaults = the 2026 curve."""
    xy = 0.02 + 0.02 * dist * dist
    if tags <= 1:
        xy *= 2.0
    elif tags >= 5:
        xy *= 0.7
    return xy


class OdometryTrust:
    """Mirror of 9584-skeleton-robot OdometryTrust (keep the two in step)."""

    def __init__(self, slip_amps, locations, pushing_fraction=0.85, pushing_wheels=1,
                 skid_mps=1.0, drift_fraction=0.02, base_std=0.1, max_std=5.0, max_unc=20.0):
        self.slip_amps, self.loc = slip_amps, locations
        self.pushing_fraction, self.pushing_wheels = pushing_fraction, pushing_wheels
        self.skid_mps, self.drift_fraction = skid_mps, drift_fraction
        self.base_std, self.max_std, self.max_unc = base_std, max_std, max_unc
        self.uncertainty = 0.0
        self.pushing = self.skidding = False

    def update(self, dt, states, omega, amps):
        n = min(len(states), len(self.loc))
        if n == 0 or dt <= 0:
            return
        vx, vy = [], []
        for i in range(n):
            speed, ang = states[i]
            rx, ry = self.loc[i]
            vx.append(speed * math.cos(ang) + omega * ry)
            vy.append(speed * math.sin(ang) - omega * rx)
        mx, my = sum(vx) / n, sum(vy) / n
        dev = max(math.hypot(vx[i] - mx, vy[i] - my) for i in range(n))
        self.skidding = dev > self.skid_mps
        limit = self.pushing_fraction * self.slip_amps
        self.pushing = sum(1 for a in amps[:n] if abs(a) >= limit) >= self.pushing_wheels
        dist = math.hypot(mx, my) * dt
        suspect = dist if (self.pushing or self.skidding) else self.drift_fraction * dist
        self.uncertainty = min(self.max_unc, self.uncertainty + suspect)

    def state_std(self):
        return min(self.max_std, math.hypot(self.base_std, self.uncertainty))

    def on_accepted(self, residual, vstd):
        k = gain(self.state_std(), vstd)
        self.uncertainty = min(self.max_unc, vstd + (1 - k) * abs(residual))

    def reset(self):
        self.uncertainty = 0.0
        self.pushing = self.skidding = False


class RuleSet:
    name = "base"
    reapply = False      # 2026: the same estimate was applied every loop until a new one arrived

    def __init__(self, vcfg):
        self.L, self.W = vcfg["field_length_m"], vcfg["field_width_m"]
        self.max_heading = vcfg["max_heading_error_deg"]

    def on_loop(self, dt, states, omega, amps):
        pass

    def on_reset(self):
        pass

    def state_std(self):
        return 0.1

    def sane(self, e):
        """Not a known-bad solve: used to measure residuals the same way for every rule set."""
        if abs(e["x"] - self.L / 2) < 0.05 and abs(e["y"] - self.W / 2) < 0.05 and abs(e["heading_deg"]) < 0.5:
            return False
        if not (-0.1 <= e["x"] <= self.L + 0.1 and -0.1 <= e["y"] <= self.W + 0.1):
            return False
        return e["gyro_deg"] is None or abs(wrap_deg(e["heading_deg"] - e["gyro_deg"])) <= self.max_heading

    def decide(self, e, residual):
        """Return (accepted, reason)."""
        raise NotImplementedError


class Rules2026(RuleSet):
    name = "2026"
    reapply = True

    def decide(self, e, residual):
        heading_ok = e["gyro_deg"] is None or abs(wrap_deg(e["heading_deg"] - e["gyro_deg"])) < self.max_heading
        spin_ok = e["omega"] < 3.0 or (e["tags"] or 0) > 1
        if heading_ok and spin_ok:
            return True, "ACCEPTED"
        return False, "HEADING_MISMATCH" if not heading_ok else "SPINNING"


class RulesSkeleton(RuleSet):
    name = "skeleton"
    single_cap = 1.0

    def decide(self, e, residual):
        tags = e["tags"] or 0
        if abs(e["x"] - self.L / 2) < 0.05 and abs(e["y"] - self.W / 2) < 0.05 and abs(e["heading_deg"]) < 0.5:
            return False, "FIELD_CENTER"
        if not (-0.1 <= e["x"] <= self.L + 0.1 and -0.1 <= e["y"] <= self.W + 0.1):
            return False, "OFF_FIELD"
        if e["gyro_deg"] is not None and abs(wrap_deg(e["heading_deg"] - e["gyro_deg"])) > self.max_heading:
            return False, "HEADING_MISMATCH"
        single = tags == 1
        if single and e["omega"] > 3.0:
            return False, "SPINNING"
        if (e["dist"] or 0) > 5.0:
            return False, "TOO_FAR"
        if not single:
            return True, "ACCEPTED"
        return self.single_tag(e, residual)

    def single_tag(self, e, residual):
        if residual <= self.single_cap:
            return True, "ACCEPTED"
        return False, "LARGE_CORRECTION"


class RulesPrototype(RulesSkeleton):
    name = "prototype"

    def __init__(self, vcfg, dcfg, agree_n=3, agree_m=0.3, window_s=1.0, skid_mps=1.0):
        super().__init__(vcfg)
        self.trust = OdometryTrust(dcfg["drive_slip_current_a"], [tuple(p) for p in dcfg["module_positions"]],
                                   skid_mps=skid_mps)
        self.agree_n, self.agree_m, self.window_s = agree_n, agree_m, window_s
        self.recent = []

    def on_loop(self, dt, states, omega, amps):
        self.trust.update(dt, states, omega, amps)

    def on_reset(self):
        self.trust.reset()
        self.recent.clear()

    def state_std(self):
        return self.trust.state_std()

    def single_tag(self, e, residual):
        t = e["t"]
        self.recent = [c for c in self.recent if t - c[0] <= self.window_s]
        self.recent.append((t, e["x"], e["y"]))
        agreeing = sum(1 for c in self.recent if math.hypot(c[1] - e["x"], c[2] - e["y"]) <= self.agree_m)
        if residual <= self.single_cap:
            return True, "ACCEPTED"
        if residual <= self.single_cap + self.trust.uncertainty:
            return True, "ACCEPTED_UNCERTAIN_ODOMETRY"
        if agreeing >= self.agree_n:
            return True, "ACCEPTED_RECOVERY"
        return False, "LARGE_CORRECTION"


def replay(ctx, rules, events=False, trace=None):
    log, vcfg, dcfg = ctx.log, ctx.robot["vision"], ctx.robot["drivetrain"]
    L, W = vcfg["field_length_m"], vcfg["field_width_m"]
    pose = log.out("Drive/Pose")
    speeds = log.out("Drive/MeasuredSpeeds")
    states = log.out("Drive/MeasuredStates")
    count = log.out("Vision/EstimateCount")
    omega_s = log.out("Vision/OmegaRadPerSec")
    amps = [log.series(dcfg["module_prefix"] + m + "/Drive/StatorCurrentAmps") for m in dcfg["modules"]]
    est = estimates(ctx)
    for e in est:
        e["omega"] = abs(omega_s.at(e["t"]) or 0.0)
    ei = 0
    auto_starts = {a for a, _ in ctx.auto_windows}
    win_starts = {a for a, _ in ctx.enabled_windows}

    sim = None
    stats = {"loops": 0, "off": 0, "max_off": 0.0, "jumps": 0, "reasons": Counter(),
             "residuals": [], "events": [], "pushing_loops": 0, "skid_loops": 0}
    pending = []  # (estimate, remaining applications) for the 2026 re-apply behaviour
    times, values = pose.times, pose.values
    for i in range(1, len(times)):
        t0, t1 = times[i - 1], times[i]
        p0, p1 = values[i - 1], values[i]
        if not ctx.is_enabled(t1):
            continue
        dt = t1 - t0
        start = next((a for a in win_starts if a <= t1 <= a + 0.1), None)
        if sim is None or start in auto_starts or dt > 0.5 and start is not None and sim is None:
            sim = [p1[0], p1[1]]
            rules.on_reset()
            pending = []
            continue
        if dt > 0.5:
            continue  # a disabled gap: the robot did not move, carry the pose across
        # odometry step: fused delta, unless the robot applied an estimate in the loop that produced
        # it. The 2026 code logged Drive/Pose from the state read BEFORE addVisionMeasurement, so a
        # correction applied in the loop logged at t0 first shows in the pose logged at t1.
        if (count.at(t0) or 0) > 0:
            sp = speeds.at(t0) or (0.0, 0.0, 0.0)
            c, s = math.cos(p0[2]), math.sin(p0[2])
            dx, dy = (sp[0] * c - sp[1] * s) * dt, (sp[0] * s + sp[1] * c) * dt
        else:
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        before = (sim[0], sim[1])
        sim[0] += dx
        sim[1] += dy
        sp1 = speeds.at(t1) or (0.0, 0.0, 0.0)
        rules.on_loop(dt, states.at(t1) or [], sp1[2], [a.at(t1) or 0.0 for a in amps])
        if getattr(rules, "trust", None) is not None:
            stats["pushing_loops"] += rules.trust.pushing
            stats["skid_loops"] += rules.trust.skidding

        # new estimates that arrived in (t0, t1]
        while ei < len(est) and est[ei]["t"] <= t1:
            e = est[ei]
            ei += 1
            if e["t"] <= t0:
                continue
            residual = math.hypot(e["x"] - sim[0], e["y"] - sim[1])
            if rules.sane(e):
                stats["residuals"].append(residual)
            ok, reason = rules.decide(e, residual)
            stats["reasons"][reason] += 1
            if ok:
                pending = [[e, e["loops"] if rules.reapply else 1]]
            if events and reason not in ("ACCEPTED", "FIELD_CENTER", "HEADING_MISMATCH", "SPINNING", "OFF_FIELD", "TOO_FAR"):
                unc = rules.trust.uncertainty if getattr(rules, "trust", None) is not None else 0.0
                stats["events"].append((t1, reason, residual, e, unc, (sim[0], sim[1])))
        for item in pending:
            e, n = item
            if n <= 0:
                continue
            vstd = vision_std(e["tags"] or 0, e["dist"] or 0.0)
            k = gain(rules.state_std(), vstd)
            residual = math.hypot(e["x"] - sim[0], e["y"] - sim[1])
            sim[0] += k * (e["x"] - sim[0])
            sim[1] += k * (e["y"] - sim[1])
            item[1] = n - 1
            if getattr(rules, "trust", None) is not None:
                rules.trust.on_accepted(residual, vstd)
        pending = [it for it in pending if it[1] > 0]

        if trace and trace[0] <= t1 <= trace[1]:
            print(f"      {t1:8.3f} fused ({p1[0]:6.2f},{p1[1]:6.2f}) sim ({sim[0]:6.2f},{sim[1]:6.2f}) step ({dx:+.3f},{dy:+.3f})"
                  f" {'speeds' if (count.at(t0) or 0) > 0 else 'fused '} n={count.at(t0)} std={rules.state_std():.2f}")
        stats["loops"] += 1
        off = max(0.0, -sim[0], sim[0] - L, -sim[1], sim[1] - W)
        if off > 0:
            stats["off"] += 1
            stats["max_off"] = max(stats["max_off"], off)
        if math.hypot(sim[0] - before[0], sim[1] - before[1]) > ctx.th.get("pose_jump_m", 0.5):
            stats["jumps"] += 1
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--robot", default=DEFAULT_ROBOT)
    ap.add_argument("--events", action="store_true", help="list what the prototype accepted beyond the cap, and why")
    ap.add_argument("--skid-mps", type=float, default=1.0, help="prototype: module velocity disagreement that counts as skidding (OdometryTrust default 1.0)")
    ap.add_argument("--trace", nargs=2, type=float, metavar=("T0", "T1"), help="print the prototype replay loop by loop between these times")
    a = ap.parse_args()
    robot = load_robot(a.robot)
    header = f"{'log':34} {'rules':9} {'off-field':>9} {'max off':>8} {'jumps':>5} {'resid p50':>9} {'p90':>6} {'>1 m':>5} {'accepted':>8}  accepted by reason / rejected"
    print(header)
    for path in a.logs:
        ctx = Context(Log(path), robot)
        if not ctx.enabled_windows:
            print(f"{os.path.basename(path):34} (never enabled)")
            continue
        name = os.path.basename(path).replace("akit_", "").replace(".wpilog", "")[:34]
        for rules in (Rules2026(robot["vision"]), RulesSkeleton(robot["vision"]),
                      RulesPrototype(robot["vision"], robot["drivetrain"], skid_mps=a.skid_mps)):
            s = replay(ctx, rules, events=a.events, trace=a.trace if rules.name == "prototype" else None)
            res = s["residuals"]
            acc = {k: v for k, v in s["reasons"].items() if k.startswith("ACCEPTED")}
            rej = {k: v for k, v in s["reasons"].items() if not k.startswith("ACCEPTED")}
            n_acc = sum(acc.values())
            fmt = lambda d: ", ".join(f"{k.replace('ACCEPTED_', '').lower()} {v}" for k, v in sorted(d.items()))
            print(f"{name:34} {rules.name:9} {100 * s['off'] / max(1, s['loops']):8.1f}% {s['max_off']:7.1f}m {s['jumps']:5d} "
                  f"{pct(res, .5) or 0:8.2f}m {pct(res, .9) or 0:5.1f}m {100 * sum(1 for r in res if r > 1) / max(1, len(res)):4.0f}% "
                  f"{n_acc:8d}  {fmt(acc)} / {fmt(rej)}")
            if a.events and rules.name == "prototype":
                print(f"    pushing {s['pushing_loops']} loops, skidding {s['skid_loops']} loops (of {s['loops']})")
                for t, reason, residual, e, unc, sim in s["events"]:
                    print(f"    {t:7.1f}s {reason:28} residual {residual:5.1f} m  uncertainty {unc:5.1f} m  pose ({sim[0]:5.1f}, {sim[1]:5.1f})"
                          f"  tags {e['tags']:.0f} at {e['dist']:.1f} m -> ({e['x']:.1f}, {e['y']:.1f})")
    print("\noff-field: share of enabled loops the replayed pose was outside the field; max off: how far.")
    print("resid: distance from the replayed pose to each sane estimate when it arrived (p50/p90, and share over 1 m).")


if __name__ == "__main__":
    main()
