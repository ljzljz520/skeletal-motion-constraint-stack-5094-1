import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from acs.app import RigApp, _poses_close
from acs.constraints import (
    CopyLocation, CopyRotation, LimitDistance, LimitRotation, TrackTo,
)
from acs.evaluator import ConstraintStack, fingerprint_worlds
from acs.flipbook import (
    ANIMATION_CARDS, GROUP_CARD, LOBBY, FAMILY,
    build_flipbook, default_permissions, permissions_animation_revoked,
    record_flipbook,
)
from acs.math3d import Quat, Transform, Vec3
from acs.reference import reference_evaluate
from acs.skeleton import Skeleton


class TestMath(unittest.TestCase):
    def test_rotation_basis(self):
        q = Quat.from_axis_angle(Vec3(0, 0, 1), math.pi / 2)
        v = q.rotate(Vec3(1, 0, 0))
        self.assertAlmostEqual(v.x, 0.0, places=9)
        self.assertAlmostEqual(v.y, 1.0, places=9)

    def test_shortest_arc_small_angle(self):
        # Regression: tiny angles must not collapse to identity.
        for deg in (0.001, 0.01, 0.17):
            a = Vec3(1, 0, 0)
            ang = math.radians(deg)
            b = Vec3(math.cos(ang), math.sin(ang), 0)
            got = Quat.shortest_arc(a, b).rotate(a)
            self.assertLess((got - b).length(), 1e-8)

    def test_shortest_arc_180(self):
        got = Quat.shortest_arc(Vec3(1, 0, 0), Vec3(-1, 0, 0)).rotate(Vec3(1, 0, 0))
        self.assertLess((got - Vec3(-1, 0, 0)).length(), 1e-8)

    def test_slerp_endpoints(self):
        q0 = Quat.identity()
        q1 = Quat.from_euler(0.0, 0.0, 1.0)
        self.assertEqual(q0.slerp(q1, 0.0).to_tuple(), q0.to_tuple())
        end = q0.slerp(q1, 1.0)
        self.assertAlmostEqual(end.w, q1.w, places=9)
        self.assertAlmostEqual(end.z, q1.z, places=9)


class TestSkeletonFK(unittest.TestCase):
    def test_rest_chain(self):
        skel = Skeleton.paper_three_joints()
        w = skel.world_poses()
        self.assertAlmostEqual(w["paper_root"].p.y, 0.0)
        self.assertAlmostEqual(w["paper_head"].p.y, 1.0)
        self.assertAlmostEqual(w["paper_ribbon"].p.y, 2.0)

    def test_local_write_propagates(self):
        skel = Skeleton.paper_three_joints()
        skel.set_local(
            "paper_head",
            Transform(Vec3(0, 1, 0), Quat.from_euler(0, 0, math.pi / 2)),
        )
        w = skel.world_poses()
        # +Z +90deg maps the child's +Y offset to -X
        self.assertAlmostEqual(w["paper_ribbon"].p.x, -1.0, places=8)
        self.assertAlmostEqual(w["paper_ribbon"].p.y, 1.0, places=8)


class TestCycleDetection(unittest.TestCase):
    def test_mutual_aim_ring_located_before_writes(self):
        app = RigApp()
        app.load_scenario("mutual_aim")
        app.set_mode("strict")
        report = app.evaluate()
        self.assertFalse(report.ok)
        self.assertTrue(report.cycles)
        self.assertEqual(report.calls, [])  # nothing was written
        self.assertIn("paper_head", report.cycles[0])
        self.assertIn("paper_ribbon", report.cycles[0])

    def test_acyclic_mixed_scenario(self):
        app = RigApp()
        app.set_mode("strict")
        report = app.evaluate()
        self.assertTrue(report.ok)
        self.assertEqual(report.cycles, [])
        self.assertEqual(len(report.calls), 6)


