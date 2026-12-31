import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import './App.css';
import {
  getEntities,
  getEntries,
  getEntry,
  getFactors,
  getMeta,
  getPsychology,
  getRandomEntry,
  getSetupPipelineStatus,
  getSetupStatus,
  getTimeline,
  keepHighlight,
  muteHighlight,
} from './api';
import ArchiveView from './components/ArchiveView';
import AskView from './components/AskView';
import EntryReaderDrawer from './components/EntryReaderDrawer';
import FeedView from './components/FeedView';
import HomeView from './components/HomeView';
import InsightsView from './components/InsightsView';
import JaiAppBar from './components/JaiAppBar';
import SetupWizardView from './components/SetupWizardView';
import type {
  AppView,
  DatePreset,
  EntitySeries,
  EntryItem,
  EntrySourceType,
  FactorDimension,
  FactorsResponse,
  FeedCategoryFilter,
  MetaResponse,
  PsychologyResponse,
  SetupStatusResponse,
  SourceType,
  TimelineBucket,
} from './models';
import { TOKENS } from './theme';

function computeDateRange(
  preset: DatePreset,
  maxDate: string | null | undefined,
): { start: string | null; stop: string | null } {
  if (preset === 'all') {
    return { start: null, stop: null };
  }
  if (preset === '2024' || preset === '2025' || preset === '2026') {
    return { start: `${preset}-01`, stop: `${preset}-12` };
  }
  const anchor =
    maxDate && maxDate.length >= 7 ? maxDate.slice(0, 7) : new Date().toISOString().slice(0, 7);
  const year = Number(anchor.slice(0, 4));
  const month = Number(anchor.slice(5, 7));
  let startYear = year;
  let startMonth = month - 11;
  if (startMonth <= 0) {
    startMonth += 12;
    startYear -= 1;
  }
  return {
    start: `${String(startYear).padStart(4, '0')}-${String(startMonth).padStart(2, '0')}`,
    stop: anchor,
  };
}

