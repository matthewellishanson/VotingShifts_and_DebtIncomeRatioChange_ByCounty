"""Heideman v1.0.0 adapter and coverage audit for KS/MO regular elections."""
import csv
import io
import json
from collections import Counter, defaultdict
from zipfile import ZipFile

from .pipeline import digest, load_config, margin, read_csv, write_csv, write_json

YEARS = range(2000, 2025, 2)
OFFICES = ("president", "house", "senate")
# U.S. Senate classes, per the Senate Historical Office's state rosters.
SENATE_CLASSES = {"KS": (2, 3), "MO": (1, 3)}
MAP_ERAS = (range(1996, 2001, 2), range(2002, 2011, 2), range(2012, 2021, 2), range(2022, 2025, 2))
PARTIES = ("DEM", "REP", "OTHER")
VOTE_FIELDS = ("dem_votes", "rep_votes", "other_votes", "total_votes")
RELEASE = "Heideman"
MEDSL = "MEDSL"
KC_ID = "MO-KANSAS-CITY"


def zip_rows(archive, member):
    with archive.open(member) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def county_universe(root, config):
    """Use the same county equivalents as the demo, with no debt fields."""
    path = root / "data/raw/fed/county_debt_ks_mo.csv"
    rows = read_csv(path)
    universe = {}
    for state, prefix in config["states"].items():
        keys = {r["area_fips"] for r in rows if r["area_fips"].startswith(prefix)}
        if len(keys) != config["expected_counties"][state] or any(
            not key.isascii() or not key.isdigit() or len(key) != 5 for key in keys
        ):
            raise ValueError(f"{state}: invalid project county universe")
        universe[state] = keys
    return universe


def schedule(state, year, office):
    if office == "house" or office == "president" and year % 4 == 0:
        return ""
    if office == "senate":
        return next((str(seat) for seat in SENATE_CLASSES[state] if (year - seat * 2) % 6 == 0), None)
    return None


def contest_id(state, year, office, district="", senate_class=""):
    return "-".join(str(x) for x in (state, year, office, district or senate_class) if x != "")


def tags(values):
    return ";".join(sorted({tag for value in values for tag in value.split(";") if tag}))


def candidate_rows(archive, version, universe):
    candidates, seen = [], set()
    parts_by_year = defaultdict(set)
    names = {}
    for row in zip_rows(archive, "us_county_results_long.csv"):
        state = row["state_po"]
        if state not in universe:
            continue
        year, office = int(row["year"]), row["office"]
        if year not in YEARS and (office != "house" or year not in (1996, 1998)):
            continue
        county, district, stage = (row[k] for k in ("county_fips", "district", "stage"))
        kc = state == "MO" and row["county_name"].strip().casefold() == "kansas city"
        if county not in universe[state] and not kc:
            raise ValueError(f"Unexpected reporting geography: {state} {county} {row['county_name']}")
        unit = KC_ID if kc else county
        if not kc:
            names[county] = row["county_name"]
        if office == "house" and not kc:
            parts_by_year[state, year].add((county, district))
        if year not in YEARS:
            continue
        seat = schedule(state, year, office)
        if seat is None or stage != "general" or (office == "house") != bool(district):
            raise ValueError(f"Unexpected contest or stage: {(state, year, office, district, stage)}")
        if district and (len(district) != 2 or not district.isdigit()):
            raise ValueError(f"Invalid district: {district}")
        race = contest_id(state, year, office, district, seat)
        identity = (race, stage, unit, row["candidate"], row["party"])
        votes = int(row["votes"])
        if identity in seen or votes < 0 or row["party_group"] not in PARTIES:
            raise ValueError(f"Duplicate or invalid candidate-party line: {identity}")
        seen.add(identity)
        candidates.append(dict(
            state=state, year=year, office=office, senate_class=seat, district=district, stage=stage,
            contest_id=race, reporting_unit_id=unit, county_fips=None if kc else county,
            source_geography_code=county, source_geography_name=row["county_name"],
            candidate=row["candidate"], party=row["party"], party_group=row["party_group"], votes=votes,
            source_dataset=RELEASE, source_version=version, source=row["source"],
            source_quality_flags=row["quality_flag"],
        ))
    return candidates, parts_by_year, names


