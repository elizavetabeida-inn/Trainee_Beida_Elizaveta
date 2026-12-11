import os
import logging
from datetime import datetime, timezone
import functions_framework
import requests
from google.cloud import storage

logging.basicConfig(level=logging.INFO)
storage_client = storage.Client()

TOMORROW_API_URL = "https://api.tomorrow.io/v4/weather/realtime"


@functions_framework.http
def ingest_weather(request):
    api_key = os.environ.get("TOMORROW_API_KEY")
    bucket_name = os.environ.get("GCS_BUCKET_NAME")
    location = os.environ.get("WEATHER_LOCATION", "warsaw")

    if not api_key or not bucket_name:
        return ("Missing required environment variables", 500)

    resp = requests.get(
        TOMORROW_API_URL,
        params={"location": location, "units": "metric", "apikey": api_key},
        headers={"accept": "application/json"},
        timeout=15,
    )
    resp.raise_for_status()

    now_utc = datetime.now(timezone.utc)
    loc_slug = location.lower().replace(" ", "_")
    ts_str = now_utc.strftime("%Y%m%dT%H%M%SZ")
    blob_path = (
        f"bronze/weather/realtime/{loc_slug}/"
        f"{now_utc:%Y/%m/%d/%H}/{ts_str}.json"
    )

    bucket = storage_client.bucket(bucket_name)
    blob = bucket.blob(blob_path)
    blob.upload_from_string(resp.text, content_type="application/json")

    logging.info("Saved raw payload to gs://%s/%s", bucket_name, blob_path)
    return {"status": "ok", "gcs_path": f"gs://{bucket_name}/{blob_path}"}, 200