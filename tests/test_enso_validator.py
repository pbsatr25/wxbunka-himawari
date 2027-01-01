"""Offline tests for Module 1. Run with `pytest` or `python -m unittest`."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from src.climate import enso_validator as ev
from src.utils.config import load_config

CLIMATE = load_config()["climate"]
ENSO = CLIMATE["enso_thresholds"]

ONI_TEXT = """ SEAS  YR   TOTAL   ANOM
  DJF 2026  26.15  -0.39
  NDJ 2026  29.00  -99.90
"""
RONI_TEXT = "SEAS   YR  ANOM\nSON  2026  2.15\n"
CPC_DMI_TEXT = """Data sources for indices:
DMI  = WTIO - SETIO

Year   Month     WTIO      SETIO       DMI

  2026     9       0.81      -0.08       0.90
  2026    10       0.92      -0.04       0.95
"""
HAD_ROW = "  ".join(["0.1"] * 11 + ["-9999.000"])
HAD_DMI_TEXT = f" 2025 2026\n2025 {HAD_ROW}\n2026 {HAD_ROW}\n-9999\nDMI HadISST1.1\nPreliminary.\n"


def monthly(values, start):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="MS"), dtype="float64")


def table(oni, start="2015-01-01", dmi=0.0):
    """Index table in which RONI equals ONI and the DMI is constant."""
    series = monthly(oni, start)
    return pd.DataFrame({"oni": series, "roni": series, "dmi_cpc": dmi, "dmi_hadisst": dmi})


def climate(first, last):
    return {**CLIMATE, "first_season": first, "last_season": last}


class ParsingTests(unittest.TestCase):
    def test_oni_uses_centre_month_and_drops_missing(self):
        series = ev.parse_seasonal_index(ONI_TEXT, "oni")
        self.assertEqual(series.to_dict(), {pd.Timestamp("2026-01-01"): -0.39})

    def test_roni_has_no_total_column(self):
        series = ev.parse_seasonal_index(RONI_TEXT, "roni")
        self.assertEqual(series.to_dict(), {pd.Timestamp("2026-10-01"): 2.15})

    def test_cpc_dmi_skips_preamble(self):
        series = ev.parse_dmi_cpc(CPC_DMI_TEXT)
        self.assertEqual(list(series), [0.90, 0.95])
        self.assertEqual(series.index[-1], pd.Timestamp("2026-10-01"))

    def test_hadisst_dmi_drops_missing_and_footer(self):
        series = ev.parse_dmi_hadisst(HAD_DMI_TEXT)
        self.assertEqual(len(series), 22)
        self.assertNotIn(pd.Timestamp("2026-12-01"), series.index)

    def test_bad_files_are_rejected(self):
        cases = [
            (ev.parse_seasonal_index, ("<html>Not found</html>", "oni")),
            (ev.parse_seasonal_index, ("SEAS YR TOTAL ANOM\n", "oni")),
            (ev.parse_seasonal_index, ("SEAS YR TOTAL ANOM\nDJF 2026 26.15\n", "oni")),
            (ev.parse_seasonal_index, ("SEAS YR TOTAL ANOM\nXYZ 2026 26.15 0.1\n", "oni")),
            (ev.parse_dmi_cpc, ("<html>Not found</html>",)),
            (ev.parse_dmi_cpc, (CPC_DMI_TEXT + "  2026  11  n/a\n",)),
            (ev.parse_dmi_hadisst, ("",)),
            (ev.parse_dmi_hadisst, (f"2025 2026\n2025 {HAD_ROW}\n",)),
        ]
        for parser, args in cases:
            with self.subTest(parser=parser.__name__, text=args[0][:40]):
                self.assertRaises(ev.IndexFormatError, parser, *args)

    def test_merge_gives_gap_free_months(self):
        merged = ev.merge_indices([monthly([1.0], "2020-01-01").rename("a"), monthly([2.0], "2020-04-01").rename("b")])
        self.assertEqual(merged.index[0], ev.FIRST_MONTH)
        self.assertEqual(merged.index[-1], pd.Timestamp("2020-04-01"))
        self.assertEqual(merged.index.freqstr, "MS")


class ClassificationTests(unittest.TestCase):
    def test_enso_class_boundaries(self):
        cases = {1.5: "Strong El Nino", 1.4: "Moderate El Nino", 1.0: "Moderate El Nino", 0.9: "Weak El Nino",
                 0.5: "Weak El Nino", 0.4: "Neutral", -0.4: "Neutral", -0.5: "La Nina"}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(ev.enso_class(value, ENSO), expected)

    def test_round_half_up_is_symmetric(self):
        rounded = ev.round_half_up(pd.Series([1.45, 1.44, 0.25, -0.45, -0.44]))
        self.assertEqual([round(v, 1) for v in rounded], [1.5, 1.4, 0.3, -0.5, -0.4])

    def test_iod_class_boundaries(self):
        limits = CLIMATE["iod_thresholds"]
        self.assertEqual([ev.iod_class(v, limits) for v in (0.4, 0.39, -0.39, -0.4)],
                         ["Positive", "Neutral", "Neutral", "Negative"])

    def test_event_needs_five_consecutive_seasons(self):
        four = ev.event_mask(monthly([0, 0.6, 0.6, 0.6, 0.6, 0], "2020-01-01"), ENSO, 5)
        five = ev.event_mask(monthly([0, 0.6, 0.6, 0.6, 0.6, 0.6, 0], "2020-01-01"), ENSO, 5)
        self.assertEqual((four.sum(), five.sum()), (0, 5))

    def test_missing_month_breaks_a_run(self):
        mask = ev.event_mask(monthly([0.6, 0.6, 0.6, None, 0.6, 0.6], "2020-01-01"), ENSO, 5)
        self.assertFalse(mask.any())

    def test_short_excursion_is_neutral_with_a_note(self):
        oni = [0.0] * 10 + [-0.6, -0.6, -0.6] + [0.0] * 11
        row = ev.classify_seasons(table(oni), climate(2015, 2015)).loc[2015]
        self.assertEqual(row["enso"], "Neutral")
        self.assertIn("ONI threshold met for < 5 seasons", row["notes"])

    def test_peak_comes_from_ond_to_jfm_only(self):
        oni = [0.0] * 6 + [1.0, 1.0, 1.0, 2.0] + [1.2, 1.3, 1.1, 1.0] + [3.0] + [0.0] * 9
        row = ev.classify_seasons(table(oni), climate(2015, 2015)).loc[2015]
        self.assertEqual((row["oni_peak"], row["enso"], row["provisional"]), (1.3, "Moderate El Nino", False))

    def test_season_ahead_of_data_uses_latest_value(self):
        oni = [0.0] * 4 + [1.0, 1.4, 1.8, 2.2, 2.5, 2.7]  # ends at SON 2015
        row = ev.classify_seasons(table(oni, dmi=0.9), climate(2015, 2015)).loc[2015]
        self.assertEqual((row["enso"], row["oni_peak"], row["oni_basis"]), ("Strong El Nino", 2.7, "to SON"))
        self.assertTrue(row["provisional"])
        self.assertIn("IOD provisional", row["notes"])

    def test_season_without_any_data(self):
        row = ev.classify_seasons(table([0.0] * 6), climate(2015, 2015)).loc[2015]
        self.assertEqual((row["enso"], row["iod"]), ("No data", "No data"))

    def test_neutral_choice_is_smallest_oni_plus_dmi(self):
        seasons = pd.DataFrame(
            {"enso": ["Neutral", "Neutral", "Neutral", "La Nina", "Neutral"],
             "oni_peak": [0.1, -0.4, 0.3, 0.0, 0.0],
             "dmi_son": [0.9, -0.3, 0.2, 0.0, 0.0],
             "provisional": [False, False, False, False, True]},
            index=[2016, 2017, 2018, 2019, 2020],
        )
        self.assertEqual(ev.choose_neutral(seasons), 2018)
        self.assertIsNone(ev.choose_neutral(seasons.loc[[2019, 2020]]))


class EndToEndTests(unittest.TestCase):
    def test_run_writes_all_outputs(self):
        months = pd.date_range("2015-01-01", "2026-10-01", freq="MS")
        strong = [t for year in (2015, 2023, 2026) for t in pd.date_range(f"{year}-06-01", periods=10, freq="MS")]
        oni = {t: 2.0 if t in strong else 0.1 for t in months}
        seasonal = "SEAS YR ANOM\n" + "".join(f"{ev.SEASONS[t.month - 1]} {t.year} {v}\n" for t, v in oni.items())
        cpc = "Year Month WTIO SETIO DMI\n" + "".join(f"{t.year} {t.month} 0 0 {t.month / 100}\n" for t in months)
        had = "2015 2026\n" + "".join(f"{y} " + " ".join(str(m / 100) for m in range(1, 13)) + "\n" for y in range(2015, 2027))
        config = load_config()
        texts = {config["climate"][key]: text for key, text in
                 {"oni_url": seasonal, "roni_url": seasonal, "dmi_cpc_url": cpc, "dmi_hadisst_url": had}.items()}

        with tempfile.TemporaryDirectory() as folder:
            config["paths"]["climate"] = folder
            with mock.patch.object(ev, "fetch_text", side_effect=lambda url, _: texts[url]):
                seasons = ev.run(config)
            written = pd.read_csv(Path(folder) / "climate_indices.csv", parse_dates=["month"])
            self.assertEqual(list(written.columns), ["month", "oni", "roni", "dmi_cpc", "dmi_hadisst"])
            self.assertEqual(len(pd.read_csv(Path(folder) / "wet_seasons.csv")), 12)
            self.assertEqual((Path(folder) / "enso_iod_timeline.png").read_bytes()[:4], b"\x89PNG")
            summary = (Path(folder) / "enso_summary.md").read_text(encoding="utf-8")
        self.assertIn("2026/27 (provisional): Strong El Nino, ONI +2.00", summary)
        self.assertEqual(summary.count("| El Nino reference |"), 2)
        self.assertEqual(summary.count("| Neutral baseline |"), 1)
        self.assertEqual(seasons.loc[2026, "role"], "Study")
        self.assertIn("2026/27 (provisional): Strong El Nino", ev.describe_study(seasons, 2026))


if __name__ == "__main__":
    unittest.main()