def missing_house_parts(parts_by_year, no_ballot):
    """Find portions present in every other election under the same district map."""
    missing = defaultdict(set)
    for state in SENATE_CLASSES:
        for era in MAP_ERAS:
            for year in sorted(set(era) & set(YEARS)):
                peers = [parts_by_year[state, peer] for peer in era if peer != year]
                expected = set.intersection(*peers)
                absent = expected - parts_by_year[state, year]
                for county, district in absent:
                    if district not in no_ballot.get((state, year, county), ()):
                        missing[state, year, county].add(district)
    return missing


def vote_totals(rows):
    votes = Counter()
    for row in rows:
        votes[row["party_group"]] += row["votes"]
    return (votes["DEM"], votes["REP"], votes["OTHER"], sum(votes.values()))


def read_medsl(root, universe):
    """Check the tracked extract and optionally the earlier archive years."""
    subset = root / "data/raw/medsl/president_2024_ks_mo.csv"
    archive_path = root / "data/archives/dataverse_files.zip"
    rows = read_csv(subset) if subset.exists() else []
    inputs = {subset.relative_to(root).as_posix(): digest(subset)} if subset.exists() else {}
    if archive_path.exists():
        inputs[archive_path.relative_to(root).as_posix()] = digest(archive_path)
        with ZipFile(archive_path) as archive:
            rows.extend(r for r in zip_rows(archive, "countypres_2000-2024.csv")
                        if r["state_po"] in universe and (not subset.exists() or r["year"] != "2024"))
    groups = defaultdict(list)
    for row in rows:
        state = row["state_po"]
        if state not in universe or int(row["year"]) not in YEARS:
            continue
        code = row["county_fips"]
        unit = (code if code in universe[state] else KC_ID
                if state == "MO" and row["county_name"].strip().casefold() == "kansas city" else code)
        groups[state, int(row["year"]), unit].append(row)
    selected, totals = [], {}
    for (state, year, unit), group in sorted(groups.items()):
        total_rows = [r for r in group if r["mode"] == "TOTAL"]
        lines = total_rows or group
        identities = {(r["candidate"], r["party"], r["mode"]) for r in lines}
        if len(identities) != len(lines):
            raise ValueError(f"Duplicate MEDSL candidate line: {state} {year} {unit}")
        totals[state, year, unit] = vote_totals([
            {"party_group": {"DEMOCRAT": "DEM", "REPUBLICAN": "REP"}.get(r["party"], "OTHER"),
             "votes": int(r["candidatevotes"])} for r in lines
        ])
        if unit != KC_ID:
            continue
        for row in lines:
            votes = int(row["candidatevotes"])
            selected.append(dict(
                state=state, year=year, office="president", senate_class="", district="", stage="general",
                contest_id=contest_id(state, year, "president"), reporting_unit_id=unit, county_fips=None,
                source_geography_code=row["county_fips"], source_geography_name=row["county_name"].strip(),
                candidate=row["candidate"], party=row["party"],
                party_group={"DEMOCRAT": "DEM", "REPUBLICAN": "REP"}.get(row["party"], "OTHER"),
                votes=votes, source_dataset=MEDSL, source_version=row["version"],
                source="countypres_2000-2024", source_quality_flags="",
            ))
    return selected, totals, inputs


def return_status(rows, geography, missing, omitted, incomplete, ballot):
    if omitted and not rows:
        return "unopposed_no_ballot"
    if not rows:
        return "missing"
    if missing or omitted or incomplete:
        return "partial"
    if geography != "county_matched":
        return "unresolved_geography"
    if ballot != "both_major_parties":
        return "observed_noncomparable_ballot"
    dem, rep, _, total = vote_totals(rows)
    return "complete" if dem > 0 and rep > 0 and total > 0 else "observed_zero_major_party_votes"


