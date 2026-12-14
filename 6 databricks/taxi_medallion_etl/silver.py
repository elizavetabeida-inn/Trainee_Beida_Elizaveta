from pyspark import pipelines as dp
from pyspark.sql import functions as F

CATALOG = "workspace"

@dp.table(
    name=f"{CATALOG}.silver.etl_taxi",
    comment="Cleaned taxi trips stream with payment description",
    table_properties={"delta.feature.timestampNtz": "supported"}
)
@dp.expect_or_drop("valid_passenger_count", "passenger_count > 0")
@dp.expect_or_drop("valid_trip_distance", "trip_distance > 0")
@dp.expect_or_drop("valid_fare_amount", "fare_amount > 0")
def silver_etl_taxi():
    return (
        spark.readStream.table(f"{CATALOG}.bronze.etl_taxi")
        .withColumn(
            "description",
            F.when(F.col("payment_type") == 1, "Credit Card")
             .when(F.col("payment_type") == 2, "Cash")
             .otherwise("Other")
        )
        .withColumn("ingest_time", F.current_timestamp())
    )

@dp.materialized_view(
    name=f"{CATALOG}.silver.etl_drivers",
    comment="Cleaned and deduplicated driver profiles"
)
@dp.expect_or_drop("valid_experience", "experience > 0")
@dp.expect_or_drop("valid_rating", "rating >= 1.0 AND rating <= 5.0")
def silver_etl_drivers():
    return (
        spark.read.table(f"{CATALOG}.bronze.etl_drivers")
        .withColumn("ingest_time", F.current_timestamp())
        .dropDuplicates(["driver_id"])
    )

@dp.materialized_view(
    name=f"{CATALOG}.silver.etl_users",
    comment="Cleaned users with registration_date"
)
@dp.expect_or_drop("valid_name", "name IS NOT NULL")
def silver_etl_users():
    return (
        spark.read.table(f"{CATALOG}.bronze.etl_users")
        .withColumn("registration_date", F.current_date())
        .withColumn("ingest_time", F.current_timestamp())
        .dropDuplicates()
    )
    