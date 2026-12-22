-- ATMOS schema (PostgreSQL + PostGIS). Gridded fields live in NetCDF; the
-- database holds run metadata, station-level series, predictions, verification.
-- All timestamps are timestamptz and written in UTC.
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS stations (
    station_id  text PRIMARY KEY,
    name        text NOT NULL,
    latitude    double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude   double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    elevation   real NOT NULL,
    geom        geometry(Point, 4326) GENERATED ALWAYS AS
                (ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)) STORED
);
CREATE INDEX IF NOT EXISTS stations_geom ON stations USING gist (geom);

-- Measurements only. Forecast values never enter this table.
CREATE TABLE IF NOT EXISTS observations (
    observation_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id      text NOT NULL REFERENCES stations,
    "timestamp"     timestamptz NOT NULL,
    source          text NOT NULL,
    temperature     real,   -- degC
    dew_point       real,   -- degC
    humidity        real,   -- %, derived from temperature and dew point for ISD
    pressure        real,   -- hPa at station level
    pressure_msl    real,   -- hPa
    wind_speed      real,   -- m/s
    wind_direction  real,   -- degrees, direction the wind blows from
    wind_gust       real,   -- m/s
    visibility      real,   -- m
    precipitation_1h  real, -- mm over the period ENDING at "timestamp"; NULL = not reported
    precipitation_6h  real,
    precipitation_12h real,
    precipitation_24h real,
    qc_flags        text[] NOT NULL DEFAULT '{}',
    UNIQUE (station_id, "timestamp", source)
);

CREATE TABLE IF NOT EXISTS model_runs (
    run_id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_name          text NOT NULL,
    initialization_time timestamptz NOT NULL,
    source_created_at   timestamptz NOT NULL,  -- when the run became usable; training must respect it
    retrieved_at        timestamptz NOT NULL,
    source_url          text NOT NULL,
    file_path           text NOT NULL,
    problems            text[] NOT NULL DEFAULT '{}',
    UNIQUE (model_name, initialization_time),
    CHECK (source_created_at >= initialization_time)
);

-- Native-cell values nearest to each station (no interpolation, no height correction).
CREATE TABLE IF NOT EXISTS model_forecasts (
    forecast_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id              bigint NOT NULL REFERENCES model_runs ON DELETE CASCADE,
    station_id          text NOT NULL REFERENCES stations,
    model_name          text NOT NULL,
    initialization_time timestamptz NOT NULL,
    valid_time          timestamptz NOT NULL,
    forecast_lead_time  real GENERATED ALWAYS AS
                        (EXTRACT(EPOCH FROM valid_time - initialization_time) / 3600) STORED,
    latitude            double precision NOT NULL,  -- of the model cell
    longitude           double precision NOT NULL,
    model_elevation     real,
    variable            text NOT NULL,
    value               real NOT NULL,
    unit                text NOT NULL,
    UNIQUE (run_id, station_id, variable, valid_time),
    CHECK (valid_time >= initialization_time)
);
CREATE INDEX IF NOT EXISTS model_forecasts_lookup
    ON model_forecasts (station_id, variable, valid_time, model_name);

CREATE TABLE IF NOT EXISTS radar_observations (
    radar_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product      text NOT NULL,
    "timestamp"  timestamptz NOT NULL,
    source_url   text NOT NULL,
    file_path    text NOT NULL,
    unit         text,
    footprint    geometry(Polygon, 4326),
    retrieved_at timestamptz NOT NULL,
    UNIQUE (product, "timestamp")
);

CREATE TABLE IF NOT EXISTS atm_predictions (
    prediction_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_version          text NOT NULL,
    initialization_time    timestamptz NOT NULL,
    valid_time             timestamptz NOT NULL,
    latitude               double precision NOT NULL,
    longitude              double precision NOT NULL,
    predicted_variable     text NOT NULL,
    predicted_value        real,
    prediction_probability real CHECK (prediction_probability BETWEEN 0 AND 1),
    created_at             timestamptz NOT NULL DEFAULT now(),
    UNIQUE (model_version, initialization_time, valid_time, latitude, longitude, predicted_variable),
    CHECK (valid_time >= initialization_time),
    CHECK (predicted_value IS NOT NULL OR prediction_probability IS NOT NULL)
);

-- Scores either an ATMOS prediction or a source-model forecast (the baseline).
CREATE TABLE IF NOT EXISTS verification (
    verification_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    prediction_id     bigint REFERENCES atm_predictions,
    forecast_id       bigint REFERENCES model_forecasts,
    observation_id    bigint NOT NULL REFERENCES observations,
    error             real NOT NULL,   -- predicted minus observed
    evaluation_metric text NOT NULL,
    verification_time timestamptz NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(prediction_id, forecast_id) = 1)
);
