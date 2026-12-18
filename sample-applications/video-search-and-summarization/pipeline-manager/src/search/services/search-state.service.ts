// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger, NotFoundException } from '@nestjs/common';
import {
  SearchQuery,
  SearchQueryStatus,
  SearchResult,
  SearchResultBody,
  SearchResultRO,
  SearchShimQuery,
  TimeFilterSelection,
  TimeFilterUnit,
} from '../model/search.model';
import { SearchEntity } from '../model/search.entity';
import { SearchDbService } from './search-db.service';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { SocketEvent } from 'src/events/socket.events';
import { SearchEvents } from 'src/events/Pipeline.events';
import { SearchShimService } from './search-shim.service';
import { lastValueFrom } from 'rxjs';
import { v4 as uuidV4 } from 'uuid';
import { VideoService } from 'src/video-upload/services/video.service';
import { VideoEntity } from 'src/video-upload/models/video.entity';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { SearchConfigService } from './search-config.service';
import { resolveObservedTime } from '../utils/observed-time';

@Injectable()
export class SearchStateService {
  constructor(
    private $searchDB: SearchDbService,
    private $video: VideoService,
    private $emitter: EventEmitter2,
    private $searchShim: SearchShimService,
    private $datastore: DatastoreService,
    private $searchConfig: SearchConfigService,
  ) {}

  private normalizeTimeFilter(timeFilter?: TimeFilterSelection | null): {
    selection: TimeFilterSelection | null;
    range: { start: string; end: string } | null;
  } {
    if (!timeFilter) {
      return { selection: null, range: null };
    }

    if (timeFilter.start || timeFilter.end) {
      if (!timeFilter.start || !timeFilter.end) {
        return { selection: null, range: null };
      }

      const startDate = new Date(timeFilter.start);
      const endDate = new Date(timeFilter.end);
      if (
        Number.isNaN(startDate.getTime()) ||
        Number.isNaN(endDate.getTime()) ||
        startDate > endDate
      ) {
        return { selection: null, range: null };
      }

      const startIso = startDate.toISOString();
      const endIso = endDate.toISOString();

      return {
        selection: {
          ...timeFilter,
          start: startIso,
          end: endIso,
          source: timeFilter.source || 'absolute',
        },
        range: { start: startIso, end: endIso },
      };
    }

    if (
      timeFilter.value === undefined ||
      timeFilter.value === null ||
      !timeFilter.unit
    ) {
      return { selection: null, range: null };
    }

    const value = Number(timeFilter.value);
    if (Number.isNaN(value) || value <= 0) {
      return { selection: null, range: null };
    }

    const now = new Date();
    const start = new Date(now);
    const unit = timeFilter.unit;
    switch (unit) {
      case 'minutes':
        start.setMinutes(start.getMinutes() - value);
        break;
      case 'hours':
        start.setHours(start.getHours() - value);
        break;
      case 'days':
        start.setDate(start.getDate() - value);
        break;
      case 'weeks':
        start.setDate(start.getDate() - value * 7);
        break;
      default:
        return { selection: null, range: null };
    }

    const startIso = start.toISOString();
    const endIso = now.toISOString();

    return {
      selection: {
        ...timeFilter,
        value,
        unit,
        start: startIso,
        end: endIso,
        source: timeFilter.source || 'relative',
      },
      range: { start: startIso, end: endIso },
    };
  }

  buildTimeFilterRange(timeFilter?: TimeFilterSelection | null) {
    return this.normalizeTimeFilter(timeFilter);
  }

  private buildTimeFilterFromEntity(
    entity: SearchEntity,
  ): TimeFilterSelection | null {
    const hasRange = entity.timeFilterStart || entity.timeFilterEnd;
    const hasSelection =
      entity.timeFilterValue !== null &&
      entity.timeFilterValue !== undefined &&
      !!entity.timeFilterUnit;

    if (!hasRange && !hasSelection) {
      return null;
    }

    return {
      value: entity.timeFilterValue ?? undefined,
      unit: (entity.timeFilterUnit as TimeFilterUnit) ?? undefined,
      start: entity.timeFilterStart ?? undefined,
      end: entity.timeFilterEnd ?? undefined,
      source: hasSelection ? 'relative' : hasRange ? 'absolute' : undefined,
    };
  }