class TestSoftBreak(unittest.TestCase):
    def test_soft_constraint_disconnect_linearises_ring(self):
        app = RigApp()
        app.load_scenario("mutual_aim_soft")
        app.set_mode("soft")
        report = app.evaluate()
        self.assertTrue(report.ok)
        self.assertEqual(
            [d["constraint"] for d in report.disconnected],
            ["ribbon_track_head"],
        )
        self.assertEqual(report.write_order, ["head_track_ribbon"])

    def test_hard_only_ring_cannot_be_broken(self):
        app = RigApp()
        app.load_scenario("mutual_aim")
        app.set_mode("soft")
        report = app.evaluate()
        self.assertFalse(report.ok)
        self.assertTrue(report.infeasibility)


class TestIterativeSolver(unittest.TestCase):
    def test_damped_ring_converges_with_evidence(self):
        app = RigApp()
        app.load_scenario("mutual_aim_damped")
        report = app.stack.evaluate(
            mode="iterative", tolerance=1e-6, max_iterations=64,
        )
        self.assertTrue(report.feasible)
        self.assertGreater(report.iterations, 1)
        self.assertLessEqual(report.final_max_residual, 1e-6)
        # monotone non-increasing residual history
        for a, b in zip(report.residual_history, report.residual_history[1:]):
            self.assertLessEqual(b, a + 1e-12)

    def test_contradictory_constraints_infeasible(self):
        app = RigApp()
        app.load_scenario("same_bone")
        app.stack.add(CopyLocation(
            name="ribbon_glue", owner="paper_ribbon",
            target="paper_head", influence=1.0,
        ))
        app.stack.add(LimitDistance(
            name="band_far", owner="paper_ribbon", target="paper_head",
            min_dist=2.0, max_dist=2.0, influence=1.0,
        ))
        report = app.stack.evaluate(
            mode="iterative", tolerance=1e-8, max_iterations=30,
        )
        self.assertFalse(report.feasible)
        self.assertIsNotNone(report.infeasibility)
        self.assertGreaterEqual(report.final_max_residual, 1.9)
        self.assertEqual(report.infeasibility["worst_constraint"], "ribbon_glue")


class TestSameBoneContention(unittest.TestCase):
    def test_swap_changes_write_order_and_poses(self):
        app = RigApp()
        app.load_scenario("same_bone")
        app.set_mode("strict")
        app.timeline.apply_frame(2)
        # give the ribbon its own twist so root and ribbon are distinct
        # sources; mark direction as drag so evaluate keeps this input
        rib = app.skeleton.bones["paper_ribbon"]
        app.skeleton.set_local(
            "paper_ribbon",
            Transform(rib.local.p, Quat.from_euler(0.0, 0.0, 0.6)),
        )
        app.timeline.last_direction = "drag"
        r1 = app.evaluate()
        first1 = r1.calls[0].name
        app.stack.swap("head_copy_root", "head_copy_ribbon_soft")
        r2 = app.evaluate()
        first2 = r2.calls[0].name
        self.assertNotEqual(first1, first2)
        self.assertEqual(r1.calls[0].name, "head_copy_root")
        self.assertEqual(r2.calls[0].name, "head_copy_ribbon_soft")
        # re-ordering changes the final owner pose because priority flipped
        self.assertNotEqual(
            r1.final_world_poses["paper_head"],
            r2.final_world_poses["paper_head"],
        )

    def test_soft_mode_keeps_first_writer(self):
        app = RigApp()
        app.load_scenario("same_bone")
        app.set_mode("soft")
        report = app.evaluate()
        names = {d["constraint"] for d in report.disconnected}
        self.assertIn("head_copy_ribbon_soft", names)
        self.assertIn("head_copy_root", report.write_order)


