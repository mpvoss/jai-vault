import type {
  ChatModelsResponse,
  ChatRequest,
  ChatResponse,
  DossierResponse,
  EntriesResponse,
  EntitySeries,
  EntryItem,
  FactorDimension,
  FactorsResponse,
  FeedbackAction,
  FeedbackResponse,
  FeedResponse,
  HealthResponse,
  HeatmapResponse,
  HighlightCategory,
  LifeMapResponse,
  LoopOutcomeStatus,
  MetaResponse,
  OpenLoopsResponse,
  PsychologyResponse,
  RecurringLoopsResponse,
  ResurfacedHighlightsResponse,
  RoutingSourceType,
  SetupEstimateResponse,
  SetupPipelineStatusResponse,
  SetupProviderTestResponse,
  SetupScanResponse,
  SetupStatusResponse,
  SourceType,
  TimelineBucket,
  PipelineStage,
} from './models';

const envApiBase = import.meta.env.VITE_API_BASE_URL;
export const API_BASE_URL = (
  envApiBase !== undefined ? envApiBase : import.meta.env.PROD ? '' : 'http://127.0.0.1:8005'
).replace(/\/+$/, '');

function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      qs.set(key, String(value));
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : '';
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE_URL}${path}`, init);
  if (!resp.ok) {
    let detail = '';
    try {
      const raw = await resp.text();
      if (raw) {
        const parsed = JSON.parse(raw) as { detail?: unknown };
        if (typeof parsed?.detail === 'string' && parsed.detail.trim()) {
          detail = parsed.detail.trim();
        }
      }
    } catch {
      // Ignore body parse errors and fall back to HTTP status string
    }
    throw new Error(detail || `API ${resp.status}: ${path}`);
  }
  return resp.json() as Promise<T>;
}

export function getHealth(): Promise<HealthResponse> {
  return fetchJson<HealthResponse>('/api/health');
}

export function getMeta(): Promise<MetaResponse> {
  return fetchJson<MetaResponse>('/api/meta');
}

export function getEntries(params: {
  start?: string | null;
  stop?: string | null;
  entry_date?: string | null;
  source_type?: SourceType;
  include_undated?: boolean;
  category?: string | null;
  tag?: string | null;
  entity?: string | null;
  q?: string | null;
  limit?: number;
  offset?: number;
}): Promise<EntriesResponse> {
  return fetchJson<EntriesResponse>(`/api/entries${buildQuery(params)}`);
}

export function getEntry(entryId: number): Promise<EntryItem> {
  return fetchJson<EntryItem>(`/api/entries/${entryId}`);
}

export function getRandomEntry(sourceType: SourceType = 'all'): Promise<EntryItem> {
  return fetchJson<EntryItem>(`/api/entries/random${buildQuery({ source_type: sourceType })}`);
}

export function getTimeline(params: {
  start?: string | null;
  stop?: string | null;
  source_type?: SourceType;
  bucket?: 'month' | 'quarter' | 'entry';
  discount_sarcasm?: boolean;
}): Promise<TimelineBucket[]> {
  return fetchJson<TimelineBucket[]>(`/api/analytics/timeline${buildQuery(params)}`);
}

export function getFactors(params: {
  start?: string | null;
  stop?: string | null;
  entry_date?: string | null;
  source_type?: SourceType;
  dimension?: FactorDimension;
  discount_sarcasm?: boolean;
  q?: string | null;
  category?: string | null;
  tag?: string | null;
  entity?: string | null;
  top_n?: number;
}): Promise<FactorsResponse> {
  return fetchJson<FactorsResponse>(`/api/analytics/factors${buildQuery(params)}`);
}

export function getEntities(params: {
  start?: string | null;
  stop?: string | null;
  source_type?: SourceType;
  top_n?: number;
  discount_sarcasm?: boolean;
}): Promise<EntitySeries[]> {
  return fetchJson<EntitySeries[]>(`/api/analytics/entities${buildQuery(params)}`);
}

export function getHeatmap(params: {
  year?: number | null;
  source_type?: SourceType;
  q?: string | null;
  category?: string | null;
  tag?: string | null;
  entity?: string | null;
}): Promise<HeatmapResponse> {
  return fetchJson<HeatmapResponse>(`/api/analytics/heatmap${buildQuery(params)}`);
}

export function getPsychology(params: {
  start?: string | null;
  stop?: string | null;
  source_type?: SourceType;
  bucket?: 'quarter' | 'month';
}): Promise<PsychologyResponse> {
  return fetchJson<PsychologyResponse>(`/api/analytics/psychology${buildQuery(params)}`);
}

export function getLifeMap(params: {
  source_type?: SourceType;
  category?: string | null;
  tag?: string | null;
  entity?: string | null;
}): Promise<LifeMapResponse> {
  return fetchJson<LifeMapResponse>(`/api/analytics/lifemap${buildQuery(params)}`);
}

export function getRecurringLoops(params: {
  tag?: string | null;
  entity?: string | null;
  min_similarity?: number;
  limit?: number;
}): Promise<RecurringLoopsResponse> {
  return fetchJson<RecurringLoopsResponse>(`/api/analytics/recurring-loops${buildQuery(params)}`);
}

export function keepHighlight(highlightId: number): Promise<{
  status: string;
  highlight_id: number;
  boost_count: number;
  muted: number;
}> {
  return fetchJson(`/api/highlights/${highlightId}/keep`, { method: 'POST' });
}

export function muteHighlight(highlightId: number): Promise<{
  status: string;
  highlight_id: number;
  boost_count: number;
  muted: number;
}> {
  return fetchJson(`/api/highlights/${highlightId}/mute`, { method: 'POST' });
}

export function getOpenLoops(params: {
  min_age_days?: number;
  status?: 'unresolved' | 'resolved' | 'all';
  limit?: number;
}): Promise<OpenLoopsResponse> {
  return fetchJson<OpenLoopsResponse>(`/api/open-loops${buildQuery(params)}`);
}

export function resolveOpenLoop(
  highlightId: number,
  outcome_status: LoopOutcomeStatus,
  outcome_notes?: string | null,
): Promise<{ status: string; highlight_id: number; outcome_status: LoopOutcomeStatus; outcome_notes: string | null }> {
  return fetchJson(`/api/open-loops/${highlightId}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      outcome_status,
      outcome_notes: outcome_notes ?? null,
    }),
  });
}