  private toSearchQuery(entity: SearchEntity): SearchQuery {
    const timeFilter = this.buildTimeFilterFromEntity(entity);
    const {
      timeFilterValue,
      timeFilterUnit,
      timeFilterStart,
      timeFilterEnd,
      resultsFingerprint,
      ...rest
    } = entity as any;

    return {
      ...(rest as SearchQuery),
      timeFilter,
      // Rows saved before the filter existed carry null: report the default
      // they actually run with.
      minPeakScore: this.$searchConfig.resolveMinPeakScore(entity.minPeakScore),
    };
  }

  async getQueries() {
    const queries = await this.$searchDB.readAll();

    // Enrich each query with video information
    const enrichedQueries = await Promise.all(
      queries.map((query) => this.enrichQueryWithVideos(query)),
    );

    return enrichedQueries.filter((query) => query !== null);
  }

  /**
   * Read one query with its hits joined to their videos, as `getQueries`
   * and `newQuery` return them, so a hit is playable without a separate
   * `GET /videos`. `null` when the query does not exist.
   */
  async getQuery(queryId: string): Promise<SearchQuery | null> {
    return this.enrichQueryWithVideos(await this.$searchDB.read(queryId));
  }

  async newQuery(
    query: string,
    tags: string[] = [],
    timeFilter?: TimeFilterSelection | null,
    image?: string | null,
    minPeakScore?: number,
  ) {
    const normalized = this.normalizeTimeFilter(timeFilter);
    const searchQuery: SearchQuery = {
      queryId: uuidV4(),
      // query column is non-null; image-only searches persist an empty string.
      query: query ?? '',
      image: image ?? null,
      watch: false,
      results: [],
      tags,
      timeFilter: normalized.selection,
      // Saved explicitly so a later change of the default does not silently
      // change what an existing (e.g. watched) query returns.
      minPeakScore: this.$searchConfig.resolveMinPeakScore(minPeakScore),
      queryStatus: SearchQueryStatus.RUNNING,
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    };

    Logger.log('Search Query', searchQuery);

    const res = await this.$searchDB.create(searchQuery);

    Logger.log(`Emitting RUN_QUERY for ${res.queryId} (new query)`);
    this.$emitter.emit(SearchEvents.RUN_QUERY, res.queryId);

    const enriched = await this.enrichQueryWithVideos(res);
    return enriched ?? res;
  }

  private async enrichQueryWithVideos(
    query: SearchEntity | null,
  ): Promise<SearchQuery | null> {
    if (!query) {
      return null;
    }

    if (query.results && query.results.length > 0) {
      query.results = await this.enrichResultsWithVideos(query.results);
    }

    return this.toSearchQuery(query);
  }

  /**
   * Join search hits with their source video's object-store info.
   *
   * `POST /search/query`'s one-off results and a persisted query's stored
   * results carry only `metadata.video_id`; neither knows the bucket or
   * object key needed to build a link a browser or another service can
   * actually fetch. This is the one place that join happens, so both search
   * paths return the same, directly usable `videoPlaybackUrl` instead of
   * every caller re-deriving it (or falling back to a second `list_videos`
   * call, as the MCP server previously had to).
   *
   * Mutates and returns `results`; a video that no longer exists (deleted
   * after being indexed) is left without `video`/`videoPlaybackUrl` rather
   * than dropping the hit.
   */
  async enrichResultsWithVideos(
    results: SearchResult[],
  ): Promise<SearchResult[]> {
    if (!results || results.length === 0) {
      return results;
    }

    const videos = await this.$video.getVideos();
    const videosKeyedById = videos.reduce(
      (acc, video) => {
        acc[video.videoId] = video;
        return acc;
      },
      {} as Record<string, VideoEntity>,
    );

    return results.map((result) => {
      const video = videosKeyedById[result.metadata?.video_id];
      if (video) {
        result.video = video;
        if (video.dataStore?.bucket && video.url) {
          result.videoPlaybackUrl = this.$datastore.getObjectRelativePath(
            video.url,
          );
        }
      }
      // Timeline fields are derived on every read rather than stored, so
      // results persisted before this existed get them too.
      const observed = resolveObservedTime(result, video);
      if (observed) {
        result.observedAt = observed.observedAt;
        result.timeSource = observed.timeSource;
      }
      if (
        result.metadata?.best_frame_info?.is_live &&
        result.metadata.video_id
      ) {
        result.streamId = result.metadata.video_id;
      }
      return result;
    });
  }