def result_row(key, rows, district, name, holds, unreconciled_contests, missing=(), omitted=()):
    state, year, office, unit = key
    geography = ("separate_reporting_unit" if unit == KC_ID else
                 "needs_reconciliation" if state == "MO" and unit in holds else "county_matched")
    races = {r["contest_id"] for r in rows}
    races.update(contest_id(state, year, office, d) for d in (*missing, *omitted) if d)
    if district or office != "house":
        races.add(contest_id(state, year, office, district, schedule(state, year, office)))
    incomplete = bool(unreconciled_contests & races)
    choices = {r["ballot_status"] for r in rows}
    ballot = tags(choices)
    sources = tags(r["source"] for r in rows)
    source_flags = tags(r["source_quality_flags"] for r in rows)
    observed_districts = {r["district"] for r in rows if r["district"]}
    status = return_status(rows, geography, missing, omitted, incomplete, ballot)
    source_dataset = rows[0]["source_dataset"] if rows else RELEASE
    source_version = rows[0]["source_version"] if rows else ""
    return dict(
        state=state, year=year, office=office, senate_class=schedule(state, year, office),
        stage="general", contest_ids=tags(races), district=district,
        reporting_unit_id=unit, county_fips=None if unit == KC_ID else unit, county_name=name,
        source_geography_codes=tags(r["source_geography_code"] for r in rows),
        source_geography_names=tags(r["source_geography_name"] for r in rows),
        districts_observed=tags(observed_districts), n_districts=len(observed_districts) if office == "house" else None,
        districts_missing=tags(missing), districts_no_ballot=tags(omitted),
        **dict(zip(VOTE_FIELDS, vote_totals(rows) if rows else (None,) * 4)),
        ballot_status=ballot, return_status=status, geography_status=geography, source_dataset=source_dataset,
        source_version=source_version, sources=sources, source_quality_flags=source_flags,
        quality_flags=tags([source_flags, "official_total_unreconciled" if incomplete else "",
                            "house_portion_absent" if missing else "", "house_portion_no_ballot" if omitted else "",
                            "county_geography_hold" if geography == "needs_reconciliation" else "",
                            "reporting_unit_outside_county_universe" if unit == KC_ID else ""]),
        margin_pp=None,
    )


def compare_summary(counties, summary):
    actual = {(r["state"], r["year"], r["office"], r["reporting_unit_id"]): r for r in counties
              if r["source_dataset"] == RELEASE and r["total_votes"] is not None}
    discrepancies = []
    fields = (*VOTE_FIELDS, "n_districts")
    for key in sorted(actual.keys() | summary.keys()):
        observed, published = actual.get(key), summary.get(key)
        if observed is None or published is None:
            discrepancies.append(dict(key=key, issue="missing_from_summary" if published is None else "missing_from_long"))
            continue
        for field in fields:
            value = "" if observed[field] is None else str(observed[field])
            if value != published[field]:
                discrepancies.append(dict(key=key, field=field, calculated=value, published=published[field]))
        dem, rep, _, total = (observed[field] for field in VOTE_FIELDS)
        for field, numerator, denominator in (
            ("dem_two_party_share", dem, dem + rep), ("rep_share_of_total", rep, total)
        ):
            expected = float(published[field]) if published[field] else None
            value = numerator / denominator if denominator else None
            if (expected is None) != (value is None) or (
                expected is not None and abs(value - expected) > 0.00000051
            ):
                discrepancies.append(dict(key=key, field=field, calculated=value, published=expected))
    return len(actual.keys() & summary.keys()), discrepancies


def compare_medsl(counties, medsl):
    historical = {(r["state"], r["year"], r["reporting_unit_id"]): tuple(r[k] for k in VOTE_FIELDS)
                  for r in counties if r["office"] == "president" and r["source_dataset"] == RELEASE
                  and r["total_votes"] is not None}
    overlap = historical.keys() & medsl.keys()
    return {
        "matched": sum(historical[key] == medsl[key] for key in overlap),
        "overlap": len(overlap),
        "vote_differences": [dict(key=key, heideman=historical[key], medsl=medsl[key])
                             for key in sorted(overlap) if historical[key] != medsl[key]],
        "medsl_only_reporting_units": [dict(key=key, **dict(zip(VOTE_FIELDS, medsl[key])))
                                       for key in sorted(medsl.keys() - historical.keys())],
    }


