export type SourceType = 'all' | 'journal' | 'therapy' | 'book' | 'reflection';
export type EntrySourceType = 'journal' | 'therapy' | 'book' | 'reflection';
export type TemporalFocus = 'past' | 'present' | 'future' | 'mixed';
export type LocusOfControl = 'internal' | 'external' | 'mixed';
export type FactorDimension = 'tag' | 'category' | 'emotion';
export type LoopOutcomeStatus =
  | 'aged_well'
  | 'never_happened'
  | 'resolved_differently'
  | 'still_open'
  | 'dismissed';

export interface HealthResponse {
  status: string;
  entry_count: number;
  highlight_count: number;
  has_embeddings: boolean;
}

export interface CountItem {
  name: string;
  count: number;
}

export interface MetaResponse {
  months: string[];
  min_date: string | null;
  max_date: string | null;
  source_counts: Record<EntrySourceType, number>;
  categories: string[];
  top_tags: CountItem[];
  top_entities: CountItem[];
}

export interface HighlightItem {
  id: number;
  quote: string;
  why_notable: string | null;
  category: string;
  tags: string[];
  score: number;
  boost_count: number;
  muted: number;
  valence: number | null;
  energy: number | null;
  emotions: string[];
  sarcasm_flag: number;
  locus_of_control: LocusOfControl | null;
  entities: string[];
  is_open_loop: number;
}

export interface EntrySummary {
  highlight_count: number;
  max_positive_valence: number | null;
  min_negative_valence: number | null;
  mean_valence: number | null;
  mean_energy: number | null;
  top_positive_quote: string | null;
  top_negative_quote: string | null;
}

export interface EntryItem {
  id: number;
  source_type: EntrySourceType;
  source_file: string;
  entry_date: string | null;
  entry_year_month: string | null;
  title: string | null;
  content: string;
  word_count: number | null;
  pronoun_i_ratio: number | null;
  hedge_density: number | null;
  temporal_focus: TemporalFocus | null;
  entry_tags?: string[];
  entry_links?: string[];
  summary: EntrySummary;
  highlights: HighlightItem[];
}

export interface EntriesResponse {
  total: number;
  items: EntryItem[];
  source_counts?: Record<EntrySourceType, number>;
}

export interface TimelineBucket {
  period: string;
  positive_valence: number;
  positive_score_10: number;
  negative_valence: number;
  negative_score_10: number;
  mean_energy: number | null;
  top_positive_quote: string | null;
  top_negative_quote: string | null;
  entry_count: number;
  total_words: number;
  mean_pronoun_i_ratio: number | null;
  mean_hedge_density: number | null;
  temporal_focus: Record<TemporalFocus, number>;
}

export interface FactorItem {
  name: string;
  value: number;
  count: number;
}

export interface FactorsResponse {
  positive: FactorItem[];
  negative: FactorItem[];
}

export interface EntityHistoryPoint {
  date: string;
  index: number;
  value: number | null;
  mentions: number;
  sample_quote: string | null;
}

export interface EntitySeries {
  name: string;
  total_mentions: number;
  net_valence: number;
  history: EntityHistoryPoint[];
}

export interface HeatmapDay {
  date: string;
  entry_count: number;
  word_count: number;
  highlight_count: number;
  mean_valence: number | null;
  mean_energy: number | null;
  match_entry_count?: number;
  match_word_count?: number;
}

export interface HeatmapResponse {
  years: number[];
  days: HeatmapDay[];
  filter_active?: boolean;
  matching_entries?: number;
  matching_days?: number;
  matching_year_counts?: Record<string, number>;
}

export interface LocusBucket {
  period: string;
  internal: number;
  external: number;
  mixed: number;
}

export interface EmotionBucket {
  period: string;
  other: number;
  [emotion: string]: string | number;
}

export interface PsychologyResponse {
  locus_series: LocusBucket[];
  top_emotions: string[];
  emotion_series: EmotionBucket[];
}

export interface LifeMapPoint {
  highlight_id: number;
  entry_id: number;
  x: number;
  y: number;
  quote: string;
  category: string;
  score: number;
  valence: number | null;
  energy: number | null;
  entry_date: string | null;
  source_type: EntrySourceType;
  tags: string[];
  entities: string[];
}

export interface LifeMapResponse {
  available: boolean;
  model_name: string | null;
  items: LifeMapPoint[];
}

export interface LoopEndpoint {
  id: number;
  entry_id: number;
  entry_date: string;
  source_type: EntrySourceType;
  text: string;
}

export interface RecurringLoop {
  target_type: 'highlight' | 'entry';
  similarity: number;
  gap_days: number;
  a: LoopEndpoint;
  b: LoopEndpoint;
  shared_tags: string[];
  shared_entities: string[];
}

