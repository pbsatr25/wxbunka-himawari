# Receiving kit protocol (Week 3)

How to record a capture so that it can be compared with Himawari. Fields marked TODO depend on the kit you received; the contest overview (Document B) only names an antenna, a tuner and a Raspberry Pi.

## 1. Kit specification

| Item | Value |
| :--- | :--- |
| Kit type (Type 1 or Type 2) | TODO |
| Target satellite(s) | TODO |
| Signal and frequency | TODO |
| Antenna | TODO |
| Tuner | TODO |
| Raspberry Pi model and operating system | TODO |
| Receiving and decoding software, with versions | TODO |
| Output format and pixel size | TODO |
| Is the output calibrated to kelvin? | TODO |

## 2. Problem log

| Date (UTC) | Step | Exact error message | Cause | Fix |
| :--- | :--- | :--- | :--- | :--- |
| TODO | | | | |

Copy error messages as text, not as a photo.

## 3. Before each session

- [ ] Set the Raspberry Pi clock from the internet and check that it is in UTC. A clock error of 10 minutes selects the wrong Himawari scene.
- [ ] Record the site: latitude, longitude, height, and obstacles in the direction of the satellite.
- [ ] For a polar-orbiting satellite, predict the pass and choose one with a maximum elevation above 30°.
- [ ] Prefer 16:00–22:00 WIB (09–15 UTC), when storms over Java peak. Scenes without cloud cannot be scored.
- [ ] Photograph the antenna setup for the report.

## 4. What to save

Two files per capture, with the same name:

**`<capture_id>.tif`**: a GeoTIFF with a coordinate reference system. Band 1 holds brightness temperature in kelvin, or uncalibrated image values. Mark missing pixels with the nodata value. Any projection and pixel size is accepted. Do not draw coastlines, text or a grid on the image.

**`<capture_id>.json`**:

```json
{
  "capture_id": "kit_20270118_1200",
  "capture_time_utc": "2027-01-18T12:04:00",
  "satellite": "TODO",
  "channel": "infrared 10.8 um",
  "quantity": "image",
  "clouds_are_bright": true,
  "elevation_deg": 47.5,
  "snr_db": 8.2,
  "latency_s": 95,
  "receiver": "TODO",
  "notes": ""
}
```

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `capture_id` | yes | Letters, digits, `-` and `_` |
| `capture_time_utc` | yes | When the satellite observed Java, not when decoding finished |
| `satellite`, `channel` | yes | Use an infrared channel; visible images do not compare with band 13 |
| `quantity` | yes | `brightness_temperature` (kelvin) or `image` (uncalibrated) |
| `clouds_are_bright` | for `image` | `false` if cold clouds are dark in the file |
| `elevation_deg` | no | Satellite elevation above the horizon |
| `snr_db` | no | Signal-to-noise ratio reported by the receiver |
| `latency_s` | no | Seconds from observation to finished image |

## 5. Compare with Himawari

From the `pipeline` folder:

```powershell
python -m src.validation.kit_crossval path/to/capture.tif path/to/capture.json
```

If the matching scene is not on disk, the error message gives the command that fetches it.

The capture is warped to the 0.02° Java grid and compared with the scene that saw Java closest in time, at most 10 minutes apart. Results go to `data/processed/validation/`: metrics, a three-panel figure, and two COGs on the same grid for the WebGIS swipe map.

## 6. Reading the results

| Metric | Meaning | Best |
| :--- | :--- | ---: |
| IoU | Cloud area seen by both, divided by cloud area seen by either | 1 |
| F1 | Similar to IoU, but less strict | 1 |
| Pearson r | Agreement of the pixel values | 1 |
| SSIM | Agreement of local structure (7 × 7 pixels) | 1 |
| Bias, RMSE | Temperature difference in kelvin, calibrated captures only | 0 |

- For calibrated captures, cloud means colder than 245 K in both images.
- For uncalibrated images, the kit mask takes as many of the brightest pixels as Himawari has cloud. IoU and F1 then test cloud position, **not** cloud amount. Say so in the report.
- A different satellite sees clouds from another angle, so high clouds can shift by several pixels. Clouds also move during the time difference. Do not expect a score of 1.
