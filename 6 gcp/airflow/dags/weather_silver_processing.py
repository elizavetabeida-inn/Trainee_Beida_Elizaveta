import csv
import io
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.models.param import Param
from airflow.operators.python import PythonOperator
from airflow.providers.google.cloud.transfers.gcs_to_bigquery import GCSToBigQueryOperator
from google.cloud import storage

GCP_PROJECT_ID = os.environ["GCP_PROJECT_ID"]
GCS_BUCKET = os.environ["GCS_BUCKET_NAME"]
BQ_DATASET = os.environ.get("BQ_DATASET", "weather_gold")
BQ_TABLE = os.environ.get("BQ_TABLE", "realtime_weather")
DEFAULT_LOCATION = os.environ.get("DEFAULT_LOCATION", "warsaw")

NUMERIC_RANGES = {
    "temperature": (-90, 70),
    "humidity": (0, 100),
    "windSpeed": (0, 150),
    "cloudCover": (0, 100),
    "precipitationProbability": (0, 100),
}

CSV_COLUMNS = [
    "source_object",
    "event_time",
    "location_name",
    "location_lat",
    "location_lon",
    "location_type",
    "ingested_at_utc",
    "weather_temperature",
    "weather_humidity",
    "weather_windSpeed",
    "weather_cloudCover",
    "weather_precipitationProbability",
]


def is_valid_number(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def parse_and_validate_record(payload: dict, source_object: str, ingested_at_utc: str):
    if not isinstance(payload, dict):
        logging.warning("Invalid JSON root in %s: not a dict", source_object)
        return None

    data = payload.get("data")
    location = payload.get("location")
    if not isinstance(data, dict) or not isinstance(location, dict):
        logging.warning("Missing or invalid 'data'/'location' dict in %s", source_object)
        return None

    values = data.get("values")
    if not isinstance(values, dict):
        logging.warning("Missing or invalid 'data.values' dict in %s", source_object)
        return None

    event_time = data.get("time")
    location_name = location.get("name")
    if not event_time or not location_name:
        logging.warning("Missing required 'data.time' or 'location.name' in %s", source_object)
        return None

    for field, (min_v, max_v) in NUMERIC_RANGES.items():
        if field in values and values[field] is not None:
            val = values[field]
            if not is_valid_number(val):
                logging.warning("Field %s is not numeric in %s: %r", field, source_object, val)
                return None
            if not (min_v <= val <= max_v):
                logging.warning("Field %s=%s out of range [%s, %s] in %s", field, val, min_v, max_v, source_object)
                return None

    return {
        "source_object": source_object,
        "event_time": event_time,
        "location_name": str(location_name),
        "location_lat": location.get("lat"),
        "location_lon": location.get("lon"),
        "location_type": location.get("type"),
        "ingested_at_utc": ingested_at_utc,
        "weather_temperature": values.get("temperature"),
        "weather_humidity": values.get("humidity"),
        "weather_windSpeed": values.get("windSpeed"),
        "weather_cloudCover": values.get("cloudCover"),
        "weather_precipitationProbability": values.get("precipitationProbability"),
    }


def process_bronze_to_silver(**context) -> str:
    source_path = (context["params"].get("source_path") or "").strip()
    now_utc = datetime.now(timezone.utc)
    ingested_at_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    run_ts = now_utc.strftime("%Y%m%dT%H%M%SZ")

    if source_path:
        clean_path = re.sub(r"^gs://[^/]+/", "", source_path).lstrip("/")
        prefix = clean_path if clean_path.endswith("/") else f"{clean_path}/"

        match = re.search(r"bronze/weather/realtime/([^/]+/\d{4}/\d{2}/\d{2}/\d{2})/?", prefix)
        if match:
            silver_subpath = match.group(1)
        else:
            prev_hour = now_utc - timedelta(hours=1)
            silver_subpath = f"{DEFAULT_LOCATION}/{prev_hour.strftime('%Y/%m/%d/%H')}"
    else:
        prev_hour = now_utc - timedelta(hours=1)
        silver_subpath = f"{DEFAULT_LOCATION}/{prev_hour.strftime('%Y/%m/%d/%H')}"
        prefix = f"bronze/weather/realtime/{silver_subpath}/"

    client = storage.Client()
    bucket = client.bucket(GCS_BUCKET)
    blobs = [b for b in bucket.list_blobs(prefix=prefix) if b.name.endswith(".json")]

    if not blobs:
        raise AirflowFailException(f"No .json files found under gs://{GCS_BUCKET}/{prefix}")

    valid_rows = []
    seen_keys = set()

    for blob in blobs:
        source_uri = f"gs://{GCS_BUCKET}/{blob.name}"
        try:
            payload = json.loads(blob.download_as_text())
        except Exception as exc:
            logging.warning("Failed to parse JSON %s: %s", source_uri, exc)
            continue


        row = parse_and_validate_record(payload, source_uri, ingested_at_utc)
        if not row:
            continue

        if "location_name" not in row or "event_time" not in row:
            logging.warning("Missing location_name or event_time")
            continue

        dedup_key = (row["location_name"], row["event_time"])
        if dedup_key in seen_keys:
            logging.info("Duplicate record skipped for key %s in %s", dedup_key, source_uri)
            continue
        seen_keys.add(dedup_key)
        valid_rows.append(row)


    if not valid_rows:
        raise AirflowFailException("Zero valid records remain after validation.")


    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(valid_rows)

    silver_object = f"silver/weather/realtime/{silver_subpath}/{run_ts}.csv"
    bucket.blob(silver_object).upload_from_string(output.getvalue(), content_type="text/csv")
    logging.info("Uploaded %d rows to gs://%s/%s", len(valid_rows), GCS_BUCKET, silver_object)

    return silver_object


with DAG(
    dag_id="weather_silver_processing",
    dag_display_name="weather silver processing",
    start_date=datetime(2026, 12, 10, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    params={"source_path": Param(None, type=["null", "string"], description="Optional bronze GCS prefix")},
    tags=["weather", "silver", "gold"],
) as dag:
    transform_task = PythonOperator(
        task_id="transform_and_validate",
        python_callable=process_bronze_to_silver,
    )

    load_to_bq = GCSToBigQueryOperator(
        task_id="load_silver_to_bigquery",
        bucket=GCS_BUCKET,
        source_objects=["{{ ti.xcom_pull(task_ids='transform_and_validate') }}"],
        destination_project_dataset_table=f"{GCP_PROJECT_ID}.{BQ_DATASET}.{BQ_TABLE}",
        source_format="CSV",
        skip_leading_rows=1,
        write_disposition="WRITE_APPEND",
        create_disposition="CREATE_NEVER",
        autodetect=False,
        schema_fields=[
            {"name": "source_object", "type": "STRING", "mode": "REQUIRED"},
            {"name": "event_time", "type": "TIMESTAMP", "mode": "REQUIRED"},
            {"name": "location_name", "type": "STRING", "mode": "REQUIRED"},
            {"name": "location_lat", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "location_lon", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "location_type", "type": "STRING", "mode": "NULLABLE"},
            {"name": "ingested_at_utc", "type": "TIMESTAMP", "mode": "REQUIRED"},
            {"name": "weather_temperature", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "weather_humidity", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "weather_windSpeed", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "weather_cloudCover", "type": "FLOAT", "mode": "NULLABLE"},
            {"name": "weather_precipitationProbability", "type": "FLOAT", "mode": "NULLABLE"},
        ],
    )

    transform_task >> load_to_bq