export interface RecurringLoopsResponse {
  available: boolean;
  model_name: string | null;
  items: RecurringLoop[];
}

export interface OpenLoopItem {
  highlight_id: number;
  entry_id: number;
  quote: string;
  why_notable: string | null;
  category: string;
  score: number;
  tags: string[];
  entities: string[];
  source_type: EntrySourceType;
  source_file: string;
  entry_date: string | null;
  title: string | null;
  outcome_status: LoopOutcomeStatus | null;
  outcome_notes: string | null;
  resolved_at: string | null;
  updated_at: string | null;
  age_days: number | null;
}

export interface OpenLoopStats {
  total_open_loops: number;
  matured_count: number;
  unresolved_matured_count: number;
  resolved_count: number;
  by_outcome: Record<LoopOutcomeStatus, number>;
}

export interface OpenLoopsResponse {
  stats: OpenLoopStats;
  items: OpenLoopItem[];
}

export type AppView = 'home' | 'feed' | 'archive' | 'insights' | 'ask' | 'setup';
export type HighlightCategory = 'insight' | 'pattern' | 'goal' | 'funny' | 'book_idea';
export type FeedCategoryFilter = 'all' | HighlightCategory;
export type FeedbackAction = 'like' | 'unlike' | 'skip' | 'seen';
export type ConfidenceLevel = 'high' | 'moderate' | 'emerging' | 'low';
export type DatePreset = 'all' | 'last_1y' | '2024' | '2025' | '2026';

export interface FeedItemTelemetry {
  words: number | null;
  i_ratio: string | null;
}

export interface FeedItem {
  highlight_id: number;
  entry_id: number;
  source: EntrySourceType;
  date: string | null;
  title: string | null;
  quote: string;
  why_notable?: string | null;
  category: HighlightCategory;
  score: number;
  tags?: string[];
  sarcasm_flag?: number | boolean;
  telemetry: FeedItemTelemetry;
  boost_count?: number;
  liked: boolean;
  seen: boolean;
}

export interface FeedResponse {
  seed: number;
  total: number;
  has_more: boolean;
  session_ts: string;
  items: FeedItem[];
}

export interface FeedbackResponse {
  status: string;
  highlight_id: number;
  action: FeedbackAction;
  liked: boolean;
  boost_count: number;
  muted: number;
  seen: boolean;
}

export interface ResurfacedHighlightItem {
  highlight_id: number;
  entry_id: number;
  quote: string;
  why_notable: string | null;
  category: string;
  tags: string[];
  score: number;
  boost_count: number;
  muted: number;
  valence: number | null;
  energy: number | null;
  emotions: string[];
  sarcasm_flag: number;
  locus_of_control: LocusOfControl | null;
  entities: string[];
  is_open_loop: number;
  source_type: EntrySourceType;
  source_file: string;
  entry_date: string | null;
  title: string | null;
  is_on_this_day: boolean;
}

export interface ResurfacedHighlightsResponse {
  total_eligible: number;
  items: ResurfacedHighlightItem[];
}

export interface QuoteCitation {
  quote: string;
  entry_id: number;
  highlight_id?: number | null;
  source_type: EntrySourceType;
  entry_date: string | null;
  title?: string | null;
  context_note?: string | null;
}

export interface EvidenceBundle {
  evidence_id: string;
  label: string;
  summary: string;
  confidence: ConfidenceLevel;
  sample_count?: number | null;
  supporting_quotes: QuoteCitation[];
  counter_evidence_quotes: QuoteCitation[];
}

export interface ProfileArchetype {
  label: string;
  fit: 'primary' | 'secondary';
  basis: string;
}

export interface ProfileEvidenceBasis {
  entries_analyzed: number;
  date_span: string;
  confidence: ConfidenceLevel;
}

export interface ProfileSummary {
  headline: string;
  archetypes: ProfileArchetype[];
  paragraphs: string[];
  evidence_basis: ProfileEvidenceBasis;
}

export interface DossierHeader {
  title: string;
  subtitle: string | null;
  generated_at: string;
  date_span_start: string;
  date_span_end: string;
  total_entries: number;
  total_words: number;
  source_breakdown: Record<EntrySourceType, number>;
  overall_confidence: ConfidenceLevel;
  confidence_rationale: string;
  methodology_note: string;
}

export interface SpectrumItem {
  id: string;
  left_pole: string;
  right_pole: string;
  mean_score: number;
  min_score: number;
  max_score: number;
  recent_score: number | null;
  stability_label: 'stable_trait' | 'moderate_range' | 'state_dependent';
  interpretation: string;
  evidence: EvidenceBundle;
}

export interface OceanFacet {
  id: string;
  name: string;
  score: number;
  confidence: ConfidenceLevel;
  evidence: EvidenceBundle;
}

