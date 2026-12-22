Bump: patch

API requests now fail promptly during a Valkey outage. The health endpoint reports Valkey and PostgreSQL status, and session requests recover when Valkey returns.

Release steps: none.
