# How to Build from Source

This section shows how to build the Document Summarization Sample Application from the source.

> [!NOTE]
> 
> - The build instruction is applicable only on an Ubuntu system. Build from source is not supported for the sample application on [Edge Microvisor Toolkit](https://github.com/open-edge-platform/edge-microvisor-toolkit). It is recommended to use prebuilt images on Edge Microvisor Toolkit.

## Prerequisites

Before you begin, ensure that you have the following prerequisites:

- Docker platform installed on your system: [Installation Guide](https://docs.docker.com/get-docker/).

## Steps to Build from Source

1. **Clone the Repository**:
    - Clone the Document Summarization Sample Application repository:

      ```bash
      # Clone the latest on mainline
      git clone https://github.com/open-edge-platform/edge-ai-libraries.git edge-ai-libraries
      # Alternatively, Clone a specific release branch
      git clone https://github.com/open-edge-platform/edge-ai-libraries.git edge-ai-libraries -b release-2026.3.0
      ```

      > [!NOTE]
      > Adjust the repo link appropriately in case of forked repo.

2. **Navigate to the Directory**:

    - Go to the directory where the Dockerfile is located:

      ```bash
      cd edge-ai-libraries/sample-applications/document-summarization
      ```

3. **Set Up Environment Variables**:
    - Set up the following environment variables:

      ```bash
      # OVMS Configuration
      export VOLUME_OVMS=<model-export-path-for-OVMS>  # For example, use: export VOLUME_OVMS="$PWD"
      export LLM_MODEL="Qwen/Qwen3-4B-Instruct-2507"

      # Docker Image Registry Configuration
      export REGISTRY="intel/"
      export TAG=2026.3.0-rc3
      ```

      CPU is the default target. To use an Intel GPU, set the target and GPU device group before sourcing `setup.sh`:

      ```bash
      export TARGET_DEVICE=GPU
      export GPU_GID="$(stat -c '%g' /dev/dri/renderD128)"
      ```

      To run a **GATED MODEL** like Llama models, the user will need to pass their [huggingface token](https://huggingface.co/docs/hub/security-tokens#user-access-tokens). The user will need to request access to specific model by going to the respective model page on HuggingFace.

      _Go to [huggingface tokens page](https://huggingface.co/settings/tokens) to get your token._

      ```bash
      # Login using the hf CLI
      pip install huggingface-hub
      hf auth login
      # pass hugging face token
      ```

      > [!NOTE]
      > OpenTelemetry and OpenLit Configurations are optional. Set these only if there is an OTLP endpoint available.
      > 
      > ```bash
      >  export OTLP_ENDPOINT=<OTLP-endpoint>
      >  export no_proxy=${no_proxy},$OTLP_ENDPOINT,
      >   ```

    - Run the following script to set up the rest of the environment:

        ```bash
        source ./setup.sh
        ```

4. **Build the Docker Image**:

    - Build the Docker image for the Document Summarization Sample Application:

      ```bash
      docker compose build
      ```

      > [!NOTE]
      > The build downloads the NLTK data (`stopwords`, `punkt_tab`) and fails if the download fails. If the build host is behind a proxy and the download fails, opt in to proxied downloads by setting the `NLTK_ALLOW_PROXIED_URLOPEN` build argument. Docker must also be configured to pass your proxy settings to builds.
      >
      > ```bash
      > export NLTK_ALLOW_PROXIED_URLOPEN=1
      > docker compose build
      > ```

5. **Run the Docker Container**:

    - Run the Docker container using the built image:

      ```bash
      docker compose up
      ```

    - This will start:

        - The OVMS service for model serving (gRPC: port 9300, REST: port 8300)

        - The FastAPI backend service (port 8090)

        - The Gradio UI service (port 9998)

        - The nginx (port 8101)

6. **Access the Application**:
    - Open a browser and go to `http://<host-ip>:8101` to access the application dashboard.

## Verification

- Ensure that the application is running by checking the Docker container status:

  ```bash
  docker ps
  ```

- Access the application dashboard and verify that it is functioning as expected.

## Troubleshooting

- If you encounter any issues during the build or run process, check the Docker logs for errors:

  ```bash
  docker logs <container-id>
  ```
