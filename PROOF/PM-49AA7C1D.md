# Incident Postmortem: INC-DFC77195

| Metadata | Details |
|---|---|
| Incident ID | INC-DFC77195 |
| Service | sentinelops-demo-service |
| Root Cause | Database connection pool exhaustion due to a db_leak fault |
| Triggering Commit | c3ce24a |

## Root Cause Analysis
Tool output from check_demo_health explicitly shows active_fault set to db_leak, db_pool_in_use at 8 of 8, and db_pool_utilization at 1.0 (100%), matching runbook RUNBOOK_DB_LEAKS.

## Citations
- RUNBOOK_DB_LEAKS
- check_demo_health

## Prevention
Implement stricter automated connection management and add alerting for connection pool utilization above 80%.