  async addToWatch(queryId: string, minPeakScore?: number) {
    await this.applyWatchMinPeakScore(queryId, minPeakScore);
    await this.$searchDB.updateWatch(queryId, true);
  }

  async removeFromWatch(queryId: string, minPeakScore?: number) {
    await this.applyWatchMinPeakScore(queryId, minPeakScore);
    await this.$searchDB.updateWatch(queryId, false);
  }

  /**
   * Saves a minimum peak score sent with a watch toggle. When it changes, the
   * query re-runs in the background so the stored results match the new
   * threshold now, instead of only after new footage triggers a refresh.
   */
  private async applyWatchMinPeakScore(queryId: string, minPeakScore?: number) {
    if (minPeakScore === undefined) {
      return;
    }
    const query = await this.$searchDB.read(queryId);
    if (!query) {
      throw new NotFoundException(`Query with ID ${queryId} not found`);
    }
    if (query.minPeakScore === minPeakScore) {
      return;
    }
    await this.$searchDB.update(queryId, { minPeakScore });
    this.reRunQuery(queryId).catch((error) =>
      Logger.error(
        `Re-run after minPeakScore change failed for query ID ${queryId}`,
        error,
      ),
    );
  }

  @OnEvent(SearchEvents.RUN_QUERY)
  async reRunQuery(
    queryId: string,
    timeFilter?: TimeFilterSelection | null,
    minPeakScore?: number,
    tags?: string[],
  ) {
    const query = await this.$searchDB.read(queryId);
    if (!query) {
      // A stale query the server no longer has (e.g. a client re-running a
      // query that only survived in its local cache). Return 404 so the client
      // can prune it, instead of a bare throw that surfaces as a 500.
      throw new NotFoundException(`Query with ID ${queryId} not found`);
    }

    if (minPeakScore !== undefined) {
      await this.$searchDB.update(queryId, { minPeakScore });
      query.minPeakScore = minPeakScore;
    }

    if (tags !== undefined) {
      await this.$searchDB.update(queryId, { tags });
      query.tags = tags;
    }

    // Resolve the time filter for this run. A relative selection (value+unit)
    // must slide to a fresh now-based window on every re-run, mirroring the
    // watched-query refresh path (buildRefreshTimeFilter); otherwise a
    // "last N minutes" filter freezes at the bounds computed when it was first
    // created. When the caller passes no timeFilter, rebuild from the persisted
    // selection so an unchecked re-run still slides. Absolute ranges stay fixed.
    const incomingFilter =
      timeFilter !== undefined
        ? timeFilter
        : this.buildTimeFilterFromEntity(query);

    if (timeFilter !== undefined || incomingFilter) {
      const isRelative =
        incomingFilter?.value !== undefined &&
        incomingFilter?.value !== null &&
        !!incomingFilter?.unit;

      const normalized = this.normalizeTimeFilter(
        isRelative
          ? {
              value: incomingFilter!.value,
              unit: incomingFilter!.unit,
              source: 'relative',
            }
          : incomingFilter,
      );
      await this.$searchDB.update(queryId, {
        timeFilter: normalized.selection,
      });
      query.timeFilterValue = normalized.selection?.value ?? null;
      query.timeFilterUnit = normalized.selection?.unit ?? null;
      query.timeFilterStart = normalized.selection?.start ?? null;
      query.timeFilterEnd = normalized.selection?.end ?? null;
    }

    const updatedQuery = await this.$searchDB.updateQueryStatus(
      queryId,
      SearchQueryStatus.RUNNING,
    );
    const enrichedQuery = await this.enrichQueryWithVideos(updatedQuery);
    this.$emitter.emit(SocketEvent.SEARCH_UPDATE, enrichedQuery);

    try {
      console.log('=== RUNNING SEARCH ===');
      console.log(
        `Query ID: ${queryId}, Query: ${query}, Tags: ${JSON.stringify(query.tags)}`,
      );

      Logger.log(
        `Triggering runSearch for ${queryId} tags=${JSON.stringify(query.tags)} timeFilterStart=${query.timeFilterStart} timeFilterEnd=${query.timeFilterEnd}`,
      );

      const results = await this.runSearch(
        queryId,
        query.query,
        query.tags,
        query.timeFilterStart,
        query.timeFilterEnd,
        query.image,
        this.$searchConfig.resolveMinPeakScore(query.minPeakScore),
      );

      console.log('=== SEARCH RESULTS PROCESSING ===');
      console.log('Results structure:', JSON.stringify(results, null, 2));
      console.log('Results.results length:', results.results?.length || 0);

      if (results.results.length > 0) {
        const relevantResults = results.results.find(
          (el) => el.query_id === queryId,
        );

        console.log('=== RELEVANT RESULTS CHECK ===');
        console.log('Looking for query_id:', queryId);
        console.log('Found relevant results:', !!relevantResults);
        if (relevantResults) {
          console.log(
            'Relevant results count:',
            relevantResults.results?.length || 0,
          );
        } else {
          console.log(
            'Available query_ids in results:',
            results.results.map((r) => r.query_id),
          );
        }

        if (relevantResults) {
          console.log('=== UPDATING RESULTS ===');
          const freshEntity = await this.updateResults(
            queryId,
            relevantResults,
          );
          console.log(
            'Fresh entity after update:',
            JSON.stringify(freshEntity, null, 2),
          );
          return freshEntity;
        }
        console.log('=== NO RELEVANT RESULTS FOUND ===');
        return null;
      } else {
        console.log('=== NO RESULTS FROM SEARCH API ===');
        Logger.warn(`No results found for query ID ${queryId}`);
        return null;
      }
    } catch (error) {
      console.log('=== SEARCH ERROR ===');
      console.log('Error details:', error);
      Logger.error(`Error running search for query ID ${queryId}`, error);
      const errorMessage =
        'No videos found in search database. Please upload relevant videos before running queries.';
      const updatedQuery = await this.$searchDB.updateQueryStatusWithError(
        queryId,
        SearchQueryStatus.ERROR,
        errorMessage,
      );
      console.log(
        'Updated query with error:',
        JSON.stringify(updatedQuery, null, 2),
      );
      const enrichedQuery = await this.enrichQueryWithVideos(updatedQuery);
      this.$emitter.emit(SocketEvent.SEARCH_UPDATE, enrichedQuery);
      return null;
    }
  }

