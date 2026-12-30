import { useCallback, useEffect, useState } from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import CircularProgress from '@mui/material/CircularProgress';
import Collapse from '@mui/material/Collapse';
import Paper from '@mui/material/Paper';
import Skeleton from '@mui/material/Skeleton';
import Stack from '@mui/material/Stack';
import TextField from '@mui/material/TextField';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import Typography from '@mui/material/Typography';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import {
  CartesianGrid,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  getLifeMap,
  getOpenLoops,
  getRecurringLoops,
  resolveOpenLoop,
} from '../api';
import type {
  LifeMapPoint,
  LifeMapResponse,
  LoopOutcomeStatus,
  OpenLoopItem,
  OpenLoopStats,
  RecurringLoopsResponse,
  SourceType,
} from '../models';

interface LoopsAndLifeMapPanelProps {
  sourceType: SourceType;
  activeTag: string | null;
  activeCategory?: string | null;
  activeEntity: string | null;
  onOpenEntryId: (entryId: number) => void;
}

const CATEGORY_COLORS: Record<string, string> = {
  insight: '#0B4A77',
  funny: '#92400E',
  pattern: '#6B21A8',
  goal: '#2F6F4E',
  book_idea: '#236B62',
};

const CATEGORY_LEGEND: Array<{ label: string; color: string }> = [
  { label: 'Insight', color: '#0B4A77' },
  { label: 'Pattern', color: '#6B21A8' },
  { label: 'Goal', color: '#2F6F4E' },
  { label: 'Funny', color: '#92400E' },
  { label: 'Book idea', color: '#236B62' },
];

const VALENCE_LEGEND: Array<{ label: string; color: string }> = [
  { label: 'Positive (> 0.15)', color: '#2F6F4E' },
  { label: 'Neutral (-0.15 to 0.15)', color: '#78716C' },
  { label: 'Negative (< -0.15)', color: '#9F4A3C' },
  { label: 'Unscored', color: '#A8A29E' },
];

const OUTCOME_OPTIONS: Array<{ value: LoopOutcomeStatus; label: string }> = [
  { value: 'never_happened', label: 'Never Happened' },
  { value: 'aged_well', label: 'Aged Well' },
  { value: 'resolved_differently', label: 'Resolved Differently' },
  { value: 'still_open', label: 'Still Open' },
  { value: 'dismissed', label: 'Dismissed' },
];

interface LifeMapTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: LifeMapPoint }>;
}

function LifeMapTooltip({ active, payload }: LifeMapTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  return (
    <Paper elevation={4} sx={{ p: 1.25, maxWidth: 340 }}>
      <Typography variant="subtitle2" fontWeight={700}>
        {pt.source_type.toUpperCase()} · {pt.entry_date ?? 'Undated'} · {pt.category}
      </Typography>
      <Typography variant="caption" color="text.secondary" display="block" gutterBottom>
        Score {pt.score}/5
        {pt.valence !== null ? ` · Valence ${pt.valence}` : ''}
      </Typography>
      <Typography variant="body2" sx={{ fontStyle: 'italic' }}>
        &ldquo;{pt.quote.slice(0, 180)}&rdquo;
      </Typography>
    </Paper>
  );
}

function pointColor(pt: LifeMapPoint, colorBy: 'category' | 'valence'): string {
  if (colorBy === 'category') {
    return CATEGORY_COLORS[pt.category] ?? '#78716C';
  }
  if (pt.valence === null) return '#A8A29E';
  if (pt.valence > 0.15) return '#2F6F4E';
  if (pt.valence < -0.15) return '#9F4A3C';
  return '#78716C';
}

function makeLifeMapDot(colorBy: 'category' | 'valence') {
  return (rawProps: unknown) => {
    const props = rawProps as { cx?: number; cy?: number; payload?: LifeMapPoint };
    if (typeof props.cx !== 'number' || typeof props.cy !== 'number' || !props.payload) {
      return <g />;
    }
    return (
      <circle
        cx={props.cx}
        cy={props.cy}
        r={2.5}
        fill={pointColor(props.payload, colorBy)}
        fillOpacity={0.45}
        style={{ cursor: 'pointer' }}
      />
    );
  };
}

