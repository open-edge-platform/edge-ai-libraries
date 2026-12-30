# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path

from src.common import DataPrepException, Strings, logger, sanitize_for_log
from src.common.api_responses import error_responses
from src.common.schema import MediaMetadataUpdateRequest, MediaMetadataUpdateResponse
from src.core.validation import sanitize_model, validate_params
from src.core.vectorstores.factory import get_vector_store

router = APIRouter(tags=["Media Management APIs"])


@router.patch(
    "/media/{bucket_name}/{video_id}",
    summary="Update the mutable metadata (tags) of an ingested media item in the vector DB.",
    operation_id="updateMediaMetadata",
    response_model=MediaMetadataUpdateResponse,
    response_model_exclude_none=True,
    responses=error_responses(
        HTTPStatus.BAD_REQUEST,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.INTERNAL_SERVER_ERROR,
    ),
)
@validate_params
async def update_media_metadata(
    bucket_name: Annotated[
        str,
        Path(description="The bucket the media item was ingested under."),
    ],
    video_id: Annotated[
        str,
        Path(description="The video ID (directory) of the media item to update."),
    ],
    update_request: MediaMetadataUpdateRequest,
) -> MediaMetadataUpdateResponse:
    """
    ### Replace the tags stored on every embedding of an ingested media item.

    Lets a caller edit a video's tags after ingestion without re-running the
    embedding pipeline. Vectors and all other metadata are left untouched, so
    the media stays searchable while the update is applied, and subsequent
    search results report the new tags.

    #### Path Params:
    - **bucket_name (str, required) :** The bucket the media item was ingested under
    - **video_id (str, required) :** The video ID (directory) of the media item

    #### Body Params:
    - **tags (list(str), required) :** The replacement tag list; an empty list clears the tags

    #### Raises:
    - **400 Bad Request :** If parameters or the request body are missing or invalid.
    - **404 Not Found :** If the vector DB holds no embeddings for the media item.
    - **502 Bad Gateway :** When something unpleasant happens at the vector DB.
    - **500 Internal Server Error :** When some internal error occurs at DataPrep API server.

    Returns:
    - **response (json) :** Status, message and the number of embeddings updated.
    """

    try:
        update_request = sanitize_model(update_request)
        tags = list(dict.fromkeys(t.strip() for t in update_request.tags if t and t.strip()))

        try:
            updated = get_vector_store().update_embeddings_metadata(
                bucket_name, video_id, {"tags": tags}
            )
        except ValueError:
            raise
        except Exception as ex:
            logger.error("Error updating embeddings metadata in vector DB: %s", ex)
            raise DataPrepException(
                status_code=HTTPStatus.BAD_GATEWAY, msg=Strings.vectordb_update_error
            )

        if updated == 0:
            raise DataPrepException(
                status_code=HTTPStatus.NOT_FOUND,
                msg=f"No embeddings found for '{video_id}' in bucket '{bucket_name}'",
            )

        logger.info(
            "Updated tags on %d embeddings of %s in bucket %s",
            updated,
            sanitize_for_log(video_id, max_length=128),
            sanitize_for_log(bucket_name, max_length=128),
        )
        return MediaMetadataUpdateResponse(
            message=f"Metadata of {video_id} updated successfully",
            updated_embeddings=updated,
        )

    except DataPrepException as ex:
        logger.error(ex)
        raise HTTPException(status_code=ex.status_code, detail=ex.message)
    except ValueError as ex:
        logger.error(ex)
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(ex))
    except Exception as ex:
        logger.error(f"Error updating media metadata: {ex}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=Strings.server_error
        )
