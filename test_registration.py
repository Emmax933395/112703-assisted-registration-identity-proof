"""登记生效判定与双视图的规则测试，全部使用合成数据。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from registration import (
    Evidence,
    build_sessions,
    confirmed_items,
    effective_items,
    evaluate,
    handoffs,
    identity_basis,
    identity_basis_ids,
    qualified_identity_basis,
    resident_view,
    security_view,
    summary,
)
from records_view import load_sources

RECORDS = Path(__file__).with_name("records")


def case(people=(), assistance=(), requests=()):
    return {
        "people": list(people),
        "assistance": list(assistance),
        "requests": list(requests),
    }


IDENTITY_P = {"id": "id-p", "person": "p", "proof": "front_desk",
              "identity_match": True, "scope": ["identity"]}
GRANT_H = {"id": "g1", "person": "p", "helper": "h",
           "can_submit": ["contact-A", "contact-B"],
           "can_confirm": ["contact-A"], "until": 30}
DESK_P = {"id": "desk1", "desk": "D1", "session": "s1", "person": "p", "at": 1}


class BundledScenarioTests(unittest.TestCase):
    """records/ 中既定合成场景的核对结论。"""

    def setUp(self):
        self.sources = load_sources(RECORDS)
        self.report = evaluate(self.sources)

    def test_identity_basis_is_scoped_evidence(self):
        basis = identity_basis(self.sources)
        self.assertEqual(set(basis), {"resident-w", "resident-z"})
        # Evidence 既可以按记录对象取值，也可以直接与 id 列表比较。
        self.assertEqual(basis["resident-w"], ["id-w"])
        self.assertEqual(basis["resident-z"], ["id-z"])
        self.assertEqual(identity_basis_ids(self.sources, "resident-w"), ["id-w"])
        row = basis["resident-w"][0]
        self.assertTrue(row["identity_match"])
        self.assertEqual(row["scope"], ["identity"])

    def test_scope_qualification_distinguishes_unnoted_scope(self):
        # 宽口径：identity_match 是来源明确给出的独立事实，z 仍有身份依据。
        self.assertEqual(identity_basis_ids(self.sources, "resident-z"), ["id-z"])
        self.assertTrue(evaluate(self.sources, person="resident-z")["identity_verified"])
        # 严格范围口径：只有 w 的依据明确注明了 identity 用途。
        self.assertEqual(
            [r["id"] for r in qualified_identity_basis(self.sources, "resident-w")],
            ["id-w"])
        self.assertEqual(qualified_identity_basis(self.sources, "resident-z"), [])
        z_report = evaluate(self.sources, person="resident-z")
        self.assertFalse(z_report["identity_scope_complete"])
        self.assertTrue(
            evaluate(self.sources, person="resident-w")["identity_scope_complete"])

    def test_only_contact_a_is_effective_for_w(self):
        self.assertEqual(effective_items(self.sources, "resident-w"), ["contact-A"])
        self.assertEqual(effective_items(self.sources), {
            "resident-w": ["contact-A"],
            "resident-z": [],
        })

    def test_contact_a_evidence_and_actual_confirmer(self):
        item = self.report["persons"]["resident-w"]["items"]["contact-A"]
        self.assertTrue(item["effective"])
        self.assertEqual(item["actual_confirmer"], "resident-w")
        self.assertEqual(item["confirmed_at"], 40)
        # 独立分项事实 + 本人确认事件都在证据链中。
        self.assertEqual(item["evidence"], ["item-w", "change-a"])
        # 身份证据 id-w 只用于“是谁”，不得充当 contact-A 的确认证据。
        self.assertNotIn("id-w", item["evidence"])

    def test_contact_b_is_submission_only_not_consent(self):
        item = self.report["persons"]["resident-w"]["items"]["contact-B"]
        self.assertFalse(item["effective"])
        self.assertFalse(item["confirmation_found"])
        self.assertIsNone(item["actual_confirmer"])
        audit = item["events"][0]
        self.assertEqual(audit["record_id"], "change-b")
        self.assertEqual(audit["submitter"], "vol-a")
        self.assertIsNone(audit["actual_confirmer"])
        self.assertFalse(audit["valid_confirmation"])
        self.assertIn("missing_confirmation", audit["reasons"])
        # B 不在 as-1 的 can_confirm 内：即使把该递交视作代确认，也属越权。
        self.assertIn("outside_confirm_scope", audit["reasons"])
        # vol-a 递交 B 在 can_submit 范围内、时刻 42 授权尚未撤回，
        # 所以录入本身成立——但递交不等于确认。
        self.assertTrue(audit["submission"]["authorized"])
        self.assertEqual(audit["submission"]["grant_id"], "as-1")

    def test_assistance_withdrawal_is_effective_at_43(self):
        grants = {g["id"]: g for g in self.report["persons"]["resident-w"]["assistance"]}
        self.assertEqual(grants["as-1"]["status"], "withdrawn")
        self.assertEqual(grants["as-1"]["withdrawn_effective"], 43)
        self.assertEqual(grants["as-1"]["withdrawal_ids"], ["withdraw-1"])

    def test_desk_handoff_closes_visit_w_session(self):
        sessions = self.report["sessions"]
        self.assertEqual(sessions["visit-w"]["person"], "resident-w")
        self.assertEqual(sessions["visit-w"]["closed_at"], 45)
        self.assertEqual(sessions["visit-w"]["closed_by"], "swap-desk")
        self.assertEqual(sessions["visit-z"]["person"], "resident-z")
        self.assertIsNone(sessions["visit-z"]["closed_at"])
        swaps = handoffs(self.sources)
        self.assertEqual([r["id"] for r in swaps], ["swap-desk"])

    def test_pending_b_does_not_transfer_to_z(self):
        z = self.report["persons"]["resident-z"]
        self.assertEqual(z["effective_items"], [])
        self.assertEqual(list(z["items"]), [])
        # 待办 B 仍挂在 w 名下，且被标记为可重新办理。
        b = self.report["persons"]["resident-w"]["items"]["contact-B"]
        self.assertTrue(b["can_redo"])

    def test_summary_shape(self):
        compact = summary(self.sources)
        self.assertEqual(compact["identity_basis"]["resident-w"], ["id-w"])
        self.assertEqual(compact["effective_items"]["resident-w"], ["contact-A"])
        self.assertEqual(compact["pending_items"]["resident-w"], ["contact-B"])
        self.assertEqual(compact["as_of"], 50)


class ResidentViewPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.sources = load_sources(RECORDS)

    def test_resident_view_only_contains_own_matters(self):
        view = resident_view(self.sources, "resident-w")
        text = json.dumps(view, ensure_ascii=False)
        self.assertIn("contact-A", text)
        self.assertIn("contact-B", text)
        self.assertNotIn("resident-z", text)
        # 居民视图不暴露安全审计字段。
        self.assertNotIn("timeline", view)
        self.assertNotIn("evidence", view["items"][0] if view["items"] else {})
        for item in view["items"]:
            self.assertEqual(set(item), {
                "item", "status", "status_zh", "effective", "can_redo",
                "missing_proof", "missing_proofs",
            })

    def test_resident_z_sees_no_inherited_items(self):
        view = resident_view(self.sources, resident="resident-z")
        self.assertEqual(view["items"], [])
        self.assertEqual(view["effective_items"], [])
        self.assertTrue(view["identity_verified"])
        text = json.dumps(view, ensure_ascii=False)
        self.assertNotIn("resident-w", text)
        self.assertNotIn("contact-B", text)

    def test_unknown_resident_is_rejected(self):
        with self.assertRaises(KeyError):
            resident_view(self.sources, "nobody")
        with self.assertRaises(ValueError):
            resident_view(self.sources)

    def test_security_view_contains_all_persons_and_audit(self):
        view = security_view(self.sources)
        self.assertEqual(set(view["persons"]), {"resident-w", "resident-z"})
        w = security_view(self.sources, person="resident-w")
        self.assertEqual(w["person"], "resident-w")
        self.assertIn("timeline", w)


class ProxyAndScopeRuleTests(unittest.TestCase):
    def test_proxy_confirmation_inside_can_confirm_is_effective(self):
        sources = case(
            people=[IDENTITY_P],
            assistance=[GRANT_H],
            requests=[DESK_P, {
                "id": "ev1", "subject": "p", "item": "contact-A",
                "submitted_by": "h", "confirmed_by": "h",
                "session": "s1", "at": 10,
            }],
        )
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertTrue(result["effective"])
        self.assertEqual(result["actual_confirmer"], "h")
        audit = result["events"][0]["confirmation"]
        self.assertTrue(audit["valid"])
        self.assertEqual(audit["kind"], "proxy")
        self.assertEqual(audit["grant_id"], "g1")

    def test_proxy_confirmation_outside_can_confirm_is_denied(self):
        sources = case(
            people=[IDENTITY_P],
            assistance=[GRANT_H],  # B 可递交但不可代确认
            requests=[DESK_P, {
                "id": "ev1", "subject": "p", "item": "contact-B",
                "submitted_by": "h", "confirmed_by": "h",
                "session": "s1", "at": 10,
            }],
        )
        result = evaluate(sources, person="p")["items"]["contact-B"]
        self.assertFalse(result["effective"])
        reasons = result["events"][0]["reasons"]
        self.assertIn("outside_confirm_scope", reasons)
        # 递交本身仍在 can_submit 范围内。
        self.assertTrue(result["events"][0]["submission"]["authorized"])

    def test_unrelated_helper_has_no_authority(self):
        sources = case(
            people=[IDENTITY_P],
            requests=[DESK_P, {
                "id": "ev1", "subject": "p", "item": "contact-A",
                "submitted_by": "x", "confirmed_by": "x",
                "session": "s1", "at": 10,
            }],
        )
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertFalse(result["effective"])
        self.assertIn("no_assistance_grant", result["events"][0]["reasons"])
        self.assertFalse(result["events"][0]["submission"]["authorized"])

    def test_withdrawal_timing(self):
        def sources_for(at):
            return case(
                people=[IDENTITY_P],
                assistance=[GRANT_H, {"id": "wd", "for": "g1", "effective": 12}],
                requests=[DESK_P, {
                    "id": "ev1", "subject": "p", "item": "contact-A",
                    "submitted_by": "h", "confirmed_by": "h",
                    "session": "s1", "at": at,
                }],
            )
        before = evaluate(sources_for(11), person="p")["items"]["contact-A"]
        after = evaluate(sources_for(12), person="p")["items"]["contact-A"]
        self.assertTrue(before["effective"])
        self.assertFalse(after["effective"])
        self.assertIn("grant_withdrawn", after["events"][0]["reasons"])

    def test_expired_grant_denies_proxy_confirmation(self):
        sources = case(
            people=[IDENTITY_P],
            assistance=[GRANT_H],
            requests=[DESK_P, {
                "id": "ev1", "subject": "p", "item": "contact-A",
                "confirmed_by": "h", "session": "s1", "at": 31,
            }],
        )
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertFalse(result["effective"])
        self.assertIn("grant_expired", result["events"][0]["reasons"])

    def test_prior_valid_proxy_confirmation_survives_later_withdrawal(self):
        sources = case(
            people=[IDENTITY_P],
            assistance=[GRANT_H, {"id": "wd", "for": "g1", "effective": 15}],
            requests=[DESK_P, {
                "id": "ev1", "subject": "p", "item": "contact-A",
                "confirmed_by": "h", "session": "s1", "at": 10,
            }],
        )
        result = evaluate(sources, at=30, person="p")["items"]["contact-A"]
        self.assertTrue(result["effective"])
        grant = evaluate(sources, at=30, person="p")["assistance"][0]
        self.assertEqual(grant["status"], "withdrawn")


class DeviceHandoffTests(unittest.TestCase):
    def _sources(self, event):
        return case(
            people=[IDENTITY_P, {"id": "id-q", "person": "q",
                                 "identity_match": True, "proof": "front_desk"}],
            assistance=[GRANT_H],
            requests=[
                DESK_P,
                {"id": "swap", "desk": "D1", "from": "p", "to": "q",
                 "session": "s2", "at": 20},
                event,
            ],
        )

    def test_late_confirmation_in_closed_session_is_rejected(self):
        sources = self._sources({
            "id": "late", "subject": "p", "item": "contact-A",
            "confirmed_by": "p", "session": "s1", "at": 25,
        })
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertFalse(result["effective"])
        self.assertIn("session_closed", result["events"][0]["reasons"])
        self.assertTrue(result["handoff_interrupted"])

    def test_confirmation_using_next_person_session_is_rejected(self):
        sources = self._sources({
            "id": "cross", "subject": "p", "item": "contact-A",
            "confirmed_by": "p", "session": "s2", "at": 21,
        })
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertFalse(result["effective"])
        self.assertIn("session_person_mismatch", result["events"][0]["reasons"])

    def test_next_resident_does_not_inherit_pending_items(self):
        sources = self._sources({
            "id": "draft", "subject": "p", "item": "contact-B",
            "submitted_by": "h", "session": "s1", "at": 10,
        })
        report = evaluate(sources)
        self.assertEqual(list(report["persons"]["q"]["items"]), [])
        self.assertEqual(effective_items(sources, "q"), [])
        q_view = json.dumps(resident_view(sources, "q"), ensure_ascii=False)
        self.assertNotIn("contact-B", q_view)

    def test_missing_session_is_unverified_but_explicit_confirmation_counts(self):
        sources = case(
            people=[IDENTITY_P],
            requests=[{"id": "ev1", "subject": "p", "item": "contact-A",
                       "confirmed_by": "p", "at": 10}],
        )
        result = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertTrue(result["effective"])
        self.assertEqual(result["events"][0]["confirmation"]["session_state"], "unverified")


class RetentionAndIndependenceTests(unittest.TestCase):
    def test_other_confirmed_items_retained_after_change(self):
        sources = case(
            people=[
                IDENTITY_P,
                {"id": "fact-a", "person": "p", "scope": ["contact-A"],
                 "item_confirmed": True},
                {"id": "fact-b", "person": "p", "scope": ["contact-B"],
                 "item_confirmed": True},
            ],
            assistance=[{"id": "g1", "person": "p", "helper": "h",
                         "can_submit": ["contact-A"], "can_confirm": [], "until": 99},
                        {"id": "wd", "for": "g1", "effective": 12}],
            requests=[
                DESK_P,
                # A 的换号新变更只有协助递交、尚未确认。
                {"id": "change-a2", "subject": "p", "item": "contact-A",
                 "submitted_by": "h", "session": "s1", "at": 20},
            ],
        )
        report = evaluate(sources, at=30, person="p")
        items = report["items"]
        # B 与本次变更/撤回无关，已确认，继续保留生效。
        self.assertTrue(items["contact-B"]["effective"])
        self.assertEqual(items["contact-B"]["status"], "effective")
        # A 保留先前确认，同时明确挂着待确认的新变更，可重新办理。
        self.assertTrue(items["contact-A"]["effective"])
        self.assertTrue(items["contact-A"]["pending"])
        self.assertEqual(items["contact-A"]["status"], "effective_pending_change")
        self.assertIn("contact-B", effective_items(sources, "p"))

    def test_identity_and_item_facts_are_independent(self):
        # 只有身份事实：不产生任何登记项。
        only_identity = case(people=[IDENTITY_P])
        self.assertEqual(collect_items_safe(only_identity, "p"), [])
        self.assertTrue(identity_basis(only_identity, "p"))

        # 只有分项确认事实：确认本身成立，但服务生效仍缺身份依据。
        no_identity = case(people=[
            {"id": "fact-a", "person": "p", "scope": ["contact-A"],
             "item_confirmed": True},
        ])
        item = evaluate(no_identity, person="p")["items"]["contact-A"]
        self.assertTrue(item["confirmation_found"])
        self.assertFalse(item["effective"])
        self.assertEqual(item["status"], "identity_required")
        self.assertTrue(any(mp["proof"] == "identity_verification"
                            for mp in item["missing_proofs"]))
        self.assertEqual(confirmed_items(no_identity, "p"), ["contact-A"])
        self.assertEqual(effective_items(no_identity, "p"), [])

    def test_identity_evidence_does_not_confirm_item(self):
        sources = case(people=[
            # 即使身份记录错误地把事项写进 scope，缺少 item_confirmed 也不能确认。
            {"id": "id1", "person": "p", "identity_match": True,
             "proof": "phone_call", "scope": ["identity", "contact-A"]},
        ])
        self.assertEqual(collect_items_safe(sources, "p"), [])
        self.assertEqual(effective_items(sources, "p"), [])

    def test_item_confirmed_requires_item_scope(self):
        sources = case(people=[
            IDENTITY_P,
            {"id": "fact", "person": "p", "item_confirmed": True, "scope": ["contact-X"]},
        ])
        self.assertNotIn("contact-A", evaluate(sources, person="p")["items"])
        self.assertIn("contact-X", evaluate(sources, person="p")["items"])

    def test_revoked_or_inapplicable_item_is_not_effective(self):
        sources = case(people=[
            IDENTITY_P,
            {"id": "fact-a", "person": "p", "scope": ["contact-A"],
             "item_confirmed": True, "applicable": False},
        ])
        item = evaluate(sources, person="p")["items"]["contact-A"]
        self.assertFalse(item["effective"])
        self.assertFalse(item["applicable"])
        self.assertTrue(item["can_redo"])


class LoadingAndCliTests(unittest.TestCase):
    def test_evaluate_accepts_directory_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            records = {
                "people.json": [IDENTITY_P],
                "assistance.json": [],
                "requests.json": [],
            }
            for name, rows in records.items():
                (path / name).write_text(json.dumps(rows), encoding="utf-8")
            report = evaluate(path)
            self.assertEqual(report["persons"]["p"]["identity_basis_ids"], ["id-p"])
            # 路径入参与 sources 字典结果一致。
            self.assertEqual(evaluate(load_sources(path))["persons"].keys(),
                             report["persons"].keys())

    def test_cli_summary_outputs_json(self):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("registration.py")),
             "--summary", "--records", str(RECORDS)],
            capture_output=True, text=True, check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["effective_items"]["resident-w"], ["contact-A"])

    def test_cli_resident_requires_person(self):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("registration.py")),
             "--role", "resident", "--records", str(RECORDS)],
            capture_output=True, text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--person", proc.stderr)

    def test_records_view_paging_cli_is_preserved(self):
        root = Path(__file__).with_name("records_view.py")
        proc = subprocess.run(
            [sys.executable, str(root), "--source", "people", "--limit", "1",
             "--records", str(RECORDS)],
            capture_output=True, text=True, check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["source"], "people")
        self.assertEqual([r["id"] for r in payload["records"]], ["id-w"])

    def test_records_view_report_bridge(self):
        root = Path(__file__).with_name("records_view.py")
        proc = subprocess.run(
            [sys.executable, str(root), "--report", "--role", "summary",
             "--records", str(RECORDS)],
            capture_output=True, text=True, check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["effective_items"]["resident-w"], ["contact-A"])


def collect_items_safe(sources, person):
    from registration import collect_items
    return collect_items(sources, person)


if __name__ == "__main__":
    unittest.main()
