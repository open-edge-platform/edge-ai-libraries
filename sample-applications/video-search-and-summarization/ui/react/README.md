# Video Search and Summarization UI

Welcome to the Video Search and Summarization UI project! This guide will help you set up and run the UI using `Docker` or `npm`. Follow the steps below to ensure a smooth deployment process.

**Note:** This **README** is helpful if you only want to run the UI services and you already have the **Backend and Data prep service endpoint**. If you want to run all the services then you should read this [**README**](/sample-applications/video-search-and-summarization/README.md).

## Prerequisites

Before you begin, ensure you have the following installed on your machine:

- Docker (if running with Docker)
- npm (if running without Docker)
- Backend service endpoint
- Data prep service endpoint

## Setup Instructions

### Step 1: Configure the UI

The UI reads its configuration from `VITE_*` variables in the `.env` file in the `ui/react` directory. In the container image, each value is an `APP_*` placeholder that `env.sh` replaces with the matching `APP_*` environment variable when the container starts, so one image serves every deployment mode. The main variables are:

| `.env` variable | Container variable | Purpose |
| --- | --- | --- |
| `VITE_BACKEND_SERVICE_ENDPOINT` | `APP_ENDPOINT_URL` | Pipeline Manager API base, for example `/manager` behind the nginx gateway |
| `VITE_ASSETS_ENDPOINT` | `APP_ASSETS_URL` | Object-store base for videos and frames, for example `/datastore` |
| `VITE_FEATURE_SUMMARY`, `VITE_FEATURE_SEARCH`, `VITE_FEATURE_MUX` | `APP_SUMMARY_FEATURE`, `APP_SEARCH_FEATURE`, `APP_FEATURE_MUX` | Which pages are shown (`FEATURE_ON` / `FEATURE_OFF`; `ATOMIC` or `SUMMARY_SEARCH`) |
| `VITE_FEATURE_LIVE_STREAMS`, `VITE_FEATURE_METRICS`, `VITE_FEATURE_MAP` | `APP_LIVE_STREAMS_FEATURE`, `APP_METRICS_FEATURE`, `APP_MAP_FEATURE` | Optional features |
| `VITE_UI_SUBTITLE`, `VITE_UI_VERSION`, `VITE_DOCS_VERSION` | `APP_UI_SUBTITLE`, `APP_UI_VERSION`, `APP_DOCS_VERSION` | Branding: sidebar subtitle, version label, and the documentation release used by help links |

The VSS `make deploy-*` targets set the container variables for you (see `docker/compose.ui.yaml`). For a local `npm run dev`, replace the placeholders in `.env` with real values, for example `VITE_BACKEND_SERVICE_ENDPOINT=http://<HOST_IP>:12345/manager`. Placeholders left unset in branding variables fall back to built-in defaults.

### Running with Docker

#### Step 2: Build the Docker Image

Navigate to the root directory `ui/react` of the project and build the Docker image using the following command:

```bash
docker build -t <docker_image_name> .
```

#### Step 3: Run the Docker Container

To run the Docker container, use the following command:

```bash
docker run -p <your_port>:8080 -e APP_ENDPOINT_URL=<pipeline_manager_url> -e APP_ASSETS_URL=<assets_url> <docker_image_name>
```

Replace `<your_port>` with the port number you want to use for accessing the UI.

Upon successfully executing this command, you can access the UI services at the URL displayed in the terminal, typically `http://localhost:<your_port>`.

### Running without Docker

#### Step 2: Install Dependencies

Navigate to the `ui/react` directory of the project and install the necessary dependencies using npm:

```bash
npm install
```

#### Step 3: Run the Application

To run the application, use the following command:

```bash
npm run dev
```

Upon successfully executing this command, you can access the UI services at the URL displayed in the terminal, typically http://localhost:5173.

## How to Run Unit Test Cases for the UI

The tests use [Vitest](https://vitest.dev/). Run them from the `ui/react` directory:

```bash
npm run test       # run the tests in watch mode in the terminal
npm run test:ui    # open the Vitest UI in the browser
npm run coverage   # single run with a coverage report in the coverage directory
```

### Conclusion

By following these steps, you will have the Video Search and Summarization UI up and running in no time.

Thank you for using the Video Search and Summarization UI!
