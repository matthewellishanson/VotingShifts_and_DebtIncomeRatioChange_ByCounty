import sys
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voting_debt.historical import (
    KC_ID, RELEASE, compare_official_totals, contest_id, missing_house_parts, result_row, schedule,
)
from voting_debt.pipeline import margin


def line(district, party, votes, ballot="both_major_parties"):
    return dict(
        district=district, contest_id=contest_id("KS", 2024, "house", district),
        party_group=party, votes=votes, ballot_status=ballot, source_dataset=RELEASE, source_version="1.0.0",
        source="fixture", source_quality_flags="", source_geography_code="20091", source_geography_name="Johnson",
    )


class HistoricalElections(unittest.TestCase):
    def test_office_schedule_and_senate_classes(self):
        self.assertEqual([y for y in range(2000, 2025, 2) if schedule("KS", y, "senate") is not None],
                         [2002, 2004, 2008, 2010, 2014, 2016, 2020, 2022])
        self.assertEqual([y for y in range(2000, 2025, 2) if schedule("MO", y, "senate") is not None],
                         [2000, 2004, 2006, 2010, 2012, 2016, 2018, 2022, 2024])
        self.assertEqual(schedule("MO", 2024, "senate"), "1")
        self.assertEqual(schedule("MO", 2022, "senate"), "3")
        self.assertIsNone(schedule("KS", 2022, "president"))
        self.assertEqual(schedule("KS", 2022, "house"), "")

    def test_house_totals_add_party_lines_and_parts_before_margin(self):
        result = result_row(
            ("KS", 2024, "house", "20091"),
            [line("02", "DEM", 7), line("02", "REP", 2), line("02", "OTHER", 1),
             line("03", "DEM", 30), line("03", "REP", 60)],
            "", "Johnson", set(), set(),
        )
        self.assertEqual(result["total_votes"], 100)
        self.assertEqual(result["n_districts"], 2)
        self.assertEqual(result["return_status"], "complete")
        self.assertEqual(margin(result["dem_votes"], result["rep_votes"], result["total_votes"]), -25)

    def test_observed_part_keeps_votes_while_missing_portion_holds_county(self):
        rows = [line("02", "DEM", 8), line("02", "REP", 2)]
        key = ("KS", 2024, "house", "20091")
        county = result_row(key, rows, "", "Johnson", set(), set(), missing={"03"})
        missing = result_row(key, [], "03", "Johnson", set(), set(), missing={"03"})
        observed = result_row(key, rows, "02", "Johnson", set(), set())
        self.assertEqual((county["return_status"], county["total_votes"]), ("partial", 10))
        self.assertEqual((missing["return_status"], missing["total_votes"]), ("missing", None))
        self.assertEqual((observed["return_status"], observed["total_votes"]), ("complete", 10))

    def test_tabulated_unopposed_contest_and_no_ballot_portion_are_distinct(self):
        key = ("KS", 2024, "house", "20091")
        rows = [line("02", "DEM", 8), line("02", "REP", 2),
                line("03", "REP", 90, "unopposed_tabulated")]
        county = result_row(key, rows, "", "Johnson", set(), set())
        omitted = result_row(key, [], "03", "Johnson", set(), set(), omitted={"03"})
        self.assertEqual(county["return_status"], "observed_noncomparable_ballot")
        self.assertEqual(omitted["return_status"], "unopposed_no_ballot")
        self.assertIsNone(omitted["total_votes"])

    def test_separate_city_and_county_hold_preserve_votes(self):
        row = line("", "REP", 12)
        city = result_row(("MO", 2024, "president", KC_ID), [row], "", "Kansas City", {"29095"}, set())
        county = result_row(("MO", 2024, "president", "29095"), [row], "", "Jackson", {"29095"}, set())
        self.assertIsNone(city["county_fips"])
        self.assertEqual(county["county_fips"], "29095")
        self.assertEqual(city["geography_status"], "separate_reporting_unit")
        self.assertEqual(county["geography_status"], "needs_reconciliation")
        self.assertEqual(city["total_votes"], 12)
        self.assertIsNone(county["margin_pp"])

    def test_absent_house_portion_checks_only_other_years_of_same_map(self):
        parts = defaultdict(set, {("MO", year): {("29101", "04"), ("29101", "05")}
                                  for year in (2002, 2004, 2006, 2008, 2010)})
        parts["MO", 2002].remove(("29101", "05"))
        self.assertEqual(dict(missing_house_parts(parts, {})), {("MO", 2002, "29101"): {"05"}})
        self.assertEqual(dict(missing_house_parts(parts, {("MO", 2002, "29101"): {"05"}})), {})

    def test_official_jurisdiction_check_does_not_modify_candidate_counts(self):
        key = dict(state="MO", year="2024", office="house", district="05")
        candidates = [dict(key, year=2024, votes=50)]
        units = [dict(key, total_votes="47", dem_votes="22", rep_votes="20", other_votes="5")]
        controls = [dict(key, official_total_votes="100", subtract_separate_kansas_city="yes", source_url="fixture")]
        check, = compare_official_totals(candidates, units, controls)
        self.assertEqual(check["remaining_difference"], 3)
        self.assertEqual(candidates[0]["votes"], 50)


if __name__ == "__main__":
    unittest.main()