export interface OceanTrait {
  code: 'O' | 'C' | 'E' | 'A' | 'N';
  name: string;
  score: number;
  min_score: number | null;
  max_score: number | null;
  confidence: ConfidenceLevel;
  summary: string;
  facets: OceanFacet[];
  evidence: EvidenceBundle;
}

export interface CrossSourceDeltaItem {
  id: string;
  dimension: string;
  scores_by_source: Partial<Record<EntrySourceType, number>>;
  tension_summary: string;
  evidence: EvidenceBundle;
}

export interface TelemetryPoint {
  period: string;
  value: number;
}

export interface TelemetryAnnotation {
  period: string;
  label: string;
  direction: 'high' | 'low' | 'shift';
}

export interface TelemetryMetricSeries {
  id: string;
  label: string;
  unit: string;
  current_display: string;
  baseline_mean: number;
  delta_label: string;
  points: TelemetryPoint[];
  annotations: TelemetryAnnotation[];
  evidence: EvidenceBundle;
}

export interface OperatingManualBullet {
  headline: string;
  detail: string;
  evidence: EvidenceBundle;
}

export interface OperatingManual {
  energy_recharge_triggers: OperatingManualBullet[];
  early_warning_signs: OperatingManualBullet[];
  high_leverage_environments: OperatingManualBullet[];
}

export interface BehavioralExperiment {
  id: string;
  title: string;
  duration_days: number;
  observed_pattern: string;
  hypothesis: string;
  action_to_try: string;
  signal_to_track: string;
  evidence: EvidenceBundle;
}

export interface BlindSpotPrompt {
  id: string;
  theme: string;
  blind_spot_signal: string;
  journaling_prompt: string;
  evidence: EvidenceBundle;
}

export type LensSignalStatus = 'ok' | 'insufficient_signal';

export interface TemporalEraItem {
  era: string;
  date_range: string;
  entry_count: number;
  words_per_entry: number;
  entries_per_month: number;
  mean_valence: number | null;
  mean_energy: number | null;
  mean_i_ratio: number | null;
  top_tags: string[];
  key_shift: string;
  status: LensSignalStatus;
  evidence?: EvidenceBundle | null;
}

export interface RecurringLoopSummary {
  loop_label: string;
  similarity: number;
  gap_days: number;
  pattern_note: string;
  a_date: string | null;
  b_date: string | null;
  a_entry_id: number;
  b_entry_id: number;
  a_quote: string;
  b_quote: string;
}

export interface EntityValenceItem {
  entity: string;
  mention_count: number;
  mean_valence: number;
  mean_energy: number | null;
  mean_i_ratio: number | null;
  trailing_48h_valence_delta: number | null;
}

export interface EntityValenceSection {
  disclaimer: string;
  draining: EntityValenceItem[];
  lifting: EntityValenceItem[];
  status: LensSignalStatus;
}

export interface MirrorReceipt {
  entry_id: number;
  date: string | null;
  source_type: EntrySourceType | null;
  quote: string;
}

export interface HardTruthItem {
  category: string;
  claim: string;
  the_pattern: string;
  the_receipts: MirrorReceipt[];
  steelman_counter: string;
}

export interface HardTruthSection {
  status: LensSignalStatus;
  summary: string;
  items: HardTruthItem[];
}

export interface UnnoticedStrengthItem {
  category: string;
  headline: string;
  why_it_goes_unnoticed: string;
  the_receipts: MirrorReceipt[];
  reality_check: string;
}

export interface UnnoticedStrengthSection {
  status: LensSignalStatus;
  summary: string;
  items: UnnoticedStrengthItem[];
}

export interface MirrorsSection {
  blind_spots_and_friction: HardTruthSection;
  unnoticed_strengths: UnnoticedStrengthSection;
}

export interface DossierResponse {
  available: boolean;
  source: 'dossier' | 'assembled' | 'sample' | 'telemetry_only';
  schema_version: string;
  header: DossierHeader;
  profile_summary: ProfileSummary | null;
  executive_thesis: string | null;
  core_spectrums: SpectrumItem[];
  ocean_profile: OceanTrait[];
  cross_source_deltas: CrossSourceDeltaItem[];
  telemetry_strip: TelemetryMetricSeries[];
  temporal_evolution?: TemporalEraItem[];
  recurring_loops?: RecurringLoopSummary[];
  entity_valence?: EntityValenceSection | null;
  mirrors?: MirrorsSection | null;
  lens_statuses?: Record<string, string>;
  operating_manual: OperatingManual;
  experiments: BehavioralExperiment[];
  blind_spot_prompts: BlindSpotPrompt[];
}

export type ChatProvider = 'ollama' | 'bedrock';
export type ChatRetrievalMode = 'fts' | 'hybrid';
export type ChatRole = 'user' | 'assistant';

export interface ChatMessage {
  role: ChatRole;
  content: string;
}

