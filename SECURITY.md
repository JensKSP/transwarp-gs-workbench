# Security

## Report a vulnerability

Please do not open an issue. Write to the email address under **Imprint** in the
app. Describe the problem, how to reproduce it and which version you used.

Fixes go into the current `main` branch. Older versions are not maintained.

## Running a server

The Workbench has no login or access control. It listens on `127.0.0.1` by
default and is meant for local use. Before you make it reachable from a network,
put your own access controls in front of it.

Set `TWGS_DB_READONLY=1` on any shared server. This turns off the photo
calibration pages, which can otherwise save files in `.tmp/`. The Docker image
sets it already.