class TestCacheAudit(unittest.TestCase):
    def test_reverse_scrub_does_not_reuse_cache(self):
        app = RigApp()
        app.load_scenario("same_bone")
        app.set_mode("strict")
        app.timeline.apply_frame(3)
        r3 = app.evaluate()
        # remember the frame-3 head input the cache was built from
        head_input_3 = app.timeline.get(3).locals["paper_head"].q.to_tuple()
        app.timeline.apply_frame(2)
        r2 = app.evaluate(direction="reverse")
        self.assertEqual(r2.scrub_direction, "reverse")
        self.assertNotEqual(r2.input_fingerprint, r3.input_fingerprint)
        self.assertEqual(r2.cache_event, "miss")
        # the frame-2 head input genuinely differs from the frame-3 one,
        # proving the reverse read was rebuilt rather than reused
        head_input_2 = app.timeline.get(2).locals["paper_head"].q.to_tuple()
        self.assertNotEqual(head_input_2, head_input_3)
        # and the audit trail records a fresh miss for this fingerprint
        audit_fps = {a["fingerprint"] for a in app.stack.cache_audit
                     if a["event"] == "miss"}
        self.assertIn(r2.input_fingerprint, audit_fps)

    def test_cache_hit_matches_fresh_recompute(self):
        app = RigApp()
        app.load_scenario("same_bone")
        app.set_mode("strict")
        app.timeline.apply_frame(2)
        first = app.evaluate()
        app.timeline.apply_frame(3)
        app.evaluate()
        app.timeline.apply_frame(2)
        hit = app.evaluate(direction="forward")
        self.assertEqual(hit.cache_event, "hit")
        fresh = app.re_evaluate_no_cache()
        self.assertEqual(fresh.cache_event, "miss")
        self.assertEqual(hit.final_world_poses, fresh.final_world_poses)
        self.assertEqual(hit.write_order, fresh.write_order)

    def test_stack_edit_invalidates_cache(self):
        app = RigApp()
        app.set_mode("strict")
        app.timeline.apply_frame(1)
        app.evaluate()
        app.stack.move("ribbon_track_head", 0)
        report = app.evaluate()
        self.assertEqual(report.cache_event, "miss")


class TestReferenceOracle(unittest.TestCase):
    def _run(self, mode, frame=2):
        app = RigApp()
        app.timeline.apply_frame(frame)
        app.set_mode(mode)
        report = app.evaluate()
        ref = app.reference_check()
        return app, report, ref

    def test_strict_matches_oracle(self):
        _, report, ref = self._run("strict")
        self.assertTrue(ref["matches_evaluator"])
        self.assertEqual(ref["write_order"], report.write_order)
        for rc, ec in zip(ref["calls"], report.calls):
            self.assertEqual(rc["name"], ec.name)
            self.assertTrue(_poses_close(rc["written_pose"],
                                         ec.written_world_pose))

    def test_soft_matches_oracle_with_disconnects(self):
        _, report, ref = self._run("soft")
        self.assertTrue(ref["matches_evaluator"])
        self.assertEqual(
            len(ref["calls"]),
            len(report.calls),
        )

    def test_oracle_independently_locates_ring(self):
        app = RigApp()
        app.load_scenario("mutual_aim")
        app.set_mode("strict")
        app.evaluate()
        ref = app.reference_check()
        self.assertFalse(ref["feasible"])
        self.assertTrue(ref["cycles"])
        self.assertTrue(ref["matches_evaluator"])

    def test_oracle_matches_after_interactive_drag(self):
        app = RigApp()
        app.timeline.apply_frame(1)
        app.set_mode("strict")
        app.nudge_head(0.3, 0.1)
        ref = app.reference_check()
        self.assertTrue(ref["matches_evaluator"])
        self.assertEqual(ref["write_order"], app.last_report.write_order)

    def test_oracle_ignores_soft_disconnected_ring(self):
        # Regression: the oracle must build its ring graph from the constraints
        # that actually run. If it re-scans the full list it resurrects the ring
        # the soft mode just broke and falsely reports infeasibility.
        app = RigApp()
        app.load_scenario("mutual_aim_soft")
        app.set_mode("soft")
        app.timeline.apply_frame(2)
        report = app.evaluate()
        self.assertTrue(report.ok)
        self.assertEqual(report.cycles, [])
        ref = app.reference_check()
        self.assertTrue(ref["feasible"])
        self.assertEqual(ref["cycles"], [])
        self.assertTrue(ref["matches_evaluator"])
        self.assertEqual(ref["write_order"], report.write_order)


