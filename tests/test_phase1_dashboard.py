"""Rules for the local phase-1 dashboard.

The fixture is a synthetic V3 database. It does not copy Tony's snapshot.
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from phase1_dashboard.app import TEMPLATES, create_app, host_header_allowed  # noqa: E402
from phase1_dashboard import queries  # noqa: E402
from phase1_dashboard.db import DashboardDataError, connect_readonly, is_v5_analysis_path  # noqa: E402
from phase1_dashboard.present import (  # noqa: E402
    _usable_summary,
    aggregate_placeholder,
    build_compare,
    build_coverage,
    build_entity_detail,
    candidate_keys,
    classify_row,
    format_minor,
    is_usable_statement,
)
from phase1_dashboard.scope import (  # noqa: E402
    ADOPTED_NAMES,
    COMPARISON_DATES,
    FOREIGN_BRANCHES,
    LEGAL_BANKS,
    RELATED_ENTITIES,
)
from phase1_dashboard.__main__ import resolve_host  # noqa: E402
from tests.phase1_fixture import (  # noqa: E402
    POISON_COMMERCIAL_GAP,
    POISON_EXCLUDED,
    POISON_NOT_ADOPTED,
    POISON_OTHER_TYPE,
    POISON_OUTSIDE,
    POISON_OUTSIDER,
    TOTALS,
    build_fixture,
)

POISONS = (
    POISON_NOT_ADOPTED,
    POISON_OUTSIDE,
    POISON_OUTSIDER,
    POISON_EXCLUDED,
    POISON_OTHER_TYPE,
    POISON_COMMERCIAL_GAP,
)


def _entity(
    entity_id: str,
    name: str,
    entity_type: str = "bank",
    *,
    registry_status: str = "proposed",
    merged_into_entity_id: str | None = None,
) -> dict:
    return {
        "entity_id": entity_id,
        "entity_key": f"bank:{entity_id}",
        "entity_type": entity_type,
        "canonical_zh": name,
        "canonical_pt": None,
        "canonical_en": None,
        "parent_entity_id": None,
        "registry_status": registry_status,
        "merged_into_entity_id": merged_into_entity_id,
    }


def _statement(
    entity_id: str,
    name: str,
    date: str,
    *,
    adopted: bool = True,
    status: str = "active",
    statement_type: str = "balance_sheet",
    statement_id: str | None = None,
    currency: str | None = "MOP",
    unit_scale: int | None = 1,
) -> dict:
    return {
        "statement_id": statement_id or (
            f"{entity_id}-{date}" if statement_type == "balance_sheet" else f"{entity_id}-{date}-{statement_type}"
        ),
        "entity_id": entity_id,
        "canonical_zh": name,
        "entity_type": "branch",
        "statement_date": date,
        "statement_type": statement_type,
        "statement_status": status if adopted else "proposed",
        "reporting_scope": "branch",
        "currency": currency,
        "unit_scale": unit_scale,
        "amount_decimal_places": 2,
        "identity_status": "proposed",
        "metadata_status": "proposed",
        "adopted_statement_extraction_id": "ext" if adopted else None,
        "entity_name_raw": name,
        "review_status": None,
    }


class RuleTests(unittest.TestCase):
    def test_identity_proposed_stays_usable(self) -> None:
        statement = _statement("e", LEGAL_BANKS[0], "2026-06-30")
        self.assertEqual(statement["identity_status"], "proposed")
        self.assertTrue(is_usable_statement(statement))

    def test_adopted_date_is_usable_and_unadopted_is_not(self) -> None:
        self.assertTrue(is_usable_statement(_statement("e", LEGAL_BANKS[0], "2025-12-31")))
        self.assertFalse(is_usable_statement(
            _statement("e", LEGAL_BANKS[0], "2026-03-31", adopted=False)
        ))
        self.assertFalse(is_usable_statement(
            _statement("e", "澳門華人銀行股份有限公司", "2026-06-30")
        ))

    def test_known_gap_names_are_not_hard_coded_as_missing(self) -> None:
        name = "恒生銀行有限公司澳門分行"
        model = build_coverage(
            entities=[_entity("hs", name, "branch")],
            statements=[_statement("hs", name, "2026-03-31")],
            rows_by_statement={},
        )
        foreign = next(bucket for bucket in model["buckets"] if bucket["id"] == "foreign_branch")
        entity = next(item for item in foreign["entities"] if item["canonical_zh"] == name)
        self.assertEqual(entity["periods"]["2026-03-31"]["kind"], "usable")
        self.assertIsNone(entity["periods"]["2026-03-31"]["amounts"])

    def test_duplicate_names_are_not_merged(self) -> None:
        name = LEGAL_BANKS[2]
        model = build_coverage(
            entities=[_entity("a", name), _entity("b", name)],
            statements=[
                _statement("a", name, "2026-06-30"),
                _statement("b", name, "2026-06-30"),
            ],
            rows_by_statement={},
        )
        legal = next(bucket for bucket in model["buckets"] if bucket["id"] == "legal")
        rows = [item for item in legal["entities"] if item["canonical_zh"] == name]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(item["duplicate_name"] and item["merged"] is False for item in rows))
        self.assertIsNone(legal["entity_total"])

    def test_aggregate_is_blocked(self) -> None:
        placeholder = aggregate_placeholder()
        self.assertFalse(placeholder["enabled"])
        self.assertFalse(placeholder["computed"])
        self.assertIsNone(placeholder["amounts"])
        self.assertIsNone(placeholder["legal_bank_sum"])
        self.assertIsNone(placeholder["all_fifteen_sum"])
        self.assertIsNone(placeholder["column_total"])

    def test_mapping_status_and_unmapped_zero_is_not_safe(self) -> None:
        approved = classify_row(
            "r1",
            [
                {"statement_row_id": "r1", "mapping_status": "approved", "match_method": "manual", "item_key": "user:現金", "item_zh": "現金", "item_status": "approved", "merged_into_standard_item_id": None},
                {"statement_row_id": "r1", "mapping_status": "proposed", "match_method": "alias_exact", "item_key": "user:現金", "item_zh": "現金", "item_status": "approved"},
                {"statement_row_id": "r1", "mapping_status": "rejected", "match_method": "fuzzy", "item_key": "user:其他", "item_zh": "其他", "item_status": "retired"},
            ],
            None,
        )
        self.assertEqual(approved["mapping_status"], "approved")
        self.assertTrue(approved["also_proposed"])
        self.assertTrue(approved["catalogue_current"])
        self.assertFalse(approved["presented_as_approved_scale"])
        self.assertIsNone(approved["rank"])
        retired = classify_row(
            "r5",
            [{
                "statement_row_id": "r5",
                "mapping_status": "approved",
                "match_method": "manual",
                "item_key": "user:已退役",
                "item_status": "retired",
                "merged_into_standard_item_id": None,
                "standard_item_id": "si-retired",
            }],
            None,
        )
        self.assertEqual(retired["mapping_status"], "approved")
        self.assertFalse(retired["catalogue_current"])
        self.assertEqual(retired["candidates"][0]["item_status"], "retired")
        self.assertFalse(retired["presented_as_approved_scale"])
        proposed = classify_row(
            "r2",
            [{"statement_row_id": "r2", "mapping_status": "proposed", "match_method": "bilingual_exact", "item_key": "user:總計", "item_zh": "總計"}],
            None,
        )
        self.assertEqual(proposed["mapping_status"], "proposed")
        self.assertTrue(any("不是總資產" in text for text in proposed["draft_warnings"]))
        unmapped = classify_row(
            "r3",
            [{"statement_row_id": "r3", "mapping_status": "rejected", "match_method": "fuzzy", "item_key": "user:其他"}],
            None,
        )
        self.assertEqual(unmapped["mapping_status"], "unmapped")
        inserted = classify_row(
            "r4",
            [],
            {
                "standard_item_id": "si-merged",
                "item_key": "user:已合併",
                "item_zh": "已合併",
                "item_status": "merged",
                "merged_into_standard_item_id": "si-cash",
            },
        )
        self.assertEqual(inserted["mapping_status"], "insert-direct")
        self.assertFalse(inserted["catalogue_current"])
        self.assertEqual(inserted["candidates"][0]["item_status"], "merged")
        self.assertEqual(inserted["candidates"][0]["merged_into_standard_item_id"], "si-cash")
        model = build_coverage(
            entities=[_entity("e", LEGAL_BANKS[0])],
            statements=[_statement("e", LEGAL_BANKS[0], "2026-06-30")],
            rows_by_statement={"e-2026-06-30": [proposed]},
        )
        self.assertEqual(model["mapping"]["unmapped"], 0)
        self.assertFalse(model["mapping"]["unmapped_zero_means_safely_mapped"])
        self.assertFalse(model["mapping"]["safely_cross_comparable"])

    def test_share_and_amount_formatting_do_not_rescale(self) -> None:
        shown = format_minor(111111, 2)
        self.assertEqual(shown["minor"], 111111)
        self.assertEqual(shown["reading"], "1,111.11")
        raw = format_minor(50, None)
        self.assertEqual(raw["text"], "50")
        self.assertIsNone(raw["reading"])
        self.assertIsNone(format_minor(None, 2)["minor"])
        compared = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:總計",
            display="share",
            entities=[_entity("a", LEGAL_BANKS[0]), _entity("b", LEGAL_BANKS[1])],
            statements=[
                _statement("a", LEGAL_BANKS[0], "2026-06-30"),
                _statement("b", LEGAL_BANKS[1], "2026-06-30"),
            ],
            rows_by_statement={},
        )
        self.assertIsNone(compared["share"]["value"])
        self.assertFalse(compared["share"]["available"])
        self.assertIsNone(compared["column_total"])
        self.assertFalse(compared["summed"])

    def test_compare_rejects_a_mixed_or_outside_slice(self) -> None:
        from phase1_dashboard.present import ScopeError
        with self.assertRaises(ScopeError):
            build_compare(
                bucket_id="all",
                statement_date="2026-06-30",
                item_key=None,
                display="amount",
                entities=[],
                statements=[],
                rows_by_statement={},
            )
        with self.assertRaises(ScopeError):
            build_compare(
                bucket_id="legal",
                statement_date="2025-12-31",
                item_key=None,
                display="amount",
                entities=[],
                statements=[],
                rows_by_statement={},
            )

    def test_adopted_names_match_the_three_buckets(self) -> None:
        self.assertEqual(len(LEGAL_BANKS), 8)
        self.assertEqual(len(RELATED_ENTITIES), 3)
        self.assertEqual(len(FOREIGN_BRANCHES), 4)
        self.assertEqual(len(ADOPTED_NAMES), 15)
        self.assertEqual(COMPARISON_DATES, ("2026-03-31", "2026-06-30", "2026-09-30"))
        self.assertIn("香港上海滙豐銀行有限公司澳門分行", FOREIGN_BRANCHES)
        self.assertNotIn("澳門華人銀行股份有限公司", ADOPTED_NAMES)

    def test_compare_distinguishes_missing_statement_balance_sheet_and_candidate(self) -> None:
        absent_name, income_name, sheet_name, value_name = LEGAL_BANKS[:4]
        income_only = _statement("income", income_name, "2026-06-30", statement_type="income_statement")
        sheet = _statement("sheet", sheet_name, "2026-06-30")
        sheet_income = _statement("sheet", sheet_name, "2026-06-30", statement_type="income_statement")
        valued = _statement("valued", value_name, "2026-06-30")
        income_amount = 919_000_001
        leaked_from_income = 919_000_002
        balance_other = 919_000_003
        balance_hit = 919_000_004

        def candidate(item_key: str, item_status: str = "approved") -> dict:
            return {
                "item_key": item_key,
                "item_zh": item_key,
                "item_status": item_status,
                "merged_into_standard_item_id": None,
                "catalogue_current": item_status == "approved",
            }

        def row(statement: dict, item_key: str, minor: int, item_status: str = "approved") -> dict:
            return {
                "statement_id": statement["statement_id"],
                "statement_type": statement["statement_type"],
                "mapping_status": "proposed",
                "candidates": [candidate(item_key, item_status)],
                "debit": {"minor": minor, "text": str(minor), "reading": None, "note": None},
                "credit": {"minor": None, "text": None, "reading": None, "note": None},
                "currency": "MOP",
                "unit_scale": 1,
                "amount_decimal_places": 2,
                "reporting_scope": "bank",
                "match_methods": ["bilingual_exact"],
                "draft_warnings": [],
                "catalogue_current": item_status == "approved",
                "presented_as_approved_scale": False,
                "share": {"available": False, "value": None},
            }

        model = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:總計",
            display="amount",
            entities=[
                _entity("none", absent_name),
                _entity("income", income_name),
                _entity("sheet", sheet_name),
                _entity("valued", value_name),
            ],
            statements=[income_only, sheet, sheet_income, valued],
            rows_by_statement={
                income_only["statement_id"]: [row(income_only, "user:總計", income_amount)],
                sheet["statement_id"]: [row(sheet, "user:現金", balance_other)],
                sheet_income["statement_id"]: [row(sheet_income, "user:總計", leaked_from_income)],
                valued["statement_id"]: [row(valued, "user:總計", balance_hit)],
            },
        )
        by_name = {item["canonical_zh"]: item for item in model["entities"]}
        missing = by_name[absent_name]
        self.assertEqual(missing["kind"], "gap")
        self.assertEqual(missing["rows"], [])
        self.assertEqual(missing["adopted_statement_types"], [])
        income_only_cell = by_name[income_name]
        self.assertEqual(income_only_cell["kind"], "no_balance_sheet")
        self.assertEqual(income_only_cell["adopted_statement_types"], ["income_statement"])
        self.assertNotIn("此期沒有此候選", income_only_cell["note"])
        self.assertEqual(income_only_cell["rows"], [])
        self.assertNotIn(str(income_amount), str(income_only_cell))
        absent = by_name[sheet_name]
        self.assertEqual(absent["kind"], "absent")
        self.assertIn("balance_sheet", absent["adopted_statement_types"])
        self.assertIn("income_statement", absent["adopted_statement_types"])
        self.assertIn("此期沒有此候選", absent["note"])
        self.assertEqual(absent["rows"], [])
        self.assertNotIn(str(leaked_from_income), str(absent))
        self.assertNotIn(str(balance_other), str(absent))
        present = by_name[value_name]
        self.assertEqual(present["kind"], "values")
        self.assertEqual([item["debit"]["minor"] for item in present["rows"]], [balance_hit])
        self.assertIsNone(present["entity_total"])
        self.assertIsNone(model["column_total"])
        html = TEMPLATES.get_template("compare.html").render({
            "not_comparable": "未可安全比較",
            "window": list(COMPARISON_DATES),
            "buckets": [],
            "page_warnings": [],
            "mapping_statuses": (),
            "aggregate": {"reason": "不加總"},
            "model": {
                "bucket": "legal",
                "bucket_rule": "不可相加",
                "statement_date": "2026-06-30",
                "statement_type": "balance_sheet",
                "display": "amount",
                "needs_item": False,
                "scale_note": "",
                "draft_warnings": [],
                "available_items": [],
                "share": {"reason": "未計算"},
                "item_key": "user:總計",
                "entities": [income_only_cell],
            },
        })
        self.assertIn("沒有 balance_sheet", html)
        self.assertNotIn("此期沒有此候選", html)

    def test_entity_lifecycle_stays_visible(self) -> None:
        name = LEGAL_BANKS[0]
        model = build_coverage(
            entities=[
                _entity("live", name, registry_status="approved"),
                _entity("old", name, registry_status="merged", merged_into_entity_id="live"),
                _entity("gone", LEGAL_BANKS[1], registry_status="retired"),
                _entity("out", LEGAL_BANKS[2], registry_status="excluded"),
            ],
            statements=[],
            rows_by_statement={},
        )
        legal = next(bucket for bucket in model["buckets"] if bucket["id"] == "legal")
        by_id = {item["entity_id"]: item for item in legal["entities"] if item["entity_id"]}
        self.assertFalse(by_id["live"]["merged"])
        self.assertIsNone(by_id["live"]["lifecycle_note"])
        self.assertTrue(by_id["old"]["merged"])
        self.assertEqual(by_id["old"]["merged_into_entity_id"], "live")
        self.assertIn("merged", by_id["old"]["lifecycle_note"])
        self.assertIn("retired", by_id["gone"]["lifecycle_note"])
        self.assertIn("excluded", by_id["out"]["lifecycle_note"])
        self.assertFalse(by_id["gone"]["merged"])

    def test_repeated_candidate_rows_keep_labels_and_value_state(self) -> None:
        name = LEGAL_BANKS[0]
        statement = _statement("e", name, "2026-06-30")

        def row(order: int, label: str, state: str, raw: str) -> dict:
            return {
                "statement_id": statement["statement_id"],
                "statement_order": order,
                "statement_type": "balance_sheet",
                "label": label,
                "label_raw": raw,
                "row_type": "heading" if order == 1 else "item",
                "mapping_status": "proposed",
                "candidates": [{
                    "item_key": "user:總計",
                    "item_zh": "總計",
                    "item_status": "approved",
                    "merged_into_standard_item_id": None,
                }],
                "debit_state": state,
                "credit_state": "blank",
                "debit": {"text": None, "reading": None, "minor": None, "note": None},
                "credit": {"text": None, "reading": None, "minor": None, "note": None},
                "debit_raw": "???",
                "credit_raw": None,
                "currency": "MOP",
                "unit_scale": 1,
                "amount_decimal_places": None,
                "reporting_scope": "bank",
                "match_methods": [],
                "draft_warnings": [],
                "catalogue_current": True,
                "presented_as_approved_scale": False,
                "share": {"available": False, "value": None, "reason": "未計算"},
            }

        model = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:總計",
            display="amount",
            entities=[_entity("e", name)],
            statements=[statement],
            rows_by_statement={
                statement["statement_id"]: [
                    row(1, "總計", "unreadable", "總額"),
                    row(2, "總顏", "dash", "總顏"),
                ],
            },
        )
        cell = next(item for item in model["entities"] if item["canonical_zh"] == name)
        self.assertEqual(cell["kind"], "values")
        self.assertEqual(len(cell["rows"]), 2)
        self.assertTrue(any("2 行" in note and "未相加" in note for note in cell["repeated_row_notes"]))
        context = {
            "not_comparable": "未可安全比較",
            "window": list(COMPARISON_DATES),
            "buckets": [],
            "page_warnings": [],
            "mapping_statuses": (),
            "aggregate": {"reason": "不加總"},
            "model": {
                "bucket": "legal",
                "bucket_rule": "不可相加",
                "statement_date": "2026-06-30",
                "statement_type": "balance_sheet",
                "display": "share",
                "needs_item": False,
                "scale_note": "",
                "draft_warnings": [],
                "available_items": [],
                "share": {"reason": "未計算"},
                "item_key": "user:總計",
                "entities": [cell],
            },
        }
        html = TEMPLATES.get_template("compare.html").render(context)
        self.assertIn("同一報表有 2 行對應此候選，未相加。", html)
        self.assertIn("row_type", html)
        self.assertIn("heading", html)
        self.assertIn("unreadable", html)
        self.assertIn("dash", html)
        self.assertIn("label_raw", html)
        self.assertIn("未計算", html)
        self.assertIn("庫內金額（追溯）", html)
        after_header = html.split("庫內金額（追溯）", 1)[1]
        before_amounts, amounts = after_header.split("<td>未計算</td>", 1)
        self.assertNotIn("unreadable", before_amounts)
        self.assertIn("unreadable", amounts)

    def test_distinct_candidates_are_not_collapsed(self) -> None:
        same = classify_row(
            "same",
            [
                {"statement_row_id": "same", "mapping_status": "approved", "match_method": "manual", "standard_item_id": "si-cash", "item_key": "user:現金", "item_status": "approved"},
                {"statement_row_id": "same", "mapping_status": "proposed", "match_method": "alias_exact", "standard_item_id": "si-cash", "item_key": "user:現金", "item_status": "approved"},
            ],
            None,
        )
        self.assertEqual(candidate_keys(same), ["user:現金"])
        self.assertEqual(len(same["candidates"]), 1)
        self.assertEqual(same["candidates"][0]["mapping_status"], "approved")
        self.assertTrue(same["also_proposed"])

        two = classify_row(
            "two",
            [
                {"statement_row_id": "two", "mapping_status": "proposed", "match_method": "bilingual_exact", "standard_item_id": "si-cash", "item_key": "user:現金", "item_status": "approved"},
                {"statement_row_id": "two", "mapping_status": "proposed", "match_method": "bilingual_exact", "standard_item_id": "si-other", "item_key": "user:其他資產", "item_status": "approved"},
            ],
            None,
        )
        self.assertEqual(candidate_keys(two), ["user:現金", "user:其他資產"])
        self.assertEqual(two["mapping_status"], "proposed")

        mixed = classify_row(
            "mixed",
            [
                {"statement_row_id": "mixed", "mapping_status": "approved", "match_method": "manual", "standard_item_id": "si-cash", "item_key": "user:現金", "item_status": "approved"},
                {"statement_row_id": "mixed", "mapping_status": "proposed", "match_method": "bilingual_exact", "standard_item_id": "si-other", "item_key": "user:其他資產", "item_status": "approved"},
            ],
            None,
        )
        self.assertEqual(mixed["mapping_status"], "approved")
        self.assertEqual(candidate_keys(mixed), ["user:現金", "user:其他資產"])
        self.assertTrue(mixed["also_proposed"])

        def compared_row(keys: list[str], minor: int) -> dict:
            return {
                "statement_id": "sheet-1",
                "statement_type": "balance_sheet",
                "label": "現金",
                "label_raw": "現金",
                "row_type": "item",
                "statement_order": 1,
                "mapping_status": "approved" if len(keys) == 1 else "proposed",
                "candidates": [
                    {"item_key": key, "item_zh": key, "item_status": "approved", "merged_into_standard_item_id": None}
                    for key in keys
                ],
                "debit": {"minor": minor, "text": str(minor), "reading": None, "note": None},
                "credit": {"minor": None, "text": None, "reading": None, "note": None},
                "debit_state": "amount",
                "credit_state": "blank",
                "currency": "MOP",
                "unit_scale": 1,
                "amount_decimal_places": 2,
                "reporting_scope": "bank",
                "match_methods": [],
                "draft_warnings": [],
                "catalogue_current": True,
                "metadata_compliant": True,
                "metadata_notes": [],
                "presented_as_approved_scale": False,
                "share": {"available": False, "value": None},
            }

        name = LEGAL_BANKS[0]
        statement = _statement("e", name, "2026-06-30")
        multi = compared_row(["user:現金", "user:其他資產"], 777001)
        single = compared_row(["user:現金"], 10)
        model = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            display="amount",
            entities=[_entity("e", name), _entity("f", LEGAL_BANKS[1])],
            statements=[statement, _statement("f", LEGAL_BANKS[1], "2026-06-30")],
            rows_by_statement={
                statement["statement_id"]: [multi],
                "f-2026-06-30": [single],
            },
        )
        mixed_cell = next(item for item in model["entities"] if item["canonical_zh"] == name)
        self.assertEqual(mixed_cell["kind"], "ambiguous")
        self.assertEqual(mixed_cell["rows"], [])
        self.assertEqual(mixed_cell["ambiguous_rows"][0]["debit"]["minor"], 777001)
        single_cell = next(item for item in model["entities"] if item["canonical_zh"] == LEGAL_BANKS[1])
        self.assertEqual(single_cell["kind"], "values")
        self.assertEqual(single_cell["rows"][0]["debit"]["minor"], 10)
        detail = build_entity_detail(
            entity_id="e",
            selected_date="2026-06-30",
            entities=[_entity("e", name)],
            statements=[statement],
            rows_by_statement={statement["statement_id"]: [multi]},
        )
        self.assertIn(multi, detail["unaligned"]["2026-06-30"])
        for item in detail["pivot"]:
            for period in item["cells"].values():
                self.assertNotIn(multi, period["rows"])

    def test_entity_unaligned_table_shows_value_states(self) -> None:
        row = {
            "label": "同一行",
            "label_raw": "同一行raw",
            "row_type": "item",
            "statement_order": 7,
            "mapping_status": "proposed",
            "candidates": [
                {"item_key": "user:現金"},
                {"item_key": "user:其他資產"},
            ],
            "debit_state": "unreadable",
            "credit_state": "dash",
            "debit": {"text": None, "reading": None},
            "credit": {"text": None, "reading": None},
            "debit_raw": "???",
            "credit_raw": "-",
        }
        periods = {
            date: {
                "kind": "gap",
                "reason": "沒有報表",
                "statements": [],
                "not_adopted": [],
            }
            for date in COMPARISON_DATES
        }
        model = {
            "canonical_zh": LEGAL_BANKS[0],
            "bucket_title": "本地法人商業銀行",
            "bucket_rule": "不可相加",
            "entity_type": "bank",
            "registry_status": "approved",
            "parent_entity_id": None,
            "merged_into_entity_id": None,
            "lifecycle_note": None,
            "duplicate_name": False,
            "window": list(COMPARISON_DATES),
            "periods": periods,
            "selected_date": "2026-06-30",
            "selected_rows_by_statement": [],
            "pivot": [],
            "unaligned": {date: [] for date in COMPARISON_DATES},
            "entity_id": "e",
        }
        model["unaligned"]["2026-06-30"] = [row]
        html = TEMPLATES.get_template("entity.html").render({
            "not_comparable": "未可安全比較",
            "window": list(COMPARISON_DATES),
            "buckets": [],
            "page_warnings": [],
            "mapping_statuses": (),
            "aggregate": {"reason": "不加總"},
            "model": model,
        })
        self.assertIn("未能以單一候選對齊", html)
        self.assertIn("unreadable", html)
        self.assertIn("dash", html)
        self.assertIn("raw ???", html)
        self.assertIn("raw -", html)

    def test_non_adopted_statement_stays_visible_beside_an_adopted_one(self) -> None:
        name = LEGAL_BANKS[0]
        balance = _statement("e", name, "2026-06-30", statement_type="balance_sheet")
        income = _statement("e", name, "2026-06-30", statement_type="income_statement", adopted=False)
        poison = 616161616
        income_row = {
            "statement_id": income["statement_id"],
            "statement_type": "income_statement",
            "mapping_status": "proposed",
            "candidates": [{"item_key": "user:總計", "item_status": "approved"}],
            "debit": {"minor": poison, "text": str(poison), "reading": None},
            "credit": {"minor": poison, "text": str(poison), "reading": None},
            "currency": "MOP",
            "unit_scale": 1,
        }
        coverage = build_coverage(
            entities=[_entity("e", name)],
            statements=[balance, income],
            rows_by_statement={income["statement_id"]: [income_row]},
        )
        cell = next(
            item for item in next(bucket for bucket in coverage["buckets"] if bucket["id"] == "legal")["entities"]
            if item["entity_id"] == "e"
        )["periods"]["2026-06-30"]
        self.assertEqual(cell["kind"], "usable")
        self.assertEqual([item["statement_type"] for item in cell["statements"]], ["balance_sheet"])
        self.assertEqual(cell["not_adopted"][0]["statement_type"], "income_statement")
        self.assertIsNone(cell["not_adopted"][0]["amounts"])
        self.assertIn("未 adopted", cell["not_adopted_reason"])
        self.assertNotIn(str(poison), str(cell))
        detail = build_entity_detail(
            entity_id="e",
            selected_date="2026-06-30",
            entities=[_entity("e", name)],
            statements=[balance, income],
            rows_by_statement={income["statement_id"]: [income_row]},
        )
        shown_ids = [block["statement"]["statement_id"] for block in detail["selected_rows_by_statement"]]
        self.assertEqual(shown_ids, [balance["statement_id"]])
        self.assertNotIn(str(poison), str(detail["selected_rows_by_statement"]))
        self.assertEqual(detail["periods"]["2026-06-30"]["not_adopted"][0]["statement_id"], income["statement_id"])
        compared = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:總計",
            display="amount",
            entities=[_entity("e", name)],
            statements=[balance, income],
            rows_by_statement={income["statement_id"]: [income_row]},
        )
        compared_cell = next(item for item in compared["entities"] if item["entity_id"] == "e")
        self.assertEqual(compared_cell["not_adopted"][0]["statement_type"], "income_statement")
        self.assertEqual(compared_cell["rows"], [])
        self.assertNotIn(str(poison), str(compared_cell))
        html = TEMPLATES.get_template("compare.html").render({
            "not_comparable": "未可安全比較",
            "window": list(COMPARISON_DATES),
            "buckets": [],
            "page_warnings": [],
            "mapping_statuses": (),
            "aggregate": {"reason": "不加總"},
            "model": {
                "bucket": "legal",
                "bucket_rule": "不可相加",
                "statement_date": "2026-06-30",
                "statement_type": "balance_sheet",
                "display": "amount",
                "needs_item": False,
                "scale_note": "",
                "draft_warnings": [],
                "available_items": [],
                "share": {"reason": "未計算"},
                "item_key": "user:總計",
                "entities": [compared_cell],
            },
        })
        self.assertIn("另有未 adopted 報表（income_statement）", html)
        self.assertIn("未 adopted", html)
        self.assertNotIn(str(poison), html)

    def test_project_metadata_rule_warns_without_rescaling(self) -> None:
        ok = _usable_summary(_statement("e", LEGAL_BANKS[0], "2026-06-30"), {})
        self.assertTrue(ok["metadata_compliant"])
        self.assertEqual(ok["notes"], [])
        foreign = _usable_summary(
            _statement("e", LEGAL_BANKS[0], "2026-06-30", currency="USD"),
            {},
        )
        self.assertFalse(foreign["metadata_compliant"])
        self.assertTrue(any("不是 MOP" in note for note in foreign["notes"]))
        for scale in (1000, 1000000, None):
            warned = _usable_summary(
                _statement("e", LEGAL_BANKS[0], "2026-06-30", unit_scale=scale),
                {},
            )
            self.assertFalse(warned["metadata_compliant"], scale)
            self.assertTrue(any("不是 1" in note and "沒有把金額乘或除" in note for note in warned["notes"]))
        name = LEGAL_BANKS[0]
        statement = _statement("e", name, "2026-06-30", unit_scale=1000)
        stored = 50
        row = {
            "statement_id": statement["statement_id"],
            "statement_type": "balance_sheet",
            "label": "總計",
            "mapping_status": "proposed",
            "candidates": [{"item_key": "user:總計", "item_status": "approved", "item_zh": "總計"}],
            "debit": format_minor(stored, None),
            "credit": format_minor(stored, None),
            "debit_state": "amount",
            "credit_state": "amount",
            "currency": "MOP",
            "unit_scale": 1000,
            "amount_decimal_places": None,
            "metadata_compliant": False,
            "metadata_notes": ["unit_scale 是 1000，不是 1。項目規則是 1，沒有把金額乘或除。"],
            "reporting_scope": "bank",
            "match_methods": [],
            "draft_warnings": [],
            "catalogue_current": True,
            "presented_as_approved_scale": False,
            "share": {"available": False, "value": None},
        }
        compared = build_compare(
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:總計",
            display="amount",
            entities=[_entity("e", name)],
            statements=[statement],
            rows_by_statement={statement["statement_id"]: [row]},
        )
        self.assertIn("currency = MOP、unit_scale = 1", compared["scale_note"])
        self.assertIn("沒有自動換算", compared["scale_note"])
        shown = next(item for item in compared["entities"] if item["kind"] == "values")
        self.assertEqual(shown["rows"][0]["debit"]["minor"], stored)
        self.assertNotEqual(shown["rows"][0]["debit"]["minor"], stored * 1000)


class HostAndDatabaseTests(unittest.TestCase):
    def test_only_loopback_is_accepted(self) -> None:
        self.assertEqual(resolve_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(resolve_host("localhost"), "127.0.0.1")
        self.assertEqual(resolve_host("::1"), "127.0.0.1")
        for host in ("0.0.0.0", "192.168.1.8", ""):
            with self.subTest(host=host):
                with self.assertRaises(SystemExit):
                    resolve_host(host)

    def test_host_header_allows_loopback_names_and_ports_only(self) -> None:
        for value in (
            "127.0.0.1",
            "127.0.0.1:8010",
            "127.0.0.1:1",
            "127.0.0.1:65535",
            "localhost",
            "localhost:80",
            "LOCALHOST:8000",
            "  localhost:8010  ",
        ):
            with self.subTest(value=value):
                self.assertTrue(host_header_allowed(value))
        for value in (
            None,
            "",
            "evil.example",
            "evil.example:8010",
            "127.0.0.1.evil.example",
            "localhost.evil.example",
            "0.0.0.0",
            "0.0.0.0:8010",
            "[::1]",
            "[::1]:8010",
            "127.0.0.1:8010:1",
            "127.0.0.1:",
            "localhost:0",
            "localhost:65536",
            "localhost:abc",
            "127.0.0.1:80, evil.example",
            "user@127.0.0.1",
        ):
            with self.subTest(value=value):
                self.assertFalse(host_header_allowed(value))

    def test_http_rejects_rebound_host_before_reading_the_database(self) -> None:
        missing = Path(tempfile.mkdtemp()) / "missing.sqlite"
        client = TestClient(create_app(missing), base_url="http://127.0.0.1")
        rejected = client.get("/api/coverage", headers={"Host": "evil.example"})
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("Host", rejected.json()["error"])
        self.assertNotIn("canonical_zh", rejected.text)
        allowed = client.get("/health", headers={"Host": "127.0.0.1"})
        self.assertEqual(allowed.status_code, 400)
        self.assertIn("找不到資料庫", allowed.json()["error"])

    def test_corrupt_or_locked_database_is_a_dashboard_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.sqlite"
            broken.write_bytes(b"this is not sqlite")
            with self.assertRaises(DashboardDataError) as corrupt:
                connect_readonly(broken)
            self.assertIn("不是可讀的 SQLite", str(corrupt.exception))
            client = TestClient(create_app(broken), base_url="http://127.0.0.1")
            response = client.get("/health")
            self.assertEqual(response.status_code, 400)
            self.assertIn("不是可讀的 SQLite", response.json()["error"])

            locked = Path(tmp) / "locked.sqlite"
            sqlite3.connect(locked).close()
            writer = sqlite3.connect(locked)
            try:
                writer.execute("BEGIN EXCLUSIVE")
                with self.assertRaises(DashboardDataError) as held:
                    connect_readonly(locked, timeout=0.05)
                self.assertIn("鎖住", str(held.exception))
            finally:
                writer.rollback()
                writer.close()

    def test_v5_path_is_refused_before_it_is_read_as_analysis(self) -> None:
        self.assertTrue(is_v5_analysis_path(Path("archive/database/macau_balancete.sqlite")))
        self.assertFalse(is_v5_analysis_path(Path("data/macau_balancete_v3.sqlite")))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "archive" / "database" / "macau_balancete.sqlite"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"this is not a database")
            with self.assertRaises(DashboardDataError) as caught:
                connect_readonly(target)
            self.assertIn("V5", str(caught.exception))

    def test_connection_is_query_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "my db" / "macau_balancete_v3.sqlite"
            path.parent.mkdir()
            build_fixture(path)
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            connection = connect_readonly(path)
            try:
                self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("UPDATE statements SET notes='x'")
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("CREATE TABLE should_not_exist(x)")
            finally:
                connection.close()
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class DashboardFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tempdir.name) / "fixture.sqlite"
        cls.meta = build_fixture(cls.db_path)
        cls.client = TestClient(create_app(cls.db_path), base_url="http://127.0.0.1")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_sql_against_real_views_matches_independent_usable_count(self) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            placeholders = ",".join("?" for _ in ADOPTED_NAMES)
            discovered = connection.execute(
                f"""
                SELECT DISTINCT s.statement_date
                FROM statements s
                JOIN reporting_entities e ON e.entity_id = s.reporting_entity_id
                WHERE e.canonical_zh IN ({placeholders})
                  AND length(s.statement_date) = 10
                ORDER BY s.statement_date
                """,
                tuple(ADOPTED_NAMES),
            ).fetchall()
            usable = connection.execute(
                f"""
                SELECT COUNT(*)
                FROM statements s
                JOIN reporting_entities e ON e.entity_id = s.reporting_entity_id
                WHERE e.canonical_zh IN ({placeholders})
                  AND length(s.statement_date) = 10
                  AND s.statement_status = 'active'
                  AND s.adopted_statement_extraction_id IS NOT NULL
                """,
                tuple(ADOPTED_NAMES),
            ).fetchone()[0]
            covered = connection.execute(
                f"""
                SELECT e.canonical_zh, s.statement_date, COUNT(*)
                FROM statements s
                JOIN reporting_entities e ON e.entity_id = s.reporting_entity_id
                WHERE e.canonical_zh IN ({placeholders})
                  AND length(s.statement_date) = 10
                  AND s.statement_status = 'active'
                  AND s.adopted_statement_extraction_id IS NOT NULL
                GROUP BY e.canonical_zh, s.statement_date
                """,
                tuple(ADOPTED_NAMES),
            ).fetchall()
        finally:
            connection.close()
        body = self.client.get("/api/coverage").json()
        self.assertEqual(body["usable_statement_count"], usable)
        self.assertEqual(
            body["gap_count"],
            len(ADOPTED_NAMES) * len(discovered) - len(covered),
        )
        self.assertEqual(body["window"], [row[0] for row in discovered])
        self.assertIn("2025-12-31", body["window"])
        self.assertFalse(body["mapping"]["safely_cross_comparable"])
        self.assertFalse(body["aggregate"]["computed"])
        self.assertIsNone(body["aggregate"]["legal_bank_sum"])
        self.assertIsNone(body["aggregate"]["all_fifteen_sum"])
        self.assertGreater(usable, 0)
        connection = connect_readonly(self.db_path)
        try:
            sample = queries.fetch_entities(connection)[0]
        finally:
            connection.close()
        self.assertIn("merged_into_entity_id", sample)
        self.assertIsNone(sample["merged_into_entity_id"])

    def test_coverage_groups_and_gaps_come_from_the_database(self) -> None:
        body = self.client.get("/api/coverage").json()
        buckets = {bucket["id"]: bucket for bucket in body["buckets"]}
        self.assertEqual(
            [item["canonical_zh"] for item in buckets["legal"]["entities"]],
            list(LEGAL_BANKS),
        )
        self.assertEqual(
            [item["canonical_zh"] for item in buckets["related"]["entities"]],
            list(RELATED_ENTITIES),
        )
        self.assertEqual(
            [item["canonical_zh"] for item in buckets["foreign_branch"]["entities"]],
            list(FOREIGN_BRANCHES),
        )
        self.assertTrue(all(bucket["summed"] is False for bucket in body["buckets"]))
        legal_names = {item["canonical_zh"] for item in buckets["legal"]["entities"]}
        related_names = {item["canonical_zh"] for item in buckets["related"]["entities"]}
        self.assertIn("中國工商銀行(澳門)股份有限公司", legal_names)
        self.assertIn("中國工商銀行(澳門)股份有限公司(集團)", related_names)
        self.assertNotIn("中國工商銀行(澳門)股份有限公司(集團)", legal_names)
        self.assertNotIn("中國工商銀行股份有限公司澳門分行", legal_names)

        def cell(bucket: str, name: str, date: str) -> dict:
            entity = next(item for item in buckets[bucket]["entities"] if item["canonical_zh"] == name)
            return entity["periods"][date]

        boc_gap = cell("legal", "中國銀行(澳門)股份有限公司", "2026-03-31")
        self.assertEqual(boc_gap["kind"], "gap")
        self.assertIn("reviewed", boc_gap["reason"])
        self.assertIsNone(boc_gap["amounts"])
        boc_open = cell("legal", "中國銀行(澳門)股份有限公司", "2026-06-30")
        self.assertEqual(boc_open["kind"], "usable")
        self.assertEqual(boc_open["statements"][0]["identity_status"], "proposed")
        self.assertEqual(boc_open["statements"][0]["metadata_status"], "proposed")
        commercial = cell("legal", "澳門商業銀行股份有限公司", "2026-09-30")
        self.assertEqual(commercial["kind"], "gap")
        self.assertIn("reviewed", commercial["reason"])
        branch_gap = cell("related", "中國銀行股份有限公司澳門分行", "2026-06-30")
        self.assertEqual(branch_gap["kind"], "gap")
        self.assertNotIn("reviewed", branch_gap["reason"])
        self.assertEqual(cell("related", "中國銀行股份有限公司澳門分行", "2026-09-30")["reason"], "沒有報表")
        self.assertEqual(cell("foreign_branch", "恒生銀行有限公司澳門分行", "2026-03-31")["reason"], "沒有報表")
        self.assertEqual(cell("foreign_branch", "恒生銀行有限公司澳門分行", "2026-06-30")["kind"], "usable")
        group = next(item for item in buckets["related"]["entities"] if item["canonical_zh"].endswith("(集團)"))
        self.assertEqual(group["entity_type"], "bank")
        self.assertIsNone(group["parent_entity_id"])
        libo = next(item for item in buckets["legal"]["entities"] if item["canonical_zh"] == "立橋銀行股份有限公司")
        self.assertEqual(libo["registry_status"], "proposed")
        outside_dates = [item["statement_date"] for item in body["outside_window"]]
        self.assertNotIn("2025-12-31", outside_dates)
        self.assertEqual(libo["periods"]["2025-12-31"]["kind"], "usable")
        sparse = next(item for item in body["date_notes"] if item["statement_date"] == "2025-12-31")
        self.assertFalse(sparse["complete_panel"])
        self.assertLess(sparse["adopted_count"], 15)
        self.assertIn("不是", sparse["note"])
        self.assertTrue(all(item["amounts"] is None for item in body["outside_window"]))
        encoded = str(body)
        for poison in POISONS:
            self.assertNotIn(str(poison), encoded)

    def test_compare_does_not_sum_rescale_or_mix(self) -> None:
        blocked = self.client.get("/api/compare", params={"bucket": "all", "statement_date": "2026-06-30"})
        self.assertEqual(blocked.status_code, 400)
        self.assertIsNone(blocked.json()["amounts"])
        outside = self.client.get("/api/compare", params={"bucket": "legal", "statement_date": "2025-12-31"})
        self.assertEqual(outside.status_code, 200)
        sparse = next(
            item for item in outside.json()["date_notes"]
            if item["statement_date"] == "2025-12-31"
        )
        self.assertFalse(sparse["complete_panel"])
        unknown = self.client.get("/api/compare", params={"bucket": "legal", "statement_date": "1999-01-01"})
        self.assertEqual(unknown.status_code, 400)
        catalogue = self.client.get(
            "/api/compare",
            params={"bucket": "legal", "statement_date": "2026-06-30"},
        ).json()
        self.assertTrue(catalogue["needs_item"])
        self.assertNotIn("111111", str(catalogue["available_items"]))
        keys = [item["item_key"] for item in catalogue["available_items"]]
        self.assertEqual(keys, sorted(keys))
        body = self.client.get(
            "/api/compare",
            params={
                "bucket": "legal",
                "statement_date": "2026-06-30",
                "item_key": "user:總計",
                "display": "amount",
                "entity_id": self.meta["outsider_entity_id"],
            },
        ).json()
        self.assertEqual([item["canonical_zh"] for item in body["entities"]], list(LEGAL_BANKS))
        self.assertIsNone(body["column_total"])
        self.assertIsNone(body["legal_bank_sum"])
        self.assertIsNone(body["ranking"])
        self.assertFalse(body["presented_as_approved_scale"])
        self.assertTrue(body["scale_mismatch"])
        minors = []
        for entity in body["entities"]:
            self.assertIsNone(entity["entity_total"])
            for row in entity["rows"]:
                minors.append(row["debit"]["minor"])
                self.assertEqual(row["statement_type"], "balance_sheet")
                self.assertFalse(row["presented_as_approved_scale"])
                self.assertIsNone(row["share"]["value"])
        self.assertEqual(sorted(minors), sorted(TOTALS.values()))
        self.assertNotIn(sum(TOTALS.values()), minors)
        bnu = next(item for item in body["entities"] if item["canonical_zh"] == "大西洋銀行股份有限公司")
        self.assertEqual(bnu["rows"][0]["debit"]["minor"], 50)
        self.assertEqual(bnu["rows"][0]["unit_scale"], 1000)
        self.assertIsNone(bnu["rows"][0]["debit"]["reading"])
        self.assertEqual(bnu["rows"][0]["mapping_status"], "proposed")
        self.assertTrue(any("不是總資產" in text for text in bnu["rows"][0]["draft_warnings"]))
        encoded = str(body)
        for poison in POISONS:
            self.assertNotIn(str(poison), encoded)
        share = self.client.get(
            "/api/compare",
            params={
                "bucket": "legal",
                "statement_date": "2026-06-30",
                "item_key": "user:總計",
                "display": "share",
            },
        ).json()
        self.assertEqual(share["display"], "share")
        self.assertIsNone(share["share"]["value"])
        self.assertNotIn("percent", share)

    def test_rows_keep_mapping_status_and_drop_hidden_amounts(self) -> None:
        libo = self.client.get(f"/api/statements/{self.meta['libo_statement_id']}").json()
        self.assertTrue(libo["usable"])
        statuses = [row["mapping_status"] for row in libo["rows"]]
        self.assertEqual(sorted(statuses), ["approved", "proposed", "unmapped"])
        approved = next(row for row in libo["rows"] if row["mapping_status"] == "approved")
        self.assertTrue(approved["also_proposed"])
        self.assertEqual(approved["label_raw"], "現金")
        self.assertIn("manual", approved["match_methods"])
        proposed = next(row for row in libo["rows"] if row["mapping_status"] == "proposed")
        self.assertEqual(proposed["candidates"][0]["item_key"], "user:總計")
        self.assertIn("bilingual_exact", proposed["match_methods"])
        self.assertNotIn(str(POISON_EXCLUDED), str(libo))
        inserted = self.client.get(f"/api/statements/{self.meta['insert_statement_id']}").json()
        insert_rows = [row for row in inserted["rows"] if row["mapping_status"] == "insert-direct"]
        self.assertEqual(len(insert_rows), 1)
        self.assertEqual(insert_rows[0]["debit"]["minor"], 50)
        self.assertTrue(insert_rows[0]["insert_without_ocr_label"])
        self.assertEqual(insert_rows[0]["candidates"][0]["item_key"], "user:現金")
        self.assertEqual(insert_rows[0]["candidates"][0]["item_status"], "approved")
        self.assertIsNone(insert_rows[0]["candidates"][0]["merged_into_standard_item_id"])
        self.assertTrue(insert_rows[0]["catalogue_current"])
        approved = next(row for row in libo["rows"] if row["mapping_status"] == "approved")
        self.assertEqual(approved["candidates"][0]["item_status"], "approved")
        self.assertTrue(approved["catalogue_current"])
        gap = self.client.get(f"/api/statements/{self.meta['boc_gap_statement_id']}").json()
        self.assertFalse(gap["usable"])
        self.assertEqual(gap["rows"], [])
        self.assertNotIn(str(POISON_NOT_ADOPTED), str(gap))
        outside = self.client.get(f"/api/statements/{self.meta['outside_statement_id']}").json()
        self.assertTrue(outside["usable"])
        self.assertTrue(outside["in_window"])
        self.assertIn(str(POISON_OUTSIDE), str(outside))
        missing = self.client.get(f"/api/statements/{self.meta['outsider_statement_id']}")
        self.assertEqual(missing.status_code, 404)
        outsider = self.client.get(f"/api/entities/{self.meta['outsider_entity_id']}")
        self.assertEqual(outsider.status_code, 404)

    def test_retired_and_merged_items_stay_visible(self) -> None:
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        body = self.client.get(f"/api/statements/{self.meta['lifecycle_statement_id']}").json()
        retired = next(
            row for row in body["rows"]
            if row["candidates"] and row["candidates"][0]["item_key"] == "user:已退役"
        )
        self.assertEqual(retired["mapping_status"], "approved")
        self.assertEqual(retired["candidates"][0]["item_status"], "retired")
        self.assertIsNone(retired["candidates"][0]["merged_into_standard_item_id"])
        self.assertFalse(retired["catalogue_current"])
        self.assertFalse(retired["presented_as_approved_scale"])
        merged = next(
            row for row in body["rows"]
            if row["mapping_status"] == "insert-direct"
        )
        self.assertEqual(merged["candidates"][0]["item_key"], "user:已合併")
        self.assertEqual(merged["candidates"][0]["item_status"], "merged")
        self.assertEqual(merged["candidates"][0]["merged_into_standard_item_id"], "si-cash")
        self.assertFalse(merged["catalogue_current"])
        self.assertEqual(merged["debit"]["minor"], 430043)
        page = self.client.get(f"/statements/{self.meta['lifecycle_statement_id']}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("user:已退役", page.text)
        self.assertIn("retired", page.text)
        self.assertIn("user:已合併", page.text)
        self.assertIn("merged", page.text)
        self.assertIn("si-cash", page.text)
        self.assertIn("科目不是現行有效項", page.text)
        compared = self.client.get(
            "/api/compare",
            params={
                "bucket": "legal",
                "statement_date": "2026-09-30",
                "item_key": "user:已退役",
            },
        ).json()
        taifung = next(item for item in compared["entities"] if item["canonical_zh"] == "大豐銀行股份有限公司")
        self.assertEqual(taifung["kind"], "values")
        self.assertEqual(taifung["rows"][0]["candidates"][0]["item_status"], "retired")
        self.assertFalse(taifung["rows"][0]["catalogue_current"])
        traced: list[str] = []
        connection = connect_readonly(self.db_path)
        try:
            connection.set_trace_callback(traced.append)
            queries.fetch_mappings(connection, [retired["statement_row_id"]])
            queries.fetch_inserts(connection, [self.meta["lifecycle_statement_id"]])
        finally:
            connection.close()
        self.assertTrue(traced)
        for sql in traced:
            self.assertTrue(
                sql.lstrip().upper().startswith("SELECT"),
                sql,
            )
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), before)

    def test_same_bank_view_does_not_invent_gap_values_or_mix_statement_types(self) -> None:
        boc = self.client.get(f"/api/entities/{self.meta['boc_entity_id']}?date=2026-03-31").json()
        self.assertEqual(boc["periods"]["2026-03-31"]["kind"], "gap")
        self.assertEqual(boc["selected_rows_by_statement"], [])
        self.assertNotIn(str(POISON_NOT_ADOPTED), str(boc))
        for item in boc["pivot"]:
            self.assertEqual(item["cells"]["2026-03-31"]["kind"], "gap")
            self.assertIsNone(item["cells"]["2026-03-31"]["total"])
            self.assertIsNone(item["total"])
        ocbc = self.client.get(
            "/api/entities/"
            + self.meta["entities"]["華僑銀行(澳門)股份有限公司"]
            + "?date=2026-06-30"
        ).json()
        types = [block["statement"]["statement_type"] for block in ocbc["selected_rows_by_statement"]]
        self.assertIn("balance_sheet", types)
        self.assertIn("income_statement", types)
        for item in ocbc["pivot"]:
            for row in item["cells"]["2026-06-30"]["rows"]:
                self.assertNotEqual(row["debit"]["minor"], POISON_OTHER_TYPE)
        income_rows = [
            row
            for block in ocbc["selected_rows_by_statement"]
            if block["statement"]["statement_type"] == "income_statement"
            for row in block["rows"]
        ]
        self.assertEqual(income_rows[0]["debit"]["minor"], POISON_OTHER_TYPE)

    def test_html_shows_status_and_does_not_write(self) -> None:
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        page = self.client.get("/coverage")
        self.assertEqual(page.status_code, 200)
        text = page.text
        for name in ADOPTED_NAMES:
            self.assertIn(name, text)
        self.assertNotIn("澳門華人銀行股份有限公司", text)
        self.assertIn("insert-direct", text)
        self.assertIn("proposed", text)
        self.assertIn("approved", text)
        self.assertIn("unmapped", text)
        self.assertIn("缺口", text)
        self.assertIn("不是總資產", text)
        for poison in POISONS:
            self.assertNotIn(str(poison), text)
        compare = self.client.get(
            "/compare",
            params={"bucket": "legal", "statement_date": "2026-06-30", "item_key": "user:總計"},
        )
        self.assertEqual(compare.status_code, 200)
        self.assertIn("沒有合計欄", compare.text)
        self.assertIn("proposed，不可當成已核准規模或排名。", compare.text)
        self.assertNotIn(str(sum(TOTALS.values())), compare.text)
        for poison in POISONS:
            self.assertNotIn(str(poison), compare.text)
        share = self.client.get(
            "/compare",
            params={
                "bucket": "legal",
                "statement_date": "2026-06-30",
                "item_key": "user:總計",
                "display": "share",
            },
        )
        self.assertIn("未計算", share.text)
        self.assertNotIn("%", share.text)
        statement = self.client.get(f"/statements/{self.meta['libo_statement_id']}")
        self.assertIn("Workbench 已標記，不是財務接受", statement.text)
        self.assertIn("insert-direct", self.client.get(f"/statements/{self.meta['insert_statement_id']}").text)
        statement_url = f"/api/statements/{self.meta['libo_statement_id']}"
        self.assertEqual(self.client.post(statement_url).status_code, 405)
        self.assertEqual(self.client.post(statement_url + "/adopt").status_code, 404)
        aggregate = self.client.get("/api/aggregate")
        self.assertFalse(aggregate.json()["computed"])
        self.assertIsNone(aggregate.json()["amounts"])
        for host in ("127.0.0.1", "127.0.0.1:8010", "localhost", "localhost:8010"):
            response = self.client.get("/health", headers={"Host": host})
            self.assertEqual(response.status_code, 200, host)
        for host in ("evil.example", "evil.example:8010", "127.0.0.1.evil.example", "0.0.0.0:8010"):
            response = self.client.get("/api/coverage", headers={"Host": host})
            self.assertEqual(response.status_code, 400, host)
            self.assertNotIn("中國銀行(澳門)股份有限公司", response.text)
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("<svg", home.text)
        self.assertNotIn("<th>canonical_zh</th>", home.text)
        health = self.client.get("/health").json()
        self.assertTrue(health["read_only"])
        self.assertFalse(health["authentication"])
        self.assertEqual(health["host_policy"], "127.0.0.1")
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), before)
        self.assertFalse(Path(str(self.db_path) + "-wal").exists())


    def test_batch_page_names_dates_and_working_rules(self) -> None:
        page = self.client.get("/batch", params={"bucket": "legal"})
        self.assertEqual(page.status_code, 200)
        text = page.text
        self.assertIn("國際銀行", text)
        self.assertIn("商業銀行", text)
        self.assertNotIn("澳國", text)
        self.assertNotIn("澳商", text)
        self.assertIn("不是父項的空白金額按工作規則顯示為 0", text)
        self.assertIn("不是金管局官方", text)
        self.assertIn("2025-12-31", text)
        self.assertIn("不是 15 家完整比較", text)
        self.assertIn("user:AMCM存款", text)
        self.assertNotIn("不良貸款", text)
        legal = self.client.get("/api/coverage").json()
        icbc = next(
            entity for bucket in legal["buckets"] if bucket["id"] == "legal"
            for entity in bucket["entities"]
            if entity["canonical_zh"] == "中國工商銀行(澳門)股份有限公司"
            and entity.get("entity_id")
        )
        browse = self.client.get(f"/entities/{icbc['entity_id']}?date=2026-06-30")
        self.assertEqual(browse.status_code, 200)
        self.assertIn("2026-06-30", browse.text)
        mixed = self.client.get("/batch", params={"bucket": "all"})
        self.assertEqual(mixed.status_code, 400)


class ChartBoundaryTests(unittest.TestCase):
    def _row(self, item_key: str, minor: int | None, *, debit_state="amount", credit_state="blank",
             credit_minor=None, item_status="approved", keys=None, currency="MOP", unit_scale=1,
             mapping_status="proposed") -> dict:
        chosen = keys or [item_key]
        return {
            "statement_id": "s",
            "statement_type": "balance_sheet",
            "label": item_key,
            "label_raw": item_key,
            "row_type": "item",
            "statement_order": 1,
            "mapping_status": mapping_status,
            "candidates": [
                {
                    "item_key": key,
                    "item_zh": key,
                    "item_status": item_status,
                    "merged_into_standard_item_id": None,
                    "catalogue_current": item_status == "approved",
                }
                for key in chosen
            ],
            "catalogue_current": item_status == "approved" and len(chosen) == 1,
            "debit_state": debit_state,
            "credit_state": credit_state,
            "debit": {"minor": minor, "text": None if minor is None else str(minor), "reading": None},
            "credit": {"minor": credit_minor, "text": None if credit_minor is None else str(credit_minor), "reading": None},
            "currency": currency,
            "unit_scale": unit_scale,
            "metadata_compliant": currency == "MOP" and unit_scale == 1,
            "amount_decimal_places": 2,
            "reporting_scope": "bank",
        }

    def _view(self, rows_by_name_date, **kwargs):
        from phase1_dashboard.charts import build_chart_view
        names = LEGAL_BANKS[:4]
        entities = [_entity(f"e{i}", name) for i, name in enumerate(names)]
        statements = []
        rows = {}
        for entity, name in zip(entities, names):
            for date in COMPARISON_DATES:
                spec = rows_by_name_date.get((name, date))
                if spec is None:
                    continue
                statement = _statement(entity["entity_id"], name, date)
                statements.append(statement)
                rows[statement["statement_id"]] = spec if isinstance(spec, list) else [spec]
        return build_chart_view(
            entities=entities,
            statements=statements,
            rows_by_statement=rows,
            **kwargs,
        )

    def test_bars_follow_perimeter_order_not_magnitude(self) -> None:
        name_a, name_b, name_c = LEGAL_BANKS[:3]
        view = self._view(
            {
                (name_a, "2026-06-30"): self._row("user:現金", 1),
                (name_b, "2026-06-30"): self._row("user:現金", 999),
                (name_c, "2026-06-30"): self._row("user:現金", 50),
            },
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            entity_id=None,
        )
        included = [slot["canonical_zh"] for slot in view["cross_bank"]["slots"] if slot["included_in_chart"]]
        self.assertEqual(included, [name_a, name_b, name_c])
        self.assertLess(
            view["cross_bank"]["svg"].find(f'data-name="{name_a}"'),
            view["cross_bank"]["svg"].find(f'data-name="{name_b}"'),
        )
        self.assertFalse(view["cross_bank"]["ranked"])
        self.assertFalse(view["cross_bank"]["summed"])
        self.assertIsNone(view["cross_bank"].get("column_total"))
        self.assertNotIn("999", view["cross_bank"]["order"][0])

    def test_unsafe_rows_stay_out_of_the_chart(self) -> None:
        name = LEGAL_BANKS[0]
        other = LEGAL_BANKS[1]
        view = self._view(
            {
                (name, "2026-06-30"): self._row("user:現金", 20, keys=["user:現金", "user:其他資產"]),
                (other, "2026-06-30"): self._row("user:現金", 30, item_status="retired"),
                (LEGAL_BANKS[2], "2026-06-30"): self._row("user:現金", 40, unit_scale=1000),
                (LEGAL_BANKS[3], "2026-06-30"): self._row("user:現金", 15, credit_state="amount", credit_minor=15),
            },
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            entity_id=None,
        )
        self.assertFalse(view["cross_bank"]["drawn"])
        self.assertIsNone(view["cross_bank"]["svg"])
        statuses = {slot["canonical_zh"]: slot["status"] for slot in view["cross_bank"]["slots"]}
        self.assertEqual(statuses[name], "ambiguous")
        self.assertEqual(statuses[other], "inactive_candidate")
        self.assertEqual(statuses[LEGAL_BANKS[2]], "metadata")
        self.assertEqual(statuses[LEGAL_BANKS[3]], "chart")
        for slot in view["cross_bank"]["slots"]:
            self.assertIsNone(slot["minor"])

    def test_missing_quarter_is_a_gap_not_zero(self) -> None:
        name = LEGAL_BANKS[0]
        view = self._view(
            {
                (name, "2026-03-31"): self._row("user:現金", 10),
                (LEGAL_BANKS[1], "2026-06-30"): self._row("user:現金", 1),
                (name, "2026-09-30"): self._row("user:現金", 30),
            },
            bucket_id="legal",
            statement_date="2026-09-30",
            item_key="user:現金",
            entity_id="e0",
        )
        trend = {slot["statement_date"]: slot for slot in view["trend"]["slots"]}
        self.assertTrue(trend["2026-03-31"]["included_in_chart"])
        self.assertEqual(trend["2026-06-30"]["status"], "gap")
        self.assertIsNone(trend["2026-06-30"]["minor"])
        self.assertNotIn('data-minor="0"', view["trend"]["svg"])
        self.assertEqual(view["trend"]["svg"].count('class="trend-line"'), 0)
        self.assertEqual(view["trend"]["svg"].count("<circle"), 2)

    def test_equal_two_sided_zero_does_not_block_the_trend(self) -> None:
        name = LEGAL_BANKS[0]
        view = self._view(
            {
                (name, "2026-03-31"): self._row(
                    "user:現金", 0, credit_state="amount", credit_minor=0
                ),
                (name, "2026-06-30"): self._row("user:現金", 100),
            },
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            entity_id="e0",
        )
        trend = {slot["statement_date"]: slot for slot in view["trend"]["slots"]}
        self.assertTrue(trend["2026-03-31"]["included_in_chart"])
        self.assertEqual(trend["2026-03-31"]["minor"], 0)
        self.assertEqual(trend["2026-03-31"]["display"], "0.00")
        self.assertTrue(view["trend"]["drawn"])
        self.assertTrue(view["trend"]["is_trend"])
        self.assertEqual(view["trend"]["side"], "debit")
        self.assertNotIn(
            "借貸淨額（借方與貸方相等）", view["trend"]["svg"]
        )
        self.assertIn("借方", view["trend"]["svg"])

    def test_equal_two_sided_zero_matches_the_other_bank_side(self) -> None:
        name_a, name_b = LEGAL_BANKS[:2]
        view = self._view(
            {
                (name_a, "2026-06-30"): self._row(
                    "user:現金", 0, credit_state="amount", credit_minor=0
                ),
                (name_b, "2026-06-30"): self._row("user:現金", 100),
            },
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            entity_id=None,
        )
        self.assertTrue(view["cross_bank"]["drawn"])
        self.assertIsNotNone(view["cross_bank"]["svg"])
        self.assertEqual(view["cross_bank"]["side"], "debit")
        self.assertNotIn(
            "借貸淨額（借方與貸方相等）", view["cross_bank"]["svg"]
        )

    def test_one_bank_does_not_become_a_cross_bank_chart(self) -> None:
        name = LEGAL_BANKS[0]
        view = self._view(
            {(name, "2026-06-30"): self._row("user:現金", 10)},
            bucket_id="legal",
            statement_date="2026-06-30",
            item_key="user:現金",
            entity_id="e0",
        )
        self.assertFalse(view["cross_bank"]["drawn"])
        self.assertIsNone(view["cross_bank"]["svg"])
        self.assertTrue(view["trend"]["drawn"])
        self.assertFalse(view["financially_validated"])
        self.assertFalse(view["is_total_assets"])


class BatchWorkingRuleTests(unittest.TestCase):
    def _line(
        self,
        key: str,
        *,
        credit: int | None = None,
        debit: int | None = None,
        parent: bool = False,
        debit_state: str | None = None,
        credit_state: str | None = None,
        places: int | None = 2,
    ) -> dict:
        if debit_state is None:
            debit_state = "amount" if debit is not None else "blank"
        if credit_state is None:
            credit_state = "amount" if credit is not None else "blank"
        return {
            "statement_row_id": "sr-" + key,
            "statement_type": "balance_sheet",
            "label": key,
            "row_type": "heading" if parent else "item",
            "is_parent_item": parent,
            "statement_order": 1,
            "mapping_status": "proposed",
            "candidates": [{
                "item_key": key,
                "item_zh": key,
                "item_status": "approved",
                "merged_into_standard_item_id": None,
                "is_catalogue_parent": parent,
                "catalogue_current": True,
            }],
            "catalogue_current": True,
            "debit_state": debit_state,
            "credit_state": credit_state,
            "debit": {"minor": debit, "text": None, "reading": None},
            "credit": {"minor": credit, "text": None, "reading": None},
            "currency": "MOP",
            "unit_scale": 1,
            "metadata_compliant": True,
            "amount_decimal_places": places,
            "reporting_scope": "bank",
        }

    def _view(self, specs: dict[tuple[str, str], list[dict]], **kwargs):
        from phase1_dashboard.working import build_batch_view
        names = []
        for name, _date in specs:
            if name not in names:
                names.append(name)
        entities = [_entity(f"e{index}", name) for index, name in enumerate(names)]
        by_name = {entity["canonical_zh"]: entity for entity in entities}
        statements = []
        rows: dict[str, list] = {}
        for (name, date), lines in specs.items():
            statement = _statement(by_name[name]["entity_id"], name, date)
            statements.append(statement)
            stamped = []
            for line in lines:
                row = dict(line)
                row["statement_id"] = statement["statement_id"]
                stamped.append(row)
            rows[statement["statement_id"]] = stamped
        return build_batch_view(
            entities=entities,
            statements=statements,
            rows_by_statement=rows,
            **kwargs,
        )

    def _deposits(self, *, notice_credit: int | None, demand_mop: int | None, demand_fx: int | None) -> list[dict]:
        lines = [
            self._line("user:活期存款>澳門元", credit=demand_mop),
            self._line("user:活期存款>外幣", credit=demand_fx),
            self._line("user:定期存款>澳門元", credit=300),
            self._line("user:定期存款>外幣", credit=40),
            self._line("user:通知存款>澳門元", credit=notice_credit),
            self._line("user:通知存款>外幣", credit=0),
            self._line("user:公共機構存款", credit=50),
            self._line("user:AMCM存款>澳門元", credit=9_000_000),
            self._line("user:放款", debit=800),
        ]
        if notice_credit is None:
            lines[4] = self._line("user:通知存款>澳門元")
        return lines

    def test_display_names_replace_awkward_abbreviations(self) -> None:
        from phase1_dashboard.scope import display_name
        self.assertEqual(display_name("澳門國際銀行股份有限公司"), "國際銀行")
        self.assertEqual(display_name("澳門商業銀行股份有限公司"), "商業銀行")
        self.assertNotIn("澳國", display_name("澳門國際銀行股份有限公司"))
        self.assertNotIn("澳商", display_name("澳門商業銀行股份有限公司"))
        self.assertEqual(display_name("中國工商銀行股份有限公司澳門分行"), "工銀分行")

    def test_non_parent_blank_is_working_zero_and_parent_blank_is_not(self) -> None:
        name = LEGAL_BANKS[0]
        view = self._view(
            {(name, "2026-06-30"): self._deposits(notice_credit=None, demand_mop=1000, demand_fx=200)},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        slot = view["deposits"][0]
        self.assertTrue(slot["included"])
        self.assertTrue(slot["blank_as_zero"])
        self.assertEqual(slot["minor"], 1000 + 200 + 300 + 40 + 0 + 0 + 50)
        self.assertNotEqual(slot["minor"], slot["minor"] + 9_000_000)
        self.assertTrue(slot["amcm_present"])
        self.assertIn("不是父項的空白金額按工作規則顯示為 0", view["footnotes"][0])
        piece = slot["components"][0]["pieces"][0]
        self.assertEqual(piece["mapping_status"], "proposed")
        self.assertEqual(piece["item_key"], "user:活期存款>澳門元")
        self.assertTrue(piece["source_label"])
        child_blank = self._view(
            {(name, "2026-06-30"): self._deposits(notice_credit=0, demand_mop=None, demand_fx=200)},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        demand = child_blank["deposits"][0]
        self.assertTrue(demand["included"])
        self.assertTrue(demand["blank_as_zero"])
        self.assertEqual(demand["minor"], 0 + 200 + 300 + 40 + 0 + 0 + 50)
        self.assertTrue(child_blank["ratios"][0]["included"])
        dashed = self._deposits(notice_credit=0, demand_mop=1000, demand_fx=200)
        dashed[3] = self._line(
            "user:定期存款>外幣", debit_state="dash", credit_state="blank",
        )
        not_blank = self._view(
            {(name, "2026-06-30"): dashed},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        self.assertFalse(not_blank["deposits"][0]["included"])
        self.assertIn("不是 0", not_blank["deposits"][0]["reason"])
        self.assertNotIn("父項", not_blank["deposits"][0]["reason"])

    def test_bnu_parent_blank_is_not_zero(self) -> None:
        bnu = "大西洋銀行股份有限公司"
        lines = [
            self._line("user:活期存款", parent=True),
            self._line("user:活期存款>外幣", credit=30),
            self._line("user:定期存款", credit=200, parent=True),
            self._line("user:定期存款>外幣", credit=20),
            self._line("user:通知存款", credit=0, parent=True),
            self._line("user:通知存款>外幣", credit=0),
            self._line("user:公共機構存款", credit=15),
            self._line("user:放款", debit=100),
        ]
        view = self._view(
            {(bnu, "2026-06-30"): lines},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        slot = next(item for item in view["deposits"] if item["canonical_zh"] == bnu)
        self.assertFalse(slot["included"])
        self.assertIsNone(slot["minor"])
        self.assertIn("父項", slot["reason"])
        self.assertIn("空白不當 0", slot["reason"])
        ratio = next(item for item in view["ratios"] if item["canonical_zh"] == bnu)
        self.assertFalse(ratio["included"])

    def test_branch_demand_blank_child_completes_with_zero(self) -> None:
        branch = "中國工商銀行股份有限公司澳門分行"
        lines = [
            self._line("user:活期存款>澳門元"),
            self._line("user:活期存款>外幣", credit=500),
            self._line("user:定期存款>澳門元", credit=10),
            self._line("user:定期存款>外幣", credit=10),
            self._line("user:通知存款>澳門元"),
            self._line("user:通知存款>外幣"),
            self._line("user:公共機構存款", credit=10),
            self._line("user:放款", debit=400),
            self._line("user:AMCM存款", credit=8_000_000),
        ]
        view = self._view(
            {(branch, "2026-06-30"): lines},
            bucket_id="related",
            statement_date="2026-06-30",
        )
        slot = next(item for item in view["deposits"] if item["canonical_zh"] == branch)
        self.assertEqual(slot["display_name"], "工銀分行")
        self.assertTrue(slot["included"])
        self.assertTrue(slot["blank_as_zero"])
        self.assertEqual(slot["minor"], 0 + 500 + 10 + 10 + 0 + 0 + 10)
        self.assertNotIn("8000000", str(slot["minor"]))
        ratio = next(item for item in view["ratios"] if item["canonical_zh"] == branch)
        loan = next(item for item in view["loans"] if item["canonical_zh"] == branch)
        self.assertTrue(ratio["included"])
        self.assertTrue(loan["included"])
        self.assertIn("空白", view["footnotes"][0])

    def test_unadopted_and_missing_periods_are_not_zero(self) -> None:
        name = LEGAL_BANKS[0]
        statement = _statement("e0", name, "2026-06-30", adopted=False)
        other = _statement("e0", name, "2026-03-31")
        rows = {other["statement_id"]: [self._line("user:放款", debit=10)]}
        rows[other["statement_id"]][0]["statement_id"] = other["statement_id"]
        from phase1_dashboard.working import build_batch_view
        model = build_batch_view(
            bucket_id="legal",
            statement_date="2026-06-30",
            entity_id=None,
            entities=[_entity("e0", name)],
            statements=[statement, other],
            rows_by_statement=rows,
        )
        self.assertFalse(model["loans"][0]["included"])
        self.assertIsNone(model["loans"][0]["minor"])
        self.assertIn("不是 0", model["loans"][0]["reason"])
        sparse = next(item for item in model["date_notes"] if item["statement_date"] == "2026-03-31")
        self.assertFalse(sparse["complete_panel"])
        self.assertEqual(sparse["adopted_count"], 1)

    def test_both_amount_sides_are_a_labelled_net(self) -> None:
        name = LEGAL_BANKS[2]
        lines = self._deposits(notice_credit=0, demand_mop=100, demand_fx=20)
        lines[-1] = self._line("user:放款", debit=500, credit=100)
        view = self._view(
            {(name, "2026-06-30"): lines},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        loan = next(item for item in view["loans"] if item["canonical_zh"] == name)
        self.assertTrue(loan["included"])
        self.assertTrue(loan["net"])
        self.assertEqual(loan["minor"], 400)
        self.assertIn("借貸淨額", view["loan_svg"])
        self.assertIn("大豐", loan["display_name"])

    def test_bnu_uses_parent_mop_and_buckets_stay_separate(self) -> None:
        bnu = "大西洋銀行股份有限公司"
        legal = "中國工商銀行(澳門)股份有限公司"
        group = "中國工商銀行(澳門)股份有限公司(集團)"
        bnu_lines = [
            self._line("user:活期存款", credit=700, parent=True),
            self._line("user:活期存款>外幣", credit=30),
            self._line("user:定期存款", credit=200, parent=True),
            self._line("user:定期存款>外幣", credit=20),
            self._line("user:通知存款", credit=0, parent=True),
            self._line("user:通知存款>外幣"),
            self._line("user:公共機構存款", credit=15),
            self._line("user:放款", debit=500, credit=0),
        ]
        twin = [self._line("user:放款", debit=500)]
        view = self._view(
            {
                (bnu, "2026-06-30"): bnu_lines,
                (legal, "2026-06-30"): twin,
                (group, "2026-06-30"): twin,
            },
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        names = [slot["canonical_zh"] for slot in view["loans"]]
        self.assertIn(bnu, names)
        self.assertIn(legal, names)
        self.assertNotIn(group, names)
        bnu_slot = next(slot for slot in view["deposits"] if slot["canonical_zh"] == bnu)
        self.assertTrue(bnu_slot["included"])
        self.assertTrue(bnu_slot["blank_as_zero"])
        self.assertEqual(bnu_slot["minor"], 700 + 30 + 200 + 20 + 0 + 0 + 15)
        self.assertEqual(view["loans"][names.index(bnu)]["net"], True)
        self.assertIn("大西洋", view["footnotes"][3])
        related = self._view(
            {
                (bnu, "2026-06-30"): bnu_lines,
                (legal, "2026-06-30"): twin,
                (group, "2026-06-30"): twin,
            },
            bucket_id="related",
            statement_date="2026-06-30",
        )
        related_names = [slot["canonical_zh"] for slot in related["loans"]]
        self.assertIn(group, related_names)
        self.assertNotIn(legal, related_names)
        self.assertNotIn(bnu, related_names)

    def test_null_or_mixed_decimal_places_block_deposit_and_ldr(self) -> None:
        name = LEGAL_BANKS[0]
        missing = self._deposits(notice_credit=0, demand_mop=1000, demand_fx=200)
        missing[0] = self._line("user:活期存款>澳門元", credit=1000, places=None)
        view = self._view(
            {(name, "2026-06-30"): missing},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        slot = view["deposits"][0]
        self.assertFalse(slot["included"])
        self.assertIsNone(slot["minor"])
        self.assertIsNone(slot["display"])
        self.assertIn("amount_decimal_places", slot["reason"])
        self.assertFalse(view["ratios"][0]["included"])
        self.assertIsNone(view["deposit_svg"])
        mixed = self._deposits(notice_credit=0, demand_mop=1000, demand_fx=200)
        mixed[3] = self._line("user:定期存款>外幣", credit=40, places=None)
        mixed_view = self._view(
            {(name, "2026-06-30"): mixed},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        mixed_slot = mixed_view["deposits"][0]
        self.assertFalse(mixed_slot["included"])
        self.assertIsNone(mixed_slot["minor"])
        self.assertIn("amount_decimal_places", mixed_slot["reason"])
        self.assertIsNone(mixed_view["deposit_svg"])

    def test_credit_side_loan_stays_negative(self) -> None:
        name = LEGAL_BANKS[0]
        lines = self._deposits(notice_credit=0, demand_mop=1000, demand_fx=200)
        lines[-1] = self._line("user:放款", debit=100, credit=500)
        view = self._view(
            {(name, "2026-06-30"): lines},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        loan = next(item for item in view["loans"] if item["canonical_zh"] == name)
        self.assertTrue(loan["included"])
        self.assertEqual(loan["minor"], -400)
        self.assertEqual(loan["display"], "-4.00")
        self.assertIn('data-sign="neg"', view["loan_svg"])
        self.assertIn("-4.00", view["loan_svg"])
        self.assertIn('class="axis-line"', view["loan_svg"])

    def test_negative_deposit_component_is_not_stacked(self) -> None:
        name = LEGAL_BANKS[0]
        lines = self._deposits(notice_credit=0, demand_mop=1000, demand_fx=200)
        lines[0] = self._line("user:活期存款>澳門元", debit=800, credit=100)
        view = self._view(
            {(name, "2026-06-30"): lines},
            bucket_id="legal",
            statement_date="2026-06-30",
        )
        slot = view["deposits"][0]
        self.assertFalse(slot["included"])
        self.assertIsNone(slot["minor"])
        self.assertIn("負數", slot["reason"])
        self.assertIsNone(view["deposit_svg"])
        self.assertFalse(view["ratios"][0]["included"])

    def test_batch_defaults_to_the_latest_adopted_balance_sheet(self) -> None:
        from phase1_dashboard.working import build_batch_view
        name = LEGAL_BANKS[0]
        adopted = _statement("e0", name, "2026-06-30")
        later = _statement("e0", name, "2026-09-30", adopted=False)
        row = self._line("user:放款", debit=10)
        row["statement_id"] = adopted["statement_id"]
        model = build_batch_view(
            bucket_id="legal",
            statement_date=None,
            entity_id=None,
            entities=[_entity("e0", name)],
            statements=[adopted, later],
            rows_by_statement={adopted["statement_id"]: [row]},
        )
        self.assertEqual(model["statement_date"], "2026-06-30")
        loan = next(item for item in model["loans"] if item["canonical_zh"] == name)
        self.assertTrue(loan["included"])


if __name__ == "__main__":
    unittest.main()
