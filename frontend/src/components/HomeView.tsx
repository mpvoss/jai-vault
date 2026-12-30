import { useEffect, useMemo, useState } from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Paper from '@mui/material/Paper';
import Skeleton from '@mui/material/Skeleton';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import FavoriteBorderIcon from '@mui/icons-material/FavoriteBorder';
import FavoriteIcon from '@mui/icons-material/Favorite';
import ShuffleIcon from '@mui/icons-material/Shuffle';
import {
  getFeed,
  getOpenLoops,
  getResurfacedHighlights,
  getTimeline,
  postFeedback,
} from '../api';
import type {
  EntrySourceType,
  FeedCategoryFilter,
  FeedItem,
  HighlightCategory,
  MetaResponse,
  OpenLoopItem,
  ResurfacedHighlightItem,
  TimelineBucket,
} from '../models';
import {
  CATEGORY_META,
  SOURCE_ORDER,
  SOURCE_PILL_TOKENS,
  TOKENS,
} from '../theme';
import SourceBadge from './SourceBadge';

type SparkRange = '30d' | '1y' | 'all';

const PREVIEW_CATEGORIES: HighlightCategory[] = ['insight', 'pattern', 'goal', 'funny'];
const CROSS_SOURCES = new Set<EntrySourceType>(['therapy', 'reflection', 'book']);

interface DigestCard {
  slotLabel: string;
  slotTone: 'otd' | 'insight' | 'cross';
  highlight_id: number;
  entry_id: number;
  source: EntrySourceType;
  date: string | null;
  quote: string;
  category: string;
  score: number;
  liked: boolean;
  seen: boolean;
  isOnThisDay: boolean;
}

const SLOT_BADGE_STYLES: Record<DigestCard['slotTone'], { bg: string; fg: string }> = {
  otd: { bg: '#FEF3C7', fg: '#92400E' },
  insight: { bg: '#E0F2FE', fg: '#0B4A77' },
  cross: { bg: '#F3E8FF', fg: '#6B21A8' },
};

function fromResurfaced(
  item: ResurfacedHighlightItem,
  slotLabel: string,
  slotTone: DigestCard['slotTone'],
): DigestCard {
  return {
    slotLabel,
    slotTone,
    highlight_id: item.highlight_id,
    entry_id: item.entry_id,
    source: item.source_type,
    date: item.entry_date,
    quote: item.quote,
    category: item.category,
    score: item.score,
    liked: item.boost_count > 0,
    seen: false,
    isOnThisDay: item.is_on_this_day,
  };
}

function fromFeedItem(
  item: FeedItem,
  slotLabel: string,
  slotTone: DigestCard['slotTone'],
): DigestCard {
  return {
    slotLabel,
    slotTone,
    highlight_id: item.highlight_id,
    entry_id: item.entry_id,
    source: item.source,
    date: item.date,
    quote: item.quote,
    category: item.category,
    score: item.score,
    liked: item.liked,
    seen: item.seen,
    isOnThisDay: false,
  };
}

interface HomeViewProps {
  meta: MetaResponse | null;
  discountSarcasm: boolean;
  onOpenEntryId: (entryId: number) => void;
  onBrowseSource: (source: EntrySourceType) => void;
  onOpenFeed: (category: FeedCategoryFilter) => void;
  onHighlightMutated: (highlightId: number, patch: { boost_count: number; muted: number }) => void;
}

function computeSparkWindow(
  range: SparkRange,
  maxDate: string | null | undefined,
): { start: string | null; stop: string | null; bucket: 'entry' | 'month' } {
  if (range === 'all') {
    return { start: null, stop: null, bucket: 'month' };
  }
  const anchorIso =
    maxDate && /^\d{4}-\d{2}-\d{2}$/.test(maxDate)
      ? maxDate
      : new Date().toISOString().slice(0, 10);

  if (range === '30d') {
    const dt = new Date(`${anchorIso}T00:00:00Z`);
    dt.setUTCDate(dt.getUTCDate() - 30);
    const startIso = dt.toISOString().slice(0, 10);
    return { start: startIso, stop: anchorIso, bucket: 'entry' };
  }

  // 1y monthly window
  const year = Number(anchorIso.slice(0, 4));
  const month = Number(anchorIso.slice(5, 7));
  let startYear = year;
  let startMonth = month - 11;
  if (startMonth <= 0) {
    startMonth += 12;
    startYear -= 1;
  }
  return {
    start: `${String(startYear).padStart(4, '0')}-${String(startMonth).padStart(2, '0')}`,
    stop: anchorIso.slice(0, 7),
    bucket: 'month',
  };
}