class TestModeCacheIsolation(unittest.TestCase):
    def test_mode_switch_is_not_served_from_cache(self):
        app = RigApp()
        app.load_scenario("mutual_aim_soft")
        app.set_mode("strict")
        strict = app.evaluate()
        self.assertFalse(strict.ok)
        self.assertEqual(strict.cache_event, "miss")
        app.set_mode("soft")
        soft = app.evaluate()
        self.assertTrue(soft.ok)
        self.assertEqual(soft.cache_event, "miss")
        self.assertTrue(soft.disconnected)

    def test_same_input_hit_after_repeat_evaluation(self):
        app = RigApp()
        app.set_mode("strict")
        app.timeline.apply_frame(2)
        first = app.evaluate()
        second = app.evaluate()
        self.assertEqual(first.cache_event, "miss")
        self.assertEqual(second.cache_event, "hit")
        self.assertEqual(first.final_world_poses, second.final_world_poses)


class TestRenderer(unittest.TestCase):
    def test_svg_contains_all_three_joints(self):
        app = RigApp()
        app.timeline.apply_frame(1)
        app.evaluate()
        svg = app.render_svg(title="t")
        self.assertTrue(svg.startswith("<svg"))
        for label in ("纸关节·根", "纸关节·头部", "纸关节·饰带"):
            self.assertIn(label, svg)

    def test_step_snapshots_cover_each_write(self):
        app = RigApp()
        app.set_mode("strict")
        app.timeline.apply_frame(2)
        report = app.evaluate()
        self.assertEqual(
            [s["name"] for s in app.last_step_snapshots],
            report.write_order,
        )
        for snap in app.last_step_snapshots:
            self.assertEqual(set(snap["worlds"]), set(app.skeleton.bones))


class TestViewpoint(unittest.TestCase):
    def test_restore_recovers_camera_exactly(self):
        app = RigApp()
        app.timeline.apply_frame(2)
        app.evaluate()
        app.save_viewpoint("paper_observation")
        app.orbit_camera(0.7, -0.4)
        app.zoom_camera(1.6)
        restored = app.restore_viewpoint("paper_observation")
        self.assertEqual(restored.to_dict(),
                         app.book.presets["paper_observation"])

    def test_same_viewpoint_after_parameter_change(self):
        app = RigApp()
        app.timeline.apply_frame(2)
        app.set_mode("soft")
        app.evaluate()
        before = app.camera.to_dict()
        app.set_influence("head_swing_copy", 0.95)
        app.evaluate()
        self.assertEqual(app.camera.to_dict(), before)


