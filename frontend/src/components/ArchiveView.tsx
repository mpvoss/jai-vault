import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import type {
  DatePreset,
  EntitySeries,
  EntryItem,
  EntrySourceType,
  FactorDimension,
  FactorsResponse,
  MetaResponse,
  PsychologyResponse,
  SourceType,
  TimelineBucket,
} from '../models';
import { SOURCE_ORDER, SOURCE_PILL_TOKENS, TOKENS } from '../theme';
import CalendarHeatmap from './CalendarHeatmap';
import FactorPanel from './FactorPanel';
import JournalTable from './JournalTable';
import LoopsAndLifeMapPanel from './LoopsAndLifeMapPanel';
import PersonChart from './PersonChart';
import TelemetryCharts from './TelemetryCharts';

interface ArchiveViewProps {
  meta: MetaResponse | null;
  sourceCounts: Record<EntrySourceType, number> | null;
  sourceType: SourceType;
  onSourceTypeChange: (src: SourceType) => void;
  datePreset: DatePreset;
  onDatePresetChange: (preset: DatePreset) => void;
  selectedDate: string | null;
  onToggleDate: (isoDate: string) => void;
  onClearDate: () => void;
  factorDimension: FactorDimension;
  onFactorDimensionChange: (dim: FactorDimension) => void;
  factors: FactorsResponse;
  activeTag: string | null;
  activeCategory: string | null;
  activeEntity: string | null;
  searchQuery: string;
  onSelectFactor: (name: string) => void;
  onClearTag: () => void;
  onClearCategory: () => void;
  onClearEntity: () => void;
  onClearSearch: () => void;
  onClearAllFilters: () => void;
  entries: EntryItem[];
  entriesTotal: number;
  timeline: TimelineBucket[];
  entities: EntitySeries[];
  psychology: PsychologyResponse;
  onSelectEntry: (entry: EntryItem) => void;
  onOpenEntryId: (entryId: number) => void;
  onSelectTag: (tag: string) => void;
  onSelectEntity: (entity: string) => void;
  onSearchEntity: (entity: string) => void;
}

const DATE_PRESETS: Array<{ id: DatePreset; label: string }> = [
  { id: 'all', label: 'All time' },
  { id: 'last_1y', label: 'Last 1Y' },
  { id: '2024', label: '2024' },
  { id: '2025', label: '2025' },
  { id: '2026', label: '2026' },
];