def compare_official_totals(candidates, official_units, official_totals):
    fields = ("state", "year", "office", "district")
    units = {tuple(row[k] for k in fields): row for row in official_units}
    for row in official_units:
        if sum(int(row[k]) for k in VOTE_FIELDS[:3]) != int(row["total_votes"]):
            raise ValueError(f"Official reporting-unit arithmetic mismatch: {row}")
    summed = Counter()
    for row in candidates:
        key = tuple(str(row[k]) for k in fields)
        summed[key] += row["votes"]
    checks = []
    for row in official_totals:
        key = tuple(row[k] for k in fields)
        state, year, office, district = key
        separate = int(units[key]["total_votes"]) if row["subtract_separate_kansas_city"] == "yes" else 0
        official = int(row["official_total_votes"])
        checks.append(dict(
            state=state, year=int(year), office=office, district=district,
            contest_id=contest_id(state, int(year), office, district, schedule(state, int(year), office)),
            official_total_votes=official, heideman_total_votes=summed[key],
            separate_kansas_city_votes=separate, remaining_difference=official - summed[key] - separate,
            source_url=row["source_url"],
        ))
    return checks


def coverage_rows(universe, counties, gaps, no_ballot, candidates, official_units, official_checks):
    groups = defaultdict(list)
    for row in counties:
        groups[row["state"], row["year"], row["office"]].append(row)
    ballot_detail = defaultdict(set)
    for row in candidates:
        if row["ballot_status"] != "both_major_parties":
            ballot_detail[row["state"], row["year"], row["office"]].add(
                (row["district"] or "statewide", row["ballot_status"])
            )
    output = []
    for state, expected in sorted(universe.items()):
        for year in YEARS:
            for office in OFFICES:
                key = state, year, office
                group = groups[key]
                scheduled = schedule(*key) is not None
                gap = gaps.get(key, {})
                matched = [r for r in group if r["county_fips"]]
                observed = sum(row["total_votes"] is not None for row in matched)
                statuses = Counter(row["return_status"] for row in matched)
                unreconciled = sum(r["geography_status"] == "needs_reconciliation" for r in matched)
                missing = tags(f"{r['county_name']} ({r['county_fips']})" for r in matched
                               if r["return_status"] == "missing")
                partial = tags(f"{r['county_name']} ({r['county_fips']})" for r in matched
                               if r["return_status"] == "partial")
                separate = tags([
                    *(f"{r['source_geography_names']} ({r['source_dataset']}: {r['source_geography_codes']})"
                      for r in group if not r["county_fips"]),
                    *("Kansas City (official jurisdiction check)" for r in official_units
                      if (r["state"], int(r["year"]), r["office"]) == key),
                ])
                no_ballot_counties = sum((state, year, r["county_fips"]) in no_ballot for r in matched
                                        if office == "house")
                issues = []
                if missing:
                    issues.append(f"Missing counties: {missing}")
                missing_parts = tags(f"{r['county_name']} CD-{r['districts_missing']}" for r in matched
                                     if r["districts_missing"])
                if missing_parts:
                    issues.append(f"House portions absent relative to same-map years: {missing_parts}")
                differences = [r for r in official_checks if (r["state"], r["year"], r["office"]) == key
                               and r["remaining_difference"]]
                if differences:
                    issues.append("Official totals differ after accounting for known separate reporting: " +
                                  ", ".join(f"{r['district'] or 'statewide'} ({r['remaining_difference']:+,})"
                                            for r in differences))
                if unreconciled:
                    issues.append(f"{unreconciled} Kansas City-area county margins held pending reconciliation")
                if separate:
                    issues.append(f"Separate reporting unit: {separate}")
                if gap:
                    issues.append(gap["note"] or gap["gap_reason"])
                status = ("special_election_only" if gap.get("gap_reason") == "special_election_only" else
                          "no_scheduled_contest" if not scheduled else
                          "missing_or_partial" if missing or partial else
                          "unresolved_reporting_geography" if unreconciled or separate else
                          "unopposed_no_ballot" if no_ballot_counties else "observed")
                output.append(dict(
                    state=state, year=year, office=office, senate_class=schedule(*key), coverage_status=status,
                    county_universe=len(expected), expected_counties=len(expected) if scheduled else 0,
                    observed_counties=observed, missing_counties=statuses["missing"],
                    partial_counties=statuses["partial"], geography_hold_counties=unreconciled,
                    no_ballot_counties=no_ballot_counties, comparable_counties=statuses["complete"],
                    unopposed_or_nonmajor_party_contests=tags(
                        f"{district}: {flag}" for district, flag in ballot_detail[key]
                    ),
                    missing_county_list=missing, partial_county_list=partial, separate_reporting_units=separate,
                    release_gap_reason=gap.get("gap_reason"), release_gap_expected=gap.get("counties_expected"),
                    release_gap_observed=gap.get("counties_covered"), notes=" | ".join(issues),
                ))
    return output