class TestFlipbook(unittest.TestCase):
    def _app(self):
        app = RigApp()
        app.load_scenario("mixed")
        app.set_mode("strict")
        return app

    def test_group_card_shares_one_puppet_for_two_faces(self):
        result = build_flipbook(self._app())
        group = next(c for c in result.cards if c.frame_id == GROUP_CARD)
        self.assertEqual(sorted(group.faces), ["face_alpha", "face_beta"])
        # a single shared skeleton pose carries both faces
        self.assertEqual(set(group.skeleton_worlds), {"paper_root",
                                                       "paper_head",
                                                       "paper_ribbon"})

    def test_alpha_leaks_only_via_backprint_on_public_clip(self):
        result = build_flipbook(self._app())
        alpha_anim = next(t for t in result.takedowns
                          if t.face == "face_alpha"
                          and t.product == "public_animation")
        # card 3's reverse overlaps both neighbours under fast flipping, so
        # the leak shows across cards 2-4, but the source is card 3
        self.assertEqual(alpha_anim.exposed_cards, [2, 3, 4])
        # backprint-only leak -> single-card reshoot, not a cut
        self.assertEqual(alpha_anim.action, "reshoot_one_card")
        self.assertEqual(alpha_anim.touched_cards, [3])
        # the run itself is kept contiguous
        self.assertEqual(result.public_clip()["gif_frames"],
                         list(ANIMATION_CARDS))

    def test_private_album_keeps_both_faces(self):
        result = build_flipbook(self._app())
        album = result.private_album()
        self.assertEqual(album["cards"], [1, 2, 3, 4])
        self.assertEqual(sorted(album["visible_faces"]),
                         ["face_alpha", "face_beta"])
        self.assertEqual(album["withdrawn_faces"], [])

    def test_public_still_erases_uncovered_alpha(self):
        result = build_flipbook(self._app())
        still = result.public_still()
        self.assertEqual(still["cards"], [GROUP_CARD])
        self.assertEqual(still["visible_faces"], ["face_beta"])
        self.assertEqual(still["withdrawn_faces"], ["face_alpha"])

    def test_public_clip_redacts_alpha_and_keeps_beta(self):
        result = build_flipbook(self._app())
        clip = result.public_clip()
        self.assertEqual(clip["visible_faces"], ["face_beta"])
        self.assertEqual(clip["withdrawn_faces"], ["face_alpha"])
        self.assertEqual(clip["reshot_cards"], [3])

    def test_still_and_animation_permissions_are_independent(self):
        # Revoking only the contiguous (animation) grant removes face_beta
        # from the public clip while the public still keeps it.
        app = self._app()
        result = build_flipbook(app,
                                permissions=permissions_animation_revoked())
        self.assertEqual(result.public_still()["visible_faces"], ["face_beta"])
        self.assertEqual(result.public_clip()["visible_faces"], [])
        self.assertIn("face_beta", result.public_clip()["withdrawn_faces"])

    def test_permission_signed_before_handoff(self):
        perms = default_permissions()
        self.assertTrue(all(p.signed for p in perms.values()))
        self.assertIn(FAMILY, perms["甲家"].still_audiences)
        self.assertNotIn(LOBBY, perms["甲家"].still_audiences)

    def test_slow_flip_does_not_leak_backprint(self):
        app = self._app()
        slow = build_flipbook(app, fast=False)
        self.assertNotIn("face_alpha", slow.public_clip()["withdrawn_faces"])
        self.assertEqual(slow.public_clip()["reshot_cards"], [])
        fast = build_flipbook(app, fast=True)
        self.assertIn("face_alpha", fast.public_clip()["withdrawn_faces"])
        self.assertEqual(fast.public_clip()["reshot_cards"], [3])

    def test_recording_includes_private_and_public_flips(self):
        rec = record_flipbook(self._app())
        self.assertEqual(rec["private_album"]["audience"], FAMILY)
        self.assertEqual(rec["public_clip"]["audience"], LOBBY)
        self.assertIn("public_still", rec)
        self.assertEqual(len(rec["faces_by_card"]), 4)
        self.assertTrue(any(t["action"] == "reshoot_one_card"
                            for t in rec["takedowns"]))


class TestSingleInputChange(unittest.TestCase):
    def test_only_head_input_changes_between_demo_frames(self):
        app = RigApp()
        app.set_mode("strict")
        app.timeline.apply_frame(1)
        r1 = app.evaluate()
        app.timeline.apply_frame(2)
        r2 = app.evaluate()
        # write order stays; input fingerprints differ; root/ribbon inputs same
        self.assertEqual(r1.write_order, r2.write_order)
        self.assertNotEqual(r1.input_fingerprint, r2.input_fingerprint)
        f1 = app.timeline.get(1).locals
        f2 = app.timeline.get(2).locals
        self.assertEqual(set(f2) - set(f1), {"paper_head"})

    def test_head_drag_changes_input_then_evaluates(self):
        app = RigApp()
        app.timeline.apply_frame(1)
        before = app.skeleton.bones["paper_head"].local.q.to_tuple()
        app.nudge_head(0.2, 0.0)
        after = app.skeleton.bones["paper_head"].local.q.to_tuple()
        self.assertNotEqual(before, after)
        self.assertEqual(app.last_report.scrub_direction, "drag")


if __name__ == "__main__":
    unittest.main(verbosity=2)
