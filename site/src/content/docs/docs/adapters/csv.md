---
title: "CSV files and S3"
description: "How the CSV source reads files from a folder or from an S3-compatible bucket."
---

The `csv` source reads CSV files from a folder or from an S3-compatible bucket (AWS S3, MinIO, Ceph,
Wasabi...): `ListObjectsV2` and `GetObject` signed with AWS Signature V4, or anonymous. Read-only access is
enough.

## Files

The file template is rendered for each leaf and may end in a wildcard, so daily files work:
`{asset}/{signal}/*.csv` binds `robot-1/vibration` to every `robot-1/vibration/2026-12-21.csv`.

## Layouts

- **Wide:** a timestamp column and one column per field, with the unit in brackets in the header:
  `acc_x [m/s²]`.
- **Long:** one row per value, with a tag column matched by a key template such as `{asset}.{signal}`, and
  an optional field column.

## Timestamps

Unix milliseconds, Unix seconds and ISO 8601 are detected. Times without a time zone are read in the
configured time zone.

## Incremental reads

- Files named by date are skipped outside the requested range.
- Parsed files are cached.
- A file that only grew is read from where the last read stopped (a `Range` request on S3).

## In the simulated plant

The CSV exports are written to `data/csv` (today's files grow every 15 seconds), and the same folder is served
as the bucket `plant-data` on port 9000, with demo credentials (access key `aiseam`, secret `aiseam-secret`).
Files can also be uploaded there with any S3 client:

```bash
aws --endpoint-url http://localhost:9000 s3 cp export.csv s3://plant-data/...
```