function App() {
  const [activeView, setActiveView] = useState<AppView>('home');
  const [hasOpenedAsk, setHasOpenedAsk] = useState<boolean>(false);
  const [feedCategory, setFeedCategory] = useState<FeedCategoryFilter>('all');
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  const [sourceType, setSourceType] = useState<SourceType>('all');
  const [datePreset, setDatePreset] = useState<DatePreset>('all');
  const [searchInput, setSearchInput] = useState<string>('');
  const [debouncedQuery, setDebouncedQuery] = useState<string>('');
  const [discountSarcasm, setDiscountSarcasm] = useState<boolean>(false);

  const [factorDimension, setFactorDimension] = useState<FactorDimension>('tag');
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [activeCategory, setActiveCategory] = useState<string | null>(null);
  const [activeEntity, setActiveEntity] = useState<string | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);

  const [entries, setEntries] = useState<EntryItem[]>([]);
  const [entriesTotal, setEntriesTotal] = useState<number>(0);
  const [sourceCounts, setSourceCounts] = useState<Record<EntrySourceType, number> | null>(null);
  const [timeline, setTimeline] = useState<TimelineBucket[]>([]);
  const [factors, setFactors] = useState<FactorsResponse>({ positive: [], negative: [] });
  const [entities, setEntities] = useState<EntitySeries[]>([]);
  const [psychology, setPsychology] = useState<PsychologyResponse>({
    locus_series: [],
    top_emotions: [],
    emotion_series: [],
  });

  const [selectedEntry, setSelectedEntry] = useState<EntryItem | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatusResponse | null>(null);
  const prevPipelineStateRef = useRef<string | null>(null);

  useEffect(() => {
    if (activeView === 'ask') {
      setHasOpenedAsk(true);
    }
  }, [activeView]);

  // Debounce full-text search input (300ms)
  useEffect(() => {
    const handle = window.setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
    }, 300);
    return () => window.clearTimeout(handle);
  }, [searchInput]);

  const refreshMeta = useCallback(() => {
    getMeta()
      .then((res) => {
        setMeta(res);
        setApiError(null);
      })
      .catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : 'Unable to reach pd-jai-api';
        setApiError(msg);
      });
  }, []);

  // Load /api/meta and /api/setup/status once on mount
  useEffect(() => {
    refreshMeta();
    getSetupStatus()
      .then((st) => {
        setSetupStatus(st);
        prevPipelineStateRef.current = st.pipeline.state;
        if (st.needs_setup) {
          setActiveView('setup');
        }
      })
      .catch(() => {
        // Older backend without /api/setup/status stays on Home.
      });
  }, [refreshMeta]);

  // Poll pipeline progress when running outside the Setup tab
  useEffect(() => {
    if (!setupStatus || setupStatus.pipeline.state !== 'running' || activeView === 'setup') {
      return;
    }
    const id = window.setInterval(() => {
      getSetupPipelineStatus()
        .then((res) => {
          setSetupStatus((prev) =>
            prev
              ? {
                  ...prev,
                  needs_setup: res.counts.entries === 0,
                  counts: res.counts,
                  pipeline: res.pipeline,
                }
              : prev,
          );
        })
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(id);
  }, [setupStatus, activeView]);

  // Refresh app metadata when pipeline transitions to completed
  useEffect(() => {
    const currentState = setupStatus?.pipeline.state ?? null;
    if (prevPipelineStateRef.current === 'running' && currentState === 'completed') {
      refreshMeta();
    }
    prevPipelineStateRef.current = currentState;
  }, [setupStatus?.pipeline.state, refreshMeta]);

  const { start: startMonth, stop: stopMonth } = useMemo(
    () => computeDateRange(datePreset, meta?.max_date),
    [datePreset, meta?.max_date],
  );

  // Fetch filtered entries for Archive
  useEffect(() => {
    if (!meta) return;
    let cancelled = false;
    getEntries({
      start: selectedDate ? null : startMonth,
      stop: selectedDate ? null : stopMonth,
      entry_date: selectedDate,
      source_type: sourceType,
      include_undated: selectedDate ? false : sourceType !== 'journal',
      category: activeCategory,
      tag: activeTag,
      entity: activeEntity,
      q: debouncedQuery || null,
      limit: 1000,
    })
      .then((res) => {
        if (!cancelled) {
          setEntries(res.items);
          setEntriesTotal(res.total);
          setSourceCounts(res.source_counts ?? null);
        }
      })
      .catch((err) => console.error(err));
    return () => {
      cancelled = true;
    };
  }, [
    meta,
    startMonth,
    stopMonth,
    selectedDate,
    sourceType,
    activeCategory,
    activeTag,
    activeEntity,
    debouncedQuery,
  ]);

  // Fetch timeline, entities, psychology for Archive deep dive
  useEffect(() => {
    if (!meta) return;
    let cancelled = false;

    getTimeline({
      start: startMonth,
      stop: stopMonth,
      source_type: sourceType,
      bucket: 'month',
      discount_sarcasm: discountSarcasm,
    })
      .then((res) => {
        if (!cancelled) setTimeline(res);
      })
      .catch((err) => console.error(err));

    getEntities({
      start: startMonth,
      stop: stopMonth,
      source_type: sourceType,
      discount_sarcasm: discountSarcasm,
    })
      .then((res) => {
        if (!cancelled) setEntities(res);
      })
      .catch((err) => console.error(err));

    getPsychology({
      start: startMonth,
      stop: stopMonth,
      source_type: sourceType,
      bucket: 'quarter',
    })
      .then((res) => {
        if (!cancelled) setPsychology(res);
      })
      .catch((err) => console.error(err));

    return () => {
      cancelled = true;
    };
  }, [meta, startMonth, stopMonth, sourceType, discountSarcasm]);

  // Fetch factors whenever dimension, range, or active filters change
  useEffect(() => {
    if (!meta) return;
    let cancelled = false;
    const isUndatedSource = sourceType === 'book' || sourceType === 'reflection';
    getFactors({
      start: selectedDate || isUndatedSource ? null : startMonth,
      stop: selectedDate || isUndatedSource ? null : stopMonth,
      entry_date: selectedDate,
      source_type: sourceType,
      dimension: factorDimension,
      discount_sarcasm: discountSarcasm,
      q: debouncedQuery || null,
      category: activeCategory,
      tag: activeTag,
      entity: activeEntity,
    })
      .then((res) => {
        if (!cancelled) setFactors(res);
      })
      .catch((err) => console.error(err));
    return () => {
      cancelled = true;
    };
  }, [
    meta,
    startMonth,
    stopMonth,
    selectedDate,
    sourceType,
    factorDimension,
    discountSarcasm,
    debouncedQuery,
    activeCategory,
    activeTag,
    activeEntity,
  ]);

  const handleRandomEntry = useCallback(() => {
    getRandomEntry(activeView === 'archive' ? sourceType : 'all')
      .then((entry) => setSelectedEntry(entry))
      .catch((err) => console.error(err));
  }, [activeView, sourceType]);

  // Spacebar shortcut when no form input is focused
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (
          tag === 'INPUT' ||
          tag === 'TEXTAREA' ||
          tag === 'SELECT' ||
          tag === 'BUTTON' ||
          target.isContentEditable
        ) {
          return;
        }
      }
      e.preventDefault();
      handleRandomEntry();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleRandomEntry]);

  const applyHighlightPatch = useCallback(
    (highlightId: number, patch: { boost_count: number; muted: number }) => {
      setEntries((prev) =>
        prev.map((entry) => ({
          ...entry,
          highlights: entry.highlights.map((hl) =>
            hl.id === highlightId ? { ...hl, ...patch } : hl,
          ),
        })),
      );
      setSelectedEntry((prev) =>
        prev
          ? {
              ...prev,
              highlights: prev.highlights.map((hl) =>
                hl.id === highlightId ? { ...hl, ...patch } : hl,
              ),
            }
          : null,
      );
    },
    [],
  );

  const handleKeepHighlight = useCallback(
    (highlightId: number) => {
      keepHighlight(highlightId)
        .then((res) =>
          applyHighlightPatch(highlightId, {
            boost_count: res.boost_count,
            muted: res.muted,
          }),
        )
        .catch((err) => console.error(err));
    },
    [applyHighlightPatch],
  );

  const handleMuteHighlight = useCallback(
    (highlightId: number) => {
      muteHighlight(highlightId)
        .then((res) =>
          applyHighlightPatch(highlightId, {
            boost_count: res.boost_count,
            muted: res.muted,
          }),
        )
        .catch((err) => console.error(err));
    },
    [applyHighlightPatch],
  );

  const handleSelectFactor = (name: string) => {
    if (factorDimension === 'category') {
      setActiveCategory((prev) => (prev === name ? null : name));
    } else if (factorDimension === 'tag') {
      setActiveTag((prev) => (prev === name ? null : name));
    }
  };

  const handleOpenEntryId = useCallback(
    (entryId: number) => {
      const existing = entries.find((e) => e.id === entryId);
      if (existing) {
        setSelectedEntry(existing);
        return;
      }
      getEntry(entryId)
        .then((entry) => setSelectedEntry(entry))
        .catch((err) => console.error(err));
    },
    [entries],
  );

  const handleBrowseSource = useCallback((source: EntrySourceType) => {
    setSourceType(source);
    setDatePreset('all');
    setSelectedDate(null);
    setActiveTag(null);
    setActiveCategory(null);
    setActiveEntity(null);
    setActiveView('archive');
  }, []);

  const handleJumpToEntity = useCallback((entity: string) => {
    setSourceType('all');
    setDatePreset('all');
    setSelectedDate(null);
    setActiveTag(null);
    setActiveCategory(null);
    setSearchInput('');
    setDebouncedQuery('');
    setActiveEntity(entity);
    setActiveView('archive');
  }, []);

  const handleSearchEntity = useCallback((entity: string) => {
    const trimmed = entity.trim();
    setActiveEntity(null);
    setSelectedDate(null);
    setSearchInput(trimmed);
    setDebouncedQuery(trimmed);
    setActiveView('archive');
  }, []);

  const handleJumpToTag = useCallback((tag: string) => {
    setSourceType('all');
    setDatePreset('all');
    setSelectedDate(null);
    setActiveEntity(null);
    setActiveCategory(null);
    setSearchInput('');
    setDebouncedQuery('');
    setActiveTag(tag);
    setActiveView('archive');
  }, []);

  const handleToggleDate = useCallback((isoDate: string) => {
    setSelectedDate((prev) => (prev === isoDate ? null : isoDate));
  }, []);

  const handleDatePresetChange = useCallback((preset: DatePreset) => {
    setSelectedDate(null);
    setDatePreset(preset);
  }, []);

  const handleOpenFeed = useCallback((cat: FeedCategoryFilter) => {
    setFeedCategory(cat);
    setActiveView('feed');
  }, []);

  const handleClearAllFilters = () => {
    setActiveTag(null);
    setActiveCategory(null);
    setActiveEntity(null);
    setSelectedDate(null);
    setSearchInput('');
    setDebouncedQuery('');
  };

  return (
    <Box
      sx={{
        minHeight: '100vh',
        background: TOKENS.canvasGradient,
        backgroundAttachment: 'fixed',
      }}
    >
      <JaiAppBar
        activeView={activeView}
        onViewChange={setActiveView}
        onJumpToSource={handleBrowseSource}
        searchQuery={searchInput}
        onSearchQueryChange={setSearchInput}
        discountSarcasm={discountSarcasm}
        onDiscountSarcasmChange={setDiscountSarcasm}
        onRandomEntry={handleRandomEntry}
      />

      {setupStatus?.pipeline.state === 'running' && activeView !== 'setup' && (
        <Box
          sx={{
            bgcolor: TOKENS.accentPrimarySoft,
            borderBottom: `1px solid ${TOKENS.borderHairline}`,
            px: { xs: 2, md: 3 },
            py: 0.75,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 1.5,
            fontSize: '0.82rem',
            color: TOKENS.accentNavy,
          }}
        >
          <span>
            Pipeline running: <strong>{setupStatus.pipeline.current_stage ?? 'starting'}</strong> (
            {setupStatus.pipeline.progress.completed}/{setupStatus.pipeline.progress.total}
            {setupStatus.pipeline.progress.eta_seconds !== null
              ? ` · ETA ${Math.round(setupStatus.pipeline.progress.eta_seconds)}s`
              : ''}
            )
          </span>
          <Button
            size="small"
            variant="text"
            onClick={() => setActiveView('setup')}
            sx={{ py: 0, px: 0.75, fontSize: '0.8rem', fontWeight: 600 }}
          >
            View Progress
          </Button>
        </Box>
      )}

      <Box
        component="main"
        sx={{
          maxWidth: 1240,
          mx: 'auto',
          px: { xs: 2, md: 3 },
          pt: { xs: 3, md: 3.5 },
          pb: 8,
        }}
      >
        {apiError && (
          <Alert
            severity="warning"
            variant="outlined"
            sx={{ mb: 3, borderRadius: '14px', bgcolor: '#FFFBEB', borderColor: '#FDE68A' }}
          >
            Could not connect to <code>pd-jai-api</code> ({apiError}). Start the backend with{' '}
            <code>uv run pd-jai-api</code> inside <code>jai-vault/</code>.
          </Alert>
        )}

        {activeView === 'home' && (
          <HomeView
            meta={meta}
            discountSarcasm={discountSarcasm}
            onOpenEntryId={handleOpenEntryId}
            onBrowseSource={handleBrowseSource}
            onOpenFeed={handleOpenFeed}
            onHighlightMutated={applyHighlightPatch}
          />
        )}

        {activeView === 'feed' && (
          <FeedView
            category={feedCategory}
            onCategoryChange={setFeedCategory}
            discountSarcasm={discountSarcasm}
            onDisableSarcasm={() => setDiscountSarcasm(false)}
            onOpenEntryId={handleOpenEntryId}
            onHighlightMutated={applyHighlightPatch}
            drawerOpen={Boolean(selectedEntry)}
          />
        )}

        {activeView === 'archive' && (
          <ArchiveView
            meta={meta}
            sourceCounts={sourceCounts}
            sourceType={sourceType}
            onSourceTypeChange={setSourceType}
            datePreset={datePreset}
            onDatePresetChange={handleDatePresetChange}
            selectedDate={selectedDate}
            onToggleDate={handleToggleDate}
            onClearDate={() => setSelectedDate(null)}
            factorDimension={factorDimension}
            onFactorDimensionChange={setFactorDimension}
            factors={factors}
            activeTag={activeTag}
            activeCategory={activeCategory}
            activeEntity={activeEntity}
            searchQuery={debouncedQuery}
            onSelectFactor={handleSelectFactor}
            onClearTag={() => setActiveTag(null)}
            onClearCategory={() => setActiveCategory(null)}
            onClearEntity={() => setActiveEntity(null)}
            onClearSearch={() => {
              setSearchInput('');
              setDebouncedQuery('');
            }}
            onClearAllFilters={handleClearAllFilters}
            entries={entries}
            entriesTotal={entriesTotal}
            timeline={timeline}
            entities={entities}
            psychology={psychology}
            onSelectEntry={setSelectedEntry}
            onOpenEntryId={handleOpenEntryId}
            onSelectTag={(t) => setActiveTag((prev) => (prev === t ? null : t))}
            onSelectEntity={(ent) => setActiveEntity((prev) => (prev === ent ? null : ent))}
            onSearchEntity={handleSearchEntity}
          />
        )}

        {activeView === 'insights' && (
          <InsightsView
            onOpenEntryId={handleOpenEntryId}
            onJumpToEntity={handleJumpToEntity}
            onJumpToTag={handleJumpToTag}
          />
        )}

        {(hasOpenedAsk || activeView === 'ask') && (
          <Box sx={{ display: activeView === 'ask' ? 'block' : 'none' }}>
            <AskView
              meta={meta}
              discountSarcasm={discountSarcasm}
              onOpenEntryId={handleOpenEntryId}
            />
          </Box>
        )}

        {activeView === 'setup' && (
          <SetupWizardView
            setupStatus={setupStatus}
            onStatusUpdated={setSetupStatus}
            onOpenVault={() => {
              refreshMeta();
              setActiveView('home');
            }}
          />
        )}
      </Box>

      <EntryReaderDrawer
        entry={selectedEntry}
        onClose={() => setSelectedEntry(null)}
        onKeepHighlight={handleKeepHighlight}
        onMuteHighlight={handleMuteHighlight}
      />
    </Box>
  );
}

export default App;
