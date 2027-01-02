# WxBUNKA: Convective Clouds and Rainfall over Java

Phase 1 data pipeline for the 2nd Satellite Observation Data Utilization Contest (WNI WxBUNKA Foundation). It collects Himawari-8/9 infrared imagery, CHIRPS rainfall and ENSO/IOD indices for Java (104.5–115.5°E, 9.5–5.0°S), to compare the 2026/27 wet season with earlier ones.

## Folders

| Folder | Content |
| :--- | :--- |
| `pipeline/` | Python: downloads, analysis and the export for the site |
| `pipeline/src/` | `climate`, `ingest`, `gis`, `validation`, `viz`, and shared `utils` |
| `pipeline/config/` | Settings and the list of events |
| `pipeline/scripts/`, `pipeline/tests/` | Quality checks on real scenes; offline tests |
| `pipeline/data/` | Satellite and rainfall files, kept out of Git |
| `web/` | The TaniJawa Watch site (Next.js); its data files are in `web/public/data/` |
| `docs/` | Protocols and documentation |

## Setup (Windows)

1. Install Miniforge:

   ```powershell
   winget install --id CondaForge.Miniforge3 -e
   ```

2. Open **Miniforge Prompt** from the Start menu, go to the `pipeline` folder, and create the environment (about 5 minutes):

   ```powershell
   conda env create -f environment.yml
   conda activate wxbunka
   ```

3. Check that everything works:

   ```powershell
   python -m pytest
   python scripts/verify_scene.py
   ```

   `verify_scene.py` processes one real scene from each satellite (72 MB) and saves three-panel figures to `data/processed/qc/`. Both should say `PASS`.

Run every Python command below from the `pipeline` folder, in Miniforge Prompt, with `wxbunka` active. Paths that start with `data/`, `config/` or `scripts/` are inside `pipeline/`.

## Week 1 tasks

### 1. Climate state

```powershell
python -m src.climate.enso_validator
```

Writes the verdict and comparison seasons (`enso_summary.md`), `climate_indices.csv`, `wet_seasons.csv` and `enso_iod_timeline.png` to `data/processed/climate/`. Run it again each month: NOAA publishes a new ONI value and may revise recent ones.

### 2. Himawari imagery

See what the four seasons would cost. This downloads nothing:

```powershell
python -m src.ingest.batch_runner --mode macro --dry-run
```

Fetch them (6-hourly, October to March). On 1 January 2027 this meant 2,437 scenes, 67 GB of traffic and 2.7 GB on disk:

```powershell
python -m src.ingest.batch_runner --mode macro
```

Add `--season 2023` to fetch one season only. 2015/16 alone needs 42 GB, because those years have no segmented files.

Registered heavy-rain events, every 10 minutes (edit `config/events.yaml` first):

```powershell
python -m src.ingest.batch_runner --mode event --dry-run
```

Join a finished month into one file for time-series work:

```powershell
python -m src.ingest.stacker --month 2026-12
```

Any other period, with GeoTIFFs for QGIS and the WebGIS:

```powershell
python -m src.ingest.himawari_pipeline --mode event --start 2026-12-31T03:00 --end 2026-12-31T12:00 --cog
```

Times are UTC (WIB minus 7 hours). Interrupt with Ctrl+C at any time; the same command continues where it stopped. Run one instance at a time.

Test the cirrus filter at 16:00, 19:00 and 22:00 WIB, with a three-panel figure of each scene (needs the land mask from task 4; downloads about 250 MB on a new computer):

```powershell
python scripts/validate_swd_filter.py
```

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

### 5. Statistics per regency

```powershell
python -m src.gis.zonal_stats --name rain_202611 data/processed/rainfall/chirps/chirps_java_202611.nc
python -m src.gis.zonal_stats --name cloud_6h_202612 data/processed/himawari_monthly/himawari_java_6h_202612.nc
```

Writes a table (Parquet and CSV) and a GeoJSON for the WebGIS to `data/processed/zonal/`.

### 6. TaniJawa Watch, the web app

Make the data files (from `pipeline`):

```powershell
python -m src.viz.export_web_data
```

Then start the site, from the repository root:

```powershell
npm install --prefix web
```

```powershell
npm run dev --prefix web
```

Open http://localhost:3000. `npm install` is needed once. The exporter takes about 30 seconds, downloads nothing, and rewrites `web/public/data/`; its settings are in the `web` section of `config/pipeline.yaml`. On Vercel, set the Root Directory to `web`.

| Page | Shows | Data |
| :--- | :--- | :--- |
| `/` | Planting status of 119 regencies, ranking, detail panel, WhatsApp text and PNG card | CHIRPS v3 and the 6-hourly Himawari scenes |
| `/replay` | The newest Himawari picture, and past storms every 10 minutes | The newest picture comes straight from NASA GIBS, about 50 minutes after it is taken. Events listed under `web.replays`; an event appears once half of its scenes are on disk |
| `/validation` | Antenna image against Himawari-9 | `web/public/data/crossval/snapshots.json`, empty until the first capture |