export default function ArchiveView({
  meta,
  sourceCounts,
  sourceType,
  onSourceTypeChange,
  datePreset,
  onDatePresetChange,
  selectedDate,
  onToggleDate,
  onClearDate,
  factorDimension,
  onFactorDimensionChange,
  factors,
  activeTag,
  activeCategory,
  activeEntity,
  searchQuery,
  onSelectFactor,
  onClearTag,
  onClearCategory,
  onClearEntity,
  onClearSearch,
  onClearAllFilters,
  entries,
  entriesTotal,
  timeline,
  entities,
  psychology,
  onSelectEntry,
  onOpenEntryId,
  onSelectTag,
  onSelectEntity,
  onSearchEntity,
}: ArchiveViewProps) {
  const activeFactorFilter =
    factorDimension === 'category'
      ? activeCategory
      : factorDimension === 'tag'
        ? activeTag
        : null;

  const hasChips = Boolean(activeTag || activeCategory || activeEntity || searchQuery || selectedDate);

  const preferredHeatmapYear =
    datePreset === '2024' || datePreset === '2025' || datePreset === '2026'
      ? Number(datePreset)
      : null;

  const effectiveCounts = sourceCounts ?? meta?.source_counts ?? null;
  const totalAllSources = effectiveCounts
    ? Object.values(effectiveCounts).reduce((acc, n) => acc + n, 0)
    : 0;

  return (
    <Stack spacing={2.5}>
      {/* Compact Filter Bar */}
      <Paper variant="outlined" sx={{ px: 2.25, py: 1.5 }}>
        <Stack
          direction="row"
          alignItems="center"
          justifyContent="space-between"
          flexWrap="wrap"
          spacing={1.5}
        >
          {/* Source Filter Pills */}
          <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap alignItems="center">
            <Button
              size="small"
              onClick={() => onSourceTypeChange('all')}
              sx={{
                borderRadius: '999px',
                px: 1.35,
                py: 0.35,
                fontSize: '0.78rem',
                fontWeight: 600,
                bgcolor: sourceType === 'all' ? TOKENS.accentPrimary : TOKENS.subtleBg,
                color: sourceType === 'all' ? '#FFFFFF' : TOKENS.textSecondary,
                '&:hover': {
                  bgcolor: sourceType === 'all' ? TOKENS.accentPrimary : TOKENS.borderHairline,
                },
              }}
            >
              All
              {effectiveCounts && (
                <Box
                  component="span"
                  sx={{
                    ml: 0.65,
                    fontFamily: TOKENS.fontMono,
                    fontSize: '0.7rem',
                    opacity: 0.85,
                  }}
                >
                  {totalAllSources.toLocaleString()}
                </Box>
              )}
            </Button>

            {SOURCE_ORDER.map((src) => {
              const token = SOURCE_PILL_TOKENS[src];
              const active = sourceType === src;
              const count = effectiveCounts?.[src] ?? 0;
              return (
                <Button
                  key={src}
                  size="small"
                  onClick={() => onSourceTypeChange(src)}
                  sx={{
                    borderRadius: '999px',
                    px: 1.3,
                    py: 0.35,
                    fontSize: '0.78rem',
                    fontWeight: 600,
                    bgcolor: active ? token.bg : 'transparent',
                    color: active ? token.fg : TOKENS.textSecondary,
                    border: `1px solid ${active ? token.fg : TOKENS.borderHairline}`,
                    opacity: !active && effectiveCounts && count === 0 ? 0.6 : 1,
                    '&:hover': {
                      bgcolor: token.bg,
                      color: token.fg,
                      opacity: 1,
                    },
                  }}
                >
                  {token.label}
                  {effectiveCounts && (
                    <Box
                      component="span"
                      sx={{
                        ml: 0.65,
                        fontFamily: TOKENS.fontMono,
                        fontSize: '0.7rem',
                        opacity: 0.8,
                      }}
                    >
                      {count.toLocaleString()}
                    </Box>
                  )}
                </Button>
              );
            })}
          </Stack>

          {/* Date Presets */}
          <Box
            sx={{
              display: 'inline-flex',
              alignItems: 'center',
              bgcolor: TOKENS.subtleBg,
              border: `1px solid ${TOKENS.borderHairline}`,
              borderRadius: '9px',
              p: '2px',
              gap: '2px',
            }}
          >
            {DATE_PRESETS.map((preset) => {
              const active = datePreset === preset.id;
              return (
                <Button
                  key={preset.id}
                  size="small"
                  onClick={() => onDatePresetChange(preset.id)}
                  sx={{
                    minWidth: 0,
                    px: 1.2,
                    py: 0.3,
                    fontSize: '0.76rem',
                    fontWeight: active ? 600 : 500,
                    borderRadius: '7px',
                    bgcolor: active ? TOKENS.cardBg : 'transparent',
                    color: active ? TOKENS.accentPrimary : TOKENS.textSecondary,
                    border: active ? `1px solid ${TOKENS.borderHairline}` : '1px solid transparent',
                    fontVariantNumeric: 'tabular-nums',
                    '&:hover': { bgcolor: active ? TOKENS.cardBg : 'rgba(255,255,255,0.5)' },
                  }}
                >
                  {preset.label}
                </Button>
              );
            })}
          </Box>
        </Stack>

        {hasChips && (
          <Stack
            direction="row"
            spacing={0.75}
            alignItems="center"
            flexWrap="wrap"
            useFlexGap
            sx={{ mt: 1.25, pt: 1.25, borderTop: `1px solid ${TOKENS.borderHairline}` }}
          >
            {activeTag && (
              <Chip
                size="small"
                label={`#${activeTag}`}
                onDelete={onClearTag}
                sx={{
                  height: 24,
                  fontSize: '0.74rem',
                  bgcolor: TOKENS.accentPrimarySoft,
                  color: TOKENS.accentPrimary,
                }}
              />
            )}
            {activeCategory && (
              <Chip
                size="small"
                label={`Category: ${activeCategory}`}
                onDelete={onClearCategory}
                sx={{
                  height: 24,
                  fontSize: '0.74rem',
                  bgcolor: TOKENS.accentPrimarySoft,
                  color: TOKENS.accentPrimary,
                }}
              />
            )}
            {activeEntity && (
              <Chip
                size="small"
                label={`Entity: ${activeEntity}`}
                onDelete={onClearEntity}
                sx={{
                  height: 24,
                  fontSize: '0.74rem',
                  bgcolor: '#F3E8FF',
                  color: '#6B21A8',
                }}
              />
            )}
            {selectedDate && (
              <Chip
                size="small"
                label={`Date: ${selectedDate}`}
                onDelete={onClearDate}
                sx={{
                  height: 24,
                  fontSize: '0.74rem',
                  fontFamily: TOKENS.fontMono,
                  bgcolor: '#FEF3C7',
                  color: '#92400E',
                }}
              />
            )}
            {searchQuery && (
              <Chip
                size="small"
                label={`Search: "${searchQuery}"`}
                onDelete={onClearSearch}
                sx={{ height: 24, fontSize: '0.74rem', bgcolor: TOKENS.subtleBg }}
              />
            )}
            <Button
              size="small"
              onClick={onClearAllFilters}
              sx={{ fontSize: '0.74rem', color: TOKENS.textMuted, px: 0.75, py: 0.15 }}
            >
              Clear all
            </Button>
          </Stack>
        )}
      </Paper>

      {/* Writing-Streak Calendar Heatmap Strip */}
      <CalendarHeatmap
        sourceType={sourceType}
        preferredYear={preferredHeatmapYear}
        searchQuery={searchQuery}
        activeTag={activeTag}
        activeCategory={activeCategory}
        activeEntity={activeEntity}
        selectedDate={selectedDate}
        onToggleDate={onToggleDate}
      />

      {/* Main 2-Column Workspace: Drivers Sidebar + Archive Explorer */}
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', md: '296px minmax(0, 1fr)' },
          gap: 2.5,
          alignItems: 'start',
        }}
      >
        <FactorPanel
          dimension={factorDimension}
          onDimensionChange={onFactorDimensionChange}
          factors={factors}
          activeFilter={activeFactorFilter}
          onSelectFactor={onSelectFactor}
          onClearFilter={() => {
            onClearTag();
            onClearCategory();
          }}
        />
        <JournalTable
          entries={entries}
          total={entriesTotal}
          searchQuery={searchQuery}
          onSelectEntry={onSelectEntry}
          onSelectTag={onSelectTag}
          onSelectEntity={onSelectEntity}
          onSearchEntity={onSearchEntity}
        />
      </Box>

      {/* Deep-Dive Analytics: People, Linguistic Telemetry & Semantic Life Map */}
      <Paper variant="outlined" sx={{ overflow: 'hidden' }}>
        <Box
          sx={{
            px: 2.5,
            py: 1.5,
            borderBottom: `1px solid ${TOKENS.borderHairline}`,
          }}
        >
          <Typography sx={{ fontSize: '0.95rem', fontWeight: 600, color: TOKENS.textPrimary }}>
            People, Linguistic Telemetry &amp; Semantic Life Map
          </Typography>
        </Box>
        <Stack spacing={2.5} sx={{ p: 2.5 }}>
          <PersonChart
            entries={entities}
            activeEntity={activeEntity}
            onSelectEntity={onSelectEntity}
            onClearEntity={onClearEntity}
          />
          <TelemetryCharts timeline={timeline} psychology={psychology} />
          <LoopsAndLifeMapPanel
            sourceType={sourceType}
            activeTag={activeTag}
            activeCategory={activeCategory}
            activeEntity={activeEntity}
            onOpenEntryId={onOpenEntryId}
          />
        </Stack>
      </Paper>
    </Stack>
  );
}
