from pyspark import pipelines as dp
from pyspark.sql import functions as F

CATALOG = "workspace"

@dp.materialized_view(
    name=f"{CATALOG}.gold.etl_taxi_metrics",
    comment="Total trips and revenue per pickup zone and payment method"
)
def gold_etl_taxi_metrics():
    return (
        spark.read.table(f"{CATALOG}.silver.etl_taxi")
        .groupBy("PULocationID", "description")
        .agg(
            F.count("*").alias("total_trips"),
            F.round(F.sum("fare_amount"), 2).alias("total_revenue")
        )
    )

@dp.materialized_view(
    name=f"{CATALOG}.gold.etl_enriched_trips",
    comment="Taxi trips enriched with driver profiles via LEFT JOIN",
    table_properties={"delta.feature.timestampNtz": "supported"}
)
def gold_etl_enriched_trips():
    trips = spark.read.table(f"{CATALOG}.silver.etl_taxi").withColumn(
        "driver_id",
        (F.abs(F.hash(F.concat_ws("_", "tpep_pickup_datetime", "PULocationID", "DOLocationID", "fare_amount"))) % 50) + 1
    )
    drivers = spark.read.table(f"{CATALOG}.silver.etl_drivers").select(
        "driver_id",
        F.col("name").alias("driver_name"),
        F.col("experience").alias("driver_experience"),
        F.col("rating").alias("driver_rating")
    )
    return trips.join(drivers, on="driver_id", how="left")
    