  async runSearch(
    queryId: string,
    query: string,
    tags: string[],
    timeFilterStart?: string | null,
    timeFilterEnd?: string | null,
    image?: string | null,
    minPeakScore?: number,
  ) {
    const queryShim: SearchShimQuery = {
      query_id: queryId,
      tags,
      min_peak_score: this.$searchConfig.resolveMinPeakScore(minPeakScore),
    };

    // Image-only search: send the image and omit the text query so search-ms
    // takes the by-vector path. Otherwise send the text query.
    if (image) {
      queryShim.image_base64 = image;
    } else {
      queryShim.query = query;
    }

    if (timeFilterStart && timeFilterEnd) {
      queryShim.time_filter = { start: timeFilterStart, end: timeFilterEnd };
    }

    console.log('=== SEARCH STATE SERVICE ===');
    console.log(
      'Running search with payload:',
      JSON.stringify([queryShim], null, 2),
    );

    const results = await lastValueFrom(this.$searchShim.search([queryShim]));

    console.log('=== SEARCH API RESPONSE ===');
    console.log('Raw response:', JSON.stringify(results.data, null, 2));

    return results.data || { results: [] };
  }

  async updateResults(queryId: string, results: SearchResultBody) {
    console.log('=== UPDATE RESULTS METHOD ===');
    console.log('Query ID:', queryId);
    console.log('Results body:', JSON.stringify(results, null, 2));
    console.log('Results count:', results.results?.length || 0);

    const query = await this.$searchDB.addResults(queryId, results.results);
    if (query) {
      console.log('=== UPDATING QUERY STATUS TO IDLE ===');
      await this.$searchDB.updateQueryStatus(
        query.queryId,
        SearchQueryStatus.IDLE,
      );

      // Keep the fingerprint in sync so a manual re-run does not make the next
      // automatic refresh report a spurious change. Emit the row it saved, so
      // clients get this run's lastRefreshedAt rather than the previous one.
      const refreshed = await this.$searchDB.markRefreshed(
        query.queryId,
        this.buildResultsFingerprint(results.results),
      );

      const enrichedQuery = await this.enrichQueryWithVideos(
        refreshed ?? query,
      );
      console.log('=== EMITTING SOCKET UPDATE ===');
      console.log('Enriched query:', JSON.stringify(enrichedQuery, null, 2));
      Logger.log(
        `Emitting SEARCH_UPDATE socket for ${queryId} with ${results.results.length} results`,
      );
      this.$emitter.emit(SocketEvent.SEARCH_UPDATE, enrichedQuery);
      return enrichedQuery;
    }
    return query;
  }

