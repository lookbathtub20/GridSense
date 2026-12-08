from pathlib import Path
from types import SimpleNamespace
import pandas as pd

from app.pipelines.bronze_storage import BronzeStorageClient, compute_sha256_bytes
from app.pipelines.cleaning import (
    normalize_energy_kwh,
    normalize_power_kw,
    normalize_temperature_c,
    normalize_timestamps_to_utc,
    validate_feeder_load_df,
    validate_meter_readings_chunk,
    validate_weather_df,
)


class _FakeBlobClient:
    def __init__(self, store: dict[str, dict], name: str):
        self.store = store
        self.name = name

    def upload_blob(self, data, overwrite=True, metadata=None):
        raw = data.read() if hasattr(data, "read") else bytes(data)
        self.store[self.name] = {"data": raw, "metadata": dict(metadata or {})}

    def get_blob_properties(self):
        if self.name not in self.store:
            raise KeyError(self.name)
        return SimpleNamespace(metadata=self.store[self.name]["metadata"])

    def download_blob(self):
        data = self.store[self.name]["data"]
        return SimpleNamespace(readall=lambda: data)


class _FakeContainerClient:
    def __init__(self, store: dict[str, dict]):
        self.store = store
        self.created = False

    def create_container(self):
        from azure.core.exceptions import ResourceExistsError

        if self.created:
            raise ResourceExistsError("already exists")
        self.created = True

    def get_blob_client(self, blob_path: str):
        return _FakeBlobClient(self.store, blob_path)

    def list_blobs(self, name_starts_with="raw/", include=None):
        return [
            SimpleNamespace(
                name=k,
                size=len(v["data"]),
                metadata=v["metadata"],
            )
            for k, v in self.store.items()
            if k.startswith(name_starts_with)
        ]


class _FakeBlobServiceClient:
    def __init__(self):
        self.containers: dict[str, _FakeContainerClient] = {}
        self.store: dict[str, dict] = {}

    def get_container_client(self, name: str):
        if name not in self.containers:
            self.containers[name] = _FakeContainerClient(self.store)
        return self.containers[name]


def test_timestamp_normalization():
    s = pd.Series(
        [
            "2024-01-01T05:30:00+05:30",
            "2024-01-01 05:30",
            "2024-01-01T00:45:00Z",
            "bad_date",
        ]
    )
    res = normalize_timestamps_to_utc(s, floor_hour=True)
    assert res.iloc[0] == pd.Timestamp("2024-01-01T00:00:00Z")
    assert res.iloc[1] == pd.Timestamp("2024-01-01T00:00:00Z")
    assert res.iloc[2] == pd.Timestamp("2024-01-01T00:00:00Z")
    assert pd.isna(res.iloc[3])


def test_unit_conversions():
    assert normalize_temperature_c(pd.Series([68.0, 20.0]), pd.Series(["F", "C"])).tolist() == [20.0, 20.0]
    assert normalize_power_kw(pd.Series([1.5, 500.0, 10.0]), pd.Series(["MW", "W", "kW"])).tolist() == [
        1500.0,
        0.5,
        10.0,
    ]
    assert normalize_energy_kwh(pd.Series([500.0, 1.0, 2.0]), pd.Series(["Wh", "kWh", "MWh"])).tolist() == [
        0.5,
        1.0,
        2000.0,
    ]


def test_azurite_sha256_deduplication(tmp_path: Path):
    fake_service = _FakeBlobServiceClient()
    bronze = BronzeStorageClient(container_name="gridsense-bronze", blob_service_client=fake_service)

    raw_file = tmp_path / "feeders.csv"
    raw_file.write_text("feeder_id,zone\nF01,North\n", encoding="utf-8")

    # First upload lands the blob
    r1 = bronze.upload_raw_file(raw_file, "raw/static/feeders.csv", dataset="feeders", db_engine=None)
    assert r1.status == "landed"
    assert r1.skipped is False
    assert r1.sha256_hash == compute_sha256_bytes(raw_file.read_bytes())

    # Identical re-upload is skipped idempotently
    r2 = bronze.upload_raw_file(raw_file, "raw/static/feeders.csv", dataset="feeders", db_engine=None)
    assert r2.status == "duplicate_skipped"
    assert r2.skipped is True
    assert r2.sha256_hash == r1.sha256_hash

    # Streaming returns exact bytes
    streamed = bronze.stream_blob_bytes("raw/static/feeders.csv")
    assert streamed == raw_file.read_bytes()

    # Modified content gets uploaded with a new SHA-256
    raw_file.write_text("feeder_id,zone\nF01,North\nF02,South\n", encoding="utf-8")
    r3 = bronze.upload_raw_file(raw_file, "raw/static/feeders.csv", dataset="feeders", db_engine=None)
    assert r3.status == "landed"
    assert r3.skipped is False
    assert r3.sha256_hash != r1.sha256_hash


