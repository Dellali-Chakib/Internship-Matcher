"""Phase 2 tests: fixed clocks, public fixtures, zero live HTTP."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from internship_matcher.cli import main
from internship_matcher.detector import check
from internship_matcher.errors import InvalidData, StateError
from internship_matcher.freshness import FilterPolicy, PreliminaryFilter, term_status
from internship_matcher.identity import canonical_application_url, content_fingerprint
from internship_matcher.queue import cleanup_snapshots, fixture_candidates, read_candidate_state, reconcile, reconcile_records
from internship_matcher.schemas import validate_dataset
from internship_matcher.state import FileStateStore
from test_phase1 import RECORD, client, encoded, metadata, Response

NOW = datetime(2026, 12, 9, 18, tzinfo=UTC)


def listing(number=1, *, age=60, **changes):
    return {**RECORD, "id": str(UUID(int=number)), "date_posted": int(NOW.timestamp()) - age,
            "date_updated": int(NOW.timestamp()), "url": f"https://example.com/jobs/{number:04d}",
            **changes}


def evaluate(row, *, now=NOW, policy=None):
    return PreliminaryFilter(policy or FilterPolicy()).evaluate(row, now)


def filter_rows(rows, *, now=NOW, policy=None, previous=None):
    return reconcile_records(rows, now=now, policy=policy or FilterPolicy(), previous=previous)


class FilteringTests(unittest.TestCase):
    def test_one_minute_five_minutes_twenty_three_hours(self):
        for age in (60, 300, 23 * 3600):
            with self.subTest(age=age):
                result = evaluate(listing(age=age))
                self.assertEqual(result["classification"], "preliminary")
                self.assertEqual(result["age_seconds"], age)

    def test_exact_boundary_and_older(self):
        for age in (86400, 86401, 7 * 86400):
            with self.subTest(age=age):
                self.assertIn("expired", evaluate(listing(age=age))["exclusion_reasons"])
        self.assertEqual(evaluate(listing(age=86399))["classification"], "preliminary")
        self.assertEqual(evaluate(listing(age=0))["classification"], "preliminary")

    def test_historical_updated_today(self):
        self.assertIn("expired", evaluate(listing(age=90 * 86400))["exclusion_reasons"])

    def test_future_not_actionable_then_valid(self):
        row = listing(age=-60)
        self.assertIn("future_posting", evaluate(row)["exclusion_reasons"])
        self.assertEqual(evaluate(row, now=NOW + timedelta(seconds=60))["classification"], "preliminary")

    def test_aware_timezone_equivalence(self):
        now = NOW.astimezone(timezone(timedelta(hours=-6)))
        self.assertEqual(evaluate(listing(), now=now), evaluate(listing()))

    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):
            evaluate(listing(), now=NOW.replace(tzinfo=None))

    def test_configurable_freshness_window(self):
        self.assertEqual(evaluate(listing(age=7200), policy=FilterPolicy(max_age_hours=2))["classification"], "excluded")
        self.assertEqual(evaluate(listing(age=25 * 3600), policy=FilterPolicy(max_age_hours=48))["classification"], "preliminary")

    def test_invalid_policy(self):
        for hours in (0, -1, float("inf"), float("nan"), True):
            with self.subTest(hours=hours), self.assertRaises(ValueError):
                FilterPolicy(max_age_hours=hours)

    def test_active_and_visible(self):
        self.assertIn("closed", evaluate(listing(active=False))["exclusion_reasons"])
        self.assertIn("hidden", evaluate(listing(is_visible=False))["exclusion_reasons"])

    def test_summer_and_multiple_terms(self):
        for terms in (["Summer 2027"], ["Winter 2027", "Summer 2027"], [" summer   2027 "]):
            with self.subTest(terms=terms):
                self.assertEqual(evaluate(listing(terms=terms))["term_status"], "summer_2027")

    def test_explicit_wrong_season(self):
        self.assertIn("incompatible_terms", evaluate(listing(terms=["Summer 2026", "Fall 2027"]))["exclusion_reasons"])

    def test_unknown_terms_review_default(self):
        for terms in ([], ["N/A"], ["Summer"], ["Fall 2027", "N/A"]):
            result = evaluate(listing(terms=terms))
            self.assertEqual(result["classification"], "review")
            self.assertIn("terms_unknown", result["uncertainty_reasons"])
            self.assertFalse(result["actionable"])

    def test_missing_terms_uncertainty_in_pure_filter(self):
        row = listing()
        del row["terms"]
        self.assertEqual(evaluate(row)["classification"], "review")
        # Ingest contract unchanged: missing required fields reject whole input.
        with self.assertRaises(InvalidData):
            validate_dataset(encoded([row]), now=NOW)

    def test_unknown_terms_exclude_policy(self):
        result = evaluate(listing(terms=["N/A"]), policy=FilterPolicy(unknown_terms="exclude"))
        self.assertEqual(result["classification"], "excluded")
        self.assertIn("terms_unknown", result["uncertainty_reasons"])

    def test_missing_sponsorship_uncertain_never_private_guess(self):
        row = listing()
        del row["sponsorship"]
        self.assertIn("sponsorship_unknown", evaluate(row)["uncertainty_reasons"])
        self.assertEqual(evaluate(listing(sponsorship="Other"))["classification"], "preliminary")

    def test_advanced_degrees_uncertain_not_rejected(self):
        result = evaluate(listing(degrees=["PhD", "Master's"]))
        self.assertEqual(result["classification"], "preliminary")
        self.assertIn("advanced_degree_requirement_ambiguous", result["uncertainty_reasons"])

    def test_missing_degree_and_locations(self):
        row = listing(locations=[])
        del row["degrees"]
        result = evaluate(row)
        self.assertIn("degrees_unknown", result["uncertainty_reasons"])
        self.assertIn("locations_unknown", result["uncertainty_reasons"])

    def test_category_aliases(self):
        for category in ("Software", "Software Engineering", "AI/ML/Data", "Data Science, AI & Machine Learning"):
            with self.subTest(category=category):
                self.assertEqual(evaluate(listing(category=category))["classification"], "preliminary")

    def test_software_unexpected_categories(self):
        for category in ("Hardware", "Product", "Quant", "Unknown"):
            with self.subTest(category=category):
                self.assertEqual(evaluate(listing(category=category))["role_classification"], "relevant")

    def test_short_keywords_no_substring_false_positive(self):
        for title in ("Maintenance Intern", "HTML Intern", "Rapid Logistics", "Sweater Design Intern", "SDEquipment Intern"):
            with self.subTest(title=title):
                result = evaluate(listing(title=title, category="Unknown"))
                self.assertEqual(result["role_classification"], "ambiguous")

    def test_short_keywords_match_whole_words(self):
        for word in ("AI", "ML", "SWE", "SDE", "QA", "API"):
            self.assertEqual(evaluate(listing(title=word + " Engineering Intern", category="Unknown"))["role_classification"], "relevant")

    def test_relevant_role_families(self):
        for title in ("Frontend Engineer", "Back-end Engineer", "Full Stack Developer", "Mobile Developer",
                      "Machine Learning Engineer", "Data Engineer", "Cloud Engineer", "Platform Engineer",
                      "DevOps Intern", "Infrastructure Engineering Intern", "Software Systems Engineer",
                      "Automation Engineer", "Software Testing Intern", "Application Developer"):
            with self.subTest(title=title):
                self.assertEqual(evaluate(listing(title=title, category="Unknown"))["role_classification"], "relevant")

    def test_clearly_irrelevant(self):
        self.assertEqual(evaluate(listing(title="Accounting Intern", category="Other"))["classification"], "excluded")

    def test_conflicting_role_evidence_reviews_not_rejects(self):
        self.assertEqual(evaluate(listing(title="Software Developer - Marketing"))["classification"], "review")
        self.assertEqual(evaluate(listing(title="Marketing Intern"))["classification"], "review")

    def test_ambiguous_role_default_and_policies(self):
        row = listing(title="Systems Engineering Intern", category="Hardware")
        self.assertEqual(evaluate(row)["classification"], "review")
        self.assertEqual(evaluate(row, policy=FilterPolicy(ambiguous_roles="include"))["classification"], "preliminary")
        self.assertEqual(evaluate(row, policy=FilterPolicy(ambiguous_roles="exclude"))["classification"], "excluded")

    def test_configurable_public_role_phrase(self):
        policy = FilterPolicy(extra_role_terms=("computational optics",))
        self.assertEqual(evaluate(listing(title="Computational Optics Intern", category="Hardware"), policy=policy)["classification"], "preliminary")

    def test_raw_data_not_mutated(self):
        row = listing(category="Software")
        original = json.dumps(row, sort_keys=True)
        filter_rows([row])
        self.assertEqual(original, json.dumps(row, sort_keys=True))


class IdentityTests(unittest.TestCase):
    def test_updated_timestamp_alone_is_same_fingerprint(self):
        row = listing()
        self.assertEqual(content_fingerprint(row), content_fingerprint({**row, "date_updated": row["date_updated"] + 99}))

    def test_material_change_changes_fingerprint(self):
        self.assertNotEqual(content_fingerprint(listing()), content_fingerprint(listing(title="Backend Engineer")))

    def test_unknown_fields_not_meaningful_change(self):
        self.assertEqual(content_fingerprint(listing()), content_fingerprint(listing(extra_field="new")))

    def test_category_aliases_same_fingerprint(self):
        self.assertEqual(content_fingerprint(listing(category="Software")), content_fingerprint(listing(category="Software Engineering")))

    def test_tracking_only_normalization(self):
        url = "https://Example.com:443/jobs/123?jobId=A&ref=internal&utm_source=Simplify&ref=Simplify#route"
        result = canonical_application_url(url)
        self.assertEqual(result, "https://example.com/jobs/123?jobId=A&ref=internal#route")

    def test_requisition_keys_and_fragments_preserved(self):
        urls = ["https://example.com/jobs?jobId=A", "https://example.com/jobs?jobId=B",
                "https://example.com/jobs#one", "https://example.com/jobs#two"]
        self.assertEqual(len({canonical_application_url(x) for x in urls}), 4)

    def test_identical_strong_url_duplicates_suppressed(self):
        rows = [listing(1), listing(2, url=listing(1)["url"])]
        report, _ = filter_rows(rows)
        self.assertEqual(report["counts"]["pending_candidates"], 1)
        self.assertEqual(report["counts"]["duplicate_aliases_suppressed"], 1)
        self.assertEqual(report["deduplication"][0]["aliases"], {rows[1]["id"]: rows[0]["id"]})

    def test_tracking_url_variants(self):
        rows = [listing(1), listing(2, url=listing(1)["url"] + "?utm_medium=list&ref=Simplify")]
        report, _ = filter_rows(rows)
        self.assertEqual(report["counts"]["pending_candidates"], 1)
        self.assertEqual(report["evaluations"][1]["application_url"], rows[1]["url"])

    def test_distinct_requisitions_never_merge(self):
        rows = [listing(1, url="https://example.com/jobs?jobId=1"), listing(2, url="https://example.com/jobs?jobId=2")]
        report, _ = filter_rows(rows)
        self.assertEqual(report["counts"]["pending_candidates"], 2)
        self.assertEqual(report["counts"]["potential_duplicate_records"], 0)

    def test_same_employer_title_distinct_jobs(self):
        report, _ = filter_rows([listing(1), listing(2)])
        self.assertEqual(report["counts"]["pending_candidates"], 2)

    def test_different_locations_do_not_merge(self):
        report, _ = filter_rows([listing(1), listing(2, url=listing(1)["url"], locations=["Boston, MA"])])
        self.assertEqual(report["counts"]["pending_candidates"], 2)
        self.assertEqual(report["counts"]["potential_duplicate_records"], 2)

    def test_generic_url_uncertain_retained(self):
        report, _ = filter_rows([listing(1, url="https://example.com/careers"), listing(2, url="https://example.com/careers")])
        self.assertEqual(report["counts"]["pending_candidates"], 2)
        self.assertIn("potential_duplicate", report["candidates"][0]["uncertainty_reasons"])

    def test_missing_locations_prevents_merge(self):
        report, _ = filter_rows([listing(1, locations=[]), listing(2, url=listing(1)["url"], locations=[])])
        self.assertEqual(report["counts"]["pending_candidates"], 2)

    def test_stable_representative_preserves_existing_pending(self):
        _, previous = filter_rows([listing(2, url=listing(1)["url"])])
        report, _ = filter_rows([listing(1), listing(2, url=listing(1)["url"])], previous=previous)
        self.assertEqual(report["candidates"][0]["id"], listing(2)["id"])
        self.assertEqual(report["counts"]["new_queue_entries"], 0)

    def test_generic_year_slug_not_sufficient_for_merge(self):
        rows = [listing(1, url="https://example.com/careers2027"), listing(2, url="https://example.com/careers2027")]
        self.assertEqual(filter_rows(rows)[0]["counts"]["pending_candidates"], 2)

    def test_unknown_query_bytes_and_order_remain_exact(self):
        value = "https://example.com/jobs/123?token=one%20two&x=%2f&x=%2F&ref=requisition&utm_source=Simplify"
        self.assertEqual(canonical_application_url(value), value.rsplit("&utm_source", 1)[0])

    def test_source_urls_are_not_executed_or_fetched(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError("URL fetched")):
            self.assertEqual(filter_rows([listing(title="$(bad command); AI Engineer")])[0]["counts"]["pending_candidates"], 1)

    def test_expired_duplicate_does_not_suppress_fresh_candidate(self):
        report, _ = filter_rows([listing(1, age=86401), listing(2, url=listing(1)["url"])])
        self.assertEqual(report["candidates"][0]["id"], listing(2)["id"])

    def test_large_duplicate_group_is_linear_output(self):
        rows = [listing(n, url=listing(1)["url"]) for n in range(1, 501)]
        report, _ = filter_rows(rows)
        self.assertEqual(len(report["deduplication"]), 1)
        self.assertEqual(report["counts"]["duplicate_aliases_suppressed"], 499)
        self.assertNotIn("duplicate_peers", report["evaluations"][0])


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix=".local-state-phase2-", dir=Path(__file__).parent.parent)
        self.addCleanup(self.directory.cleanup)
        self.guard = patch("socket.create_connection", side_effect=AssertionError("network forbidden"))
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.store = FileStateStore(Path(self.directory.name))

    def snapshot(self, rows):
        data = encoded(rows)
        api, _, _ = client(metadata(data) + [Response(data)])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "validated_new_snapshot")

    def queue(self, **kwargs):
        return reconcile(self.store, now=kwargs.pop("now", NOW), **kwargs)

    def queue_bytes(self):
        return (self.store.directory / "candidates.json").read_bytes()

    def test_repeated_reconciliation_zero_insertions(self):
        self.snapshot([listing()])
        self.assertEqual(self.queue()["counts"]["new_queue_entries"], 1)
        old = self.queue_bytes()
        result = self.queue()
        self.assertEqual(result["counts"]["new_queue_entries"], 0)
        self.assertEqual(self.queue_bytes(), old)

    def test_new_uuid_and_unchanged_listing_events(self):
        self.snapshot([listing(1)])
        self.queue()
        self.snapshot([listing(1), listing(2)])
        report = self.queue()
        self.assertEqual(report["event_counts"]["newly_observed"], 1)
        self.assertEqual(report["event_counts"]["unchanged"], 1)
        self.assertEqual(report["counts"]["new_queue_entries"], 1)

    def test_update_timestamp_alone_no_requeue(self):
        self.snapshot([listing()])
        self.queue()
        self.snapshot([listing(date_updated=int(NOW.timestamp()) + 1)])
        report = self.queue()
        self.assertEqual(report["event_counts"]["unchanged"], 1)
        self.assertEqual(report["counts"]["new_queue_entries"], 0)

    def test_material_update_no_duplicate_entry(self):
        self.snapshot([listing()])
        self.queue()
        self.snapshot([listing(title="Backend Engineering Intern")])
        report = self.queue()
        self.assertEqual(report["event_counts"]["updated"], 1)
        self.assertEqual(report["counts"]["new_queue_entries"], 0)
        self.assertEqual(len(report["candidates"]), 1)

    def test_closed_and_hidden_removed_from_pending(self):
        self.snapshot([listing(1), listing(2)])
        self.queue()
        self.snapshot([listing(1, active=False), listing(2, is_visible=False)])
        report = self.queue()
        self.assertEqual(report["counts"]["pending_candidates"], 0)
        self.assertEqual(report["event_counts"]["closed"], 1)
        self.assertEqual(report["event_counts"]["hidden"], 1)

    def test_reopened_fresh(self):
        self.snapshot([listing(active=False)])
        self.queue()
        self.snapshot([listing()])
        result = self.queue()
        self.assertEqual(result["counts"]["pending_candidates"], 1)
        self.assertEqual(result["event_counts"]["reopened"], 1)

    def test_reopened_historical_does_not_bypass_age(self):
        self.snapshot([listing(active=False, age=2 * 86400)])
        self.queue()
        self.snapshot([listing(age=2 * 86400, date_updated=int(NOW.timestamp()))])
        self.assertEqual(self.queue()["counts"]["pending_candidates"], 0)

    def test_posted_timestamp_reset_does_not_refresh_observed_identity(self):
        self.snapshot([listing(age=2 * 86400)])
        self.queue()
        self.snapshot([listing(age=0)])
        report = self.queue()
        self.assertEqual(report["counts"]["pending_candidates"], 0)
        self.assertEqual(report["evaluations"][0]["age_seconds"], 2 * 86400)

    def test_removed_listing_leaves_tombstone_not_pending(self):
        self.snapshot([listing(1), listing(2)])
        self.queue()
        self.snapshot([listing(2)])
        report = self.queue()
        self.assertEqual(report["removed_ids"], [listing(1)["id"]])
        self.assertEqual(report["counts"]["pending_candidates"], 1)
        self.assertFalse(read_candidate_state(self.store)["index"][listing(1)["id"]]["present"])

    def test_tombstones_expire_after_seven_days(self):
        self.snapshot([listing(1), listing(2)])
        self.queue()
        self.snapshot([listing(2)])
        self.queue(now=NOW + timedelta(days=8))
        self.assertNotIn(listing(1)["id"], read_candidate_state(self.store)["index"])

    def test_queue_survives_restart(self):
        self.snapshot([listing()])
        self.queue()
        result = reconcile(FileStateStore(self.store.directory), now=NOW)
        self.assertEqual(result["counts"]["pending_candidates"], 1)
        self.assertEqual(result["counts"]["new_queue_entries"], 0)

    def test_expiry_reconciled_on_same_blob(self):
        self.snapshot([listing(age=86399)])
        self.queue()
        blob = self.store.load().blob_sha
        report = self.queue(now=NOW + timedelta(seconds=1))
        self.assertEqual(report["counts"]["pending_candidates"], 0)
        self.assertEqual(self.store.load().blob_sha, blob)

    def test_pending_survives_unchanged_check(self):
        rows = [listing()]
        self.snapshot(rows)
        self.queue()
        api, transport, _ = client(metadata(encoded(rows)))
        self.assertEqual(check(api, self.store, now=NOW)["status"], "unchanged")
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(self.queue()["counts"]["pending_candidates"], 1)

    def test_snapshot_advanced_before_reconcile_recoverable(self):
        self.snapshot([listing(1)])
        self.queue()
        old_blob = read_candidate_state(self.store)["source_blob_sha"]
        self.snapshot([listing(1), listing(2)])
        self.assertNotEqual(self.store.load().blob_sha, old_blob)
        restarted = FileStateStore(self.store.directory)
        report = reconcile(restarted, now=NOW)
        self.assertEqual(report["counts"]["pending_candidates"], 2)
        self.assertEqual(report["counts"]["new_queue_entries"], 1)

    def test_atomic_queue_write_failure_recovery(self):
        self.snapshot([listing(1)])
        self.queue()
        old = self.queue_bytes()
        self.snapshot([listing(1), listing(2)])
        with patch.object(self.store, "_atomic_write", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.queue()
        self.assertEqual(self.queue_bytes(), old)
        report = reconcile(FileStateStore(self.store.directory), now=NOW)
        self.assertEqual(report["counts"]["pending_candidates"], 2)

    def test_os_replace_failure_preserves_candidate_checkpoint(self):
        self.snapshot([listing()])
        self.queue()
        old = self.queue_bytes()
        with patch("internship_matcher.state.os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.queue(now=NOW + timedelta(seconds=2))
        self.assertEqual(self.queue_bytes(), old)
        self.assertFalse(list(self.store.directory.glob(".tmp-*")))

    def test_concurrent_reconcile_rejected(self):
        self.snapshot([listing()])
        with self.store.lock(), self.assertRaisesRegex(StateError, "state_busy"):
            reconcile(FileStateStore(self.store.directory), now=NOW)

    def test_dry_run_no_mutation(self):
        self.snapshot([listing()])
        before = {str(p): p.read_bytes() for p in self.store.directory.rglob('*') if p.is_file()}
        report = self.queue(dry_run=True)
        after = {str(p): p.read_bytes() for p in self.store.directory.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(report["counts"]["pending_candidates"], 1)

    def test_dry_run_existing_state_preserved(self):
        self.snapshot([listing(age=86399)])
        self.queue()
        old = self.queue_bytes()
        self.assertEqual(self.queue(now=NOW + timedelta(seconds=1), dry_run=True)["counts"]["pending_candidates"], 0)
        self.assertEqual(old, self.queue_bytes())

    def test_deterministic_newest_first_sort(self):
        self.snapshot([listing(3, age=300), listing(2, age=60), listing(1, age=60)])
        self.assertEqual([x["id"] for x in self.queue()["candidates"]], [listing(1)["id"], listing(2)["id"], listing(3)["id"]])

    def test_review_queue_separate(self):
        self.snapshot([listing(1), listing(2, terms=["N/A"])])
        report = self.queue()
        self.assertEqual(report["counts"]["pending_candidates"], 1)
        self.assertEqual(report["counts"]["pending_review"], 1)
        self.assertEqual(read_candidate_state(self.store)["review_ids"], [listing(2)["id"]])

    def test_candidate_corruption_fails_closed(self):
        self.snapshot([listing()])
        (self.store.directory / "candidates.json").write_text('{"bad":true}')
        with self.assertRaisesRegex(StateError, "invalid_candidate_state"):
            self.queue()

    def test_cleanup_keeps_both_checkpoints(self):
        self.snapshot([listing(1)])
        self.queue()
        old = read_candidate_state(self.store)["source_blob_sha"]
        for n in range(2, 7):
            self.snapshot([listing(n)])
        current = self.store.load().blob_sha
        with self.store.lock():
            cleanup_snapshots(self.store)
        survivors = {p.stem for p in (self.store.directory / "snapshots").glob('*.json')}
        self.assertIn(old, survivors)
        self.assertIn(current, survivors)
        self.assertLessEqual(len(survivors), 3)
        self.queue()
        self.assertLessEqual(len(list((self.store.directory / "snapshots").glob('*.json'))), 2)

    def test_reconciliation_failure_does_not_cleanup(self):
        self.snapshot([listing(1)])
        self.queue()
        self.snapshot([listing(2)])
        old_files = list((self.store.directory / "snapshots").glob('*.json'))
        with patch.object(self.store, "_atomic_write", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.queue()
        self.assertTrue(all(path.exists() for path in old_files))

    def test_fixture_cli_with_fixed_clock_offline(self):
        fixture = self.store.directory / "fixture.json"
        fixture.write_bytes(encoded([listing()]))
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["candidates", "--fixture", str(fixture), "--at", NOW.isoformat()])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["counts"]["pending_candidates"], 1)
        self.assertFalse((self.store.directory / "candidates.json").exists())

    def test_pending_cli_recomputes_expiration_without_writes(self):
        self.snapshot([listing(age=86399)])
        self.queue()
        old = self.queue_bytes()
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["pending", "--state-dir", str(self.store.directory), "--at", (NOW + timedelta(seconds=1)).isoformat()])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["counts"]["pending_candidates"], 0)
        self.assertEqual(self.queue_bytes(), old)

    def test_cli_failure_sanitized(self):
        self.snapshot([listing()])
        with patch("internship_matcher.cli.reconcile", side_effect=OSError("secret-value")), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["reconcile", "--state-dir", str(self.store.directory)]), 4)
        self.assertNotIn("secret-value", output.getvalue())

    def test_check_opt_in_reconciliation_unchanged(self):
        self.snapshot([listing()])
        self.queue()
        api, _, _ = client(metadata(encoded([listing()])))
        with patch("internship_matcher.cli.UpstreamClient.from_environment", return_value=api), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["check", "--state-dir", str(self.store.directory), "--reconcile", "--at", NOW.isoformat()]), 0)
        self.assertEqual(json.loads(output.getvalue())["reconciliation"]["counts"]["new_queue_entries"], 0)

    def test_alias_queue_state_persists_without_reinsertion(self):
        self.snapshot([listing(1), listing(2, url=listing(1)["url"])])
        self.queue()
        result = self.queue()
        self.assertEqual(result["counts"]["new_queue_entries"], 0)
        self.assertEqual(result["counts"]["pending_candidates"], 1)

    def test_no_first_seen_freshness_substitution(self):
        self.snapshot([listing(age=3 * 86400)])
        result = self.queue()
        self.assertEqual(result["counts"]["pending_candidates"], 0)
        self.assertEqual(result["evaluations"][0]["first_seen_at"], NOW.timestamp())

    def test_future_small_clock_skew_not_actionable_until_source_posting(self):
        self.snapshot([listing(age=-60)])
        self.assertEqual(self.queue()["counts"]["pending_candidates"], 0)
        self.assertEqual(self.queue(now=NOW + timedelta(seconds=60))["counts"]["pending_candidates"], 1)

    def test_cleanup_failure_does_not_rollback_valid_queue(self):
        self.snapshot([listing()])
        with patch("internship_matcher.queue.cleanup_snapshots", side_effect=OSError("disk")):
            result = self.queue()
        self.assertEqual(result["cleanup_warning"], "snapshot_cleanup_io_failure")
        self.assertEqual(len(read_candidate_state(self.store)["pending_ids"]), 1)

    def test_snapshot_checksum_corruption_blocks_reconciliation(self):
        self.snapshot([listing()])
        state = self.store.load()
        (self.store.directory / state.snapshot_path).write_bytes(b"not-valid")
        with self.assertRaises(StateError):
            self.queue()
        self.assertFalse((self.store.directory / "candidates.json").exists())

    def test_invalid_candidate_queue_ids_fail_closed(self):
        self.snapshot([listing()])
        self.queue()
        state = json.loads(self.queue_bytes())
        state["pending_ids"].append(state["pending_ids"][0])
        (self.store.directory / "candidates.json").write_text(json.dumps(state))
        with self.assertRaisesRegex(StateError, "invalid_candidate_state"):
            self.queue()

    def test_removed_then_returned_preserves_original_posting(self):
        self.snapshot([listing(1, age=3 * 86400), listing(2)])
        self.queue()
        self.snapshot([listing(2)])
        self.queue()
        self.snapshot([listing(1, age=0), listing(2)])
        result = self.queue()
        self.assertEqual(result["event_counts"]["returned"], 1)
        self.assertNotIn(listing(1)["id"], [r["id"] for r in result["candidates"]])

    def test_cli_limit_does_not_truncate_persisted_queue(self):
        self.snapshot([listing(1), listing(2)])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["reconcile", "--state-dir", str(self.store.directory), "--at", NOW.isoformat(), "--limit", "1"]), 0)
        self.assertEqual(len(json.loads(output.getvalue())["candidates"]), 1)
        self.assertEqual(len(read_candidate_state(self.store)["pending_ids"]), 2)

    def test_reconciliation_index_is_single_bounded_file(self):
        self.snapshot([listing(n, age=10 * 86400) for n in range(1, 101)])
        self.queue()
        self.assertEqual(len(list(self.store.directory.glob('candidates*.json'))), 1)
        self.assertEqual(len(read_candidate_state(self.store)["index"]), 100)
        self.assertEqual(read_candidate_state(self.store)["pending_ids"], [])