  /**
   * Stable fingerprint of a result set. Used to detect whether an auto-refresh
   * actually produced new information, so the UI is only notified on real
   * change instead of on every refresh cycle.
   *
   * The identity of a result is the *moment of a video* it points at, not the
   * video alone. Aggregated results from the search backend carry no `id` or
   * `interval_num` (both are undefined at runtime), so the clip is identified
   * by its timestamp and segment bounds. Using `video_id` alone would make the
   * fingerprint nearly static for a single continuously-ingested live stream,
   * where every result shares one `video_id`.
   *
   * Floats are rounded so harmless jitter does not register as a change.
   */
  buildResultsFingerprint(results: SearchResult[] | null | undefined): string {
    if (!results || results.length === 0) {
      return 'empty';
    }

    const num = (value: unknown, digits: number): string =>
      typeof value === 'number' && Number.isFinite(value)
        ? value.toFixed(digits)
        : 'na';

    const parts = results.map((result) => {
      const metadata = result.metadata ?? ({} as SearchResult['metadata']);
      const clipTime = metadata.timestamp ?? metadata.seek_timestamp;

      return [
        metadata.video_id ?? '',
        metadata.id ?? result.id ?? '',
        metadata.interval_num ?? '',
        num(clipTime, 3),
        num(metadata.segment_start, 3),
        num(metadata.segment_end, 3),
        num(metadata.relevance_score, 4),
      ].join(':');
    });

    return `${results.length}|${parts.join(',')}`;
  }

  /**
   * Builds the time window an automatic refresh should search.
   *
   * Relative selections (e.g. "last 5 minutes") are stored as absolute
   * start/end values at creation time. Reusing them for every refresh would
   * pin a watched query to its original window forever, so relative filters
   * are re-normalized against the current wall clock on each refresh.
   * Absolute ranges are left untouched.
   */
  private buildRefreshTimeFilter(
    entity: SearchEntity,
  ): TimeFilterSelection | null {
    const isRelative =
      entity.timeFilterValue !== null &&
      entity.timeFilterValue !== undefined &&
      !!entity.timeFilterUnit;

    if (!isRelative) {
      return null;
    }

    const { selection } = this.normalizeTimeFilter({
      value: entity.timeFilterValue as number,
      unit: entity.timeFilterUnit as TimeFilterUnit,
      source: 'relative',
    });

    return selection;
  }