def test_weather_quarantine_and_dedup():
    df = pd.DataFrame(
        [
            {"zone": "North", "timestamp": "bad_ts", "temp": 25.0, "humidity_pct": 50.0, "unit": "C"},
            {"zone": "North", "timestamp": "2024-01-01 05:30", "temp": 150.0, "humidity_pct": 50.0, "unit": "C"},
            {"zone": "North", "timestamp": "2024-01-01 05:30", "temp": 20.0, "humidity_pct": 120.0, "unit": "C"},
            {"zone": "North", "timestamp": "2024-01-01 05:30", "temp": 68.0, "humidity_pct": 55.0, "unit": "F"},
            {"zone": "North", "timestamp": "2024-01-01T00:00:00Z", "temp": 22.0, "humidity_pct": 60.0, "unit": "C"},
        ]
    )
    clean, quarantined = validate_weather_df(df)
    reasons = {reason: len(bad) for bad, reason in quarantined}
    assert reasons == {"invalid_timestamp": 1, "impossible_weather_value": 2}
    # Duplicate (North, 2024-01-01T00:00:00Z) keeps latest row (22.0°C)
    assert len(clean) == 1
    assert clean.iloc[0]["temp_c"] == 22.0


def test_feeder_load_and_meter_quarantine():
    fl_df = pd.DataFrame(
        [
            {"feeder_id": "F99", "timestamp": "2024-01-01 05:30", "load_kw": 100.0, "unit": "kW"},
            {"feeder_id": "F01", "timestamp": "not-a-date", "load_kw": 100.0, "unit": "kW"},
            {"feeder_id": "F01", "timestamp": "2024-01-01 05:30", "load_kw": 5000.0, "unit": "kW"},
            {"feeder_id": "F01", "timestamp": "2024-01-01 05:30", "load_kw": 1.2, "unit": "MW"},
        ]
    )
    fl_clean, fl_q = validate_feeder_load_df(fl_df, valid_feeders={"F01"})
    fl_reasons = {reason: len(bad) for bad, reason in fl_q}
    assert fl_reasons == {
        "unknown_feeder_id": 1,
        "invalid_timestamp": 1,
        "impossible_load_kw": 1,
    }
    assert len(fl_clean) == 1
    assert fl_clean.iloc[0]["load_kw"] == 1200.0

    mr_df = pd.DataFrame(
        [
            {"meter_id": "M999999", "reading_ts": "2024-01-01 05:30", "value": 2.0, "unit": "kWh", "quality": "actual"},
            {"meter_id": "m000001", "reading_ts": "bad_ts", "value": 2.0, "unit": "kWh", "quality": "actual"},
            {"meter_id": "M000001", "reading_ts": "2024-01-01 05:30", "value": -1.0, "unit": "kWh", "quality": "actual"},
            {"meter_id": "M000001", "reading_ts": "2024-01-01 05:30", "value": 50.0, "unit": "kWh", "quality": "actual"},
            {"meter_id": "m000001", "reading_ts": "2024-01-01 05:30", "value": 500.0, "unit": "Wh", "quality": "estimated"},
        ]
    )
    mr_clean, mr_q = validate_meter_readings_chunk(
        mr_df, valid_meters={"M000001"}, sanctioned_map={"M000001": 5.0}
    )
    mr_reasons = {reason: len(bad) for bad, reason in mr_q}
    assert mr_reasons == {
        "unknown_meter_id": 1,
        "invalid_timestamp": 1,
        "impossible_kwh": 2,
    }
    assert len(mr_clean) == 1
    assert mr_clean.iloc[0]["meter_id"] == "M000001"
    assert mr_clean.iloc[0]["kwh"] == 0.5
    assert bool(mr_clean.iloc[0]["is_estimated"]) is True
