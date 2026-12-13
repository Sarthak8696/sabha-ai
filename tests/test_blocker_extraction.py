import json
import unittest

from sabha.blocker_extraction import Blocker, BlockerChanges, extract_blocker_changes


class BlockerExtractionTests(unittest.TestCase):
    def test_changes_require_latest_turn_evidence_and_known_resolution(self):
        class Model:
            def reply(self, messages, tools):
                case.assertEqual([], tools)
                context = json.loads(messages[-1]["content"])
                if "candidates" in context:
                    case.assertEqual(context["candidates"], [{**open_blockers[0], "evidence": payments}])
                    case.assertEqual(context["openings"], [{"id": "0", "summary": summary, "evidence": catalog}])
                    return {"content": json.dumps({"confirmed": ["payments", "inventory"], "opened": ["0"]})}
                case.assertEqual(context["open_blockers"], open_blockers)
                changes = {
                    "opened": [
                        {"summary": summary, "evidence": catalog},
                        {"summary": summary, "evidence": catalog},
                        {"summary": "Auth access", "evidence": previous},
                    ],
                    "resolved": [
                        {"id": "payments", "evidence": payments},
                        {"id": "inventory", "evidence": payments},
                        {"id": "authentication", "evidence": previous},
                    ],
                }
                return {"content": f"```json\n{json.dumps(changes)}\n```"}

        case = self
        catalog = "The catalog release is waiting for a signer."
        summary = "Catalog release needs a signer"
        payments = "The payments team can proceed now that the queue is back."
        previous = "The authentication account is still locked."
        open_blockers = [
            {"id": "payments", "summary": "Payments is waiting for queue access"},
            {"id": "authentication", "summary": "The authentication account is locked"},
        ]
        changes = extract_blocker_changes(
            Model(), {"speaker": "Priya", "body": f"{catalog} {payments}"},
            [{"speaker": "Lee", "body": previous}], open_blockers,
        )

        self.assertEqual(changes, BlockerChanges(opened=(Blocker(summary, catalog),), resolved=("payments",)))

    def test_verifier_can_reject_a_grounded_candidate(self):
        excerpt = "the preview build is stalled without a test signer"

        class Model:
            def reply(self, messages, tools):
                context = json.loads(messages[-1]["content"])
                if "openings" in context:
                    return {"content": json.dumps({"confirmed": [], "opened": []})}
                return {"content": json.dumps({
                    "resolved": [], "opened": [{"summary": "Preview build needs a signer", "evidence": excerpt}],
                })}

        changes = extract_blocker_changes(
            Model(), {"speaker": "Lee", "body": f"Imagine {excerpt}."}, [], [],
        )

        self.assertEqual(changes, BlockerChanges(opened=(), resolved=()))