def prepare(root):
    config = load_config(root)
    universe = county_universe(root, config)
    holds = set(config["missouri_unresolved_counties"])
    source = json.loads((root / "data/heideman_source.json").read_text(encoding="utf-8"))
    path = root / source["path"]
    if digest(path) != source["sha256"]:
        raise ValueError(f"{path} differs from the documented release. Review and record the new snapshot.")
    with ZipFile(path) as archive:
        version = archive.read("VERSION").decode("ascii").strip()
        if version != source["version"]:
            raise ValueError(f"Unexpected Heideman release: {version}")
        release_rows, parts_by_year, names = candidate_rows(archive, version, universe)
        state_names = {"KANSAS": "KS", "MISSOURI": "MO"}
        gaps = {(state_names[r["state"]], int(r["year"]), r["office"]): r
                for r in zip_rows(archive, "us_county_results_gaps.csv")
                if r["state"] in state_names and int(r["year"]) in YEARS}
        no_ballot = defaultdict(set)
        for row in zip_rows(archive, "us_county_results_no_ballot.csv"):
            if row["state_po"] in universe and int(row["year"]) in YEARS:
                no_ballot[row["state_po"], int(row["year"]), row["county_fips"]].add(row["district"])
        corrections = [r for r in zip_rows(archive, "data_corrections_log.csv")
                       if set(r["state"].split(";")) & universe.keys()]
        summary = {(r["state_po"], int(r["year"]), r["office"], r["county_fips"]): r
                   for r in zip_rows(archive, "us_county_results_summary.csv")
                   if r["state_po"] in universe and int(r["year"]) in YEARS}
        source_index = [r for r in zip_rows(archive, "SOURCES.csv")
                        if r["state_po"] in universe and int(r["year"]) in YEARS]
    missing = missing_house_parts(parts_by_year, no_ballot)
    medsl_rows, medsl_totals, medsl_inputs = read_medsl(root, universe)
    release_city = {(r["state"], r["year"], r["office"]) for r in release_rows
                    if r["reporting_unit_id"] == KC_ID}
    rows = release_rows + [r for r in medsl_rows if (r["state"], r["year"], r["office"]) not in
                           release_city]
    by_county, by_part, participants = defaultdict(list), defaultdict(list), defaultdict(set)
    for row in rows:
        key = tuple(row[k] for k in ("state", "year", "office", "reporting_unit_id"))
        by_county[key].append(row)
        if row["office"] == "house":
            by_part[(*key, row["district"])].append(row)
        if row["votes"] > 0 and row["source_dataset"] == RELEASE:
            participants[row["contest_id"]].add((row["candidate"], row["party_group"]))
    ballots = {}
    for race, candidates in participants.items():
        groups = {party for _, party in candidates}
        ballots[race] = ("unopposed_tabulated" if len(candidates) == 1 else
                         "both_major_parties" if {"DEM", "REP"} <= groups else "one_major_party_missing")
    for row in rows:
        row["ballot_status"] = ballots.get(row["contest_id"], "no_positive_candidate_votes")
    official_units = read_csv(root / "data/heideman_official_reporting_units.csv")
    official_totals = read_csv(root / "data/heideman_official_totals.csv")
    official_checks = compare_official_totals(release_rows, official_units, official_totals)
    unreconciled = {r["contest_id"] for r in official_checks if r["remaining_difference"]}
    for state, counties in universe.items():
        for year in YEARS:
            for office in OFFICES:
                if schedule(state, year, office) is not None:
                    for county in counties:
                        by_county.setdefault((state, year, office, county), [])
    county_results, house_parts = [], []
    for key, group in sorted(by_county.items()):
        state, year, office, unit = key
        name = names[unit] if unit != KC_ID else "Kansas City"
        absent = missing.get((state, year, unit), set()) if office == "house" else set()
        omitted = no_ballot.get((state, year, unit), set()) if office == "house" else set()
        county_results.append(result_row(key, group, "", name, holds, unreconciled, absent, omitted))
        for district in absent | omitted:
            by_part.setdefault((*key, district), [])
    for (*key, district), group in sorted(by_part.items()):
        state, year, _, unit = key
        pair = state, year, unit
        house_parts.append(result_row(key, group, district, names.get(unit, "Kansas City"), holds, unreconciled,
                                      {district} & missing.get(pair, set()), {district} & no_ballot.get(pair, set())))
    coverage = coverage_rows(universe, county_results, gaps, no_ballot, rows, official_units, official_checks)
    for row in county_results + house_parts:
        if not row["source_version"]:
            row["source_version"] = version
        if row["return_status"] == "complete":
            row["margin_pp"] = margin(row["dem_votes"], row["rep_votes"], row["total_votes"])
    county_index = {(r["state"], r["year"], r["office"], r["reporting_unit_id"]): r for r in county_results}
    part_index = {(r["state"], r["year"], r["office"], r["reporting_unit_id"], r["district"]): r
                  for r in house_parts}
    for row in rows:
        key = tuple(row[k] for k in ("state", "year", "office", "reporting_unit_id"))
        county = county_index[key]
        area = part_index[(*key, row["district"])] if row["office"] == "house" else county
        for field in ("quality_flags", "return_status", "geography_status"):
            row[field] = area[field]
        row["county_return_status"] = county["return_status"]
    summary_matches, summary_differences = compare_summary(county_results, summary)
    reconciliation = dict(summary_overlap=summary_matches, summary_differences=summary_differences,
                          medsl=compare_medsl(county_results, medsl_totals), medsl_inputs=medsl_inputs,
                          official_reporting_units=official_units, official_total_checks=official_checks)
    write_outputs(root, source, coverage, county_results, house_parts, rows, reconciliation, source_index,
                  corrections, no_ballot)


