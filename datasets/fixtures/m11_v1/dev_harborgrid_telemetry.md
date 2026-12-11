# HarborGrid Telemetry Specification v2.4

## Section 1: Network Transport
Telemetry collectors stream signed frames over TCP port 7420.
Primary failover triggers after missing three consecutive heartbeats across a 45-second window.

## Section 2: Retention Window
Raw buoy pressure packets remain in hot storage for 14 calendar days before archival compaction.
Note: Enterprise cold-backup encryption key rotation schedules are maintained offline outside this specification.