export function getResurfacedHighlights(params?: {
  limit?: number;
  min_score?: number;
  cooldown_days?: number;
  seed?: string | null;
}): Promise<ResurfacedHighlightsResponse> {
  return fetchJson<ResurfacedHighlightsResponse>(
    `/api/highlights/resurfaced${buildQuery(params ?? {})}`,
  );
}

export function getDossier(params?: {
  include_sample?: boolean;
}): Promise<DossierResponse> {
  return fetchJson<DossierResponse>(
    `/api/insights/dossier${buildQuery(params ?? {})}`,
  );
}

export function getFeed(params?: {
  seed?: number | null;
  offset?: number;
  limit?: number;
  category?: HighlightCategory | null;
  min_score?: number;
  discount_sarcasm?: boolean;
  exclude_seen?: boolean;
  cooldown_days?: number;
  session_ts?: string | null;
}): Promise<FeedResponse> {
  return fetchJson<FeedResponse>(`/api/feed${buildQuery(params ?? {})}`);
}

export function postFeedback(
  highlightId: number,
  action: FeedbackAction,
): Promise<FeedbackResponse> {
  return fetchJson<FeedbackResponse>('/api/feedback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      highlight_id: highlightId,
      action,
    }),
  });
}

export function getChatModels(): Promise<ChatModelsResponse> {
  return fetchJson<ChatModelsResponse>('/api/chat/models');
}

export function postChat(payload: ChatRequest): Promise<ChatResponse> {
  return fetchJson<ChatResponse>('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function getSetupStatus(): Promise<SetupStatusResponse> {
  return fetchJson<SetupStatusResponse>('/api/setup/status');
}

export function getSetupScan(): Promise<SetupScanResponse> {
  return fetchJson<SetupScanResponse>('/api/setup/scan');
}

export function saveSetupConfig(payload: {
  default_unmatched: RoutingSourceType;
  folder_overrides: Record<string, RoutingSourceType | 'auto'>;
}): Promise<SetupScanResponse> {
  return fetchJson<SetupScanResponse>('/api/setup/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function testSetupProvider(): Promise<SetupProviderTestResponse> {
  return fetchJson<SetupProviderTestResponse>('/api/setup/test-provider', {
    method: 'POST',
  });
}

export function getSetupEstimate(): Promise<SetupEstimateResponse> {
  return fetchJson<SetupEstimateResponse>('/api/setup/estimate', {
    method: 'POST',
  });
}

export function startSetupPipeline(payload: {
  stages: PipelineStage[];
  max_workers: number;
  force_profile?: boolean;
}): Promise<SetupPipelineStatusResponse> {
  return fetchJson<SetupPipelineStatusResponse>('/api/setup/pipeline/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function getSetupPipelineStatus(): Promise<SetupPipelineStatusResponse> {
  return fetchJson<SetupPipelineStatusResponse>('/api/setup/pipeline/status');
}

export function cancelSetupPipeline(): Promise<{ status: string }> {
  return fetchJson<{ status: string }>('/api/setup/pipeline/cancel', {
    method: 'POST',
  });
}
