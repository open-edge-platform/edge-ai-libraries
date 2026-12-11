# Release Notes: Time Series Analytics

## Version 2026.3.0

**Release Date:** December 10, 2026

This release introduces **pipeline control APIs**, **a source-built Kapacitor 1.8.7**, and **a smaller containerized image**, along with dependency updates and documentation improvements.

**New:**

- **Pipeline status APIs**: added endpoints to check the configured User Defined Function (UDF) task's status and stop analytics. Stopping analytics shuts down Kapacitor and verifies it has stopped, while keeping the API and UDF configuration available.

**Improved:**

- **Kapacitor**: built version 1.8.7 from source and kept build tools out of the runtime image.
- **Smaller containerized image**: removed unused dependencies and simplified driver installation.
- **Dependencies**: updated Python runtime, test, and simulator dependencies, including FastAPI, scikit-learn, asyncua, and protobuf.
- **Deployment images**: updated Docker image versions to 2026.3.0 and refreshed the Python base image.
- **Ubuntu 26.04 GPU support**: configured Docker Compose to grant the container access to GPU render devices on Ubuntu 26.04 hosts.
- **Security**: updated the Go toolchain and Kapacitor dependencies, including Go Crypto, Go Net, Go JOSE, Klaus Post Compress, and the OpenTelemetry SDK. Also upgraded the container's `zlib1g`, `libc-bin`, and `libc6` packages to address security scan findings.
- **Validation**: added shell linting to CI and corrected ShellCheck findings in startup scripts.
- **Documentation**: improved component cross-links, standardized admonitions, and updated release documentation.

**Fixed:**

- **Configuration API**: corrected the restart field to use a non-nullable boolean in the API and OpenAPI schema.
- **Swagger UI**: fixed the display of the optional restart parameter.
- **Classifier startup**: resolved CodeQL findings in startup handling.
- **Temperature simulator**: added an HTTP request timeout so an unresponsive endpoint cannot block the simulator indefinitely.

**Removed:**

- **Helm deployment**: Helm charts have been retired and are no longer maintained or distributed starting with version 2026.3. Use Docker Compose for deployment.

## Version 2026.2

**Release Date:** September 9, 2026

This release introduces **updated Intel GPU driver support**, **removed Model Registry integration**, and **hardened path handling**, along with dependency upgrades and documentation improvements.

**Improved**:

- **Intel GPU driver support**: Updated the Intel® GPU driver/compute-runtime stack to version `26.27.39122`, adding the corresponding install script logic for the new driver and IGC packages.
- **Deployment simplification**: Removed leftover Model Registry integration references (`MODEL_REGISTRY_URL` environment variable and related config) from Docker Compose and Helm deployment artifacts, and updated unit tests to match.
- **Security**: Bumped Kapacitor to `1.8.6`, `python-multipart` to `0.0.32`, and `setuptools` to `83.0.0` in `requirements.txt`.
- **Documentation**: Updated release notes structure, GitHub branch references, and Helm deployment links across the user guide.

**Fixed**:

- **Path traversal hardening**: Added `sanitize_dir_name()` validation before deriving UDF working directories from configuration/environment input, addressing an SDLe-reported vulnerability in `classifier_startup.py`.

## Version 2026.1

**Release Date:** June 17, 2026

**New:**

- Support for optional CPU core-pinning enabled with the `CORE_PINNING`
  environment variable, which allows the service to prefer specific core types
  (E-cores, P-cores, or low-power cores).
- A `/udfs/package` API endpoint for uploading and extracting UDF deployment
  packages as tar archives via HTTP. The UDF updates do not require manual
  placement of files.

**Improved:**

- The base Kapacitor Docker image is replaced by a Debian-based Python slim
  image with Kapacitor installed via `.deb`, reducing image size and improving
  flexibility.
- Updated Intel® GPU drivers to support WCL (compute-runtime/IGC version `26.14.37833`).
- Updated the Kapacitor and Python library dependency versions.

## Version 2026.0

**Release Date:** March 27, 2026

This release improves deployment consistency, reliability, and documentation usability for
Time Series Analytics.

**New:**

- Standardized container image versioning across deployment methods.
- Updated Helm chart versioning format for clearer chart tracking.

**Improved:**

- Fixed issues in API utility and Docker test workflows.
- Resolved unit test stability issues.
- Simplified documentation by removing outdated Model Registry references.
- Reorganized documentation structure and navigation for easier access.

## Previous Releases

- [Release notes 2025](./release-notes/release-notes-2025.md)

<!--hide_directive
```{toctree}
:maxdepth: 5
:hidden:

Release Notes 2025 <./release-notes/release-notes-2025.md>

```
hide_directive-->
