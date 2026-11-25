# Security

Report a problem by opening an issue without private details. If the report has private details, contact Mehmet Tuzunkan through https://www.linkedin.com/in/mstuzunkan and share the details there.

The repo holds synthetic data only and has no credentials. No test or workflow connects to Snowflake. The repo owner runs a proof script by hand against a real account (`src/ledgersnow/proof/run.py`). It reads credentials from environment variables only, never from a file in the repo, and no test or workflow runs it against an account.