export default function LoopsAndLifeMapPanel({
  sourceType,
  activeTag,
  activeCategory,
  activeEntity,
  onOpenEntryId,
}: LoopsAndLifeMapPanelProps) {
  const [lifeMap, setLifeMap] = useState<LifeMapResponse>({
    available: false,
    model_name: null,
    items: [],
  });
  const [loadingLifeMap, setLoadingLifeMap] = useState<boolean>(true);
  const [colorBy, setColorBy] = useState<'category' | 'valence'>('category');
  const [recurring, setRecurring] = useState<RecurringLoopsResponse>({
    available: false,
    model_name: null,
    items: [],
  });
  const [loadingRecurring, setLoadingRecurring] = useState<boolean>(true);

  const [openLoopsExpanded, setOpenLoopsExpanded] = useState<boolean>(false);
  const [loopStatus, setLoopStatus] = useState<'unresolved' | 'resolved' | 'all'>('unresolved');
  const [openLoops, setOpenLoops] = useState<OpenLoopItem[]>([]);
  const [loadingOpenLoops, setLoadingOpenLoops] = useState<boolean>(false);
  const [loopStats, setLoopStats] = useState<OpenLoopStats | null>(null);
  const [noteDrafts, setNoteDrafts] = useState<Record<number, string>>({});

  useEffect(() => {
    let cancelled = false;
    setLoadingLifeMap(true);
    getLifeMap({
      source_type: sourceType,
      category: activeCategory ?? null,
      tag: activeTag,
      entity: activeEntity,
    })
      .then((res) => {
        if (!cancelled) setLifeMap(res);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoadingLifeMap(false);
      });

    setLoadingRecurring(true);
    getRecurringLoops({
      tag: activeTag,
      entity: activeEntity,
    })
      .then((res) => {
        if (!cancelled) setRecurring(res);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoadingRecurring(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sourceType, activeCategory, activeTag, activeEntity]);

  const loadOpenLoops = useCallback(() => {
    setLoadingOpenLoops(true);
    getOpenLoops({ min_age_days: 90, status: loopStatus })
      .then((res) => {
        setOpenLoops(res.items);
        setLoopStats(res.stats);
        const drafts: Record<number, string> = {};
        for (const item of res.items) {
          drafts[item.highlight_id] = item.outcome_notes ?? '';
        }
        setNoteDrafts(drafts);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        setLoadingOpenLoops(false);
      });
  }, [loopStatus]);

  useEffect(() => {
    if (!openLoopsExpanded) return;
    loadOpenLoops();
  }, [openLoopsExpanded, loadOpenLoops]);

  const handleResolve = async (highlightId: number, outcome: LoopOutcomeStatus) => {
    try {
      await resolveOpenLoop(highlightId, outcome, noteDrafts[highlightId] ?? null);
      loadOpenLoops();
    } catch (err) {
      console.error(err);
    }
  };

  return (
    <Stack spacing={2.5}>
      {loadingLifeMap && !lifeMap.available ? (
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', lg: '7fr 5fr' },
            gap: 2.5,
          }}
        >
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Stack direction="row" spacing={1.25} alignItems="center" sx={{ mb: 1.5 }}>
              <CircularProgress size={16} />
              <Typography variant="subtitle1" fontWeight={600}>
                Loading 2D Semantic Life Map…
              </Typography>
            </Stack>
            <Skeleton variant="rounded" height={380} />
          </Paper>
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Skeleton variant="text" width="70%" height={28} sx={{ mb: 1 }} />
            <Stack spacing={1.25}>
              <Skeleton variant="rounded" height={96} />
              <Skeleton variant="rounded" height={96} />
              <Skeleton variant="rounded" height={96} />
            </Stack>
          </Paper>
        </Box>
      ) : !lifeMap.available ? (
        <Alert severity="info" variant="outlined">
          Run <code>uv run pd-embed</code> in <code>jai-vault</code> to enable 2D Semantic Life Map &amp; Recurring Loop detection.
        </Alert>
      ) : (
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', lg: '7fr 5fr' },
            gap: 2.5,
          }}
        >
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1 }}>
              <Box>
                <Typography variant="subtitle1" fontWeight={600}>
                  2D Semantic Life Map ({lifeMap.items.length} highlights)
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Model: {lifeMap.model_name} · Click any point to read the full entry.
                </Typography>
              </Box>
              <ToggleButtonGroup
                size="small"
                exclusive
                value={colorBy}
                onChange={(_e, val: 'category' | 'valence' | null) => {
                  if (val !== null) setColorBy(val);
                }}
              >
                <ToggleButton value="category">Category</ToggleButton>
                <ToggleButton value="valence">Valence</ToggleButton>
              </ToggleButtonGroup>
            </Stack>

            <Stack
              direction="row"
              spacing={1.5}
              flexWrap="wrap"
              useFlexGap
              alignItems="center"
              sx={{ mb: 1.25 }}
            >
              {(colorBy === 'category' ? CATEGORY_LEGEND : VALENCE_LEGEND).map((entry) => (
                <Stack key={entry.label} direction="row" spacing={0.6} alignItems="center">
                  <Box
                    sx={{
                      width: 9,
                      height: 9,
                      borderRadius: '50%',
                      bgcolor: entry.color,
                      opacity: 0.75,
                    }}
                  />
                  <Typography variant="caption" color="text.secondary">
                    {entry.label}
                  </Typography>
                </Stack>
              ))}
            </Stack>

            <Box sx={{ width: '100%', height: 380 }}>
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 10, right: 16, bottom: 10, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                  <XAxis type="number" dataKey="x" domain={[-1.05, 1.05]} tick={{ fontSize: 11 }} />
                  <YAxis type="number" dataKey="y" domain={[-1.05, 1.05]} tick={{ fontSize: 11 }} />
                  <Tooltip
                    cursor={{ strokeDasharray: '3 3', strokeOpacity: 0.4 }}
                    content={<LifeMapTooltip />}
                  />
                  <Scatter
                    data={lifeMap.items}
                    shape={makeLifeMapDot(colorBy)}
                    isAnimationActive={false}
                    cursor="pointer"
                    onClick={(pt) => {
                      const entryId = (pt as unknown as { entry_id?: number })?.entry_id;
                      if (typeof entryId === 'number') onOpenEntryId(entryId);
                    }}
                  />
                </ScatterChart>
              </ResponsiveContainer>
            </Box>
          </Paper>

          <Paper variant="outlined" sx={{ p: 2, maxHeight: 460, overflowY: 'auto' }}>
            <Typography variant="subtitle1" fontWeight={600} gutterBottom>
              Recurring Mental &amp; Life Loops ({recurring.items.length})
            </Typography>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1.5 }}>
              Unique echoes 6–24 months apart (&ge; 40 chars, cosine similarity &ge; 0.80).
            </Typography>

            {loadingRecurring && recurring.items.length === 0 ? (
              <Stack spacing={1.25}>
                <Skeleton variant="rounded" height={88} />
                <Skeleton variant="rounded" height={88} />
              </Stack>
            ) : recurring.items.length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                No 6–24 month recurring loops matched the current filters.
              </Typography>
            ) : (
              <Stack spacing={1.25}>
                {recurring.items.map((loop, idx) => (
                  <Paper key={`${loop.a.id}-${loop.b.id}-${idx}`} variant="outlined" sx={{ p: 1.25 }}>
                    <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.75 }}>
                      <Chip
                        size="small"
                        color="secondary"
                        label={`${Math.round(loop.similarity * 100)}% match`}
                      />
                      <Typography variant="caption" color="text.secondary">
                        {loop.gap_days} days apart
                      </Typography>
                    </Stack>
                    <Typography
                      variant="body2"
                      sx={{ cursor: 'pointer', mb: 0.5 }}
                      onClick={() => onOpenEntryId(loop.a.entry_id)}
                    >
                      <strong>{loop.a.entry_date}:</strong> &ldquo;{loop.a.text}&rdquo;
                    </Typography>
                    <Typography
                      variant="body2"
                      sx={{ cursor: 'pointer' }}
                      onClick={() => onOpenEntryId(loop.b.entry_id)}
                    >
                      <strong>{loop.b.entry_date}:</strong> &ldquo;{loop.b.text}&rdquo;
                    </Typography>
                  </Paper>
                ))}
              </Stack>
            )}
          </Paper>
        </Box>
      )}

      <Paper variant="outlined" sx={{ overflow: 'hidden' }}>
        <Box
          component="button"
          type="button"
          aria-expanded={openLoopsExpanded}
          onClick={() => setOpenLoopsExpanded((prev) => !prev)}
          sx={{
            appearance: 'none',
            border: 'none',
            bgcolor: 'transparent',
            width: '100%',
            px: 2,
            py: 1.5,
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            textAlign: 'left',
            '&:hover': { bgcolor: 'rgba(244, 242, 236, 0.5)' },
          }}
        >
          <Box>
            <Typography variant="subtitle1" fontWeight={600} sx={{ lineHeight: 1.3 }}>
              Open Loop &amp; Prediction Ledger (&ge; 90 Days)
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {openLoopsExpanded
                ? 'Reality-test past worries, pending decisions, and predictions against what actually happened.'
                : 'Click to load past worries, pending decisions, and predictions.'}
            </Typography>
          </Box>
          <ExpandMoreIcon
            sx={{
              fontSize: 20,
              color: 'text.secondary',
              transform: openLoopsExpanded ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.2s ease',
              flexShrink: 0,
              ml: 1.5,
            }}
          />
        </Box>

        <Collapse in={openLoopsExpanded} unmountOnExit>
          <Box sx={{ px: 2, pb: 2, pt: 1.5, borderTop: '1px solid #D6D3CD' }}>
            <Stack
              direction="row"
              alignItems="center"
              justifyContent="flex-end"
              sx={{ mb: 1.5 }}
            >
              <ToggleButtonGroup
                size="small"
                exclusive
                value={loopStatus}
                onChange={(_e, val: 'unresolved' | 'resolved' | 'all' | null) => {
                  if (val !== null) setLoopStatus(val);
                }}
              >
                <ToggleButton value="unresolved">Unresolved</ToggleButton>
                <ToggleButton value="resolved">Resolved</ToggleButton>
                <ToggleButton value="all">All</ToggleButton>
              </ToggleButtonGroup>
            </Stack>

            {loopStats && (
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
                <Chip
                  size="small"
                  color="warning"
                  label={`Pending >=90d: ${loopStats.unresolved_matured_count}`}
                />
                <Chip
                  size="small"
                  color="success"
                  variant="outlined"
                  label={`Never Happened: ${loopStats.by_outcome.never_happened}`}
                />
                <Chip
                  size="small"
                  color="info"
                  variant="outlined"
                  label={`Aged Well: ${loopStats.by_outcome.aged_well}`}
                />
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Resolved Differently: ${loopStats.by_outcome.resolved_differently}`}
                />
              </Stack>
            )}

            {loadingOpenLoops && openLoops.length === 0 ? (
              <Stack spacing={1.25} sx={{ py: 1 }}>
                <Skeleton variant="rounded" height={90} />
                <Skeleton variant="rounded" height={90} />
              </Stack>
            ) : openLoops.length === 0 ? (
              <Typography variant="body2" color="text.secondary" sx={{ py: 2 }}>
                No open loops found for this status filter.
              </Typography>
            ) : (
              <Stack spacing={1.5}>
                {openLoops.map((item) => (
                  <Paper key={item.highlight_id} variant="outlined" sx={{ p: 1.5 }}>
                    <Stack
                      direction="row"
                      alignItems="center"
                      justifyContent="space-between"
                      sx={{ mb: 0.5 }}
                    >
                      <Typography variant="caption" color="text.secondary">
                        {item.entry_date ?? 'Undated'}
                        {item.age_days !== null ? ` · ${item.age_days} days ago` : ''} · Status:{' '}
                        <strong>{item.outcome_status ?? 'unresolved'}</strong>
                      </Typography>
                      <Button size="small" onClick={() => onOpenEntryId(item.entry_id)}>
                        Open Context
                      </Button>
                    </Stack>

                    <Typography variant="body1" sx={{ fontStyle: 'italic', mb: 1 }}>
                      &ldquo;{item.quote}&rdquo;
                    </Typography>

                    <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
                      {OUTCOME_OPTIONS.map((opt) => (
                        <Button
                          key={opt.value}
                          size="small"
                          variant={item.outcome_status === opt.value ? 'contained' : 'outlined'}
                          onClick={() => handleResolve(item.highlight_id, opt.value)}
                        >
                          {opt.label}
                        </Button>
                      ))}
                    </Stack>

                    <TextField
                      size="small"
                      fullWidth
                      placeholder="Optional outcome notes..."
                      value={noteDrafts[item.highlight_id] ?? ''}
                      onChange={(e) =>
                        setNoteDrafts((prev) => ({
                          ...prev,
                          [item.highlight_id]: e.target.value,
                        }))
                      }
                    />
                  </Paper>
                ))}
              </Stack>
            )}
          </Box>
        </Collapse>
      </Paper>
    </Stack>
  );
}