  /**
   * Marks a watched query as errored during auto-refresh and pushes the update
   * to connected clients so the UI can show an error indicator. The query's
   * existing results are preserved (only the status/message change), and the
   * refresh timestamp is advanced so the scheduler keeps the normal cadence.
   */
  private async markQueryRefreshError(
    entity: SearchEntity,
    errorMessage: string,
  ): Promise<void> {
    // Avoid redundant emits if the query is already showing the same error.
    if (
      entity.queryStatus === SearchQueryStatus.ERROR &&
      entity.errorMessage === errorMessage
    ) {
      await this.$searchDB.markRefreshed(entity.queryId);
      return;
    }

    const updated = await this.$searchDB.updateQueryStatusWithError(
      entity.queryId,
      SearchQueryStatus.ERROR,
      errorMessage,
    );
    await this.$searchDB.markRefreshed(entity.queryId);
    entity.queryStatus = SearchQueryStatus.ERROR;
    entity.errorMessage = errorMessage;

    if (updated) {
      const enrichedQuery = await this.enrichQueryWithVideos(updated);
      this.$emitter.emit(SocketEvent.SEARCH_UPDATE, enrichedQuery);
    }
  }

  /**
   * Refreshes a set of watched queries using a single batched call to the
   * search service. The whole chain (search service and vector-retriever)
   * accepts a list of queries and applies its own bounded concurrency, so
   * batching replaces N request round-trips with one and moves concurrency
   * control server-side.
   *
   * Auto-refresh is intentionally silent: it does not flip queries to RUNNING
   * and does not emit socket updates unless the result set actually changed.
   */
  async refreshQueries(
    queryIds: string[],
  ): Promise<{ refreshed: number; changed: number }> {
    if (!queryIds || queryIds.length === 0) {
      return { refreshed: 0, changed: 0 };
    }

    const entities: SearchEntity[] = [];
    const shimQueries: SearchShimQuery[] = [];

    for (const queryId of queryIds) {
      const entity = await this.$searchDB.read(queryId);
      if (!entity) {
        Logger.warn(`Skipping refresh for unknown query ID ${queryId}`);
        continue;
      }

      const refreshedFilter = this.buildRefreshTimeFilter(entity);
      if (refreshedFilter) {
        // Persist the moving window so the UI reflects what was searched.
        await this.$searchDB.update(queryId, { timeFilter: refreshedFilter });
        entity.timeFilterStart = refreshedFilter.start ?? null;
        entity.timeFilterEnd = refreshedFilter.end ?? null;
      }

      const shimQuery: SearchShimQuery = {
        query_id: entity.queryId,
        tags: entity.tags,
        min_peak_score: this.$searchConfig.resolveMinPeakScore(
          entity.minPeakScore,
        ),
      };

      // Image-based watched queries carry no text: send the image and take the
      // by-vector path, exactly like the manual runSearch flow. Forwarding only
      // the empty text would make the search service reject the entire batch
      // (HTTP 422), freezing refresh for every other watched query too.
      if (entity.image) {
        shimQuery.image_base64 = entity.image;
      } else if (entity.query) {
        shimQuery.query = entity.query;
      } else {
        // Neither text nor image: nothing valid to search. Skip this query so a
        // single malformed entry cannot poison the batch, but still record the
        // refresh so the scheduler does not keep re-selecting it.
        Logger.warn(
          `Skipping auto-refresh for query ${entity.queryId}: no text or image`,
        );
        await this.$searchDB.markRefreshed(entity.queryId);
        continue;
      }

      if (entity.timeFilterStart && entity.timeFilterEnd) {
        shimQuery.time_filter = {
          start: entity.timeFilterStart,
          end: entity.timeFilterEnd,
        };
      }

      entities.push(entity);
      shimQueries.push(shimQuery);
    }

    if (shimQueries.length === 0) {
      return { refreshed: 0, changed: 0 };
    }

    let response: SearchResultRO;
    try {
      const res = await lastValueFrom(this.$searchShim.search(shimQueries));
      response = res.data ?? { results: [] };
    } catch (error) {
      // A whole-batch transport/search failure must not wipe the last good
      // results of a watched query, but the user still needs to know the query
      // stopped refreshing. Flip each affected query to ERROR (results are kept)
      // and push the update so the UI shows the error state; a later successful
      // tick clears it back to idle.
      Logger.error(
        `Batched auto-refresh failed for ${shimQueries.length} watched queries`,
        error as Error,
      );
      const errorMessage =
        'Search service is unavailable. Showing the last results; auto-refresh will retry.';
      for (const entity of entities) {
        await this.markQueryRefreshError(entity, errorMessage);
      }
      return { refreshed: 0, changed: 0 };
    }

    const resultsByQueryId = new Map<string, SearchResultBody>();
    for (const block of response.results ?? []) {
      resultsByQueryId.set(block.query_id, block);
    }

    let changed = 0;

    for (const entity of entities) {
      const block = resultsByQueryId.get(entity.queryId);
      if (!block) {
        // The search service processed the batch but returned nothing for this
        // query: surface it as an error so the user is not left staring at
        // stale results with no explanation.
        Logger.warn(
          `Search service returned no result block for query ${entity.queryId}`,
        );
        await this.markQueryRefreshError(
          entity,
          'Search service returned no result for this query.',
        );
        continue;
      }

      if (block.error) {
        // The search service accepted the batch but flagged this specific query
        // as invalid/failed (e.g. an image query that lost its image). Surface
        // it per-query without affecting the other watched queries.
        Logger.warn(
          `Search service reported an error for query ${entity.queryId}: ${block.error}`,
        );
        await this.markQueryRefreshError(entity, block.error);
        continue;
      }

      // A previously errored query recovered on this tick: clear the error so
      // the UI drops the error indicator before we publish fresh results.
      if (entity.queryStatus === SearchQueryStatus.ERROR) {
        await this.$searchDB.updateQueryStatus(
          entity.queryId,
          SearchQueryStatus.IDLE,
        );
        entity.queryStatus = SearchQueryStatus.IDLE;
      }

      const fingerprint = this.buildResultsFingerprint(block.results);

      if (fingerprint === entity.resultsFingerprint) {
        // Nothing new for this query: record the refresh and tell clients only
        // when it ran, without resending the unchanged results.
        const stamped = await this.$searchDB.markRefreshed(entity.queryId);
        if (stamped?.lastRefreshedAt) {
          this.$emitter.emit(SocketEvent.SEARCH_REFRESHED, {
            queryId: entity.queryId,
            lastRefreshedAt: stamped.lastRefreshedAt,
          });
        }
        continue;
      }

      const updated = await this.$searchDB.addResults(
        entity.queryId,
        block.results ?? [],
      );
      // Emit the row markRefreshed saved, so it carries this run's timestamp.
      const refreshed = await this.$searchDB.markRefreshed(
        entity.queryId,
        fingerprint,
      );

      if (updated) {
        changed += 1;
        const enrichedQuery = await this.enrichQueryWithVideos(
          refreshed ?? updated,
        );
        Logger.log(
          `Auto-refresh updated ${entity.queryId} with ${block.results?.length ?? 0} results`,
        );
        this.$emitter.emit(SocketEvent.SEARCH_UPDATE, enrichedQuery);
      }
    }

    if (changed > 0) {
      this.$emitter.emit(SocketEvent.SEARCH_NOTIFICATION);
    }

    return { refreshed: entities.length, changed };
  }
}
