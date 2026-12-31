import { useCallback, useEffect, useState } from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Checkbox from '@mui/material/Checkbox';
import Chip from '@mui/material/Chip';
import FormControl from '@mui/material/FormControl';
import FormControlLabel from '@mui/material/FormControlLabel';
import InputLabel from '@mui/material/InputLabel';
import LinearProgress from '@mui/material/LinearProgress';
import MenuItem from '@mui/material/MenuItem';
import Paper from '@mui/material/Paper';
import Select from '@mui/material/Select';
import Stack from '@mui/material/Stack';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import PlayArrowRoundedIcon from '@mui/icons-material/PlayArrowRounded';
import RefreshIcon from '@mui/icons-material/Refresh';
import StopRoundedIcon from '@mui/icons-material/StopRounded';
import {
  cancelSetupPipeline,
  getSetupEstimate,
  getSetupPipelineStatus,
  getSetupScan,
  saveSetupConfig,
  startSetupPipeline,
  testSetupProvider,
} from '../api';
import type {
  PipelineStage,
  RoutingSourceType,
  SetupDiscoveredFolder,
  SetupEstimateResponse,
  SetupProviderTestResponse,
  SetupScanResponse,
  SetupStatusResponse,
} from '../models';
import { TOKENS } from '../theme';

interface SetupWizardViewProps {
  setupStatus: SetupStatusResponse | null;
  onStatusUpdated: (next: SetupStatusResponse) => void;
  onOpenVault: () => void;
}

const STAGE_META: Array<{ id: PipelineStage; label: string }> = [
  { id: 'ingest', label: 'Ingest' },
  { id: 'preprocess', label: 'Extract Highlights' },
  { id: 'embed', label: 'Embeddings' },
  { id: 'profile', label: 'Psychological Profile' },
];

const ROUTING_OPTIONS: Array<{ value: RoutingSourceType; label: string }> = [
  { value: 'journal', label: 'Journal' },
  { value: 'therapy', label: 'Therapy' },
  { value: 'book', label: 'Book' },
  { value: 'reflection', label: 'Reflection' },
  { value: 'skip', label: 'Skip — Do not import' },
];

function formatEta(etaSeconds: number | null): string {
  if (etaSeconds === null || !Number.isFinite(etaSeconds)) return 'calculating…';
  if (etaSeconds < 60) return `${Math.max(1, Math.round(etaSeconds))}s`;
  const mins = Math.floor(etaSeconds / 60);
  const secs = Math.round(etaSeconds % 60);
  return `${mins}m ${String(secs).padStart(2, '0')}s`;
}

function folderStatusChip(folder: SetupDiscoveredFolder) {
  if (folder.effective_source_type === 'skip' && folder.status === 'ready') {
    return { label: 'Skipped', bg: TOKENS.subtleBg, fg: TOKENS.textMuted };
  }
  if (folder.status === 'ready') {
    return { label: 'Ready', bg: TOKENS.positiveSoft, fg: TOKENS.positive };
  }
  if (folder.status === 'empty') {
    return { label: 'Empty — skipped', bg: TOKENS.subtleBg, fg: TOKENS.textMuted };
  }
  return { label: 'Missing — skipped', bg: TOKENS.subtleBg, fg: TOKENS.textMuted };
}