export interface ChatFilters {
  source: SourceType;
  category: FeedCategoryFilter;
  min_score: number;
  discount_sarcasm: boolean;
  open_loops_only: boolean;
  date_from?: string | null;
  date_to?: string | null;
  top_k?: number;
}

export interface ChatSourceItem {
  entry_id: number;
  highlight_id: number | null;
  source: EntrySourceType;
  date: string | null;
  title: string | null;
  category: HighlightCategory | null;
  score: number | null;
  valence: number | null;
  energy: number | null;
  sarcasm_flag: boolean;
  locus_of_control: LocusOfControl | null;
  is_open_loop: boolean;
  i_ratio: string | null;
  temporal_focus: TemporalFocus | null;
  quote: string | null;
  snippet: string;
}

export interface ChatRequest {
  messages: ChatMessage[];
  filters: ChatFilters;
  provider: ChatProvider;
  model?: string | null;
  mode: ChatRetrievalMode;
  include_dossier_context?: boolean;
}

export interface ChatResponse {
  reply: string;
  sources: ChatSourceItem[];
  provider: ChatProvider;
  retrieval_mode: ChatRetrievalMode;
  model: string;
  used_dossier_context: boolean;
}

export interface ChatModelsResponse {
  default_provider: ChatProvider;
  ollama: {
    available: boolean;
    base_url: string;
    default_model: string;
    models: string[];
    error: string | null;
  };
  bedrock: {
    available: boolean;
    region: string;
    default_model: string;
    models: string[];
  };
  hybrid: {
    available: boolean;
    embedding_model: string | null;
    requires_bedrock_embed: boolean;
  };
  dossier_context_available: boolean;
}

export type RoutingSourceType = 'journal' | 'therapy' | 'book' | 'reflection' | 'skip';
export type PipelineStage = 'ingest' | 'preprocess' | 'embed' | 'profile';
export type PipelineState = 'idle' | 'running' | 'completed' | 'cancelled' | 'failed';

export interface SetupCounts {
  entries: number;
  highlights: number;
  embeddings: number;
  has_dossier: boolean;
}

export interface SetupStorageStatus {
  vault_writable: boolean;
  free_disk_gb: number;
  low_disk_warning: boolean;
}

export interface SetupProvidersStatus {
  llm_provider: string;
  llm_model: string;
  embed_provider: string;
  embed_model: string;
  preprocess_workers: number;
  ollama_base_url: string;
  openai_compat_base_url: string;
  openai_api_key_set: boolean;
  is_external_cloud_api: boolean;
  aws_region: string;
  aws_credentials_set: boolean;
}

export interface SetupPipelineProgress {
  completed: number;
  total: number;
  percent: number;
  eta_seconds: number | null;
  ok: number;
  content_filtered: number;
  error: number;
}

export interface SetupPipelineSnapshot {
  state: PipelineState;
  current_stage: PipelineStage | null;
  stages_requested: PipelineStage[];
  stages_completed: PipelineStage[];
  progress: SetupPipelineProgress;
  message: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
}

export interface SetupStatusResponse {
  needs_setup: boolean;
  counts: SetupCounts;
  storage: SetupStorageStatus;
  providers: SetupProvidersStatus;
  pipeline: SetupPipelineSnapshot;
}

export interface SetupDiscoveredFolder {
  rel_path: string;
  is_standard: boolean;
  status: 'ready' | 'empty' | 'missing';
  file_counts: {
    pdf: number;
    docx: number;
    md: number;
  };
  total_files: number;
  inferred_source_type: RoutingSourceType;
  effective_source_type: RoutingSourceType;
  override_active: boolean;
  reason: string;
}

export interface SetupScanResponse {
  raw_dir: string;
  default_unmatched: RoutingSourceType;
  summary: {
    ready_folders: number;
    empty_folders: number;
    missing_folders: number;
    skipped_folders: number;
    total_active_files: number;
  };
  folders: SetupDiscoveredFolder[];
}

export interface ProviderProbeResult {
  provider: string;
  model: string;
  ok: boolean;
  detail: string;
  hint: string | null;
}

export interface SetupProviderTestResponse {
  llm: ProviderProbeResult;
  embed: ProviderProbeResult;
}

export interface SetupEstimateResponse {
  files_scanned: number;
  entries_parsed: number;
  entries_new_or_updated: number;
  entries_unchanged: number;
  total_words: number;
  chunks_total: number;
  chunks_cached: number;
  chunks_to_process: number;
  estimated_input_tokens: number;
  estimated_minutes: number;
  by_source: Record<string, { files: number; entries: number; words: number }>;
  warnings: string[];
}

export interface SetupPipelineStatusResponse {
  pipeline: SetupPipelineSnapshot;
  counts: SetupCounts;
}
