# Kansas–Missouri historical federal elections

The historical panel covers regular general elections for U.S. president, U.S. House and U.S. Senate in the 13 even-year cycles from 2000 through 2024. Heideman describes the release as final results. The audit records coverage exceptions and targeted checks against official returns. The separate 2026 Call the Map snapshot remains provisional and unverified.

## Rebuild in PowerShell

Keep the unmodified national archive at `data/raw/HeidemanCountyElections_1990to2024.zip`. Python 3.12 or newer reads it in place with the standard library. The existing tracked MEDSL extract supplies the 2024 check. With the original MEDSL ZIP at `data/archives/dataverse_files.zip`, the check and supplementary Kansas City rows also cover 2000–2020. The reconciliation export records the input paths and hashes used.

```powershell
Set-Location 'C:\Users\mehan\code\VotingShifts_and_DebtIncomeRatioChange_ByCounty'
.\.venv\Scripts\python.exe .\scripts\prepare_historical_elections.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

To rebuild the separate provisional comparison from the current source subsets, run the existing demo preparation. Use `all` to regenerate those subsets when the three original demo ZIPs are available.

```powershell
.\.venv\Scripts\python.exe .\scripts\run.py prepare
# Reimport the original demo snapshots and rebuild
.\.venv\Scripts\python.exe .\scripts\run.py all
```

The 2026 comparison is available in `data/processed/county_demo.csv` and `county_demo.json`. Its county and county-part votes remain available in `data/raw/callthemap/counties_2026_ks_mo.csv`.

## Historical outputs

| Path | Contents |
| --- | --- |
| `data/processed/historical_elections/coverage.csv` | State, cycle and office, with schedule, expected versus observed counties, and separate gap, geography and ballot fields |
| `data/processed/historical_elections/county_results.csv` | One row per scheduled county and office-year, with separate MEDSL Kansas City presidential rows where available |
| `data/processed/historical_elections/house_county_district.csv` | County–district returns and placeholders for identified missing portions, with the district contest ID |
| `data/processed/historical_elections/candidate_results.csv` | Candidate-party lines with source geography, contest, district, stage, party, vote count and quality flags |
| `data/processed/historical_elections/source_index.csv` | Heideman's scoped source tokens, bibliographic details and underlying terms |
| `data/processed/historical_elections/reconciliation.json` | Counts, Heideman summary and shared-lineage MEDSL discrepancies, official control totals and separate reporting-unit checks |
| `reports/historical_elections_audit.md` | Readable coverage, known exceptions, corrections and follow-up records |

## Reading the data

- `expected_counties` counts scheduled county observations independently of the release. A year with no regular contest has zero expected rows and no county results. Missouri's 2002 Senate special election is identified explicitly. `observed_counties` counts counties with any vote records. `comparable_counties` counts the rows with published margins. A county can be observed and held or partial. Geography-hold counts can overlap partial returns.
- House detail retains district IDs, including both portions of split counties. Expected portions for the audit come from repeated membership in the other elections of the same map era, including 1996 and 1998 as controls for 2000. This can miss portions absent from all years and can flag changes in effective precinct coverage, as with Johnson County CD-05 in 2002. Missing county and portion votes are blank. The release lists zero KS/MO no-ballot portions. Kansas CD-01 in 2012 is a tabulated unopposed contest.
- Candidate rows contain the source party line and `party_group`. Each valid line enters the sum once. Separate fusion lines contain separate votes. Heideman already excludes contest totals, undervotes and overvotes. The MEDSL check uses TOTAL when present and otherwise sums distinct component rows. Import FIPS, source geography codes and district numbers as text in spreadsheets.
- The whole-county House calculation sums the votes in all reported district portions first. The divisor is all candidate votes, including third-party and write-in votes. The historical margin is `100 * (dem_votes - rep_votes) / total_votes`. Incomplete totals, unresolved geography, non-D/R contests and observations without positive votes on both major-party sides have blank margins. These checks apply to each constituent House contest for the countywide figure. The output contains election levels only.
- Kansas City records use `reporting_unit_id=MO-KANSAS-CITY` with blank county FIPS. MEDSL's original codes include `2938000` and `36000`. Scoped official spot checks are recorded in the audit and reconciliation file. The four existing Missouri holds are applied conservatively across the historical panel. County returns remain available as observed counts while Cass, Clay, Jackson and Platte await reconciliation. St. Louis city retains its own county FIPS.

## Source and attribution

Paul Heideman (2026), *U.S. county-level election results: President, U.S. House and U.S. Senate, 1990–2024*, v1.0.0, released September 26, 2026. The national archive covers the 48 contiguous states, with shorter presidential coverage beginning in 1992. The [source record](../data/heideman_source.json) pins the local ZIP's SHA-256. The compilation uses CC BY 4.0 and each underlying source retains its terms. [Zenodo DOI](https://doi.org/10.5281/zenodo.22976553) · [Release](https://github.com/pmheideman/us-county-election-results/releases/tag/v1.0.0) · [Data license](https://github.com/pmheideman/us-county-election-results/blob/main/LICENSE-DATA.md).

The ZIP contains the candidate long CSV and Parquet copy, county summary, gap and no-ballot lists, source register, corrections log, dictionary, changelog, version and member checksums. The pipeline streams the long CSV and audits the local release tables. The official totals and jurisdiction files contain targeted transcription checks with source links. They do not contribute votes to the release's county aggregates.