export default function SetupWizardView({
  setupStatus,
  onStatusUpdated,
  onOpenVault,
}: SetupWizardViewProps) {
  const [scan, setScan] = useState<SetupScanResponse | null>(null);
  const [scanLoading, setScanLoading] = useState(false);
  const [scanError, setScanError] = useState<string | null>(null);
  const [savingConfig, setSavingConfig] = useState(false);

  const [probeLoading, setProbeLoading] = useState(false);
  const [probeResult, setProbeResult] = useState<SetupProviderTestResponse | null>(null);
  const [probeError, setProbeError] = useState<string | null>(null);

  const [estimateLoading, setEstimateLoading] = useState(false);
  const [estimate, setEstimate] = useState<SetupEstimateResponse | null>(null);
  const [estimateError, setEstimateError] = useState<string | null>(null);

  const [selectedStages, setSelectedStages] = useState<PipelineStage[]>([
    'ingest',
    'preprocess',
    'embed',
    'profile',
  ]);
  const [maxWorkers, setMaxWorkers] = useState<number>(
    setupStatus?.providers.preprocess_workers ?? 4,
  );
  const [pipelineError, setPipelineError] = useState<string | null>(null);
  const [startingPipeline, setStartingPipeline] = useState(false);
  const [cancellingPipeline, setCancellingPipeline] = useState(false);

  const loadScan = useCallback(async () => {
    setScanLoading(true);
    setScanError(null);
    try {
      const res = await getSetupScan();
      setScan(res);
    } catch (err) {
      setScanError(err instanceof Error ? err.message : 'Failed to scan raw folder');
    } finally {
      setScanLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadScan();
  }, [loadScan]);

  const pipeline = setupStatus?.pipeline;
  const counts = setupStatus?.counts ?? {
    entries: 0,
    highlights: 0,
    embeddings: 0,
    has_dossier: false,
  };
  const isRunning = pipeline?.state === 'running';

  useEffect(() => {
    if (!isRunning || !setupStatus) return;
    const id = window.setInterval(() => {
      getSetupPipelineStatus()
        .then((res) => {
          onStatusUpdated({
            ...setupStatus,
            needs_setup: res.counts.entries === 0,
            counts: res.counts,
            pipeline: res.pipeline,
          });
        })
        .catch(() => {
          // Transient poll error ignored; next interval retries.
        });
    }, 1500);
    return () => window.clearInterval(id);
  }, [isRunning, setupStatus, onStatusUpdated]);

  const buildOverridesFromScan = (current: SetupScanResponse) => {
    const overrides: Record<string, RoutingSourceType> = {};
    for (const f of current.folders) {
      if (f.override_active) {
        overrides[f.rel_path] = f.effective_source_type;
      }
    }
    return overrides;
  };

  const handleFolderOverride = async (relPath: string, value: RoutingSourceType) => {
    if (!scan) return;
    setSavingConfig(true);
    setScanError(null);
    try {
      const overrides = buildOverridesFromScan(scan);
      overrides[relPath] = value;
      const refreshed = await saveSetupConfig({
        default_unmatched: scan.default_unmatched,
        folder_overrides: overrides,
      });
      setScan(refreshed);
    } catch (err) {
      setScanError(err instanceof Error ? err.message : 'Failed to save folder routing');
    } finally {
      setSavingConfig(false);
    }
  };

  const handleDefaultUnmatched = async (value: RoutingSourceType) => {
    if (!scan) return;
    setSavingConfig(true);
    setScanError(null);
    try {
      const overrides = buildOverridesFromScan(scan);
      const refreshed = await saveSetupConfig({
        default_unmatched: value,
        folder_overrides: overrides,
      });
      setScan(refreshed);
    } catch (err) {
      setScanError(err instanceof Error ? err.message : 'Failed to update default routing');
    } finally {
      setSavingConfig(false);
    }
  };

  const handleTestProvider = async () => {
    setProbeLoading(true);
    setProbeError(null);
    try {
      const res = await testSetupProvider();
      setProbeResult(res);
    } catch (err) {
      setProbeError(err instanceof Error ? err.message : 'Provider connectivity test failed');
    } finally {
      setProbeLoading(false);
    }
  };

  const handleEstimate = async () => {
    setEstimateLoading(true);
    setEstimateError(null);
    try {
      const res = await getSetupEstimate();
      setEstimate(res);
    } catch (err) {
      setEstimateError(err instanceof Error ? err.message : 'Dry-run estimate failed');
    } finally {
      setEstimateLoading(false);
    }
  };

  const toggleStage = (stage: PipelineStage) => {
    setSelectedStages((prev) =>
      prev.includes(stage) ? prev.filter((s) => s !== stage) : [...prev, stage],
    );
  };

  const handleStartPipeline = async () => {
    if (selectedStages.length === 0 || !setupStatus) return;
    setStartingPipeline(true);
    setPipelineError(null);
    try {
      const res = await startSetupPipeline({
        stages: selectedStages,
        max_workers: maxWorkers,
      });
      onStatusUpdated({
        ...setupStatus,
        needs_setup: res.counts.entries === 0,
        counts: res.counts,
        pipeline: res.pipeline,
      });
    } catch (err) {
      setPipelineError(err instanceof Error ? err.message : 'Failed to start pipeline');
    } finally {
      setStartingPipeline(false);
    }
  };

  const handleCancelPipeline = async () => {
    setCancellingPipeline(true);
    try {
      await cancelSetupPipeline();
    } catch (err) {
      setPipelineError(err instanceof Error ? err.message : 'Failed to cancel pipeline');
    } finally {
      setCancellingPipeline(false);
    }
  };

  const cardSx = {
    p: { xs: 2.25, md: 3 },
    bgcolor: TOKENS.cardBg,
    borderRadius: `${TOKENS.cardRadius}px`,
    border: `1px solid ${TOKENS.borderHairline}`,
    boxShadow: TOKENS.cardShadow,
  } as const;

  return (
    <Box sx={{ maxWidth: 920, mx: 'auto', px: { xs: 2, md: 3 }, py: 3.5 }}>
      <Box sx={{ mb: 3 }}>
        <Typography
          sx={{
            fontSize: '0.72rem',
            fontWeight: 600,
            letterSpacing: '0.09em',
            textTransform: 'uppercase',
            color: TOKENS.accentPrimary,
            mb: 0.75,
          }}
        >
          Setup &amp; Import
        </Typography>
        <Typography variant="h4" sx={{ fontSize: { xs: '1.65rem', md: '2rem' }, mb: 0.75 }}>
          Configure your local archive
        </Typography>
        <Typography sx={{ fontSize: '0.94rem', color: TOKENS.textSecondary, maxWidth: 680 }}>
          Map mounted folders (PDF, DOCX, or Obsidian Markdown vaults), verify your model provider,
          preview costs at $0, and run the pipeline in the background.
        </Typography>
      </Box>

      {setupStatus?.storage.low_disk_warning && (
        <Alert severity="warning" variant="outlined" sx={{ mb: 2.5, borderRadius: '14px' }}>
          Low disk space detected ({setupStatus.storage.free_disk_gb} GB free). Ensure at least 2 GB
          is available before running large imports.
        </Alert>
      )}

      <Stack spacing={2.5}>
        {/* Card 1: Source Folders & Obsidian Routing */}
        <Paper variant="outlined" sx={cardSx}>
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            justifyContent="space-between"
            alignItems={{ xs: 'flex-start', sm: 'center' }}
            spacing={1.5}
            sx={{ mb: 2 }}
          >
            <Box>
              <Typography variant="h6" sx={{ fontSize: '1.12rem' }}>
                1. Source Folders &amp; Obsidian Routing
              </Typography>
              <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textMuted }}>
                {scan
                  ? `${scan.summary.total_active_files} active files across ${scan.summary.ready_folders} ready folders`
                  : 'Scanning mounted raw directory…'}
              </Typography>
            </Box>
            <Stack direction="row" spacing={1} alignItems="center">
              {scan && (
                <FormControl size="small" sx={{ minWidth: 185 }}>
                  <InputLabel id="default-unmatched-label">Unmatched default</InputLabel>
                  <Select
                    labelId="default-unmatched-label"
                    label="Unmatched default"
                    value={scan.default_unmatched}
                    disabled={savingConfig}
                    onChange={(e) => handleDefaultUnmatched(e.target.value as RoutingSourceType)}
                  >
                    <MenuItem value="reflection">Reflection</MenuItem>
                    <MenuItem value="skip">Skip</MenuItem>
                  </Select>
                </FormControl>
              )}
              <Button
                variant="outlined"
                size="small"
                startIcon={<RefreshIcon sx={{ fontSize: 16 }} />}
                onClick={loadScan}
                disabled={scanLoading}
              >
                Rescan Folders
              </Button>
            </Stack>
          </Stack>

          {scanError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {scanError}
            </Alert>
          )}
          {scanLoading && !scan && <LinearProgress sx={{ mb: 2 }} />}

          <Stack spacing={1}>
            {scan?.folders.map((folder) => {
              const chip = folderStatusChip(folder);
              return (
                <Box
                  key={folder.rel_path}
                  sx={{
                    p: 1.5,
                    borderRadius: '12px',
                    border: `1px solid ${TOKENS.borderHairline}`,
                    bgcolor: TOKENS.cardSolidBg,
                    display: 'flex',
                    flexWrap: 'wrap',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 1.25,
                  }}
                >
                  <Box sx={{ minWidth: 200, flex: '1 1 220px' }}>
                    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.84rem',
                          fontWeight: 600,
                          color: TOKENS.textPrimary,
                        }}
                      >
                        {folder.rel_path}
                      </Typography>
                      <Tooltip title={folder.reason}>
                        <Chip
                          size="small"
                          label={chip.label}
                          sx={{
                            height: 21,
                            fontSize: '0.7rem',
                            bgcolor: chip.bg,
                            color: chip.fg,
                          }}
                        />
                      </Tooltip>
                    </Stack>
                    <Stack direction="row" spacing={0.75} sx={{ mt: 0.6 }}>
                      <Chip
                        size="small"
                        label={`PDF: ${folder.file_counts.pdf}`}
                        sx={{ height: 20, fontSize: '0.68rem', bgcolor: TOKENS.subtleBg }}
                      />
                      <Chip
                        size="small"
                        label={`DOCX: ${folder.file_counts.docx}`}
                        sx={{ height: 20, fontSize: '0.68rem', bgcolor: TOKENS.subtleBg }}
                      />
                      <Chip
                        size="small"
                        label={`MD: ${folder.file_counts.md}`}
                        sx={{ height: 20, fontSize: '0.68rem', bgcolor: TOKENS.subtleBg }}
                      />
                    </Stack>
                  </Box>

                  <FormControl size="small" sx={{ minWidth: 195 }}>
                    <Select
                      value={folder.effective_source_type}
                      disabled={savingConfig}
                      onChange={(e) =>
                        handleFolderOverride(folder.rel_path, e.target.value as RoutingSourceType)
                      }
                      sx={{ fontSize: '0.82rem' }}
                    >
                      {ROUTING_OPTIONS.map((opt) => (
                        <MenuItem key={opt.value} value={opt.value}>
                          {opt.label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                </Box>
              );
            })}
          </Stack>
        </Paper>

        {/* Card 2: Provider Connectivity, Privacy Boundary & Dry-Run Estimate */}
        <Paper variant="outlined" sx={cardSx}>
          <Typography variant="h6" sx={{ fontSize: '1.12rem', mb: 0.5 }}>
            2. Provider Connectivity &amp; Archive Estimate
          </Typography>
          <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textMuted, mb: 2 }}>
            Verify LLM/embedding endpoints and calculate chunk counts ($0 dry run) before spending
            compute or tokens.
          </Typography>

          {setupStatus && (
            <Stack
              direction={{ xs: 'column', sm: 'row' }}
              spacing={1.5}
              sx={{ mb: 2 }}
            >
              <Box
                sx={{
                  flex: 1,
                  p: 1.5,
                  borderRadius: '12px',
                  bgcolor: TOKENS.subtleBg,
                  border: `1px solid ${TOKENS.borderHairline}`,
                }}
              >
                <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted, fontWeight: 600 }}>
                  LLM PROVIDER
                </Typography>
                <Typography sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.84rem', mt: 0.25 }}>
                  {setupStatus.providers.llm_provider} — {setupStatus.providers.llm_model}
                </Typography>
              </Box>
              <Box
                sx={{
                  flex: 1,
                  p: 1.5,
                  borderRadius: '12px',
                  bgcolor: TOKENS.subtleBg,
                  border: `1px solid ${TOKENS.borderHairline}`,
                }}
              >
                <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted, fontWeight: 600 }}>
                  EMBEDDINGS PROVIDER
                </Typography>
                <Typography sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.84rem', mt: 0.25 }}>
                  {setupStatus.providers.embed_provider} — {setupStatus.providers.embed_model}
                </Typography>
              </Box>
            </Stack>
          )}

          {setupStatus?.providers.is_external_cloud_api && (
            <Alert severity="info" variant="outlined" sx={{ mb: 2, borderRadius: '12px' }}>
              An external OpenAI-compatible API endpoint is configured. Requests are governed by
              that provider&apos;s data-retention policy rather than local Ollama or AWS Bedrock
              zero-data-retention.
            </Alert>
          )}

          <Stack direction="row" spacing={1.25} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
            <Button
              variant="outlined"
              onClick={handleTestProvider}
              disabled={probeLoading}
            >
              {probeLoading ? 'Testing…' : 'Test Provider Connection'}
            </Button>
            <Button
              variant="outlined"
              onClick={handleEstimate}
              disabled={estimateLoading}
            >
              {estimateLoading ? 'Calculating…' : 'Calculate Archive Estimate'}
            </Button>
          </Stack>

          {probeError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {probeError}
            </Alert>
          )}
          {probeResult && (
            <Stack spacing={1} sx={{ mb: 2 }}>
              {(['llm', 'embed'] as const).map((key) => {
                const item = probeResult[key];
                return (
                  <Alert
                    key={key}
                    severity={item.ok ? 'success' : 'error'}
                    icon={item.ok ? <CheckCircleOutlineIcon /> : <ErrorOutlineIcon />}
                    variant="outlined"
                    sx={{ borderRadius: '12px' }}
                  >
                    <strong>{key === 'llm' ? 'LLM' : 'Embeddings'}</strong> ({item.provider} /{' '}
                    {item.model}): {item.detail}
                    {item.hint && (
                      <Box
                        component="code"
                        sx={{
                          display: 'block',
                          mt: 0.5,
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.78rem',
                          bgcolor: TOKENS.subtleBg,
                          px: 1,
                          py: 0.35,
                          borderRadius: '6px',
                          width: 'fit-content',
                        }}
                      >
                        {item.hint}
                      </Box>
                    )}
                  </Alert>
                );
              })}
            </Stack>
          )}

          {estimateError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {estimateError}
            </Alert>
          )}
          {estimate && (
            <Box
              sx={{
                p: 2,
                borderRadius: '12px',
                border: `1px solid ${TOKENS.borderHairline}`,
                bgcolor: TOKENS.cardSolidBg,
              }}
            >
              <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap>
                <Box>
                  <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted }}>
                    NEW / UPDATED ENTRIES
                  </Typography>
                  <Typography sx={{ fontSize: '1.25rem', fontWeight: 600 }}>
                    {estimate.entries_new_or_updated}
                  </Typography>
                </Box>
                <Box>
                  <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted }}>
                    ALREADY CACHED
                  </Typography>
                  <Typography sx={{ fontSize: '1.25rem', fontWeight: 600 }}>
                    {estimate.entries_unchanged}
                  </Typography>
                </Box>
                <Box>
                  <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted }}>
                    CHUNKS TO PREPROCESS
                  </Typography>
                  <Typography sx={{ fontSize: '1.25rem', fontWeight: 600 }}>
                    {estimate.chunks_to_process}
                  </Typography>
                </Box>
                <Box>
                  <Typography sx={{ fontSize: '0.7rem', color: TOKENS.textMuted }}>
                    ESTIMATED TIME
                  </Typography>
                  <Typography sx={{ fontSize: '1.25rem', fontWeight: 600 }}>
                    ~{estimate.estimated_minutes} min
                  </Typography>
                </Box>
              </Stack>

              {estimate.warnings.length > 0 && (
                <Stack spacing={0.75} sx={{ mt: 1.5 }}>
                  {estimate.warnings.map((w, idx) => (
                    <Alert key={idx} severity="warning" variant="outlined" sx={{ py: 0.25 }}>
                      {w}
                    </Alert>
                  ))}
                </Stack>
              )}
            </Box>
          )}
        </Paper>

        {/* Card 3: Run Pipeline & Live Telemetry */}
        <Paper variant="outlined" sx={cardSx}>
          <Typography variant="h6" sx={{ fontSize: '1.12rem', mb: 0.5 }}>
            3. Run Pipeline &amp; Live Telemetry
          </Typography>
          <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textMuted, mb: 2 }}>
            Runs in the background inside the server. You can browse your vault as soon as entries
            finish ingesting.
          </Typography>

          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            justifyContent="space-between"
            alignItems={{ xs: 'flex-start', sm: 'center' }}
            spacing={1.5}
            sx={{ mb: 2 }}
          >
            <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
              {STAGE_META.map((st) => (
                <FormControlLabel
                  key={st.id}
                  control={
                    <Checkbox
                      size="small"
                      checked={selectedStages.includes(st.id)}
                      onChange={() => toggleStage(st.id)}
                      disabled={isRunning}
                    />
                  }
                  label={<Typography sx={{ fontSize: '0.84rem' }}>{st.label}</Typography>}
                />
              ))}
            </Stack>

            <FormControl size="small" sx={{ minWidth: 120 }}>
              <InputLabel id="workers-select-label">Workers</InputLabel>
              <Select
                labelId="workers-select-label"
                label="Workers"
                value={maxWorkers}
                disabled={isRunning}
                onChange={(e) => setMaxWorkers(Number(e.target.value))}
              >
                {[1, 2, 4, 8].map((n) => (
                  <MenuItem key={n} value={n}>
                    {n} {n === 1 ? 'worker' : 'workers'}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          </Stack>

          <Stack direction="row" spacing={1.25} alignItems="center" sx={{ mb: 2.5 }}>
            {!isRunning ? (
              <Button
                variant="contained"
                startIcon={<PlayArrowRoundedIcon />}
                disabled={startingPipeline || selectedStages.length === 0 || !setupStatus}
                onClick={handleStartPipeline}
                sx={{
                  bgcolor: TOKENS.accentPrimary,
                  '&:hover': { bgcolor: TOKENS.accentNavy },
                }}
              >
                Start Pipeline
              </Button>
            ) : (
              <Button
                variant="outlined"
                color="error"
                startIcon={<StopRoundedIcon />}
                disabled={cancellingPipeline}
                onClick={handleCancelPipeline}
              >
                Stop After Current Chunk
              </Button>
            )}

            {pipeline?.message && (
              <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textSecondary }}>
                {pipeline.message}
              </Typography>
            )}
          </Stack>

          {pipelineError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {pipelineError}
            </Alert>
          )}
          {pipeline?.state === 'failed' && pipeline.error && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {pipeline.error}
            </Alert>
          )}

          {/* 4-step status chips */}
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1.75 }}>
            {STAGE_META.map((st) => {
              const completed = pipeline?.stages_completed.includes(st.id) ?? false;
              const current = pipeline?.current_stage === st.id && isRunning;
              return (
                <Chip
                  key={st.id}
                  size="small"
                  label={st.label}
                  sx={{
                    bgcolor: completed
                      ? TOKENS.positiveSoft
                      : current
                        ? TOKENS.accentPrimarySoft
                        : TOKENS.subtleBg,
                    color: completed
                      ? TOKENS.positive
                      : current
                        ? TOKENS.accentPrimary
                        : TOKENS.textMuted,
                    fontWeight: current || completed ? 600 : 500,
                  }}
                />
              );
            })}
          </Stack>

          {pipeline && (isRunning || pipeline.state === 'completed' || pipeline.state === 'cancelled') && (
            <Box>
              <LinearProgress
                variant={
                  isRunning && pipeline.progress.total === 0 ? 'indeterminate' : 'determinate'
                }
                value={pipeline.progress.percent}
                sx={{ height: 8, borderRadius: 4, mb: 1 }}
              />
              <Stack
                direction="row"
                justifyContent="space-between"
                flexWrap="wrap"
                useFlexGap
                spacing={1}
              >
                <Typography sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.78rem' }}>
                  [{pipeline.progress.completed} / {pipeline.progress.total}] (
                  {pipeline.progress.percent.toFixed(1)}%)
                </Typography>
                <Typography
                  sx={{
                    fontFamily: TOKENS.fontMono,
                    fontSize: '0.78rem',
                    color: TOKENS.textSecondary,
                  }}
                >
                  ok:{pipeline.progress.ok} / filtered:{pipeline.progress.content_filtered} / err:
                  {pipeline.progress.error}
                  {isRunning ? ` | ETA: ${formatEta(pipeline.progress.eta_seconds)}` : ''}
                </Typography>
              </Stack>
            </Box>
          )}
        </Paper>

        {/* Card 4: Progressive Unlock Footer */}
        <Paper variant="outlined" sx={cardSx}>
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            justifyContent="space-between"
            alignItems={{ xs: 'flex-start', sm: 'center' }}
            spacing={2}
          >
            <Box>
              <Typography variant="h6" sx={{ fontSize: '1.08rem' }}>
                4. Open Your Vault
              </Typography>
              <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textSecondary }}>
                {counts.entries} entries &middot; {counts.highlights} highlights &middot;{' '}
                {counts.embeddings} embeddings
                {counts.has_dossier ? ' · dossier ready' : ''}
              </Typography>
            </Box>
            <Button
              variant="contained"
              endIcon={<ArrowForwardIcon />}
              disabled={counts.entries === 0}
              onClick={onOpenVault}
              sx={{
                bgcolor: TOKENS.accentPrimary,
                '&:hover': { bgcolor: TOKENS.accentNavy },
              }}
            >
              Open JAI Vault
            </Button>
          </Stack>
        </Paper>
      </Stack>
    </Box>
  );
}