def write_outputs(root, source, coverage, counties, parts, candidates, checks, source_index, corrections, no_ballot):
    output = root / "data/processed/historical_elections"
    summary = []
    for state in SENATE_CLASSES:
        for office in OFFICES:
            group = [r for r in coverage if r["state"] == state and r["office"] == office]
            summary.append(dict(
                state=state, office=office, scheduled_elections=sum(r["expected_counties"] > 0 for r in group),
                expected_county_rows=sum(r["expected_counties"] for r in group),
                observed_county_rows=sum(r["observed_counties"] for r in group),
                comparable_county_rows=sum(r["comparable_counties"] for r in group),
                candidate_party_lines=sum(r["state"] == state and r["office"] == office and
                                          r["source_dataset"] == RELEASE for r in candidates),
                house_portions_observed=sum(r["state"] == state and r["total_votes"] is not None for r in parts)
                if office == "house" else None,
            ))
    for filename, rows in (
        ("coverage.csv", coverage), ("county_results.csv", counties), ("house_county_district.csv", parts),
        ("candidate_results.csv", candidates), ("source_index.csv", source_index),
    ):
        write_csv(output / filename, rows)
    write_json(output / "reconciliation.json", dict(source=source, counts=summary, **checks))
    text = [
        "# Kansas–Missouri historical election coverage audit", "",
        f"{source['citation']} [DOI]({source['doi']}). [License]({source['license_url']}).",
        f"Local archive `{source['path']}`, SHA-256 `{source['sha256']}`.", "",
        "Coverage spans the 13 even-year federal election cycles from 2000 through 2024. Office schedules come "
        "from the presidential cycle, the biennial House cycle, and the Senate class schedules for "
        "[Kansas](https://www.senate.gov/states/KS/senators.htm) and "
        "[Missouri](https://www.senate.gov/states/MO/senators.htm).",
        "The county universe has 105 Kansas counties and 115 Missouri county equivalents, including St. Louis city. "
        "A county counts as observed when the release has candidate votes for any part of that county. "
        "The panel also includes blank placeholders for scheduled counties with no returns.", "",
        "| State | Office | Regular elections | Expected county rows | Observed | Comparable margins | Candidate lines | House portions observed |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    text += ["| " + " | ".join("" if x is None else str(x) for x in row.values()) + " |" for row in summary]
    text += ["", "## Coverage exceptions and ballot status", ""]
    for r in coverage:
        if not (r["notes"] or r["unopposed_or_nonmajor_party_contests"] or r["no_ballot_counties"]):
            continue
        notes = " | ".join(filter(None, (r["notes"], r["unopposed_or_nonmajor_party_contests"])))
        text.append(f"- **{r['state']} {r['year']} {r['office']}** — {r['observed_counties']}/"
                    f"{r['expected_counties']} counties observed, {r['comparable_counties']} comparable. {notes}.")
    text += [
        "", "Heideman's gap file lists Missouri's 2002 special-only Senate race. The House omissions in "
        "the table above come from comparing the actual returns with the project county universe, same-map "
        "portions and official spot checks.",
        "", f"The no-ballot file lists {sum(map(len, no_ballot.values()))} KS/MO county–district portions in scope. "
        "Kansas CD-01 in 2012 was unopposed and votes were tabulated. A race with a minor-party or independent "
        "opponent and one missing major party has a different flag. Whole-county margins are withheld when "
        "any constituent House contest lacks both major parties. "
        "[Kansas 2012 official returns](https://sos.ks.gov/elections/12elec/2012_General_Election_Results.pdf).",
        "", "## Reconciliation", "",
        f"- Heideman summary overlap is **{checks['summary_overlap']:,}** reporting-unit/office/year rows "
        f"with **{len(checks['summary_differences']):,}** field or row discrepancies. The check covers "
        "D, R, other and total candidate votes, district counts and the two published shares. See `reconciliation.json` "
        "for any differences.",
        f"- Local MEDSL match is **{checks['medsl']['matched']:,} of {checks['medsl']['overlap']:,}** "
        "overlapping presidential rows on D, R, other and total candidate votes. Heideman cites MEDSL for "
        "these returns, so matching counts establish shared-source consistency. "
        "[MEDSL county presidential returns](https://doi.org/10.7910/DVN/VOQCHQ).",
        "- The presidential candidate and county exports preserve the MEDSL Kansas City records when available, "
        "including the all-zero 2000 record in the full MEDSL archive. Historical source codes remain as supplied "
        "and the county FIPS field is blank for the city. The official jurisdiction spot checks below also "
        "preserve the city separately. Cass, Clay, Jackson and Platte carry a geographic review hold across "
        "all scheduled Missouri contests as a precaution pending year- and office-specific reconciliation.",
        "",
        "| Year | Office | District | Kansas City candidate votes | Source |",
        "| ---: | --- | --- | ---: | --- |",
    ]
    for row in checks["official_reporting_units"]:
        text.append(f"| {row['year']} | {row['office']} | {row['district']} | {int(row['total_votes']):,} | "
                    f"[Official returns]({row['source_url']}) |")
    text += [
        "", "In 2000, both Missouri presidential and Senate sums already match the complete official "
        "statewide totals, including Kansas City's votes. "
        "Their county assignment remains unverified. [House Clerk 2000 statistics](https://clerk.house.gov/member_info/electionInfo/2000/2000Stat.htm).",
        "", "| Contest | Heideman votes | Official votes | Separate city votes used in check | Remaining difference |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in checks["official_total_checks"]:
        text.append(f"| {row['contest_id']} | {row['heideman_total_votes']:,} | "
                    f"{row['official_total_votes']:,} | {row['separate_kansas_city_votes']:,} | "
                    f"{row['remaining_difference']:+,} |")
    text += ["", "## Corrections log entries touching the two states", ""]
    for row in corrections:
        text.append(f"- **{row['state']} {row['years']} {row['sample']} ({row['status']})** — "
                    f"{row['issue']} {row['action']}")
    text += [
        "", "## Returns to reconcile next", "",
        "- **MO 2000 House, all nine districts.** Reconcile omitted minor-party candidate lines and "
        "the missing county return for Shannon CD-08. Check Kansas City CD-05 separately. Even accounting "
        "for the city's 119,970 votes, CD-05 is 1,516 votes short. "
        "[House Clerk totals](https://clerk.house.gov/member_info/electionInfo/2000/2000Stat.htm), "
        "[Missouri county report](https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/CountyGeneral2000.pdf).",
        "- **MO 2006 House, St. Francois CD-08, and MO 2008 House, Barton and Cass CD-04.** The state "
        "county reports show 18,414, 5,738 and 22,557 votes respectively in the omitted returns. "
        "Use the original candidate columns for a future documented reconciliation. "
        "[Missouri 2006 county report](https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/CountyGeneral2006.pdf#page=200), "
        "[Missouri 2008 Barton](https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/CountyGeneral2008.pdf#page=12), "
        "[Missouri 2008 Cass](https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/CountyGeneral2008.pdf#page=40).",
        "- **MO 2002 House, Johnson CD-05.** The later same-map elections report this portion. "
        "The 2002 official tables show only CD-04 for Johnson, so check the precinct-level assignment "
        "and whether CD-05 had any ballots before treating it as a confirmed missing return. "
        "The CD-05 release also has a one-vote excess after accounting for Kansas City. "
        "[Missouri 2002 county report](https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/CountyGeneral2002.pdf#page=93), "
        "[Missouri Official Manual](https://www.sos.mo.gov/cmsimages/BlueBook/2003-2004/622-655.pdf#page=6).",
        "- **KS 2008 House, CD-01.** Heideman's county rows sum to 214,278 votes for Jerry Moran against "
        "the official 214,549. Margins are withheld for every county with a CD-01 portion until the 271-vote "
        "difference can be assigned from official county records. "
        "[Kansas 2008 official returns](https://sos.ks.gov/elections/08elec/2008_General_Official_Results.pdf).",
        "- **MO Kansas City.** Start with the 2016 and 2024 presidential, Senate and House returns, "
        "especially CD-05, then check other scheduled years. Match city precincts to counties and House portions "
        "using official precinct returns and geographic identifiers. The statewide and jurisdiction checks above "
        "leave that crosswalk unresolved. [Missouri precinct and election archives](https://www.sos.mo.gov/elections/s_default?id=results).",
        "- **KS 2016 House, CD-01.** Heideman groups Tim Huelskamp's 874 write-in votes under REP. "
        "The Kansas canvass confirms the votes and prints no party label for the write-in. The export preserves "
        "the release party coding and withholds the margin for the contest without a Democratic nominee. "
        "[Kansas 2016 official returns](https://sos.ks.gov/elections/16elec/2016_General_Election_Official_Results.pdf).",
        "", "The 2026 Call the Map snapshot remains provisional/unverified in the separate demo pipeline. "
        "This build produces no election-to-election changes.", "",
    ]
    report = root / "reports/historical_elections_audit.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(text), encoding="utf-8")
    print(f"Prepared {len(coverage)} coverage rows, {len(counties)} results rows and {len(parts)} House portions.")
    print("Read reports/historical_elections_audit.md before analysis.")
