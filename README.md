# WxBUNKA: Convective Clouds and Rainfall over Java

Phase 1 data pipeline for the 2nd Satellite Observation Data Utilization Contest (WNI WxBUNKA Foundation). It collects Himawari-8/9 infrared imagery, CHIRPS rainfall and ENSO/IOD indices for Java (104.5–115.5°E, 9.5–5.0°S), to compare the 2026/27 wet season with earlier ones.

## Setup (Windows)

1. Install Miniforge:

   ```powershell
   winget install --id CondaForge.Miniforge3 -e
   ```

2. Open **Miniforge Prompt** from the Start menu, go to this folder, and create the environment (about 5 minutes):

   ```powershell
   conda env create -f environment.yml
   conda activate wxbunka
   ```

3. Check that everything works:

   ```powershell
   python -m pytest
   python scripts/verify_scene.py
   ```

   `verify_scene.py` processes one real scene from each satellite (72 MB) and saves maps to `data/processed/qc/`. Both should say `PASS`.

Run every command below from the repository root, in Miniforge Prompt, with `wxbunka` active.

## Week 1 tasks

### 1. Climate state

```powershell
python -m src.climate.enso_validator
```

Writes `climate_indices.csv`, `wet_seasons.csv` and the 300-DPI figure to `data/processed/climate/`. Run it again each month: NOAA publishes a new ONI value and may revise recent ones.

### 2. Himawari imagery

One month of 6-hourly scenes for the study season (124 scenes, about 1.8 GB downloaded and 150 MB kept):

```powershell
python -m src.ingest.himawari_pipeline --mode macro --start 2026-12-01 --end 2026-12-31
```

One month of the 2015/16 El Niño (about 7.1 GB downloaded, because those years have no segmented files):

```powershell
python -m src.ingest.himawari_pipeline --mode macro --start 2016-01-01 --end 2016-01-31
```

A heavy-rain case every 10 minutes, with GeoTIFFs for QGIS and the WebGIS:

```powershell
python -m src.ingest.himawari_pipeline --mode event --start 2026-12-31T03:00 --end 2026-12-31T12:00 --cog
```

Times are UTC (WIB minus 7 hours). Interrupt with Ctrl+C at any time; the same command continues where it stopped. Run one instance at a time.

### 3. Rainfall

The study season, both strong El Niño seasons and the neutral baseline:

```powershell
python -m src.ingest.rainfall_pipeline --season 2015 --season 2023 --season 2024 --season 2026
```

`--season 2026` means October 2026 to March 2027. Run it again later to fill in new days and replace preliminary data with final data.

### 4. Boundaries and land mask

```powershell
python -m src.gis.aoi_setup
```

Downloads the official BPS regency boundaries (38 MB, about one minute) and builds the maps, masks and area weights. Needed once. Then get the average rainfall of every regency, province, or Java as a whole:

```python
import xarray as xr
from src.gis.aoi_setup import load_weights, region_mean
from src.utils.config import load_config

rain = xr.open_mfdataset("data/processed/rainfall/chirps/*.nc", combine="by_coords")["precip"]
weights = load_weights("chirps", load_config())
by_regency = region_mean(rain, weights)           # also "province" or "java"
```

For Himawari data use `load_weights("himawari", ...)`.

## Outputs

| Path | Content |
| :--- | :--- |
| `data/processed/himawari_nc/YYYY/MM/` | One NetCDF per scene: B08, B13, B15 and SWD (B13 − B15) in kelvin, 0.02° grid |
| `data/processed/himawari_cog/YYYY/MM/` | B13 as Cloud Optimized GeoTIFF |
| `data/processed/rainfall/chirps/` | One NetCDF per month: daily rainfall in mm, 0.05° grid, land plus a narrow strip of coastal sea |
| `data/processed/climate/` | Indices, classified seasons, figure |
| `data/geo/java_admin.gpkg` | Regencies and provinces in full detail, for QGIS |
| `data/geo/java_*.geojson` | The same, simplified for the WebGIS |
| `data/geo/java_mask_*.nc`, `java_weights_*.parquet` | Land mask and region weights on the Himawari and CHIRPS grids |
| `data/metadata/himawari_catalog.parquet` | Status and quality metrics of every scene |

Open many scenes as one data cube:

```python
import xarray as xr
cube = xr.open_mfdataset("data/processed/himawari_nc/2026/12/*.nc", combine="by_coords")
```

Everything under `data/` stays out of Git. Each member runs the pipeline, or the team shares the folder another way.

## Settings

All settings are in `config/pipeline.yaml`: area, grid, bands, satellite routing, thresholds, sources and paths.

Removing `S0710` from `himawari.segments` nearly halves segmented downloads. In a test scene the output over Java was identical without it.

## Limits to mention in the report

- **Neutral baseline.** 2024/25 is neutral by ONI, but NOAA's relative ONI rates it La Niña. No season since 2015 is neutral by both indices.
- **Daily rainfall.** CHIRPS v3 daily values are 5-day totals split by IMERG. Prefer 5-day or monthly totals; do not use them alone for daily extremes.
- **Preliminary data.** Recent CHIRPS days are marked by `preliminary = 1`.
- **Edge of the area.** The Kangean islands (Sumenep) east of 115.5°E are outside the grid. Three areas in the boundary file are reservoirs or forest, not regencies (codes 3288, 3388, 3399); they count as Java but get no regency average.
- **Infrared only.** A cold cloud top suggests heavy rain but does not measure it.

## GSMaP hourly rainfall (not active yet)

On 1 January 2027 JAXA's GSMaP FTP service was [suspended after unauthorized access](https://earth.jaxa.jp/service-status/en.html). G-Portal is the remaining JAXA route; it was under maintenance until about 4 January.

1. Register at [G-Portal](https://gportal.jaxa.jp/gpr/).
2. Copy `.env.example` to `.env` and fill in the account.
3. Until automatic transfer is added, download the hourly HDF5 files from the website and read them:

   ```python
   from datetime import datetime
   from src.ingest.rainfall_pipeline import GSMaPAdapter
   from src.utils.config import load_config

   adapter = GSMaPAdapter.from_env(load_config())
   rain = adapter.read_hour("path/to/GPMMRG_MAP_....h5", datetime(2026, 12, 31, 6))
   ```

The reader has only been tested on synthetic files. Check the first real file against the G-Portal preview.

## Data credits

- Himawari-8/9 AHI: Japan Meteorological Agency, via NOAA Open Data on AWS
- CHIRPS v3: Climate Hazards Center, UC Santa Barbara, [doi:10.1038/s41597-026-07096-4](https://doi.org/10.1038/s41597-026-07096-4)
- ONI, RONI and DMI: NOAA Climate Prediction Center; HadISST DMI: NOAA PSL
- Administrative boundaries: BPS (Statistics Indonesia) via [OCHA](https://data.humdata.org/dataset/cod-ab-idn), CC BY-IGO
- Coastlines on the quick-look maps: Natural Earth
