# Release Notes: Document Summarization Sample Application

## Version 2026.3.0

**Release Date**: December 10, 2026

**Improved**:

- **OpenVINO™ Model Server Upgrade**: upgraded Docker Compose, Helm, and model-export setup to OpenVINO™ Model Server 2026.5.0.
- **Default LLM Model**: changed the default LLM from microsoft/Phi-4 to Qwen/Qwen3-4B-Instruct-2507 in the Makefile, Helm values, and documentation.
- **Security**: updated package versions and the container image to address known security vulnerabilities.
- **Documentation**: standardized admonitions and updated references and branch checkout instructions in the user guide.

## Version 2026.2.0

**Release Date**: September 9, 2026

**Improved**:

- **OpenVINO™ Model Server Upgrade**: upgraded the Docker Compose setup to OpenVINO™ Model Server 2026.2.
- **Default LLM Model**: changed the default LLM from microsoft/Phi-3.5-mini-instruct to microsoft/Phi-4 in the Makefile.
- **Security**: updated package versions and the container image build dependencies to address known security vulnerabilities.

## Version 2026.1.0

**Release Date:** June 17, 2026

**Fixed:**

- Fixed the LlamaIndex import issue by replacing the deprecated BaseLlamaPack dependency with an updated import structure.

## Version 1.0.5

**Release Date:** 25 Mar 2026

**Fixed:**

- Fix security vulnerabilities by updating several package versions.

## Version 1.0.4

**Release Date:** 17 Feb 2026

**Improved:**

- Updated default `CHUNK_SIZE` to 4096 to support larger files and updated supporting documents

## Previous Releases

- [Release Notes 2025](./release-notes/release-notes-2025.md)

<!--hide_directive
:::{toctree}
:hidden:

Release Notes 2025 <release-notes/release-notes-2025.md>

:::
hide_directive-->