function ValenceEnergyInlineSvg({ points }: { points: TimelineBucket[] }) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const w = 620;
  const h = 195;
  const padL = 34;
  const padR = 16;
  const padT = 18;
  const padB = 26;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const midY = padT + plotH / 2;

  const toX = (i: number) =>
    points.length === 1 ? padL + plotW / 2 : padL + (i / (points.length - 1)) * plotW;

  // Net valence on [-10, +10]
  const toValY = (net10: number) => {
    const clamped = Math.max(-10, Math.min(10, net10));
    return midY - (clamped / 10) * (plotH / 2);
  };

  // Energy [1..5] mapped onto plotH
  const toEnergyY = (energy: number) => {
    const clamped = Math.max(1, Math.min(5, energy));
    return padT + plotH - ((clamped - 1) / 4) * plotH;
  };

  const valCoords = points.map((b, i) => ({
    x: toX(i),
    y: toValY(b.positive_score_10 + b.negative_score_10),
    net: b.positive_score_10 + b.negative_score_10,
  }));

  const valLine = valCoords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
  const valArea =
    valCoords.length > 1
      ? `${valCoords[0].x.toFixed(1)},${midY.toFixed(1)} ${valLine} ${valCoords[
          valCoords.length - 1
        ].x.toFixed(1)},${midY.toFixed(1)}`
      : '';

  const energyCoords = points
    .map((b, i) => (b.mean_energy !== null ? { x: toX(i), y: toEnergyY(b.mean_energy) } : null))
    .filter((c): c is { x: number; y: number } => c !== null);
  const energyLine = energyCoords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');

  const activeIdx = hoverIdx !== null && hoverIdx < points.length ? hoverIdx : points.length - 1;
  const activeBucket = points[activeIdx];
  const activeCoord = valCoords[activeIdx];

  return (
    <Box>
      {activeBucket && (
        <Stack
          direction="row"
          spacing={1.5}
          alignItems="baseline"
          flexWrap="wrap"
          useFlexGap
          sx={{
            mb: 1,
            px: 1.25,
            py: 0.65,
            borderRadius: '10px',
            bgcolor: 'rgba(244, 242, 236, 0.7)',
            fontSize: '0.76rem',
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          <Typography sx={{ fontSize: '0.78rem', fontWeight: 700, color: TOKENS.textPrimary }}>
            {activeBucket.period}
          </Typography>
          <Typography sx={{ fontSize: '0.75rem', color: TOKENS.positive, fontWeight: 600 }}>
            +{activeBucket.positive_score_10.toFixed(1)} pos
          </Typography>
          <Typography sx={{ fontSize: '0.75rem', color: TOKENS.negative, fontWeight: 600 }}>
            {activeBucket.negative_score_10.toFixed(1)} neg
          </Typography>
          {activeBucket.mean_energy !== null && (
            <Typography sx={{ fontSize: '0.75rem', color: TOKENS.accentPrimary, fontWeight: 600 }}>
              Energy {activeBucket.mean_energy.toFixed(1)}/5
            </Typography>
          )}
          <Typography sx={{ fontSize: '0.73rem', color: TOKENS.textMuted, ml: 'auto' }}>
            {activeBucket.entry_count} {activeBucket.entry_count === 1 ? 'entry' : 'entries'} ·{' '}
            {activeBucket.total_words.toLocaleString()}w
          </Typography>
        </Stack>
      )}

      <svg
        viewBox={`0 0 ${w} ${h}`}
        width="100%"
        role="img"
        aria-label="Valence and energy gradient sparkline"
        onMouseLeave={() => setHoverIdx(null)}
        style={{ display: 'block', overflow: 'visible' }}
      >
        <defs>
          <linearGradient id="home-valence-grad" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor={TOKENS.positive} stopOpacity={0.32} />
            <stop offset="50%" stopColor="#38BDF8" stopOpacity={0.05} />
            <stop offset="100%" stopColor={TOKENS.negative} stopOpacity={0.28} />
          </linearGradient>
        </defs>

        {/* Axis guide lines */}
        <line x1={padL} y1={padT} x2={w - padR} y2={padT} stroke={TOKENS.borderHairline} strokeDasharray="3 3" />
        <line x1={padL} y1={midY} x2={w - padR} y2={midY} stroke={TOKENS.borderStrong} strokeWidth={1} />
        <line
          x1={padL}
          y1={padT + plotH}
          x2={w - padR}
          y2={padT + plotH}
          stroke={TOKENS.borderHairline}
          strokeDasharray="3 3"
        />

        <text x={padL - 6} y={padT + 4} fontSize={9.5} fill={TOKENS.textMuted} textAnchor="end">
          +10
        </text>
        <text x={padL - 6} y={midY + 3} fontSize={9.5} fill={TOKENS.textMuted} textAnchor="end">
          0
        </text>
        <text x={padL - 6} y={padT + plotH + 3} fontSize={9.5} fill={TOKENS.textMuted} textAnchor="end">
          -10
        </text>

        {/* Gradient Area + Net Valence Polyline */}
        {valArea && <polygon points={valArea} fill="url(#home-valence-grad)" />}
        {valCoords.length > 1 && (
          <polyline
            points={valLine}
            fill="none"
            stroke={TOKENS.positive}
            strokeWidth={2.2}
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        )}

        {/* Energy Line */}
        {energyCoords.length > 1 && (
          <polyline
            points={energyLine}
            fill="none"
            stroke={TOKENS.accentPrimary}
            strokeWidth={1.75}
            strokeDasharray="4 3"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        )}

        {/* Start / End X Labels */}
        <text x={padL} y={h - 6} fontSize={10} fill={TOKENS.textMuted} textAnchor="start">
          {points[0].period}
        </text>
        {points.length > 1 && (
          <text x={w - padR} y={h - 6} fontSize={10} fill={TOKENS.textMuted} textAnchor="end">
            {points[points.length - 1].period}
          </text>
        )}

        {/* Active Dot */}
        {activeCoord && (
          <>
            <line
              x1={activeCoord.x}
              y1={padT}
              x2={activeCoord.x}
              y2={padT + plotH}
              stroke={TOKENS.accentPrimary}
              strokeOpacity={0.25}
              strokeWidth={1}
            />
            <circle
              cx={activeCoord.x}
              cy={activeCoord.y}
              r={4.5}
              fill={activeCoord.net >= 0 ? TOKENS.positive : TOKENS.negative}
              stroke="#FFFFFF"
              strokeWidth={1.8}
            />
          </>
        )}

        {/* Invisible Hover Columns */}
        {points.map((pt, idx) => {
          const colW = plotW / Math.max(points.length, 1);
          const x =
            points.length === 1
              ? padL
              : Math.max(padL, toX(idx) - colW / 2);
          return (
            <rect
              key={pt.period}
              x={x}
              y={padT}
              width={points.length === 1 ? plotW : colW}
              height={plotH}
              fill="transparent"
              onMouseEnter={() => setHoverIdx(idx)}
            />
          );
        })}
      </svg>
    </Box>
  );
}

export default function HomeView({
  meta,
  discountSarcasm,
  onOpenEntryId,
  onBrowseSource,
  onOpenFeed,
  onHighlightMutated,
}: HomeViewProps) {
  const [digestSeed, setDigestSeed] = useState<number>(
    () => Math.floor(Math.random() * 1_000_000) + 1,
  );
  const [digestCards, setDigestCards] = useState<DigestCard[]>([]);
  const [loadingDigest, setLoadingDigest] = useState<boolean>(true);

  const [categoryPreviews, setCategoryPreviews] = useState<Record<HighlightCategory, FeedItem[]>>({
    insight: [],
    pattern: [],
    goal: [],
    funny: [],
    book_idea: [],
  });
  const [loadingPreviews, setLoadingPreviews] = useState<boolean>(true);

  const [sparkRange, setSparkRange] = useState<SparkRange>('1y');
  const [sparkPoints, setSparkPoints] = useState<TimelineBucket[]>([]);

  const [openLoops, setOpenLoops] = useState<OpenLoopItem[]>([]);
  const [loadingLoops, setLoadingLoops] = useState<boolean>(true);

  // Fetch the 3 distinct pulls for Today's Digest
  useEffect(() => {
    let cancelled = false;
    setLoadingDigest(true);

    Promise.all([
      getResurfacedHighlights({
        limit: 20,
        min_score: 4,
        cooldown_days: 90,
        seed: String(digestSeed),
      }),
      getFeed({
        seed: digestSeed,
        offset: 0,
        limit: 40,
        min_score: 4,
        discount_sarcasm: discountSarcasm,
        exclude_seen: true,
      }),
    ])
      .then(([resurfacedRes, feedRes]) => {
        if (cancelled) return;
        const resurfaced = discountSarcasm
          ? resurfacedRes.items.filter((it) => it.sarcasm_flag === 0)
          : resurfacedRes.items;
        const feedPool = feedRes.items;

        const used = new Set<number>();
        const cards: DigestCard[] = [];

        // 1. On This Day (prior-year MM-DD match if available, otherwise highest-score fallback)
        const otdMatch = resurfaced.find((it) => it.is_on_this_day);
        if (otdMatch) {
          used.add(otdMatch.highlight_id);
          cards.push(fromResurfaced(otdMatch, 'On This Day', 'otd'));
        } else {
          const topResurfaced = resurfaced.reduce<ResurfacedHighlightItem | null>(
            (best, cur) => (!best || cur.score > best.score ? cur : best),
            null,
          );
          if (topResurfaced) {
            used.add(topResurfaced.highlight_id);
            cards.push(fromResurfaced(topResurfaced, 'Top Highlight', 'otd'));
          } else {
            const topFeed = feedPool.reduce<FeedItem | null>(
              (best, cur) => (!best || cur.score > best.score ? cur : best),
              null,
            );
            if (topFeed) {
              used.add(topFeed.highlight_id);
              cards.push(fromFeedItem(topFeed, 'Top Highlight', 'otd'));
            }
          }
        }

        // 2. Unseen High-Signal Insight (random score >= 4 highlight)
        const unseenInsight =
          feedPool.find((it) => !used.has(it.highlight_id) && it.category === 'insight') ??
          feedPool.find((it) => !used.has(it.highlight_id));
        if (unseenInsight) {
          used.add(unseenInsight.highlight_id);
          cards.push(fromFeedItem(unseenInsight, 'Unseen Insight', 'insight'));
        } else {
          const fallbackResurfaced = resurfaced.find((it) => !used.has(it.highlight_id));
          if (fallbackResurfaced) {
            used.add(fallbackResurfaced.highlight_id);
            cards.push(fromResurfaced(fallbackResurfaced, 'Unseen Insight', 'insight'));
          }
        }

        // 3. Cross-Source Pull (therapy, reflection, or book)
        const crossResurfaced = resurfaced.find(
          (it) => !used.has(it.highlight_id) && CROSS_SOURCES.has(it.source_type),
        );
        const crossFeed = feedPool.find(
          (it) => !used.has(it.highlight_id) && CROSS_SOURCES.has(it.source),
        );
        if (crossResurfaced) {
          used.add(crossResurfaced.highlight_id);
          cards.push(fromResurfaced(crossResurfaced, 'Cross-Source Pull', 'cross'));
        } else if (crossFeed) {
          used.add(crossFeed.highlight_id);
          cards.push(fromFeedItem(crossFeed, 'Cross-Source Pull', 'cross'));
        } else {
          const lastFallbackFeed = feedPool.find((it) => !used.has(it.highlight_id));
          const lastFallbackResurfaced = resurfaced.find((it) => !used.has(it.highlight_id));
          if (lastFallbackFeed) {
            used.add(lastFallbackFeed.highlight_id);
            cards.push(fromFeedItem(lastFallbackFeed, 'Archive Pull', 'cross'));
          } else if (lastFallbackResurfaced) {
            used.add(lastFallbackResurfaced.highlight_id);
            cards.push(fromResurfaced(lastFallbackResurfaced, 'Archive Pull', 'cross'));
          }
        }

        setDigestCards(cards);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoadingDigest(false);
      });

    return () => {
      cancelled = true;
    };
  }, [digestSeed, discountSarcasm]);

  // Fetch 3 compact previews per category for the 2x2 grid
  useEffect(() => {
    let cancelled = false;
    setLoadingPreviews(true);

    Promise.all(
      PREVIEW_CATEGORIES.map((cat, idx) =>
        getFeed({
          seed: digestSeed + idx * 97 + 13,
          offset: 0,
          limit: 3,
          category: cat,
          min_score: 4,
          discount_sarcasm: discountSarcasm,
          exclude_seen: true,
        }).then((res) => [cat, res.items] as const),
      ),
    )
      .then((pairs) => {
        if (cancelled) return;
        const next: Record<HighlightCategory, FeedItem[]> = {
          insight: [],
          pattern: [],
          goal: [],
          funny: [],
          book_idea: [],
        };
        for (const [cat, list] of pairs) {
          next[cat] = list;
        }
        setCategoryPreviews(next);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoadingPreviews(false);
      });

    return () => {
      cancelled = true;
    };
  }, [digestSeed, discountSarcasm]);

  // Fetch Sparkline data according to 30D / 1Y / All toggle
  useEffect(() => {
    if (!meta) return;
    let cancelled = false;
    const win = computeSparkWindow(sparkRange, meta.max_date);
    getTimeline({
      start: win.start,
      stop: win.stop,
      source_type: 'all',
      bucket: win.bucket,
      discount_sarcasm: discountSarcasm,
    })
      .then((res) => {
        if (!cancelled) setSparkPoints(res);
      })
      .catch((err) => console.error(err));

    return () => {
      cancelled = true;
    };
  }, [meta, sparkRange, discountSarcasm]);

  // Fetch Active Open Loops
  useEffect(() => {
    let cancelled = false;
    setLoadingLoops(true);
    getOpenLoops({ min_age_days: 0, status: 'unresolved', limit: 6 })
      .then((res) => {
        if (!cancelled) setOpenLoops(res.items);
      })
      .catch((err) => console.error(err))
      .finally(() => {
        if (!cancelled) setLoadingLoops(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const patchDigestCard = (highlightId: number, patch: Partial<DigestCard>) => {
    setDigestCards((prev) =>
      prev.map((card) => (card.highlight_id === highlightId ? { ...card, ...patch } : card)),
    );
  };

  const handleLikeCard = (card: DigestCard) => {
    postFeedback(card.highlight_id, 'like')
      .then((res) => {
        patchDigestCard(card.highlight_id, { liked: res.liked });
        onHighlightMutated(card.highlight_id, {
          boost_count: res.boost_count,
          muted: res.muted,
        });
      })
      .catch((err) => console.error(err));
  };

  const handleMarkSeenCard = (card: DigestCard) => {
    if (card.seen) return;
    postFeedback(card.highlight_id, 'seen')
      .then(() => {
        patchDigestCard(card.highlight_id, { seen: true });
      })
      .catch((err) => console.error(err));
  };

  const handleShuffleDigest = () => {
    setDigestSeed((prev) => prev + Math.floor(Math.random() * 99_999) + 17);
  };

  const scoredSparkPoints = useMemo(
    () =>
      sparkPoints.filter(
        (b) => b.positive_valence !== 0 || b.negative_valence !== 0 || b.mean_energy !== null,
      ),
    [sparkPoints],
  );

  return (
    <Stack spacing={3.5}>
      {/* 1. Today's Digest (3-Card Row, No Horizontal Scroll) */}
      <Box component="section">
        <Stack
          direction="row"
          alignItems="center"
          justifyContent="space-between"
          spacing={1.5}
          sx={{ mb: 1.5 }}
        >
          <Box>
            <Typography variant="h6" sx={{ fontSize: '1.2rem' }}>
              Today&rsquo;s Digest
            </Typography>
            <Typography sx={{ fontSize: '0.8rem', color: TOKENS.textMuted }}>
              Three distinct pulls across time and sources
            </Typography>
          </Box>

          <Button
            size="small"
            variant="outlined"
            startIcon={<ShuffleIcon sx={{ fontSize: 15 }} />}
            onClick={handleShuffleDigest}
            sx={{
              bgcolor: '#FFFFFF',
              color: TOKENS.accentPrimary,
              borderColor: TOKENS.borderHairline,
              px: 1.4,
              py: 0.45,
              fontSize: '0.79rem',
              fontWeight: 600,
              flexShrink: 0,
            }}
          >
            Shuffle 3
          </Button>
        </Stack>

        {loadingDigest ? (
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', md: 'repeat(3, minmax(0, 1fr))' },
              gap: 2,
            }}
          >
            {[0, 1, 2].map((idx) => (
              <Paper key={idx} variant="outlined" sx={{ p: 2.25 }}>
                <Skeleton variant="text" width="45%" height={22} sx={{ mb: 1 }} />
                <Skeleton variant="rounded" height={110} sx={{ mb: 1.5 }} />
                <Skeleton variant="text" width="60%" height={20} />
              </Paper>
            ))}
          </Box>
        ) : digestCards.length === 0 ? (
          <Paper variant="outlined" sx={{ p: 4, textAlign: 'center' }}>
            <Typography sx={{ fontSize: '0.95rem', fontWeight: 600, color: TOKENS.textPrimary, mb: 0.5 }}>
              No high-signal digest pulls ready yet
            </Typography>
            <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted, mb: 2 }}>
              High-signal highlights (<code>score &ge; 4</code>) populate automatically as{' '}
              <code>uv run pd-preprocess</code> runs, or browse all saved highlights in the Endless Feed.
            </Typography>
            <Button
              size="small"
              variant="outlined"
              onClick={() => onOpenFeed('all')}
              sx={{ bgcolor: '#FFFFFF', color: TOKENS.accentPrimary }}
            >
              Open endless feed &rarr;
            </Button>
          </Paper>
        ) : (
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', md: 'repeat(3, minmax(0, 1fr))' },
              gap: 2,
            }}
          >
            {digestCards.map((card) => {
              const srcToken = SOURCE_PILL_TOKENS[card.source];
              const slotStyle = SLOT_BADGE_STYLES[card.slotTone];
              return (
                <Paper
                  key={`${card.slotTone}-${card.highlight_id}`}
                  variant="outlined"
                  sx={{
                    overflow: 'hidden',
                    display: 'flex',
                    flexDirection: 'column',
                    opacity: card.seen ? 0.55 : 1,
                    transition: 'opacity 0.2s ease, border-color 0.14s ease',
                    '&:hover': { borderColor: TOKENS.borderStrong },
                  }}
                >
                  <Box sx={{ height: 3, background: srcToken.gradient }} />
                  <Box
                    sx={{
                      p: 2.25,
                      flex: 1,
                      display: 'flex',
                      flexDirection: 'column',
                      background: srcToken.wash,
                    }}
                  >
                    <Stack
                      direction="row"
                      alignItems="center"
                      justifyContent="space-between"
                      spacing={1}
                      sx={{ mb: 1.25 }}
                    >
                      <Box
                        component="span"
                        sx={{
                          fontSize: '0.68rem',
                          fontWeight: 600,
                          letterSpacing: '0.03em',
                          px: 0.85,
                          py: 0.2,
                          borderRadius: '999px',
                          bgcolor: slotStyle.bg,
                          color: slotStyle.fg,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {card.slotLabel}
                      </Box>
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.71rem',
                          color: TOKENS.textMuted,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        {card.date ?? 'Undated'} · {card.score}/5
                      </Typography>
                    </Stack>

                    <Box sx={{ mb: 1 }}>
                      <SourceBadge source={card.source} />
                    </Box>

                    <Typography
                      sx={{
                        fontFamily: TOKENS.fontSerif,
                        fontSize: '0.97rem',
                        lineHeight: 1.56,
                        color: TOKENS.textPrimary,
                        flex: 1,
                        display: '-webkit-box',
                        WebkitLineClamp: 5,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                      }}
                    >
                      &ldquo;{card.quote}&rdquo;
                    </Typography>

                    <Stack
                      direction="row"
                      alignItems="center"
                      justifyContent="space-between"
                      sx={{
                        mt: 1.5,
                        pt: 1.1,
                        borderTop: `1px solid ${TOKENS.borderHairline}`,
                      }}
                    >
                      <Stack direction="row" spacing={0.4}>
                        <Button
                          size="small"
                          onClick={() => handleLikeCard(card)}
                          startIcon={
                            card.liked ? (
                              <FavoriteIcon sx={{ fontSize: 13 }} />
                            ) : (
                              <FavoriteBorderIcon sx={{ fontSize: 13 }} />
                            )
                          }
                          sx={{
                            minWidth: 0,
                            px: 0.85,
                            py: 0.2,
                            fontSize: '0.73rem',
                            color: card.liked ? TOKENS.positive : TOKENS.textSecondary,
                            bgcolor: card.liked ? TOKENS.positiveSoft : 'transparent',
                          }}
                        >
                          {card.liked ? 'Saved' : 'Like'}
                        </Button>
                        <Button
                          size="small"
                          disabled={card.seen}
                          onClick={() => handleMarkSeenCard(card)}
                          startIcon={<CheckCircleOutlineIcon sx={{ fontSize: 13 }} />}
                          sx={{
                            minWidth: 0,
                            px: 0.85,
                            py: 0.2,
                            fontSize: '0.73rem',
                            color: TOKENS.textMuted,
                          }}
                        >
                          {card.seen ? 'Seen' : 'Mark seen'}
                        </Button>
                      </Stack>

                      <Button
                        size="small"
                        onClick={() => onOpenEntryId(card.entry_id)}
                        sx={{
                          minWidth: 0,
                          px: 0.75,
                          py: 0.2,
                          fontSize: '0.74rem',
                          fontWeight: 600,
                          color: TOKENS.accentPrimary,
                        }}
                      >
                        Read &rarr;
                      </Button>
                    </Stack>
                  </Box>
                </Paper>
              );
            })}
          </Box>
        )}
      </Box>

      {/* 2. Valence & Energy Gradient Sparkline (30D / 1Y / All) + Active Open Loops */}
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', lg: '7fr 5fr' },
          gap: 2.5,
          alignItems: 'stretch',
        }}
      >
        {/* Valence & Energy Sparkline */}
        <Paper variant="outlined" sx={{ p: 2.75, display: 'flex', flexDirection: 'column' }}>
          <Stack
            direction="row"
            alignItems="center"
            justifyContent="space-between"
            flexWrap="wrap"
            spacing={1}
            sx={{ mb: 1.5 }}
          >
            <Box>
              <Typography variant="h6" sx={{ fontSize: '1.1rem' }}>
                Valence &amp; Energy
              </Typography>
              <Typography sx={{ fontSize: '0.78rem', color: TOKENS.textMuted }}>
                Net mood trajectory &amp; dashed energy curve
              </Typography>
            </Box>

            <Box
              sx={{
                display: 'inline-flex',
                bgcolor: 'rgba(244, 242, 236, 0.85)',
                border: `1px solid ${TOKENS.borderHairline}`,
                borderRadius: '999px',
                p: '2px',
                gap: '2px',
              }}
            >
              {(
                [
                  { id: '30d', label: '30D' },
                  { id: '1y', label: '1Y' },
                  { id: 'all', label: 'All' },
                ] as Array<{ id: SparkRange; label: string }>
              ).map((opt) => {
                const active = sparkRange === opt.id;
                return (
                  <Button
                    key={opt.id}
                    size="small"
                    onClick={() => setSparkRange(opt.id)}
                    sx={{
                      minWidth: 0,
                      px: 1.2,
                      py: 0.25,
                      fontSize: '0.74rem',
                      fontWeight: active ? 600 : 500,
                      borderRadius: '999px',
                      bgcolor: active ? '#FFFFFF' : 'transparent',
                      color: active ? TOKENS.accentPrimary : TOKENS.textSecondary,
                      boxShadow: active ? '0 1px 4px rgba(11,37,69,0.08)' : 'none',
                    }}
                  >
                    {opt.label}
                  </Button>
                );
              })}
            </Box>
          </Stack>

          {scoredSparkPoints.length === 0 ? (
            <Box
              sx={{
                flex: 1,
                minHeight: 175,
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                textAlign: 'center',
                px: 3,
                bgcolor: 'rgba(244, 242, 236, 0.55)',
                borderRadius: '12px',
                border: `1px dashed ${TOKENS.borderStrong}`,
              }}
            >
              <Typography sx={{ fontSize: '0.88rem', color: TOKENS.textSecondary, mb: 0.4 }}>
                No scored valence or energy points in this window yet.
              </Typography>
              <Typography sx={{ fontSize: '0.78rem', color: TOKENS.textMuted }}>
                Try switching to <strong>All</strong>, or wait for <code>pd-preprocess</code> to
                score highlights in this range.
              </Typography>
            </Box>
          ) : (
            <ValenceEnergyInlineSvg points={scoredSparkPoints} />
          )}
        </Paper>

        {/* Active Open Loops */}
        <Paper variant="outlined" sx={{ p: 2.75, display: 'flex', flexDirection: 'column' }}>
          <Typography variant="h6" sx={{ fontSize: '1.1rem' }}>
            Active Open Loops
          </Typography>
          <Typography sx={{ fontSize: '0.78rem', color: TOKENS.textMuted, mb: 1.5 }}>
            Unresolved worries, decisions, and predictions
          </Typography>

          {!loadingLoops && openLoops.length === 0 ? (
            <Box
              sx={{
                flex: 1,
                minHeight: 150,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                textAlign: 'center',
                px: 2.5,
                bgcolor: 'rgba(244, 242, 236, 0.55)',
                borderRadius: '12px',
                border: `1px dashed ${TOKENS.borderStrong}`,
              }}
            >
              <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textMuted }}>
                No unresolved open loops right now.
              </Typography>
            </Box>
          ) : (
            <Stack divider={<Box sx={{ borderBottom: `1px solid ${TOKENS.borderHairline}` }} />}>
              {openLoops.map((loop) => (
                <Box
                  key={loop.highlight_id}
                  onClick={() => onOpenEntryId(loop.entry_id)}
                  sx={{
                    py: 1.2,
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'flex-start',
                    justifyContent: 'space-between',
                    gap: 1.5,
                    '&:hover .loop-arrow': {
                      color: TOKENS.accentPrimary,
                      transform: 'translateX(2px)',
                    },
                  }}
                >
                  <Box sx={{ minWidth: 0, flex: 1 }}>
                    <Stack direction="row" spacing={0.75} alignItems="center" sx={{ mb: 0.35 }}>
                      <SourceBadge source={loop.source_type} />
                      <Typography
                        sx={{
                          fontSize: '0.72rem',
                          color: TOKENS.textMuted,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        {loop.entry_date ?? 'Undated'}
                        {loop.age_days !== null ? ` · ${loop.age_days}d` : ''}
                      </Typography>
                    </Stack>
                    <Typography
                      sx={{
                        fontSize: '0.84rem',
                        color: TOKENS.textPrimary,
                        lineHeight: 1.45,
                        display: '-webkit-box',
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                      }}
                    >
                      &ldquo;{loop.quote}&rdquo;
                    </Typography>
                  </Box>
                  <ArrowForwardIcon
                    className="loop-arrow"
                    sx={{
                      fontSize: 16,
                      color: TOKENS.textSubtle,
                      mt: 0.4,
                      flexShrink: 0,
                      transition: 'color 0.14s ease, transform 0.14s ease',
                    }}
                  />
                </Box>
              ))}
            </Stack>
          )}
        </Paper>
      </Box>

      {/* 3. Browse by Source (4 Gradient-Accented Cards) */}
      <Box component="section">
        <Typography variant="h6" sx={{ fontSize: '1.16rem', mb: 1.6 }}>
          Browse by Source
        </Typography>
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: {
              xs: '1fr',
              sm: 'repeat(2, minmax(0, 1fr))',
              md: 'repeat(4, minmax(0, 1fr))',
            },
            gap: 2,
          }}
        >
          {SOURCE_ORDER.map((src) => {
            const token = SOURCE_PILL_TOKENS[src];
            const count = meta?.source_counts[src] ?? 0;
            return (
              <Paper
                key={src}
                variant="outlined"
                onClick={() => onBrowseSource(src)}
                sx={{
                  overflow: 'hidden',
                  cursor: 'pointer',
                  transition: 'border-color 0.14s ease, transform 0.14s ease',
                  '&:hover': {
                    borderColor: token.fg,
                    transform: 'translateY(-1px)',
                  },
                  '&:hover .src-arrow': {
                    color: token.fg,
                    transform: 'translateX(3px)',
                  },
                }}
              >
                <Box sx={{ height: 4, background: token.gradient }} />
                <Box sx={{ p: 2.35, background: token.wash }}>
                  <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1.85 }}>
                    <SourceBadge source={src} />
                    <ArrowForwardIcon
                      className="src-arrow"
                      sx={{
                        fontSize: 16,
                        color: TOKENS.textSubtle,
                        transition: 'color 0.14s ease, transform 0.14s ease',
                      }}
                    />
                  </Stack>
                  <Typography
                    sx={{
                      fontFamily: TOKENS.fontSerif,
                      fontSize: '1.9rem',
                      fontWeight: 600,
                      lineHeight: 1.1,
                      color: TOKENS.textPrimary,
                      fontVariantNumeric: 'tabular-nums',
                      mb: 0.65,
                    }}
                  >
                    {count.toLocaleString()}
                  </Typography>
                  <Typography sx={{ fontSize: '0.79rem', color: TOKENS.textMuted, lineHeight: 1.45 }}>
                    {token.description}
                  </Typography>
                </Box>
              </Paper>
            );
          })}
        </Box>
      </Box>

      {/* 4. Highlights by Category (2×2 Grid, No Horizontal Scroll) */}
      <Box component="section">
        <Typography variant="h6" sx={{ fontSize: '1.16rem', mb: 1.6 }}>
          Highlights by Category
        </Typography>

        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', md: 'repeat(2, minmax(0, 1fr))' },
            gap: 2,
          }}
        >
          {PREVIEW_CATEGORIES.map((cat) => {
            const catMeta = CATEGORY_META[cat];
            const rows = categoryPreviews[cat];
            return (
              <Paper
                key={cat}
                variant="outlined"
                sx={{ p: 2.25, display: 'flex', flexDirection: 'column' }}
              >
                <Stack
                  direction="row"
                  alignItems="center"
                  justifyContent="space-between"
                  spacing={1}
                  sx={{ mb: 1.25 }}
                >
                  <Stack direction="row" spacing={0.85} alignItems="center">
                    <Box
                      component="span"
                      sx={{
                        width: 8,
                        height: 8,
                        borderRadius: '50%',
                        bgcolor: catMeta.fg,
                        opacity: 0.85,
                      }}
                    />
                    <Typography sx={{ fontSize: '0.98rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                      {catMeta.carouselTitle}
                    </Typography>
                  </Stack>

                  <Button
                    size="small"
                    onClick={() => onOpenFeed(cat)}
                    sx={{
                      minWidth: 0,
                      px: 0.75,
                      py: 0.2,
                      fontSize: '0.78rem',
                      fontWeight: 600,
                      color: TOKENS.accentPrimary,
                    }}
                  >
                    See all &rarr;
                  </Button>
                </Stack>

                {loadingPreviews ? (
                  <Stack spacing={1.25} sx={{ py: 0.5 }}>
                    <Skeleton variant="rounded" height={46} />
                    <Skeleton variant="rounded" height={46} />
                    <Skeleton variant="rounded" height={46} />
                  </Stack>
                ) : rows.length === 0 ? (
                  <Box
                    sx={{
                      flex: 1,
                      minHeight: 110,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      bgcolor: 'rgba(244, 242, 236, 0.55)',
                      borderRadius: '10px',
                      border: `1px dashed ${TOKENS.borderStrong}`,
                    }}
                  >
                    <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted }}>
                      No unseen high-signal items in {catMeta.label.toLowerCase()}.
                    </Typography>
                  </Box>
                ) : (
                  <Stack divider={<Box sx={{ borderBottom: `1px solid ${TOKENS.borderHairline}` }} />}>
                    {rows.map((row) => (
                      <Box
                        key={row.highlight_id}
                        onClick={() => onOpenEntryId(row.entry_id)}
                        sx={{
                          py: 1.15,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'flex-start',
                          justifyContent: 'space-between',
                          gap: 1.25,
                          '&:hover .cat-row-arrow': {
                            color: TOKENS.accentPrimary,
                            transform: 'translateX(2px)',
                          },
                          '&:hover .cat-row-quote': {
                            color: TOKENS.accentPrimary,
                          },
                        }}
                      >
                        <Box sx={{ minWidth: 0, flex: 1 }}>
                          <Stack direction="row" spacing={0.75} alignItems="center" sx={{ mb: 0.35 }}>
                            <SourceBadge source={row.source} />
                            <Typography
                              sx={{
                                fontFamily: TOKENS.fontMono,
                                fontSize: '0.7rem',
                                color: TOKENS.textMuted,
                                fontVariantNumeric: 'tabular-nums',
                              }}
                            >
                              {row.date ?? 'Undated'}
                            </Typography>
                          </Stack>
                          <Typography
                            className="cat-row-quote"
                            sx={{
                              fontSize: '0.85rem',
                              color: TOKENS.textPrimary,
                              lineHeight: 1.45,
                              display: '-webkit-box',
                              WebkitLineClamp: 2,
                              WebkitBoxOrient: 'vertical',
                              overflow: 'hidden',
                              transition: 'color 0.14s ease',
                            }}
                          >
                            &ldquo;{row.quote}&rdquo;
                          </Typography>
                        </Box>
                        <ArrowForwardIcon
                          className="cat-row-arrow"
                          sx={{
                            fontSize: 15,
                            color: TOKENS.textSubtle,
                            mt: 0.4,
                            flexShrink: 0,
                            transition: 'color 0.14s ease, transform 0.14s ease',
                          }}
                        />
                      </Box>
                    ))}
                  </Stack>
                )}
              </Paper>
            );
          })}
        </Box>
      </Box>
    </Stack>
  );
}
