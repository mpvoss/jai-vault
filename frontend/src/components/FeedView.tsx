import { useCallback, useEffect, useRef, useState } from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import FavoriteBorderIcon from '@mui/icons-material/FavoriteBorder';
import FavoriteIcon from '@mui/icons-material/Favorite';
import RefreshIcon from '@mui/icons-material/Refresh';
import { getFeed, postFeedback } from '../api';
import type { FeedCategoryFilter, FeedItem, HighlightCategory } from '../models';
import { CATEGORY_META, CATEGORY_ORDER, SOURCE_PILL_TOKENS, TOKENS } from '../theme';
import SourceBadge from './SourceBadge';

interface FeedViewProps {
  category: FeedCategoryFilter;
  onCategoryChange: (cat: FeedCategoryFilter) => void;
  discountSarcasm: boolean;
  onDisableSarcasm: () => void;
  onOpenEntryId: (entryId: number) => void;
  onHighlightMutated: (highlightId: number, patch: { boost_count: number; muted: number }) => void;
  drawerOpen?: boolean;
}

const PAGE_SIZE = 10;

function randomSeed(): number {
  return Math.floor(Math.random() * 2_000_000_000) + 1;
}

export default function FeedView({
  category,
  onCategoryChange,
  discountSarcasm,
  onDisableSarcasm,
  onOpenEntryId,
  onHighlightMutated,
  drawerOpen = false,
}: FeedViewProps) {
  const [seed, setSeed] = useState<number>(() => randomSeed());
  const [items, setItems] = useState<FeedItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [hasMore, setHasMore] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [focusedIndex, setFocusedIndex] = useState<number | null>(null);

  const sessionTsRef = useRef<string | null>(null);
  const offsetRef = useRef<number>(0);
  const loadingMoreRef = useRef<boolean>(false);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const cardRefs = useRef<Map<number, HTMLDivElement>>(new Map());

  // Initial load whenever seed, category, or discountSarcasm changes
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFocusedIndex(null);
    sessionTsRef.current = null;
    offsetRef.current = 0;

    getFeed({
      seed,
      offset: 0,
      limit: PAGE_SIZE,
      category: category === 'all' ? null : category,
      min_score: 3,
      discount_sarcasm: discountSarcasm,
      exclude_seen: true,
    })
      .then((res) => {
        if (cancelled) return;
        setItems(res.items);
        setTotal(res.total);
        setHasMore(res.has_more);
        sessionTsRef.current = res.session_ts;
        offsetRef.current = res.items.length;
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [seed, category, discountSarcasm]);

  const handleLoadMore = useCallback(() => {
    if (loading || loadingMoreRef.current || !hasMore) return;
    loadingMoreRef.current = true;
    setLoadingMore(true);

    getFeed({
      seed,
      offset: offsetRef.current,
      limit: PAGE_SIZE,
      category: category === 'all' ? null : category,
      min_score: 3,
      discount_sarcasm: discountSarcasm,
      exclude_seen: true,
      session_ts: sessionTsRef.current,
    })
      .then((res) => {
        setItems((prev) => {
          const existingIds = new Set(prev.map((p) => p.highlight_id));
          const deduped = res.items.filter((it) => !existingIds.has(it.highlight_id));
          return [...prev, ...deduped];
        });
        setTotal(res.total);
        setHasMore(res.has_more);
        offsetRef.current += res.items.length;
      })
      .catch((err) => console.error(err))
      .finally(() => {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      });
  }, [loading, hasMore, seed, category, discountSarcasm]);

  // IntersectionObserver for endless scroll
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore || loading) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          handleLoadMore();
        }
      },
      { rootMargin: '260px' },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasMore, loading, handleLoadMore]);

  const handleReseed = () => {
    setSeed(randomSeed());
  };

  const handleToggleLike = useCallback(
    (item: FeedItem) => {
      const action = item.liked ? 'unlike' : 'like';
      postFeedback(item.highlight_id, action)
        .then((res) => {
          setItems((prev) =>
            prev.map((it) =>
              it.highlight_id === item.highlight_id
                ? { ...it, liked: res.liked, boost_count: res.boost_count }
                : it,
            ),
          );
          onHighlightMutated(item.highlight_id, {
            boost_count: res.boost_count,
            muted: res.muted,
          });
        })
        .catch((err) => console.error(err));
    },
    [onHighlightMutated],
  );

  const handleMarkSeen = useCallback((item: FeedItem) => {
    if (item.seen) return;
    postFeedback(item.highlight_id, 'seen')
      .then(() => {
        setItems((prev) =>
          prev.map((it) =>
            it.highlight_id === item.highlight_id ? { ...it, seen: true } : it,
          ),
        );
      })
      .catch((err) => console.error(err));
  }, []);

  const scrollCardIntoView = useCallback((index: number, list: FeedItem[]) => {
    const targetItem = list[index];
    if (!targetItem) return;
    const node = cardRefs.current.get(targetItem.highlight_id);
    node?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, []);

  // Keyboard shortcuts for fast triage: j/k focus, l like/unlike, s seen, Enter open drawer
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (drawerOpen || loading || items.length === 0) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }

      if (e.key === 'j') {
        e.preventDefault();
        if (document.activeElement instanceof HTMLElement && document.activeElement.tagName === 'BUTTON') {
          document.activeElement.blur();
        }
        const nextIdx = focusedIndex === null ? 0 : Math.min(items.length - 1, focusedIndex + 1);
        setFocusedIndex(nextIdx);
        scrollCardIntoView(nextIdx, items);
        if (hasMore && nextIdx >= items.length - 2) {
          handleLoadMore();
        }
        return;
      }

      if (e.key === 'k') {
        e.preventDefault();
        if (document.activeElement instanceof HTMLElement && document.activeElement.tagName === 'BUTTON') {
          document.activeElement.blur();
        }
        const prevIdx = focusedIndex === null ? 0 : Math.max(0, focusedIndex - 1);
        setFocusedIndex(prevIdx);
        scrollCardIntoView(prevIdx, items);
        return;
      }

      if (focusedIndex === null || !items[focusedIndex]) return;
      const focusedItem = items[focusedIndex];

      if (e.key === 'l') {
        e.preventDefault();
        handleToggleLike(focusedItem);
        return;
      }

      if (e.key === 's') {
        e.preventDefault();
        handleMarkSeen(focusedItem);
        return;
      }

      if (
        e.key === 'Enter' &&
        (!target || (target.tagName !== 'BUTTON' && target.tagName !== 'A'))
      ) {
        e.preventDefault();
        onOpenEntryId(focusedItem.entry_id);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    drawerOpen,
    loading,
    items,
    focusedIndex,
    hasMore,
    handleLoadMore,
    handleToggleLike,
    handleMarkSeen,
    onOpenEntryId,
    scrollCardIntoView,
  ]);

  return (
    <Box sx={{ maxWidth: 1024, mx: 'auto' }}>
      {/* Top Controls Bar */}
      <Paper variant="outlined" sx={{ p: 2, mb: 2.5 }}>
        <Stack
          direction="row"
          alignItems="center"
          justifyContent="space-between"
          flexWrap="wrap"
          spacing={1.25}
          sx={{ mb: 1.5 }}
        >
          <Box>
            <Typography variant="h6" sx={{ fontSize: '1.14rem', lineHeight: 1.2 }}>
              Endless Feed
            </Typography>
            <Typography
              sx={{
                fontSize: '0.76rem',
                color: TOKENS.textMuted,
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              {loading ? 'Shuffling highlights…' : `${total.toLocaleString()} unseen highlights`}
            </Typography>
          </Box>

          <Stack direction="row" spacing={1.5} alignItems="center">
            <Typography
              sx={{
                display: { xs: 'none', md: 'inline' },
                fontFamily: TOKENS.fontMono,
                fontSize: '0.7rem',
                color: TOKENS.textMuted,
              }}
            >
              j/k focus · l like · s seen · ↵ read
            </Typography>
            <Button
              size="small"
              variant="outlined"
              title={`Seed #${seed}`}
              startIcon={<RefreshIcon sx={{ fontSize: 15 }} />}
              onClick={handleReseed}
              sx={{
                bgcolor: '#FFFFFF',
                fontSize: '0.79rem',
                px: 1.4,
                py: 0.45,
              }}
            >
              Reseed
            </Button>
          </Stack>
        </Stack>

        {/* Category Filter Pills */}
        <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap>
          <Button
            size="small"
            onClick={() => onCategoryChange('all')}
            sx={{
              borderRadius: '999px',
              px: 1.4,
              py: 0.32,
              fontSize: '0.78rem',
              fontWeight: 600,
              bgcolor: category === 'all' ? TOKENS.accentPrimary : 'rgba(255, 255, 255, 0.7)',
              color: category === 'all' ? '#FFFFFF' : TOKENS.textSecondary,
              border: `1px solid ${category === 'all' ? TOKENS.accentPrimary : TOKENS.borderHairline}`,
              '&:hover': {
                bgcolor: category === 'all' ? TOKENS.accentPrimary : '#FFFFFF',
              },
            }}
          >
            All
          </Button>

          {CATEGORY_ORDER.map((cat: HighlightCategory) => {
            const meta = CATEGORY_META[cat];
            const active = category === cat;
            return (
              <Button
                key={cat}
                size="small"
                onClick={() => onCategoryChange(cat)}
                sx={{
                  borderRadius: '999px',
                  px: 1.35,
                  py: 0.32,
                  fontSize: '0.78rem',
                  fontWeight: 600,
                  bgcolor: active ? meta.bg : 'rgba(255, 255, 255, 0.7)',
                  color: active ? meta.fg : TOKENS.textSecondary,
                  border: `1px solid ${active ? meta.fg : TOKENS.borderHairline}`,
                  '&:hover': {
                    bgcolor: meta.bg,
                    color: meta.fg,
                  },
                }}
              >
                {meta.label}
              </Button>
            );
          })}
        </Stack>
      </Paper>

      {/* Stream Body */}
      {loading ? (
        <Paper variant="outlined" sx={{ p: 5, textAlign: 'center' }}>
          <Typography sx={{ fontSize: '0.88rem', color: TOKENS.textMuted }}>
            Loading highlight stream…
          </Typography>
        </Paper>
      ) : items.length === 0 ? (
        <Paper variant="outlined" sx={{ p: 4.5, textAlign: 'center' }}>
          {discountSarcasm ? (
            <>
              <Typography sx={{ fontSize: '0.96rem', fontWeight: 600, color: TOKENS.textPrimary, mb: 0.6 }}>
                No highlights matched with &ldquo;Discount sarcasm&rdquo; enabled
              </Typography>
              <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textSecondary, mb: 2.25 }}>
                {category === 'funny'
                  ? 'Most humor & wry quotes carry the sarcasm flag and are hidden while Discount sarcasm is turned on.'
                  : 'Try turning off Discount sarcasm, resetting the category filter, or reseeding.'}
              </Typography>
              <Stack direction="row" spacing={1.25} justifyContent="center" flexWrap="wrap" useFlexGap>
                <Button
                  size="small"
                  variant="contained"
                  onClick={onDisableSarcasm}
                  sx={{ bgcolor: TOKENS.accentPrimary }}
                >
                  Turn off Discount sarcasm
                </Button>
                {category !== 'all' && (
                  <Button
                    size="small"
                    variant="outlined"
                    onClick={() => onCategoryChange('all')}
                    sx={{ bgcolor: '#FFFFFF' }}
                  >
                    Reset filter
                  </Button>
                )}
              </Stack>
            </>
          ) : (
            <>
              <Typography sx={{ fontSize: '0.95rem', fontWeight: 600, color: TOKENS.textPrimary, mb: 0.5 }}>
                No unseen highlights in this category
              </Typography>
              <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted, mb: 2 }}>
                All matching highlights may be within their 90-day seen cooldown, or{' '}
                <code>pd-preprocess</code> is still extracting this category.
              </Typography>
              {category !== 'all' && (
                <Button
                  size="small"
                  variant="outlined"
                  onClick={() => onCategoryChange('all')}
                  sx={{ bgcolor: '#FFFFFF' }}
                >
                  Reset filter
                </Button>
              )}
            </>
          )}
        </Paper>
      ) : (
        <>
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', lg: 'repeat(2, minmax(0, 1fr))' },
              gap: 2,
              alignItems: 'start',
            }}
          >
            {items.map((item, idx) => {
              const srcToken = SOURCE_PILL_TOKENS[item.source];
              const catToken = CATEGORY_META[item.category];
              const isFocused = focusedIndex === idx;
              const isSarcastic = item.sarcasm_flag === true || item.sarcasm_flag === 1;
              const telemetryParts: string[] = [];
              if (item.telemetry.words !== null) {
                telemetryParts.push(`${item.telemetry.words.toLocaleString()}w`);
              }
              if (item.telemetry.i_ratio) {
                telemetryParts.push(`I ${item.telemetry.i_ratio}`);
              }

              return (
                <Paper
                  key={item.highlight_id}
                  ref={(node: HTMLDivElement | null) => {
                    if (node) {
                      cardRefs.current.set(item.highlight_id, node);
                    } else {
                      cardRefs.current.delete(item.highlight_id);
                    }
                  }}
                  variant="outlined"
                  onClick={() => setFocusedIndex(idx)}
                  sx={{
                    overflow: 'hidden',
                    opacity: item.seen ? 0.55 : 1,
                    borderColor: isFocused ? TOKENS.accentPrimary : TOKENS.borderHairline,
                    boxShadow: isFocused
                      ? '0 0 0 2px rgba(11, 74, 119, 0.24), 0 8px 24px -8px rgba(11, 37, 69, 0.14)'
                      : undefined,
                    transition:
                      'opacity 0.2s ease, transform 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease',
                  }}
                >
                  {/* Source Gradient Accent Bar */}
                  <Box sx={{ height: 3, background: srcToken.gradient }} />

                  <Box sx={{ p: { xs: 2.25, sm: 2.5 }, background: srcToken.wash }}>
                    {/* Card Meta Header */}
                    <Stack
                      direction="row"
                      alignItems="center"
                      justifyContent="space-between"
                      flexWrap="wrap"
                      spacing={1}
                      sx={{ mb: 1.5 }}
                    >
                      <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap>
                        <SourceBadge source={item.source} />
                        <Box
                          component="span"
                          sx={{
                            fontSize: '0.72rem',
                            fontWeight: 600,
                            px: 1.05,
                            py: 0.25,
                            borderRadius: '999px',
                            bgcolor: catToken.bg,
                            color: catToken.fg,
                          }}
                        >
                          {catToken.label}
                        </Box>
                        {isSarcastic && (
                          <Box
                            component="span"
                            title="Flagged as dry humor, irony, or sarcasm"
                            sx={{
                              fontSize: '0.68rem',
                              fontWeight: 600,
                              px: 0.85,
                              py: 0.2,
                              borderRadius: '999px',
                              bgcolor: 'rgba(120, 113, 108, 0.10)',
                              color: TOKENS.textMuted,
                              border: `1px solid ${TOKENS.borderHairline}`,
                              letterSpacing: '0.02em',
                            }}
                          >
                            sarcasm
                          </Box>
                        )}
                      </Stack>

                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.74rem',
                          color: TOKENS.textMuted,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        {item.date ?? 'Undated'} · {item.score}/5
                      </Typography>
                    </Stack>

                    {/* Verbatim Quote */}
                    <Typography
                      sx={{
                        fontFamily: TOKENS.fontSerif,
                        fontSize: '1.05rem',
                        lineHeight: 1.6,
                        color: TOKENS.textPrimary,
                        mb: item.why_notable ? 1 : 1.5,
                      }}
                    >
                      &ldquo;{item.quote}&rdquo;
                    </Typography>

                    {item.why_notable && (
                      <Typography sx={{ fontSize: '0.8rem', color: TOKENS.textSecondary, mb: 1.5 }}>
                        {item.why_notable}
                      </Typography>
                    )}

                    {/* Parent Entry Title + Inline Telemetry */}
                    <Stack
                      direction="row"
                      spacing={1}
                      alignItems="center"
                      flexWrap="wrap"
                      useFlexGap
                      sx={{ mb: 1.75 }}
                    >
                      {item.title && (
                        <Typography sx={{ fontSize: '0.79rem', fontWeight: 500, color: TOKENS.textSecondary }}>
                          {item.title}
                        </Typography>
                      )}
                      {telemetryParts.length > 0 && (
                        <Box
                          component="span"
                          sx={{
                            fontFamily: TOKENS.fontMono,
                            fontSize: '0.71rem',
                            color: TOKENS.textMuted,
                            bgcolor: 'rgba(255, 255, 255, 0.78)',
                            border: `1px solid ${TOKENS.borderHairline}`,
                            borderRadius: '999px',
                            px: 0.9,
                            py: 0.16,
                            fontVariantNumeric: 'tabular-nums',
                          }}
                        >
                          {telemetryParts.join(' · ')}
                        </Box>
                      )}
                    </Stack>

                    {/* Actions Footer */}
                    <Stack
                      direction="row"
                      alignItems="center"
                      justifyContent="space-between"
                      flexWrap="wrap"
                      spacing={1}
                      sx={{
                        pt: 1.35,
                        borderTop: `1px solid ${TOKENS.borderHairline}`,
                      }}
                    >
                      <Stack direction="row" spacing={0.75} alignItems="center">
                        <Button
                          size="small"
                          onClick={(e) => {
                            e.stopPropagation();
                            setFocusedIndex(idx);
                            handleToggleLike(item);
                          }}
                          startIcon={
                            item.liked ? (
                              <FavoriteIcon sx={{ fontSize: 15 }} />
                            ) : (
                              <FavoriteBorderIcon sx={{ fontSize: 15 }} />
                            )
                          }
                          sx={{
                            fontSize: '0.78rem',
                            px: 1.25,
                            py: 0.35,
                            color: item.liked ? TOKENS.positive : TOKENS.textSecondary,
                            bgcolor: item.liked ? TOKENS.positiveSoft : 'rgba(255, 255, 255, 0.65)',
                            border: `1px solid ${item.liked ? '#B7D9C6' : TOKENS.borderHairline}`,
                            '&:hover': {
                              bgcolor: TOKENS.positiveSoft,
                              color: TOKENS.positive,
                            },
                          }}
                        >
                          {item.liked ? 'Saved' : 'Like'}
                          {(item.boost_count ?? 0) > 1 ? ` · ${item.boost_count}` : ''}
                        </Button>

                        <Button
                          size="small"
                          disabled={item.seen}
                          onClick={(e) => {
                            e.stopPropagation();
                            setFocusedIndex(idx);
                            handleMarkSeen(item);
                          }}
                          startIcon={<CheckCircleOutlineIcon sx={{ fontSize: 15 }} />}
                          sx={{
                            fontSize: '0.78rem',
                            px: 1.25,
                            py: 0.35,
                            color: item.seen ? TOKENS.textMuted : TOKENS.textSecondary,
                            bgcolor: 'rgba(255, 255, 255, 0.65)',
                            border: `1px solid ${TOKENS.borderHairline}`,
                            '&:hover': {
                              bgcolor: '#FFFFFF',
                              color: TOKENS.textPrimary,
                            },
                          }}
                        >
                          {item.seen ? 'Seen' : 'Mark seen'}
                        </Button>
                      </Stack>

                      <Button
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          setFocusedIndex(idx);
                          onOpenEntryId(item.entry_id);
                        }}
                        sx={{
                          fontSize: '0.79rem',
                          fontWeight: 600,
                          color: TOKENS.accentPrimary,
                          px: 1,
                          py: 0.35,
                        }}
                      >
                        Read full entry &rarr;
                      </Button>
                    </Stack>
                  </Box>
                </Paper>
              );
            })}
          </Box>

          {/* Sentinel + Explicit Load More Fallback */}
          <Box ref={sentinelRef} sx={{ pt: 2.5, pb: 2, textAlign: 'center' }}>
            {hasMore ? (
              <Button
                variant="outlined"
                disabled={loadingMore}
                onClick={handleLoadMore}
                sx={{
                  bgcolor: '#FFFFFF',
                  px: 3,
                  py: 0.85,
                  fontSize: '0.84rem',
                }}
              >
                {loadingMore ? 'Loading more…' : 'Load more entries'}
              </Button>
            ) : (
              <Typography sx={{ fontSize: '0.78rem', color: TOKENS.textMuted }}>
                End of stream · Click Reseed above for a fresh shuffle
              </Typography>
            )}
          </Box>
        </>
      )}
    </Box>
  );
}
