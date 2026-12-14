from pyspark import pipelines as dp
from pyspark.sql import functions as F
import os

CATALOG = os.environ["CATALOG"]
VOLUME_PATH = os.environ["VOLUME_PATH"]


@dp.table(
    name=f"{CATALOG}.bronze.etl_taxi",
    comment="Raw taxi trips ingested incrementally from Parquet",
    table_properties={"delta.feature.timestampNtz": "supported"}
)
def bronze_etl_taxi():
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "parquet")
        .load(f"{VOLUME_PATH}/taxi")
    )

@dp.table(
    name=f"{CATALOG}.bronze.etl_drivers",
    comment="Raw drivers stream ingested incrementally from JSON"
)
def bronze_etl_drivers():
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "json")
        .option("cloudFiles.inferColumnTypes", "true")
        .load(f"{VOLUME_PATH}/drivers_stream")
    )

@dp.table(
    name=f"{CATALOG}.bronze.etl_users",
    comment="Raw users ingested incrementally from Avro"
)
def bronze_etl_users():
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "avro")
        .load(f"{VOLUME_PATH}/users")
    )