Planting status, from rain per dekad since 1 October:

| Status | Rule |
| :--- | :--- |
| Ready to plant | Three dekads in a row reached 50 mm (BMKG onset) |
| False start risk | A wet dekad was followed by a dry one, and the onset is not confirmed |
| Transition caution | One or two wet dekads in a row so far |
| Delay planting | No wet dekad yet |

### Automatic updates

`.github/workflows/update-dekad-data.yml` runs on GitHub, so no computer of the team has to be on. It writes `web/public/data/`, commits it as `github-actions[bot]`, and Vercel rebuilds the site.

| Data | How often | Source |
| :--- | :--- | :--- |
| Newest picture on `/replay` | Checked every 5 minutes, in the browser | NASA GIBS, needs no workflow |
| Cloud layer and extreme cloud counts | Every 6 hours | Himawari archive of NOAA |
| Rain and planting status | Checked every 6 hours; changes when CHIRPS completes a dekad | CHIRPS v3, from the [copy on AWS](https://registry.opendata.aws/dynamical-ucsb-chc-chirps/) by dynamical.org (`--source aws`), because the CHIRPS server does not always answer GitHub and is updated later |

- Start it by hand: GitHub, **Actions**, **Update site data**, **Run workflow**. The first run fetches 30 days of scenes (about 1.8 GB, on GitHub's side).
- Run `git pull` before you push, because the workflow commits to `main`.
- Past storms are not updated by it. Fetch their scenes and run the exporter on a computer.
- For a new season, change the years in the workflow together with the `web` section of `config/pipeline.yaml`.

### Cropland

Rain and planting status are means over cropland, from [ESA WorldCover 2021](https://esa-worldcover.org/) (10 m, CC BY 4.0). To build the weights again, from `pipeline`:

```powershell
python -m src.gis.cropland
```

It reads about 95 MB once, keeps the map in `data/geo/worldcover/`, and writes `data/geo/java_weights_chirps_cropland.parquet`. That small file is in Git, so the scheduled update needs no download. Good to know:

- The class is every annual crop: paddy, but also maize and vegetables. Do not quote the areas as paddy area.
- Regencies with under 1 km² of cropland (`web.min_cropland_km2`) get no planting status.
- The site opens on "Farming areas": the 86 regencies with at least 40 km² of cropland (`FARM_MIN_KM2` in `web/src/lib/planting.ts`). "All Java" (`?area=all`) ranks and counts all 119.
- Extreme cloud counts and the rain front strip still cover all land.

Known gap: "normal" is the neutral 2024/25 season, not a 30-year mean. The site says so.

Checks: `npm test --prefix web`, `npm run typecheck --prefix web` and `npm run build --prefix web`.

### 7. Receiving kit (Week 3)

Follow [docs/receiving_kit_protocol.md](docs/receiving_kit_protocol.md), then:

```powershell
python -m src.validation.kit_crossval capture.tif capture.json
```

## Outputs

| Path | Content |
| :--- | :--- |
| `data/processed/himawari_nc/YYYY/MM/` | One NetCDF per scene: B08, B13, B15 and SWD (B13 − B15) in kelvin, 0.02° grid |
| `data/processed/himawari_monthly/` | One NetCDF per month, 6-hourly, chunked for time series |
| `data/processed/zonal/` | Cloud and rainfall statistics per regency |
| `data/processed/validation/` | Receiving kit compared with Himawari |
| `data/processed/himawari_cog/YYYY/MM/` | B13 as Cloud Optimized GeoTIFF |
| `data/processed/rainfall/chirps/` | One NetCDF per month: daily rainfall in mm, 0.05° grid, land plus a narrow strip of coastal sea |
| `data/processed/qc/` | `diagnostic_*.png` (B13, SWD, B08 panels) and `swd_validation.csv` |
| `data/processed/climate/` | Indices, classified seasons, figure |
| `data/geo/java_admin.gpkg` | Regencies and provinces in full detail, for QGIS |
| `data/geo/java_admin_web.geojson` | The same, simplified for the WebGIS; `level` is `province` or `regency` |
| `data/geo/java_land_sea_mask.nc` | 1 = Java land, 0 = sea or other land, on the Himawari grid |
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
- **Cirrus filter.** SWD < 2 K removes thin cirrus but also part of the coldest cloud, where the signal is noisy. Nothing is deleted: every file keeps B13 and SWD, so the limit (`cirrus_min_swd_k`) can change without new downloads.
- **Infrared only.** A cold cloud top suggests heavy rain but does not measure it.

## GSMaP hourly rainfall (not active yet)

On 1 January 2027 JAXA's GSMaP FTP service was [suspended after unauthorized access](https://earth.jaxa.jp/service-status/en.html). G-Portal is the remaining JAXA route; it was under maintenance until about 4 January.

1. Register at [G-Portal](https://gportal.jaxa.jp/gpr/).
2. In `pipeline`, copy `.env.example` to `.env` and fill in `GSMAP_USER` and `GSMAP_PASS`.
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
- Fallback coastlines: Natural Earth
