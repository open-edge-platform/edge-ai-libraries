# How to Build from Source

This guide provides step-by-step instructions for building the Chat Q&A Core Sample Application from source.

If you want to build the microservices image locally, you can optionally refer to the steps in the [Building the Backend Image](#building-the-backend-image) and [Building the UI Image](#building-the-ui-image) sections. These sections provide detailed instructions on how to build the Docker images for both the backend and UI components of the `Chat Q&A Core` application separately.

If you want to build the images via `docker compose`, please refer to the section [Build the Images via Docker Compose](#build-the-images-via-docker-compose).

Once all the images are built, you can proceed to start the service using the `docker compose` command as described in the [Get Started](./get-started.md) page.

> [!NOTE]
>
> - The build instruction is applicable only on an Ubuntu system. Build from source is not supported for the sample application on [Edge Microvisor Toolkit](https://github.com/open-edge-platform/edge-microvisor-toolkit). This guide recommends using prebuilt images on Edge Microvisor Toolkit.

## Building the Backend Image

To build the Docker image for the `Chat Q&A Core` application, follow these steps:

1. Ensure you are in the project directory:

   ```bash
   cd sample-applications/chat-question-and-answer-core
   ```

2. Build the Docker image using the provided `Dockerfile` based on your setup and prefered model framework.

   Choose one of the following options:

   - **OpenVINO™ toolkit framework**

     - Build image:

       ```bash
       docker build -t chatqna:core_latest -f docker/Dockerfile .
       ```

       This build the image using OpenVINO toolkit and includes GPU and NPU driver installation by default.

   - **Ollama framework**

     - Build image (CPU-only inferencing):

        ```bash
        docker build -t chatqna:core_ollama_latest -f docker/Dockerfile.ollama .
        ```

        This build the image with Ollama framework to support CPU-based inferencing. Currently, Ollama is enabled only for CPU-based inferencing in this sample application.

3. Verify that the Docker image has been built successfully:

   ```bash
   docker images | grep chatqna
   ```

   You should see an entry for `chatqna` with the `core_latest` or `core_ollama_latest` tag.

   > [!NOTE]
   >
   > (Optional) To additionally download the source archives of any copyleft-licensed (e.g. GPL, LGPL, MPL, EPL, CDDL) OS and Python packages bundled in the image, pass `--build-arg COPYLEFT_SOURCES=true`. This is disabled by default and not required for a normal build:
   >
   > ```bash
   > docker build -t chatqna:latest -f docker/Dockerfile --build-arg COPYLEFT_SOURCES=true .
   > ```
   >
   > The downloaded sources are stored under `/copyleft_sources` inside the built image.

## Building the UI image

To build the Docker image for the `chatqna-ui` application, follow these steps:

1. Ensure you are in the `ui/` project directory:

   ```bash
   cd sample-applications/chat-question-and-answer-core/ui
   ```

2. Build the Docker image using the provided `Dockerfile`:

   ```bash
   docker build -t chatqna-ui:core_latest .
   ```

3. Verify that the Docker image has been built successfully:

   ```bash
   docker images | grep chatqna-ui
   ```

   You should see an entry for `chatqna-ui` with the `latest` tag.

4. Once you have verified that the image has been built successfully, navigate back to the `chat-question-and-answer-core` directory:

   ```bash
   cd ..
   ```

## Build the Images via Docker Compose

This guide explains how to build the images using the `compose.yaml` file via the `docker compose` command. It also outlines how to enable GPU support during the build process.

1. Ensure you are in the project directory:

   ```bash
   cd sample-applications/chat-question-and-answer-core
   ```

2. Set Up Environment Variables:

   Choose one of the following options based on your hardware setups:

   - **OpenVINO™ toolkit framework**

     - Support CPU, GPU and NPU devices (Default):

       ```bash
       export HUGGINGFACEHUB_API_TOKEN=<your-huggingface-token>
       source scripts/setup_env.sh
       ```

   - **Ollama framework**

     - CPU-only supported

       ```bash
       source scripts/setup_env.sh -b ollama
       ```

3. Build the Docker images defined in the `compose.yaml` file:

   ```bash
   docker compose -f docker/compose.yaml build
   ```

   > [!NOTE]
   >
   > (Optional) To additionally download the source archives of any copyleft-licensed (e.g. GPL, LGPL, MPL, EPL, CDDL) OS and Python packages bundled in the backend image, export `COPYLEFT_SOURCES=true` before building. This is disabled by default and not required for a normal build:
   >
   > ```bash
   > export COPYLEFT_SOURCES=true
   > docker compose -f docker/compose.yaml build
   > ```

4. Verify that the Docker images have been built successfully:

   ```bash
   docker images | grep chatqna
   ```

   You should see entries for both `chatqna` and `chatqna-ui`.

## Running the Application Container

After building the images for the `Chat Q&A Core` application, you can run the application container using `docker compose` by following these steps:

1. **Set Up Environment Variables**:

   Choose one of the following options based on your hardware setups:

   - **OpenVINO™ toolkit framework**

     - Support CPU, GPU and NPU devices (Default):

       ```bash
       # HF Token is mandatory for gated or private model. Else, it can be skipped.
       export HUGGINGFACEHUB_API_TOKEN=<your-huggingface-token>
       source scripts/setup_env.sh
       ```

   - **Ollama framework**

     - CPU-only supported

       ```bash
       source scripts/setup_env.sh -b ollama
       ```

   Configure the models to be used (LLM, Embeddings, Rerankers) through a YAML configuration file, as outlined in the [Get-Started: Running The Application using Docker Compose](./get-started.md#running-the-application-using-docker-compose) section.

2. Start the Docker containers with the previously built images:

   ```bash
   docker compose -f docker/compose.yaml up
   ```

3. Access the application:

   - Open your web browser and navigate to `http://<host-ip>:8102` to view the application dashboard. On the first run the models are downloaded and converted, which can take several minutes; the web server starts only after the backend container is `(healthy)`.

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
