# Technical decisions

1. **Read model runs from Open-Meteo's S3 bucket, not its JSON API.** The bucket has
   complete individual runs on native cells with a publication time. The JSON API
   returns values already adjusted to the requested elevation.
2. **Use only `data_run/` for training pairs.** `data/` reaches back years but is a
   stitched series of the shortest lead times without run identity. Training a 48 h
   correction on it would leak future information and overstate skill.
3. **Store when a run became available** (`source_created_at`). Runs appear 3–7.5 h after
   initialisation. A backtest may only use runs already published at its issue time.
4. **Raw files are never interpolated or converted.** `processing/harmonise.py` is the
   only place units change. Only the regional window is kept, not global files; the
   source URL and ETag of each variable are stored for traceability.
5. **2.5 km UTM 34N grid.** Matches the finest model covering the area (2.325 km). Finer
   spacing would add no information. Values from 6.5–13 km models placed on this grid
   remain 6.5–13 km information.
6. **Grids in NetCDF, station series in PostgreSQL.** Station values are the nearest
   native cell, uncorrected for height; `model_elevation` is stored so that Module B can
   learn or apply the correction explicitly.
7. **Missing rain is NULL, not zero.** A station that omits the group has not reported 0 mm.
8. **SHMÚ hourly values follow SYNOP conventions**: stamped at the end of the hour, wind
   as a 10-minute mean, rain and gust over the hour and only when 55+ minutes exist. This
   keeps them comparable with the NOAA history.
9. **Every time axis is tested against something physical** (sun, pressure, or the
   originating service's file) before use. Three sources had misleading metadata.
10. **Quality checks flag, never delete.**
