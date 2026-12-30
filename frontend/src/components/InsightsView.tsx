import { useEffect, useState } from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Collapse from '@mui/material/Collapse';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import AutoAwesomeOutlinedIcon from '@mui/icons-material/AutoAwesomeOutlined';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import VisibilityOffOutlinedIcon from '@mui/icons-material/VisibilityOffOutlined';
import VisibilityOutlinedIcon from '@mui/icons-material/VisibilityOutlined';
import { getDossier } from '../api';
import type {
  ConfidenceLevel,
  CrossSourceDeltaItem,
  DossierResponse,
  EntityValenceItem,
  EntrySourceType,
  EvidenceBundle,
  MirrorReceipt,
  OceanTrait,
  QuoteCitation,
  SpectrumItem,
  TelemetryMetricSeries,
} from '../models';
import { SOURCE_ORDER, SOURCE_PILL_TOKENS, TOKENS } from '../theme';
import SourceBadge from './SourceBadge';

interface InsightsViewProps {
  onOpenEntryId: (entryId: number) => void;
  onJumpToEntity?: (entity: string) => void;
  onJumpToTag?: (tag: string) => void;
}

const CONFIDENCE_LABELS: Record<ConfidenceLevel, string> = {
  high: 'High Confidence',
  moderate: 'Moderate Confidence',
  emerging: 'Emerging Signal',
  low: 'Low Confidence',
};

const CONFIDENCE_DOTS: Record<ConfidenceLevel, number> = {
  high: 3,
  moderate: 2,
  emerging: 1,
  low: 1,
};

const STABILITY_LABELS: Record<SpectrumItem['stability_label'], string> = {
  stable_trait: 'Stable Trait',
  moderate_range: 'Moderate Range',
  state_dependent: 'State-Dependent',
};

const OCEAN_ORDER: Array<OceanTrait['code']> = ['O', 'C', 'E', 'A', 'N'];

function clampScore(v: number): number {
  return Math.max(0, Math.min(100, v));
}

function QuoteCard({
  quote,
  isCounter,
  isSample,
  onOpenEntryId,
}: {
  quote: QuoteCitation;
  isCounter: boolean;
  isSample: boolean;
  onOpenEntryId: (entryId: number) => void;
}) {
  return (
    <Box
      sx={{
        borderLeft: `3px solid ${isCounter ? TOKENS.negative : TOKENS.accentPrimary}`,
        bgcolor: isCounter ? TOKENS.negativeSoft : TOKENS.cardBg,
        borderRadius: '0 8px 8px 0',
        px: 1.75,
        py: 1.25,
      }}
    >
      <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 0.6 }}>
        <SourceBadge
          source={quote.source_type}
          label={isCounter ? `Counter · ${SOURCE_PILL_TOKENS[quote.source_type].label}` : undefined}
        />
        <Typography
          sx={{
            fontSize: '0.73rem',
            color: TOKENS.textMuted,
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          {quote.entry_date ?? quote.title ?? 'Undated'}
        </Typography>
        <Box sx={{ ml: 'auto' }}>
          {isSample ? (
            <Typography
              component="span"
              sx={{
                fontFamily: TOKENS.fontMono,
                fontSize: '0.71rem',
                color: TOKENS.textMuted,
              }}
            >
              #entry_{quote.entry_id}
            </Typography>
          ) : (
            <Box
              component="button"
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenEntryId(quote.entry_id);
              }}
              sx={{
                appearance: 'none',
                border: 'none',
                bgcolor: 'transparent',
                p: 0,
                cursor: 'pointer',
                fontFamily: TOKENS.fontMono,
                fontSize: '0.71rem',
                color: TOKENS.accentPrimary,
                '&:hover': { textDecoration: 'underline' },
              }}
            >
              #entry_{quote.entry_id} &rarr;
            </Box>
          )}
        </Box>
      </Stack>
      <Typography
        sx={{
          fontFamily: TOKENS.fontSerif,
          fontSize: '0.9rem',
          lineHeight: 1.56,
          color: TOKENS.textPrimary,
        }}
      >
        &ldquo;{quote.quote}&rdquo;
      </Typography>
      {quote.context_note && (
        <Typography sx={{ fontSize: '0.75rem', color: TOKENS.textSecondary, mt: 0.5 }}>
          {quote.context_note}
        </Typography>
      )}
    </Box>
  );
}

function EvidenceQuoteAccordion({
  bundle,
  isSample,
  onOpenEntryId,
}: {
  bundle: EvidenceBundle;
  isSample: boolean;
  onOpenEntryId: (entryId: number) => void;
}) {
  return (
    <Box
      onClick={(e) => e.stopPropagation()}
      sx={{
        mt: 1.75,
        pt: 1.75,
        borderTop: `1px solid ${TOKENS.borderHairline}`,
      }}
    >
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 0.75 }}>
        <Typography
          sx={{
            fontSize: '0.71rem',
            fontWeight: 600,
            letterSpacing: '0.07em',
            textTransform: 'uppercase',
            color: TOKENS.textMuted,
          }}
        >
          {CONFIDENCE_LABELS[bundle.confidence]}
          {bundle.sample_count ? ` · n = ${bundle.sample_count}` : ''}
        </Typography>
      </Stack>
      <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textSecondary, mb: 1.5 }}>
        {bundle.summary}
      </Typography>

      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' },
          gap: 1.5,
        }}
      >
        <Stack spacing={1}>
          <Typography
            sx={{
              fontSize: '0.69rem',
              fontWeight: 600,
              letterSpacing: '0.07em',
              textTransform: 'uppercase',
              color: TOKENS.accentPrimary,
            }}
          >
            Supporting Evidence ({bundle.supporting_quotes.length})
          </Typography>
          {bundle.supporting_quotes.length === 0 ? (
            <Typography sx={{ fontSize: '0.78rem', color: TOKENS.textSubtle, fontStyle: 'italic' }}>
              No supporting quotes attached.
            </Typography>
          ) : (
            bundle.supporting_quotes.map((q, idx) => (
              <QuoteCard
                key={`${q.entry_id}-sup-${idx}`}
                quote={q}
                isCounter={false}
                isSample={isSample}
                onOpenEntryId={onOpenEntryId}
              />
            ))
          )}
        </Stack>

        <Stack spacing={1}>
          <Typography
            sx={{
              fontSize: '0.69rem',
              fontWeight: 600,
              letterSpacing: '0.07em',
              textTransform: 'uppercase',
              color: TOKENS.negative,
            }}
          >
            Counter-Evidence ({bundle.counter_evidence_quotes.length})
          </Typography>
          {bundle.counter_evidence_quotes.length === 0 ? (
            <Box
              sx={{
                fontSize: '0.78rem',
                color: TOKENS.textMuted,
                fontStyle: 'italic',
                border: `1px dashed ${TOKENS.borderStrong}`,
                borderRadius: '8px',
                px: 1.5,
                py: 1.1,
              }}
            >
              No strong counter-evidence in sampled window.
            </Box>
          ) : (
            bundle.counter_evidence_quotes.map((q, idx) => (
              <QuoteCard
                key={`${q.entry_id}-ctr-${idx}`}
                quote={q}
                isCounter
                isSample={isSample}
                onOpenEntryId={onOpenEntryId}
              />
            ))
          )}
        </Stack>
      </Box>
    </Box>
  );
}

function SectionHeader({ num, title, subtitle }: { num: string; title: string; subtitle: string }) {
  return (
    <Stack
      direction="row"
      alignItems="baseline"
      justifyContent="space-between"
      flexWrap="wrap"
      spacing={1}
      sx={{
        pb: 1,
        mb: 2,
        borderBottom: `1px solid ${TOKENS.borderStrong}`,
      }}
    >
      <Stack direction="row" spacing={1.25} alignItems="baseline">
        <Typography
          component="span"
          sx={{
            fontFamily: TOKENS.fontMono,
            fontSize: '0.78rem',
            fontWeight: 700,
            color: TOKENS.accentPrimary,
          }}
        >
          {num}
        </Typography>
        <Typography variant="h5" sx={{ fontSize: '1.38rem' }}>
          {title}
        </Typography>
      </Stack>
      <Typography sx={{ fontSize: '0.79rem', color: TOKENS.textMuted }}>{subtitle}</Typography>
    </Stack>
  );
}

function EmptySectionCard({ message }: { message: string }) {
  return (
    <Paper
      variant="outlined"
      sx={{
        p: 3.5,
        textAlign: 'center',
        bgcolor: TOKENS.cardBg,
        borderStyle: 'dashed',
        borderColor: TOKENS.borderStrong,
      }}
    >
      <Typography sx={{ fontSize: '0.86rem', color: TOKENS.textMuted }}>{message}</Typography>
    </Paper>
  );
}

const MIRROR_CATEGORY_LABELS: Record<string, string> = {
  say_do_gap: 'Say–Do Gap',
  draining_entity: 'Draining Pattern',
  avoided_conclusion: 'Avoided Conclusion',
  aspirational_gap: 'Aspirational Gap',
  sabotage_trigger: 'Sabotage Trigger',
  quiet_competence: 'Quiet Competence',
  growth: 'Hard-Won Growth',
  lifting_entity: 'Lifting Relationship',
  integrity: 'Integrity Under Friction',
  resilience: 'Recovery & Resilience',
};

function formatMirrorCategory(category: string): string {
  return (
    MIRROR_CATEGORY_LABELS[category] ??
    category.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase())
  );
}

function MirrorReceiptAccordion({
  itemKey,
  tone,
  category,
  title,
  description,
  receipts,
  counterLabel,
  counterText,
  expanded,
  onToggle,
  isSample,
  onOpenEntryId,
}: {
  itemKey: string;
  tone: 'hard' | 'strength';
  category: string;
  title: string;
  description: string;
  receipts: MirrorReceipt[];
  counterLabel: string;
  counterText: string;
  expanded: boolean;
  onToggle: (id: string) => void;
  isSample: boolean;
  onOpenEntryId: (entryId: number) => void;
}) {
  const accent = tone === 'hard' ? '#9F4A3C' : '#2F6F4E';
  const pillBg = tone === 'hard' ? '#FBECE9' : '#EAF4EE';

  return (
    <Box
      onClick={() => onToggle(itemKey)}
      sx={{
        p: 2,
        borderRadius: '10px',
        bgcolor: '#FFFFFF',
        border: `1px solid ${expanded ? accent : '#E7E5E4'}`,
        cursor: 'pointer',
        transition: 'border-color 0.16s ease, background-color 0.16s ease',
        '&:hover': { borderColor: accent },
      }}
    >
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 0.75 }}>
        <Box
          component="span"
          sx={{
            display: 'inline-flex',
            alignItems: 'center',
            fontSize: '0.68rem',
            fontWeight: 700,
            letterSpacing: '0.05em',
            textTransform: 'uppercase',
            px: 1,
            py: 0.25,
            borderRadius: '999px',
            bgcolor: pillBg,
            color: accent,
          }}
        >
          {formatMirrorCategory(category)}
        </Box>
        <Stack
          direction="row"
          spacing={0.5}
          alignItems="center"
          sx={{ ml: 'auto', color: TOKENS.textMuted }}
        >
          <Typography
            component="span"
            sx={{
              fontFamily: TOKENS.fontMono,
              fontSize: '0.71rem',
              fontVariantNumeric: 'tabular-nums',
            }}
          >
            {receipts.length} {receipts.length === 1 ? 'receipt' : 'receipts'}
          </Typography>
          <ExpandMoreIcon
            sx={{
              fontSize: 18,
              transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.2s ease',
            }}
          />
        </Stack>
      </Stack>

      <Typography
        sx={{
          fontSize: '0.93rem',
          fontWeight: 600,
          color: TOKENS.textPrimary,
          lineHeight: 1.45,
          mb: 0.5,
        }}
      >
        {title}
      </Typography>
      <Typography sx={{ fontSize: '0.83rem', color: TOKENS.textSecondary, lineHeight: 1.52 }}>
        {description}
      </Typography>

      <Collapse in={expanded} unmountOnExit>
        <Box
          onClick={(e) => e.stopPropagation()}
          sx={{
            mt: 1.75,
            pt: 1.5,
            borderTop: '1px solid #E7E5E4',
          }}
        >
          <Typography
            sx={{
              fontSize: '0.69rem',
              fontWeight: 700,
              letterSpacing: '0.07em',
              textTransform: 'uppercase',
              color: accent,
              mb: 1,
            }}
          >
            Dated Verbatim Receipts ({receipts.length})
          </Typography>

          <Stack spacing={1} sx={{ mb: 1.5 }}>
            {receipts.map((receipt, rIdx) => (
              <Box
                key={`${itemKey}-r-${receipt.entry_id}-${rIdx}`}
                sx={{
                  borderLeft: `3px solid ${accent}`,
                  bgcolor: '#FAFAF9',
                  borderRadius: '0 8px 8px 0',
                  px: 1.5,
                  py: 1.1,
                }}
              >
                <Stack
                  direction="row"
                  spacing={0.75}
                  alignItems="center"
                  flexWrap="wrap"
                  useFlexGap
                  sx={{ mb: 0.5 }}
                >
                  {receipt.source_type && <SourceBadge source={receipt.source_type} />}
                  <Typography
                    sx={{
                      fontSize: '0.73rem',
                      color: TOKENS.textMuted,
                      fontVariantNumeric: 'tabular-nums',
                    }}
                  >
                    {receipt.date ?? 'Undated'}
                  </Typography>
                  <Box sx={{ ml: 'auto' }}>
                    {isSample ? (
                      <Typography
                        component="span"
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.71rem',
                          color: TOKENS.textMuted,
                        }}
                      >
                        #entry_{receipt.entry_id}
                      </Typography>
                    ) : (
                      <Box
                        component="button"
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenEntryId(receipt.entry_id);
                        }}
                        sx={{
                          appearance: 'none',
                          border: 'none',
                          bgcolor: 'transparent',
                          p: 0,
                          cursor: 'pointer',
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.71rem',
                          color: TOKENS.accentPrimary,
                          '&:hover': { textDecoration: 'underline' },
                        }}
                      >
                        #entry_{receipt.entry_id} &rarr;
                      </Box>
                    )}
                  </Box>
                </Stack>
                <Typography
                  sx={{
                    fontFamily: TOKENS.fontSerif,
                    fontSize: '0.88rem',
                    lineHeight: 1.55,
                    color: TOKENS.textPrimary,
                  }}
                >
                  &ldquo;{receipt.quote}&rdquo;
                </Typography>
              </Box>
            ))}
          </Stack>

          <Box
            sx={{
              p: 1.35,
              borderRadius: '8px',
              bgcolor: '#FAFAF9',
              border: '1px solid #E7E5E4',
            }}
          >
            <Typography
              component="span"
              sx={{
                display: 'block',
                fontSize: '0.69rem',
                fontWeight: 700,
                letterSpacing: '0.06em',
                textTransform: 'uppercase',
                color: TOKENS.textMuted,
                mb: 0.35,
              }}
            >
              {counterLabel}
            </Typography>
            <Typography sx={{ fontSize: '0.81rem', color: TOKENS.textSecondary, lineHeight: 1.5 }}>
              {counterText}
            </Typography>
          </Box>
        </Box>
      </Collapse>
    </Box>
  );
}

function SpectrumSvg({ item }: { item: SpectrumItem }) {
  const trackX = 24;
  const trackW = 592;
  const minS = clampScore(Math.min(item.min_score, item.max_score));
  const maxS = clampScore(Math.max(item.min_score, item.max_score));
  const meanS = clampScore(item.mean_score);
  const toX = (s: number) => trackX + (s / 100) * trackW;
  const gradId = `jai-spec-${item.id.replace(/[^A-Za-z0-9_-]/g, '-')}`;

  const xMin = toX(minS);
  const xMax = toX(maxS);
  const xMean = toX(meanS);
  const xMid = toX(50);

  return (
    <svg
      viewBox="0 0 640 50"
      width="100%"
      role="img"
      aria-label={`${item.left_pole} to ${item.right_pole}: mean ${meanS.toFixed(0)}`}
      style={{ display: 'block' }}
    >
      <defs>
        <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#D7E5F0" />
          <stop offset="50%" stopColor="#F5F5F4" />
          <stop offset="100%" stopColor="#D7E5F0" />
        </linearGradient>
      </defs>
      <rect
        x={trackX}
        y={22}
        width={trackW}
        height={6}
        rx={3}
        fill={`url(#${gradId})`}
        stroke={TOKENS.borderHairline}
        strokeWidth={0.6}
      />
      <line x1={xMid} y1={10} x2={xMid} y2={40} stroke="#C8C4B8" strokeWidth={1} strokeDasharray="2 2" />
      <rect
        x={xMin}
        y={15}
        width={Math.max(xMax - xMin, 2)}
        height={20}
        rx={10}
        fill="rgba(11, 74, 119, 0.14)"
        stroke="#5D87A8"
        strokeWidth={1}
      />
      <line x1={xMin} y1={18} x2={xMin} y2={32} stroke="#5D87A8" strokeWidth={1.2} />
      <line x1={xMax} y1={18} x2={xMax} y2={32} stroke="#5D87A8" strokeWidth={1.2} />
      <text x={Math.max(trackX, xMin - 4)} y={47} fontSize={10} fill={TOKENS.textMuted} textAnchor="end">
        {minS.toFixed(0)}
      </text>
      <text x={Math.min(616, xMax + 4)} y={47} fontSize={10} fill={TOKENS.textMuted} textAnchor="start">
        {maxS.toFixed(0)}
      </text>
      {item.recent_score !== null && (() => {
        const recentS = clampScore(item.recent_score);
        const xRec = toX(recentS);
        return (
          <g>
            {Math.abs(recentS - meanS) >= 5 && (
              <line
                x1={xMean}
                y1={25}
                x2={xRec}
                y2={25}
                stroke={TOKENS.accentPrimary}
                strokeWidth={1.2}
                strokeDasharray="2 2"
                opacity={0.7}
              />
            )}
            <polygon
              points={`${xRec},20 ${xRec + 5},25 ${xRec},30 ${xRec - 5},25`}
              fill="#FFFFFF"
              stroke={TOKENS.accentPrimary}
              strokeWidth={1.5}
            />
          </g>
        );
      })()}
      <circle cx={xMean} cy={25} r={7} fill={TOKENS.accentPrimary} stroke="#FFFFFF" strokeWidth={2} />
      <text x={xMean} y={11} fontSize={11} fontWeight={700} fill={TOKENS.accentPrimary} textAnchor="middle">
        {meanS.toFixed(0)}
      </text>
    </svg>
  );
}

function OceanRadarSvg({ traits }: { traits: OceanTrait[] }) {
  const cx = 185;
  const cy = 155;
  const radius = 94;
  const angles = [-90, -18, 54, 126, 198];
  const byCode = new Map(traits.map((t) => [t.code, t]));
  const ordered = OCEAN_ORDER.map((c) => byCode.get(c));

  const pt = (score: number, deg: number): [number, number] => {
    const r = (clampScore(score) / 100) * radius;
    const rad = (deg * Math.PI) / 180;
    return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
  };

  const polyPoints = ordered
    .map((t, i) => pt(t?.score ?? 0, angles[i]).join(','))
    .join(' ');

  const hasEnvelope = ordered.some((t) => t && t.max_score !== null);
  const envPoints = ordered
    .map((t, i) => pt(t?.max_score ?? t?.score ?? 50, angles[i]).join(','))
    .join(' ');

  return (
    <svg viewBox="0 0 370 300" width="100%" role="img" aria-label="Big Five OCEAN radar chart">
      {[25, 50, 75, 100].map((ring) => (
        <polygon
          key={ring}
          points={angles.map((a) => pt(ring, a).join(',')).join(' ')}
          fill="none"
          stroke={ring === 100 ? TOKENS.borderStrong : TOKENS.borderHairline}
          strokeWidth={1}
          strokeDasharray={ring === 50 ? '3 3' : undefined}
        />
      ))}
      {angles.map((a) => {
        const [x2, y2] = pt(100, a);
        return <line key={a} x1={cx} y1={cy} x2={x2} y2={y2} stroke={TOKENS.borderHairline} strokeWidth={1} />;
      })}
      {hasEnvelope && (
        <polygon
          points={envPoints}
          fill="rgba(11, 74, 119, 0.07)"
          stroke="#9BB6CB"
          strokeWidth={1}
          strokeDasharray="2 2"
        />
      )}
      <polygon
        points={polyPoints}
        fill="rgba(11, 74, 119, 0.16)"
        stroke={TOKENS.accentPrimary}
        strokeWidth={2}
      />
      {ordered.map((t, i) => {
        const code = OCEAN_ORDER[i];
        const score = t?.score ?? 0;
        const [vx, vy] = pt(score, angles[i]);
        const [lx, lyRaw] = pt(120, angles[i]);
        const anchor = angles[i] === -90 ? 'middle' : Math.cos((angles[i] * Math.PI) / 180) > 0 ? 'start' : 'end';
        const ly = angles[i] === -90 ? lyRaw - 10 : lyRaw;
        return (
          <g key={code}>
            <circle cx={vx} cy={vy} r={4.5} fill={TOKENS.accentPrimary} stroke="#FFFFFF" strokeWidth={1.5} />
            <text x={lx} y={ly} textAnchor={anchor} fontSize={11} fontWeight={700} fill={TOKENS.textPrimary}>
              {code} · {score.toFixed(0)}
            </text>
            <text x={lx} y={ly + 13} textAnchor={anchor} fontSize={9.5} fill={TOKENS.textMuted}>
              {t?.name ?? code}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function DumbbellSvg({ item }: { item: CrossSourceDeltaItem }) {
  const trackX = 18;
  const trackW = 528;
  const y = 22;
  const toX = (s: number) => trackX + (clampScore(s) / 100) * trackW;

  const entries = SOURCE_ORDER.filter((src) => typeof item.scores_by_source[src] === 'number').map(
    (src) => ({ src, val: clampScore(item.scores_by_source[src] as number) }),
  );
  const vals = entries.map((e) => e.val);
  const lo = vals.length > 0 ? Math.min(...vals) : 0;
  const hi = vals.length > 0 ? Math.max(...vals) : 0;
  const gap = hi - lo;
  const highGap = gap >= 25;

  return (
    <svg
      viewBox="0 0 640 44"
      width="100%"
      role="img"
      aria-label={`${item.dimension}: spread ${gap.toFixed(0)} points`}
      style={{ display: 'block' }}
    >
      <line x1={trackX} y1={y} x2={trackX + trackW} y2={y} stroke={TOKENS.subtleBg} strokeWidth={2} />
      {[0, 25, 50, 75, 100].map((tick) => {
        const tx = toX(tick);
        return <line key={tick} x1={tx} y1={14} x2={tx} y2={30} stroke={TOKENS.borderHairline} strokeWidth={1} />;
      })}
      {entries.length > 0 && (
        <line
          x1={toX(lo)}
          y1={y}
          x2={toX(hi)}
          y2={y}
          stroke={TOKENS.borderStrong}
          strokeWidth={3.5}
          strokeLinecap="round"
        />
      )}
      {entries.map(({ src, val }) => {
        const x = toX(val);
        const color = SOURCE_PILL_TOKENS[src].dot;
        if (src === 'journal') {
          return <circle key={src} cx={x} cy={y} r={6} fill={color} stroke="#FFFFFF" strokeWidth={1.5} />;
        }
        if (src === 'therapy') {
          return (
            <polygon
              key={src}
              points={`${x},${y - 7} ${x + 7},${y} ${x},${y + 7} ${x - 7},${y}`}
              fill={color}
              stroke="#FFFFFF"
              strokeWidth={1.5}
            />
          );
        }
        if (src === 'reflection') {
          return (
            <rect
              key={src}
              x={x - 5.5}
              y={y - 5.5}
              width={11}
              height={11}
              rx={2}
              fill={color}
              stroke="#FFFFFF"
              strokeWidth={1.5}
            />
          );
        }
        return (
          <polygon
            key={src}
            points={`${x},${y - 7} ${x + 6.5},${y + 5.5} ${x - 6.5},${y + 5.5}`}
            fill={color}
            stroke="#FFFFFF"
            strokeWidth={1.5}
          />
        );
      })}
      <rect
        x={562}
        y={10}
        width={68}
        height={24}
        rx={12}
        fill={highGap ? TOKENS.negativeSoft : TOKENS.subtleBg}
        stroke={highGap ? '#DFBDB6' : TOKENS.borderHairline}
        strokeWidth={1}
      />
      <text
        x={596}
        y={26}
        fontSize={11}
        fontWeight={700}
        fill={highGap ? TOKENS.negative : TOKENS.textSecondary}
        textAnchor="middle"
      >
        Δ {gap.toFixed(0)} pts
      </text>
    </svg>
  );
}

function TelemetrySparkline({ series }: { series: TelemetryMetricSeries }) {
  const w = 210;
  const h = 58;
  const padX = 6;
  const padY = 8;
  const pts = series.points;

  if (pts.length === 0) {
    return (
      <svg viewBox={`0 0 ${w} ${h}`} width="100%" height={h}>
        <line x1={padX} y1={h / 2} x2={w - padX} y2={h / 2} stroke={TOKENS.borderHairline} strokeDasharray="3 3" />
      </svg>
    );
  }

  const vals = [...pts.map((p) => p.value), series.baseline_mean];
  let vMin = Math.min(...vals);
  let vMax = Math.max(...vals);
  if (vMax - vMin < 1e-9) {
    vMin -= 1;
    vMax += 1;
  }
  const span = vMax - vMin;

  const coords = pts.map((p, idx) => ({
    x: padX + (idx / Math.max(pts.length - 1, 1)) * (w - 2 * padX),
    y: h - padY - ((p.value - vMin) / span) * (h - 2 * padY),
    period: p.period,
  }));

  const poly = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
  const baseY = h - padY - ((series.baseline_mean - vMin) / span) * (h - 2 * padY);
  const last = coords[coords.length - 1];
  const gradId = `spark-${series.id.replace(/[^A-Za-z0-9_-]/g, '-')}`;
  const area = `${coords[0].x.toFixed(1)},${h - padY} ${poly} ${last.x.toFixed(1)},${h - padY}`;

  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" height={h}>
      <defs>
        <linearGradient id={gradId} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor={TOKENS.accentPrimary} stopOpacity={0.16} />
          <stop offset="100%" stopColor={TOKENS.accentPrimary} stopOpacity={0.01} />
        </linearGradient>
      </defs>
      <line x1={padX} y1={baseY} x2={w - padX} y2={baseY} stroke="#C8C4B8" strokeWidth={1} strokeDasharray="3 3" />
      <polygon points={area} fill={`url(#${gradId})`} />
      <polyline points={poly} fill="none" stroke={TOKENS.accentPrimary} strokeWidth={1.75} strokeLinejoin="round" />
      <circle cx={last.x} cy={last.y} r={3} fill={TOKENS.accentPrimary} />
    </svg>
  );
}

function formatSignedValence(val: number | null | undefined): string {
  if (val === null || val === undefined) return '—';
  return `${val >= 0 ? '+' : ''}${val.toFixed(2)}`;
}

function EntityValenceCard({
  title,
  subtitle,
  tone,
  items,
  isSample,
  onJumpToEntity,
}: {
  title: string;
  subtitle: string;
  tone: 'draining' | 'lifting';
  items: EntityValenceItem[];
  isSample: boolean;
  onJumpToEntity?: (entity: string) => void;
}) {
  const accent = tone === 'draining' ? '#9F4A3C' : '#2F6F4E';
  const pillBg = tone === 'draining' ? '#FBECE9' : '#EAF4EE';

  return (
    <Paper
      variant="outlined"
      sx={{
        p: 2.25,
        bgcolor: '#FFFFFF',
        border: '1px solid #E7E5E4',
        borderTop: `3px solid ${accent}`,
      }}
    >
      <Box sx={{ mb: 1.5 }}>
        <Typography
          sx={{
            fontFamily: TOKENS.fontSerif,
            fontSize: '1.08rem',
            fontWeight: 600,
            color: TOKENS.textPrimary,
          }}
        >
          {title}
        </Typography>
        <Typography sx={{ fontSize: '0.75rem', color: TOKENS.textMuted }}>{subtitle}</Typography>
      </Box>

      {items.length === 0 ? (
        <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted }}>
          No entities met the minimum mention threshold.
        </Typography>
      ) : (
        <Box sx={{ overflowX: 'auto' }}>
          <Box
            component="table"
            sx={{
              width: '100%',
              borderCollapse: 'collapse',
              fontVariantNumeric: 'tabular-nums',
              '& th': {
                textAlign: 'left',
                fontSize: '0.68rem',
                fontWeight: 700,
                letterSpacing: '0.05em',
                textTransform: 'uppercase',
                color: TOKENS.textMuted,
                pb: 0.75,
                px: 0.75,
                borderBottom: `1px solid ${TOKENS.borderHairline}`,
              },
              '& td': {
                fontSize: '0.81rem',
                color: TOKENS.textSecondary,
                py: 0.85,
                px: 0.75,
                borderBottom: '1px solid #F1EFEA',
              },
              '& tbody tr:last-of-type td': {
                borderBottom: 'none',
              },
            }}
          >
            <thead>
              <tr>
                <th>Entity</th>
                <th style={{ textAlign: 'right' }}>N</th>
                <th style={{ textAlign: 'right' }}>Valence</th>
                <th style={{ textAlign: 'right' }}>Energy</th>
                <th style={{ textAlign: 'right' }}>I-Ratio</th>
                <th style={{ textAlign: 'right' }}>&Delta;48h</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={row.entity}>
                  <td>
                    {!isSample && onJumpToEntity ? (
                      <Box
                        component="button"
                        type="button"
                        onClick={() => onJumpToEntity(row.entity)}
                        title={`View "${row.entity}" mentions in Archive`}
                        sx={{
                          appearance: 'none',
                          border: 'none',
                          bgcolor: 'transparent',
                          p: 0,
                          cursor: 'pointer',
                          fontSize: '0.83rem',
                          fontWeight: 600,
                          color: TOKENS.accentPrimary,
                          textAlign: 'left',
                          '&:hover': { textDecoration: 'underline' },
                        }}
                      >
                        {row.entity} &rarr;
                      </Box>
                    ) : (
                      <Typography component="span" sx={{ fontSize: '0.83rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                        {row.entity}
                      </Typography>
                    )}
                  </td>
                  <td style={{ textAlign: 'right', fontFamily: TOKENS.fontMono, fontSize: '0.76rem' }}>
                    {row.mention_count}
                  </td>
                  <td style={{ textAlign: 'right' }}>
                    <Box
                      component="span"
                      sx={{
                        display: 'inline-block',
                        fontFamily: TOKENS.fontMono,
                        fontSize: '0.74rem',
                        fontWeight: 600,
                        px: 0.85,
                        py: 0.15,
                        borderRadius: '999px',
                        bgcolor: pillBg,
                        color: accent,
                      }}
                    >
                      {formatSignedValence(row.mean_valence)}
                    </Box>
                  </td>
                  <td style={{ textAlign: 'right', fontFamily: TOKENS.fontMono, fontSize: '0.75rem' }}>
                    {row.mean_energy !== null ? row.mean_energy.toFixed(2) : '—'}
                  </td>
                  <td style={{ textAlign: 'right', fontFamily: TOKENS.fontMono, fontSize: '0.75rem' }}>
                    {row.mean_i_ratio !== null ? `${(row.mean_i_ratio * 100).toFixed(1)}%` : '—'}
                  </td>
                  <td
                    style={{
                      textAlign: 'right',
                      fontFamily: TOKENS.fontMono,
                      fontSize: '0.75rem',
                      color:
                        row.trailing_48h_valence_delta === null
                          ? TOKENS.textMuted
                          : row.trailing_48h_valence_delta >= 0
                            ? TOKENS.positive
                            : TOKENS.negative,
                    }}
                  >
                    {formatSignedValence(row.trailing_48h_valence_delta)}
                  </td>
                </tr>
              ))}
            </tbody>
          </Box>
        </Box>
      )}
    </Paper>
  );
}

export default function InsightsView({
  onOpenEntryId,
  onJumpToEntity,
  onJumpToTag,
}: InsightsViewProps) {
  const [dossier, setDossier] = useState<DossierResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [useSamplePreview, setUseSamplePreview] = useState<boolean>(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [revealHardTruths, setRevealHardTruths] = useState<boolean>(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getDossier({ include_sample: useSamplePreview })
      .then((res) => {
        if (!cancelled) {
          setDossier(res);
          setExpandedId(null);
          setRevealHardTruths(false);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Unable to load insights dossier');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [useSamplePreview]);

  const toggleExpand = (id: string) => {
    setExpandedId((prev) => (prev === id ? null : id));
  };

  if (loading) {
    return (
      <Paper variant="outlined" sx={{ p: 5, textAlign: 'center' }}>
        <Typography sx={{ fontSize: '0.9rem', color: TOKENS.textMuted }}>
          Loading psychological dossier…
        </Typography>
      </Paper>
    );
  }

  if (error || !dossier) {
    return (
      <Paper variant="outlined" sx={{ p: 5, textAlign: 'center' }}>
        <Typography sx={{ fontSize: '0.94rem', color: TOKENS.negative, mb: 0.75 }}>
          Could not load insights dossier
        </Typography>
        <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted }}>
          {error ?? 'Ensure pd-jai-api is running.'}
        </Typography>
      </Paper>
    );
  }

  const isSample = dossier.source === 'sample';
  const totalSourceCount = SOURCE_ORDER.reduce(
    (sum, src) => sum + Math.max(0, dossier.header.source_breakdown[src] ?? 0),
    0,
  );
  const hasPlaybook =
    dossier.operating_manual.energy_recharge_triggers.length > 0 ||
    dossier.operating_manual.early_warning_signs.length > 0 ||
    dossier.operating_manual.high_leverage_environments.length > 0 ||
    dossier.experiments.length > 0 ||
    dossier.blind_spot_prompts.length > 0;

  return (
    <Stack spacing={4.5}>
      {/* Optional Sample Preview Banner */}
      {isSample && (
        <Paper
          variant="outlined"
          sx={{
            px: 2.5,
            py: 1.5,
            bgcolor: '#FEF3C7',
            borderColor: '#FDE68A',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 1.5,
          }}
        >
          <Typography sx={{ fontSize: '0.84rem', color: '#92400E', fontWeight: 500 }}>
            Previewing synthetic sample fixture — fictional persona data. Run{' '}
            <code>uv run pd-profile</code> to generate your real dossier.
          </Typography>
          <Button
            size="small"
            variant="outlined"
            onClick={() => setUseSamplePreview(false)}
            sx={{
              bgcolor: '#FFFFFF',
              borderColor: '#FCD34D',
              color: '#92400E',
              fontSize: '0.78rem',
              '&:hover': { bgcolor: '#FFFBEB', borderColor: '#F59E0B' },
            }}
          >
            Exit sample preview
          </Button>
        </Paper>
      )}

      {/* 1. Header & Evidence Confidence Bar */}
      <Paper
        variant="outlined"
        sx={{
          p: { xs: 2.5, md: 3.5 },
          borderTop: `3px solid ${TOKENS.accentPrimary}`,
        }}
      >
        <Stack
          direction="row"
          alignItems="flex-start"
          justifyContent="space-between"
          flexWrap="wrap"
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Box>
            <Typography
              sx={{
                fontSize: '0.71rem',
                fontWeight: 600,
                letterSpacing: '0.11em',
                textTransform: 'uppercase',
                color: TOKENS.textMuted,
                mb: 0.5,
              }}
            >
              Quantified Longitudinal Dossier · {dossier.header.generated_at}
            </Typography>
            <Typography variant="h4" sx={{ fontSize: { xs: '1.6rem', md: '2.05rem' }, lineHeight: 1.18 }}>
              {dossier.header.title}
            </Typography>
            {dossier.header.subtitle && (
              <Typography sx={{ fontSize: '0.94rem', color: TOKENS.textSecondary, mt: 0.5 }}>
                {dossier.header.subtitle}
              </Typography>
            )}
          </Box>

          <Box
            component="span"
            sx={{
              display: 'inline-flex',
              alignItems: 'center',
              px: 1.4,
              py: 0.45,
              borderRadius: '999px',
              bgcolor: TOKENS.accentPrimarySoft,
              color: TOKENS.accentPrimary,
              fontSize: '0.74rem',
              fontWeight: 600,
              whiteSpace: 'nowrap',
            }}
          >
            {CONFIDENCE_LABELS[dossier.header.overall_confidence]}
          </Box>
        </Stack>

        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr 1fr', md: 'auto auto auto 1fr' },
            gap: { xs: 2, md: 3.5 },
            py: 2,
            mb: 2,
            borderTop: `1px solid ${TOKENS.borderHairline}`,
            borderBottom: `1px solid ${TOKENS.borderHairline}`,
          }}
        >
          <Box>
            <Typography sx={{ fontSize: '0.69rem', fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: TOKENS.textMuted }}>
              Archive Span
            </Typography>
            <Typography sx={{ fontSize: '1.02rem', fontWeight: 600, fontVariantNumeric: 'tabular-nums', mt: 0.25 }}>
              {dossier.header.date_span_start && dossier.header.date_span_end
                ? `${dossier.header.date_span_start} → ${dossier.header.date_span_end}`
                : 'No dated entries'}
            </Typography>
          </Box>
          <Box>
            <Typography sx={{ fontSize: '0.69rem', fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: TOKENS.textMuted }}>
              Entries Analyzed
            </Typography>
            <Typography sx={{ fontSize: '1.02rem', fontWeight: 600, fontVariantNumeric: 'tabular-nums', mt: 0.25 }}>
              {dossier.header.total_entries.toLocaleString()}
            </Typography>
          </Box>
          <Box>
            <Typography sx={{ fontSize: '0.69rem', fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: TOKENS.textMuted }}>
              Word Corpus
            </Typography>
            <Typography sx={{ fontSize: '1.02rem', fontWeight: 600, fontVariantNumeric: 'tabular-nums', mt: 0.25 }}>
              {dossier.header.total_words.toLocaleString()}
            </Typography>
          </Box>
          <Box>
            <Typography sx={{ fontSize: '0.69rem', fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: TOKENS.textMuted }}>
              Confidence Basis
            </Typography>
            <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textSecondary, mt: 0.25 }}>
              {dossier.header.confidence_rationale}
            </Typography>
          </Box>
        </Box>

        {/* Proportional Source Breakdown Bar */}
        <Box
          sx={{
            display: 'flex',
            height: 10,
            borderRadius: '999px',
            overflow: 'hidden',
            bgcolor: TOKENS.subtleBg,
            gap: '2px',
          }}
        >
          {totalSourceCount > 0 &&
            SOURCE_ORDER.map((src: EntrySourceType) => {
              const cnt = dossier.header.source_breakdown[src] ?? 0;
              if (cnt <= 0) return null;
              return (
                <Box
                  key={src}
                  sx={{
                    width: `${(cnt / totalSourceCount) * 100}%`,
                    bgcolor: SOURCE_PILL_TOKENS[src].dot,
                  }}
                />
              );
            })}
        </Box>

        <Stack direction="row" spacing={1.5} flexWrap="wrap" useFlexGap sx={{ mt: 1.5 }}>
          {SOURCE_ORDER.map((src) => {
            const cnt = dossier.header.source_breakdown[src] ?? 0;
            const pct = totalSourceCount > 0 ? Math.round((cnt / totalSourceCount) * 100) : 0;
            return (
              <Stack key={src} direction="row" spacing={0.75} alignItems="center">
                <SourceBadge source={src} />
                <Typography
                  sx={{
                    fontSize: '0.79rem',
                    color: TOKENS.textSecondary,
                    fontVariantNumeric: 'tabular-nums',
                  }}
                >
                  <strong>{cnt.toLocaleString()}</strong> ({pct}%)
                </Typography>
              </Stack>
            );
          })}
        </Stack>

        {dossier.executive_thesis && (
          <Box
            sx={{
              mt: 2.5,
              px: 2.25,
              py: 1.75,
              bgcolor: TOKENS.subtleBg,
              borderLeft: `3px solid ${TOKENS.accentPrimary}`,
              borderRadius: '0 8px 8px 0',
            }}
          >
            <Typography
              sx={{
                fontFamily: TOKENS.fontSerif,
                fontSize: '1.01rem',
                lineHeight: 1.65,
                color: TOKENS.textPrimary,
              }}
            >
              {dossier.executive_thesis}
            </Typography>
          </Box>
        )}
      </Paper>

      {/* 2. Psychological Profile Summary Card */}
      {dossier.profile_summary ? (
        <Paper variant="outlined" sx={{ p: { xs: 2.5, md: 3.5 } }}>
          <Typography
            sx={{
              fontSize: '0.71rem',
              fontWeight: 600,
              letterSpacing: '0.11em',
              textTransform: 'uppercase',
              color: TOKENS.textMuted,
              mb: 0.75,
            }}
          >
            Psychological Profile &amp; Archetype Synthesis
          </Typography>
          <Typography
            variant="h5"
            sx={{
              fontFamily: TOKENS.fontSerif,
              fontSize: { xs: '1.35rem', md: '1.62rem' },
              lineHeight: 1.25,
              mb: 2,
            }}
          >
            {dossier.profile_summary.headline}
          </Typography>

          {dossier.profile_summary.archetypes.length > 0 && (
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', md: 'repeat(auto-fit, minmax(280px, 1fr))' },
                gap: 1.5,
                mb: 2.5,
              }}
            >
              {dossier.profile_summary.archetypes.map((arch) => {
                const isPrimary = arch.fit === 'primary';
                return (
                  <Box
                    key={arch.label}
                    sx={{
                      p: 1.75,
                      borderRadius: '10px',
                      border: `1px solid ${TOKENS.borderHairline}`,
                      bgcolor: TOKENS.canvasBg,
                    }}
                  >
                    <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.75 }}>
                      <Box
                        component="span"
                        sx={{
                          fontSize: '0.78rem',
                          fontWeight: 600,
                          px: 1.25,
                          py: 0.3,
                          borderRadius: '999px',
                          bgcolor: isPrimary ? TOKENS.accentPrimarySoft : TOKENS.subtleBg,
                          color: isPrimary ? TOKENS.accentPrimary : TOKENS.textSecondary,
                        }}
                      >
                        {arch.label}
                      </Box>
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.67rem',
                          textTransform: 'uppercase',
                          letterSpacing: '0.07em',
                          color: TOKENS.textMuted,
                        }}
                      >
                        {arch.fit}
                      </Typography>
                    </Stack>
                    <Typography sx={{ fontSize: '0.81rem', color: TOKENS.textSecondary, lineHeight: 1.5 }}>
                      {arch.basis}
                    </Typography>
                  </Box>
                );
              })}
            </Box>
          )}

          <Stack spacing={1.75} sx={{ maxWidth: 840 }}>
            {dossier.profile_summary.paragraphs.map((para, idx) => (
              <Typography
                key={idx}
                sx={{
                  fontSize: '0.97rem',
                  lineHeight: 1.72,
                  color: TOKENS.textPrimary,
                }}
              >
                {para}
              </Typography>
            ))}
          </Stack>

          <Stack
            direction="row"
            spacing={2}
            flexWrap="wrap"
            useFlexGap
            sx={{
              mt: 2.5,
              pt: 1.75,
              borderTop: `1px solid ${TOKENS.borderHairline}`,
              fontSize: '0.76rem',
              color: TOKENS.textMuted,
              fontVariantNumeric: 'tabular-nums',
            }}
          >
            <span>
              Evidence basis:{' '}
              <strong>{dossier.profile_summary.evidence_basis.entries_analyzed.toLocaleString()}</strong>{' '}
              entries analyzed
            </span>
            <span>
              Date span: <strong>{dossier.profile_summary.evidence_basis.date_span}</strong>
            </span>
            <span>
              Confidence:{' '}
              <strong>{CONFIDENCE_LABELS[dossier.profile_summary.evidence_basis.confidence]}</strong>
            </span>
          </Stack>
        </Paper>
      ) : (
        <Paper variant="outlined" sx={{ p: { xs: 2.5, md: 3.5 }, bgcolor: TOKENS.cardBg }}>
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            alignItems={{ xs: 'flex-start', sm: 'center' }}
            justifyContent="space-between"
            spacing={2}
          >
            <Box>
              <Typography
                sx={{
                  fontSize: '0.71rem',
                  fontWeight: 600,
                  letterSpacing: '0.1em',
                  textTransform: 'uppercase',
                  color: TOKENS.textMuted,
                  mb: 0.4,
                }}
              >
                Psychological Profile &amp; Archetype Synthesis
              </Typography>
              <Typography variant="h6" sx={{ fontSize: '1.15rem', mb: 0.5 }}>
                Narrative profile not generated yet
              </Typography>
              <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textSecondary }}>
                Run <code>uv run pd-profile</code> inside <code>jai-vault/</code> to synthesize
                your 2–3 paragraph profile summary, archetypes, and cross-source tensions.
              </Typography>
            </Box>
            <Button
              variant="outlined"
              startIcon={<AutoAwesomeOutlinedIcon sx={{ fontSize: 16 }} />}
              onClick={() => setUseSamplePreview(true)}
              sx={{
                whiteSpace: 'nowrap',
                borderColor: TOKENS.accentPrimary,
                color: TOKENS.accentPrimary,
                bgcolor: TOKENS.accentPrimarySoft,
                '&:hover': { bgcolor: '#CBE7FA', borderColor: TOKENS.accentPrimary },
              }}
            >
              Preview Synthetic Sample Dossier
            </Button>
          </Stack>
        </Paper>
      )}

      {/* 3. Core Spectrums */}
      <Box component="section">
        <SectionHeader
          num="01"
          title="Core Spectrums"
          subtitle="Click any spectrum to expand supporting & counter-evidence quotes"
        />
        {dossier.core_spectrums.length === 0 ? (
          <EmptySectionCard message="Core spectrums will appear once pd-profile generates your dossier." />
        ) : (
          <Stack spacing={1.5}>
            {dossier.core_spectrums.map((item) => {
              const expanded = expandedId === item.evidence.evidence_id;
              const swing = Math.round(item.max_score - item.min_score);
              return (
                <Paper
                  key={item.id}
                  variant="outlined"
                  onClick={() => toggleExpand(item.evidence.evidence_id)}
                  sx={{
                    p: 2.25,
                    cursor: 'pointer',
                    borderColor: expanded ? TOKENS.accentPrimary : TOKENS.borderHairline,
                    transition: 'border-color 0.14s ease',
                    '&:hover': { borderColor: TOKENS.accentPrimary },
                  }}
                >
                  <Box
                    sx={{
                      display: 'grid',
                      gridTemplateColumns: { xs: '1fr', sm: '1fr auto 1fr' },
                      alignItems: 'center',
                      gap: 1,
                      mb: 0.5,
                    }}
                  >
                    <Typography sx={{ fontSize: '0.88rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                      {item.left_pole}
                    </Typography>
                    <Stack direction="row" spacing={0.75} alignItems="center" justifyContent="center">
                      <Box
                        component="span"
                        sx={{
                          fontSize: '0.68rem',
                          fontWeight: 600,
                          px: 1,
                          py: 0.2,
                          borderRadius: '999px',
                          bgcolor:
                            item.stability_label === 'state_dependent'
                              ? TOKENS.negativeSoft
                              : TOKENS.subtleBg,
                          color:
                            item.stability_label === 'state_dependent'
                              ? TOKENS.negative
                              : TOKENS.textSecondary,
                        }}
                      >
                        {STABILITY_LABELS[item.stability_label]}
                      </Box>
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.7rem',
                          color: TOKENS.textMuted,
                        }}
                      >
                        {swing} pt band
                      </Typography>
                    </Stack>
                    <Typography
                      sx={{
                        fontSize: '0.88rem',
                        fontWeight: 600,
                        color: TOKENS.textPrimary,
                        textAlign: { xs: 'left', sm: 'right' },
                      }}
                    >
                      {item.right_pole}
                    </Typography>
                  </Box>

                  <SpectrumSvg item={item} />

                  <Stack direction="row" alignItems="center" justifyContent="space-between" spacing={2} sx={{ mt: 0.5 }}>
                    <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textSecondary }}>
                      {item.interpretation}
                    </Typography>
                    <Typography
                      sx={{
                        fontFamily: TOKENS.fontMono,
                        fontSize: '0.71rem',
                        color: expanded ? TOKENS.accentPrimary : TOKENS.textMuted,
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {item.evidence.supporting_quotes.length}+ / {item.evidence.counter_evidence_quotes.length}−
                      {expanded ? ' ▾' : ' ▸'}
                    </Typography>
                  </Stack>

                  <Collapse in={expanded} unmountOnExit>
                    <EvidenceQuoteAccordion
                      bundle={item.evidence}
                      isSample={isSample}
                      onOpenEntryId={onOpenEntryId}
                    />
                  </Collapse>
                </Paper>
              );
            })}
          </Stack>
        )}
      </Box>

      {/* 4. Big Five (OCEAN) Profile */}
      <Box component="section">
        <SectionHeader
          num="02"
          title="Big Five (OCEAN) Profile"
          subtitle="Domain scores (0–100) with facet-level bars and confidence indicators"
        />
        {dossier.ocean_profile.length === 0 ? (
          <EmptySectionCard message="OCEAN profile and facet breakdowns will appear once pd-profile completes." />
        ) : (
          <Paper variant="outlined" sx={{ p: { xs: 2.25, md: 3 } }}>
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', lg: '330px minmax(0, 1fr)' },
                gap: 3,
                alignItems: 'start',
              }}
            >
              <Box sx={{ position: { lg: 'sticky' }, top: { lg: 84 }, textAlign: 'center' }}>
                <OceanRadarSvg traits={dossier.ocean_profile} />
                <Typography sx={{ fontSize: '0.75rem', color: TOKENS.textMuted, mt: 0.5 }}>
                  Solid polygon = longitudinal mean · Dashed envelope = historical peak state
                </Typography>
              </Box>

              <Stack spacing={1.75}>
                {dossier.ocean_profile.map((trait) => {
                  const dots = CONFIDENCE_DOTS[trait.confidence];
                  const expanded = expandedId === trait.evidence.evidence_id;
                  return (
                    <Box
                      key={trait.code}
                      sx={{
                        border: `1px solid ${TOKENS.borderHairline}`,
                        borderRadius: '10px',
                        p: 2,
                      }}
                    >
                      <Box
                        onClick={() => toggleExpand(trait.evidence.evidence_id)}
                        sx={{ cursor: 'pointer' }}
                      >
                        <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 0.85 }}>
                          <Box
                            component="span"
                            sx={{
                              fontFamily: TOKENS.fontMono,
                              fontSize: '0.76rem',
                              fontWeight: 700,
                              color: TOKENS.accentPrimary,
                              bgcolor: TOKENS.accentPrimarySoft,
                              px: 0.85,
                              py: 0.15,
                              borderRadius: '5px',
                            }}
                          >
                            {trait.code}
                          </Box>
                          <Typography sx={{ fontFamily: TOKENS.fontSerif, fontWeight: 600, fontSize: '1.02rem' }}>
                            {trait.name}
                          </Typography>
                          <Typography
                            title={CONFIDENCE_LABELS[trait.confidence]}
                            sx={{ fontSize: '0.68rem', letterSpacing: '0.1em', color: TOKENS.accentPrimary }}
                          >
                            {'●'.repeat(dots)}
                            {'○'.repeat(3 - dots)}
                          </Typography>
                          <Typography
                            sx={{
                              ml: 'auto',
                              fontFamily: TOKENS.fontMono,
                              fontSize: '0.96rem',
                              fontWeight: 700,
                              color: TOKENS.accentPrimary,
                            }}
                          >
                            {trait.score.toFixed(0)}
                          </Typography>
                        </Stack>

                        <Box sx={{ position: 'relative', height: 8, borderRadius: '999px', bgcolor: TOKENS.subtleBg, mb: 0.85 }}>
                          <Box
                            sx={{
                              width: `${clampScore(trait.score)}%`,
                              height: '100%',
                              borderRadius: '999px',
                              bgcolor: TOKENS.accentPrimary,
                            }}
                          />
                        </Box>

                        <Typography sx={{ fontSize: '0.81rem', color: TOKENS.textSecondary }}>
                          {trait.summary}
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'grid',
                          gridTemplateColumns: { xs: '1fr', sm: 'repeat(3, minmax(0, 1fr))' },
                          gap: 1,
                          mt: 1.5,
                        }}
                      >
                        {trait.facets.map((facet) => {
                          const fDots = CONFIDENCE_DOTS[facet.confidence];
                          const fExpanded = expandedId === facet.evidence.evidence_id;
                          return (
                            <Box
                              key={facet.id}
                              onClick={() => toggleExpand(facet.evidence.evidence_id)}
                              sx={{
                                p: 1.1,
                                borderRadius: '8px',
                                border: `1px solid ${fExpanded ? TOKENS.accentPrimary : TOKENS.borderHairline}`,
                                bgcolor: TOKENS.canvasBg,
                                cursor: 'pointer',
                                '&:hover': { borderColor: TOKENS.accentPrimary },
                              }}
                            >
                              <Stack direction="row" justifyContent="space-between" spacing={0.5} sx={{ mb: 0.5 }}>
                                <Typography sx={{ fontSize: '0.74rem', color: TOKENS.textSecondary }}>
                                  {facet.name}
                                </Typography>
                                <Typography
                                  sx={{
                                    fontFamily: TOKENS.fontMono,
                                    fontSize: '0.74rem',
                                    fontWeight: 700,
                                    color: TOKENS.textPrimary,
                                  }}
                                >
                                  {facet.score.toFixed(0)}
                                </Typography>
                              </Stack>
                              <Box sx={{ height: 5, borderRadius: '999px', bgcolor: TOKENS.borderHairline, overflow: 'hidden' }}>
                                <Box
                                  sx={{
                                    width: `${clampScore(facet.score)}%`,
                                    height: '100%',
                                    borderRadius: '999px',
                                    bgcolor: '#4E7A9B',
                                  }}
                                />
                              </Box>
                              <Typography sx={{ fontSize: '0.65rem', color: TOKENS.textMuted, mt: 0.45 }}>
                                {'●'.repeat(fDots)}
                                {'○'.repeat(3 - fDots)} {facet.confidence}
                              </Typography>
                            </Box>
                          );
                        })}
                      </Box>

                      <Collapse in={expanded} unmountOnExit>
                        <EvidenceQuoteAccordion
                          bundle={trait.evidence}
                          isSample={isSample}
                          onOpenEntryId={onOpenEntryId}
                        />
                      </Collapse>

                      {trait.facets.map((facet) => (
                        <Collapse key={`${facet.id}-ev`} in={expandedId === facet.evidence.evidence_id} unmountOnExit>
                          <EvidenceQuoteAccordion
                            bundle={facet.evidence}
                            isSample={isSample}
                            onOpenEntryId={onOpenEntryId}
                          />
                        </Collapse>
                      ))}
                    </Box>
                  );
                })}
              </Stack>
            </Box>
          </Paper>
        )}
      </Box>

      {/* 5. Cross-Source Delta (Dumbbell Chart) */}
      <Box component="section">
        <SectionHeader
          num="03"
          title="Cross-Source Delta"
          subtitle="Gaps between lived behavior (journal / therapy) and aspirational self (reflection / book)"
        />
        {dossier.cross_source_deltas.length === 0 ? (
          <EmptySectionCard message="Cross-source deltas will appear once multiple modalities are analyzed." />
        ) : (
          <Paper variant="outlined" sx={{ p: { xs: 2.25, md: 3 } }}>
            <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
              {SOURCE_ORDER.map((src) => (
                <SourceBadge key={src} source={src} />
              ))}
              <Typography sx={{ ml: 'auto', fontSize: '0.75rem', color: TOKENS.textMuted }}>
                Spreads &ge; 25 pts highlighted as active growth edges
              </Typography>
            </Stack>

            <Stack spacing={1.5}>
              {dossier.cross_source_deltas.map((item) => {
                const expanded = expandedId === item.evidence.evidence_id;
                return (
                  <Box
                    key={item.id}
                    onClick={() => toggleExpand(item.evidence.evidence_id)}
                    sx={{
                      p: 2,
                      borderRadius: '10px',
                      border: `1px solid ${expanded ? TOKENS.accentPrimary : TOKENS.borderHairline}`,
                      cursor: 'pointer',
                      '&:hover': { borderColor: TOKENS.accentPrimary },
                    }}
                  >
                    <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={1} sx={{ mb: 0.5 }}>
                      <Typography sx={{ fontSize: '0.94rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                        {item.dimension}
                      </Typography>
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.71rem',
                          color: expanded ? TOKENS.accentPrimary : TOKENS.textMuted,
                        }}
                      >
                        {item.evidence.supporting_quotes.length}+ / {item.evidence.counter_evidence_quotes.length}−
                        {expanded ? ' ▾' : ' ▸'}
                      </Typography>
                    </Stack>

                    <DumbbellSvg item={item} />

                    <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textSecondary, mt: 0.5 }}>
                      {item.tension_summary}
                    </Typography>

                    <Collapse in={expanded} unmountOnExit>
                      <EvidenceQuoteAccordion
                        bundle={item.evidence}
                        isSample={isSample}
                        onOpenEntryId={onOpenEntryId}
                      />
                    </Collapse>
                  </Box>
                );
              })}
            </Stack>
          </Paper>
        )}
      </Box>

      {/* 6. Behavioral Telemetry, Life-Era Evolution & Recurring Loops */}
      {(dossier.telemetry_strip.length > 0 ||
        (dossier.temporal_evolution?.length ?? 0) > 0 ||
        (dossier.recurring_loops?.length ?? 0) > 0) && (
        <Box component="section">
          <SectionHeader
            num="04"
            title="Telemetry, Life Eras & Recurring Loops"
            subtitle="Zero-LLM baselines, frequency-normalized era shifts & long-gap semantic returns"
          />

          <Stack spacing={3}>
            {dossier.telemetry_strip.length > 0 && (
              <Box
                sx={{
                  display: 'grid',
                  gridTemplateColumns: {
                    xs: '1fr',
                    sm: 'repeat(2, minmax(0, 1fr))',
                    lg: 'repeat(5, minmax(0, 1fr))',
                  },
                  gap: 1.5,
                }}
              >
                {dossier.telemetry_strip.map((series) => (
                  <Paper key={series.id} variant="outlined" sx={{ p: 2, minWidth: 0 }}>
                    <Typography sx={{ fontSize: '0.73rem', fontWeight: 600, color: TOKENS.textSecondary, mb: 0.4 }}>
                      {series.label}
                    </Typography>
                    <Typography
                      sx={{
                        fontSize: '1.35rem',
                        fontWeight: 700,
                        color: TOKENS.textPrimary,
                        fontVariantNumeric: 'tabular-nums',
                        lineHeight: 1.15,
                      }}
                    >
                      {series.current_display}
                    </Typography>
                    <Typography sx={{ fontSize: '0.69rem', color: TOKENS.textMuted, mt: 0.25, mb: 1 }}>
                      {series.delta_label}
                    </Typography>
                    <TelemetrySparkline series={series} />
                    {series.points.length > 0 && (
                      <Stack
                        direction="row"
                        justifyContent="space-between"
                        sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.64rem', color: TOKENS.textMuted, mt: 0.35 }}
                      >
                        <span>{series.points[0].period}</span>
                        <span>{series.points[series.points.length - 1].period}</span>
                      </Stack>
                    )}
                  </Paper>
                ))}
              </Box>
            )}

            {/* Lens 4: Temporal / Life-Era Evolution */}
            {(dossier.temporal_evolution?.length ?? 0) > 0 && (
              <Box>
                <Stack
                  direction="row"
                  alignItems="baseline"
                  justifyContent="space-between"
                  flexWrap="wrap"
                  spacing={1}
                  sx={{ mb: 1.25 }}
                >
                  <Typography variant="h6" sx={{ fontSize: '1.12rem' }}>
                    Life-Era Evolution
                  </Typography>
                  <Typography sx={{ fontSize: '0.76rem', color: TOKENS.textMuted }}>
                    Equal-count chronological thirds normalized for writing cadence &amp; entry length
                  </Typography>
                </Stack>

                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', md: 'repeat(3, minmax(0, 1fr))' },
                    gap: 1.75,
                  }}
                >
                  {(dossier.temporal_evolution ?? []).map((era, idx) => (
                    <Paper
                      key={era.era}
                      variant="outlined"
                      sx={{
                        p: 2.25,
                        bgcolor: '#FFFFFF',
                        border: '1px solid #E7E5E4',
                        borderTop: `3px solid ${
                          idx === 0 ? '#78716C' : idx === 1 ? '#4E7A9B' : TOKENS.accentPrimary
                        }`,
                      }}
                    >
                      <Stack
                        direction="row"
                        alignItems="baseline"
                        justifyContent="space-between"
                        spacing={1}
                        sx={{ mb: 0.35 }}
                      >
                        <Typography
                          sx={{
                            fontFamily: TOKENS.fontSerif,
                            fontSize: '1.04rem',
                            fontWeight: 600,
                            color: TOKENS.textPrimary,
                          }}
                        >
                          {era.era}
                        </Typography>
                        <Typography
                          sx={{
                            fontFamily: TOKENS.fontMono,
                            fontSize: '0.7rem',
                            color: TOKENS.textMuted,
                            fontVariantNumeric: 'tabular-nums',
                          }}
                        >
                          {era.entry_count.toLocaleString()} entries
                        </Typography>
                      </Stack>

                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.72rem',
                          color: TOKENS.textMuted,
                          fontVariantNumeric: 'tabular-nums',
                          mb: 1.25,
                        }}
                      >
                        {era.date_range}
                      </Typography>

                      <Box
                        sx={{
                          display: 'grid',
                          gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                          gap: 0.75,
                          p: 1.1,
                          mb: 1.25,
                          borderRadius: '8px',
                          bgcolor: '#FAFAF9',
                          border: '1px solid #E7E5E4',
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        <Box>
                          <Typography sx={{ fontSize: '0.64rem', color: TOKENS.textMuted, textTransform: 'uppercase' }}>
                            Cadence
                          </Typography>
                          <Typography sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.78rem', fontWeight: 600 }}>
                            {era.entries_per_month.toFixed(1)}/mo
                          </Typography>
                        </Box>
                        <Box>
                          <Typography sx={{ fontSize: '0.64rem', color: TOKENS.textMuted, textTransform: 'uppercase' }}>
                            Avg Length
                          </Typography>
                          <Typography sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.78rem', fontWeight: 600 }}>
                            {Math.round(era.words_per_entry)}w
                          </Typography>
                        </Box>
                        <Box>
                          <Typography sx={{ fontSize: '0.64rem', color: TOKENS.textMuted, textTransform: 'uppercase' }}>
                            Valence
                          </Typography>
                          <Typography
                            sx={{
                              fontFamily: TOKENS.fontMono,
                              fontSize: '0.78rem',
                              fontWeight: 600,
                              color:
                                era.mean_valence === null
                                  ? TOKENS.textSecondary
                                  : era.mean_valence >= 0
                                    ? TOKENS.positive
                                    : TOKENS.negative,
                            }}
                          >
                            {formatSignedValence(era.mean_valence)}
                          </Typography>
                        </Box>
                      </Box>

                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.71rem',
                          color: TOKENS.textMuted,
                          mb: 1.1,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        Energy {era.mean_energy !== null ? era.mean_energy.toFixed(2) : '—'}/5 &middot; I-ratio{' '}
                        {era.mean_i_ratio !== null ? `${(era.mean_i_ratio * 100).toFixed(1)}%` : '—'}
                      </Typography>

                      {era.key_shift && (
                        <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textSecondary, lineHeight: 1.52, mb: 1.25 }}>
                          {era.key_shift}
                        </Typography>
                      )}

                      {era.top_tags.length > 0 && (
                        <Stack direction="row" spacing={0.6} flexWrap="wrap" useFlexGap>
                          {era.top_tags.slice(0, 5).map((tag) =>
                            !isSample && onJumpToTag ? (
                              <Box
                                key={tag}
                                component="button"
                                type="button"
                                onClick={() => onJumpToTag(tag)}
                                title={`Filter Archive by #${tag}`}
                                sx={{
                                  appearance: 'none',
                                  border: `1px solid ${TOKENS.borderHairline}`,
                                  bgcolor: '#FAFAF9',
                                  color: TOKENS.accentPrimary,
                                  borderRadius: '999px',
                                  px: 0.9,
                                  py: 0.2,
                                  fontSize: '0.69rem',
                                  fontWeight: 500,
                                  cursor: 'pointer',
                                  '&:hover': { bgcolor: TOKENS.accentPrimarySoft, borderColor: TOKENS.accentPrimary },
                                }}
                              >
                                #{tag}
                              </Box>
                            ) : (
                              <Box
                                key={tag}
                                component="span"
                                sx={{
                                  border: `1px solid ${TOKENS.borderHairline}`,
                                  bgcolor: '#FAFAF9',
                                  color: TOKENS.textSecondary,
                                  borderRadius: '999px',
                                  px: 0.9,
                                  py: 0.2,
                                  fontSize: '0.69rem',
                                }}
                              >
                                #{tag}
                              </Box>
                            ),
                          )}
                        </Stack>
                      )}
                    </Paper>
                  ))}
                </Box>
              </Box>
            )}

            {/* Lens 5: Recurring Semantic Loops */}
            {(dossier.recurring_loops?.length ?? 0) > 0 && (
              <Box>
                <Stack
                  direction="row"
                  alignItems="baseline"
                  justifyContent="space-between"
                  flexWrap="wrap"
                  spacing={1}
                  sx={{ mb: 1.25 }}
                >
                  <Typography variant="h6" sx={{ fontSize: '1.12rem' }}>
                    Recurring Semantic Loops
                  </Typography>
                  <Typography sx={{ fontSize: '0.76rem', color: TOKENS.textMuted }}>
                    High-similarity vector pairs (cosine &ge; 0.85) separated by 6–24 months
                  </Typography>
                </Stack>

                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', lg: 'repeat(2, minmax(0, 1fr))' },
                    gap: 1.75,
                    alignItems: 'start',
                  }}
                >
                  {(dossier.recurring_loops ?? []).map((rloop, idx) => (
                    <Paper
                      key={`${rloop.a_entry_id}-${rloop.b_entry_id}-${idx}`}
                      variant="outlined"
                      sx={{
                        p: 2.1,
                        bgcolor: '#FFFFFF',
                        border: '1px solid #E7E5E4',
                      }}
                    >
                      <Stack
                        direction="row"
                        alignItems="center"
                        justifyContent="space-between"
                        spacing={1}
                        flexWrap="wrap"
                        useFlexGap
                        sx={{ mb: 0.65 }}
                      >
                        <Typography sx={{ fontSize: '0.92rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                          {rloop.loop_label}
                        </Typography>
                        <Box
                          component="span"
                          sx={{
                            fontFamily: TOKENS.fontMono,
                            fontSize: '0.69rem',
                            fontWeight: 600,
                            px: 0.95,
                            py: 0.2,
                            borderRadius: '999px',
                            bgcolor: TOKENS.accentPrimarySoft,
                            color: TOKENS.accentPrimary,
                            fontVariantNumeric: 'tabular-nums',
                          }}
                        >
                          sim {rloop.similarity.toFixed(3)} &middot; {rloop.gap_days}d gap
                        </Box>
                      </Stack>

                      {rloop.pattern_note && (
                        <Typography sx={{ fontSize: '0.81rem', color: TOKENS.textSecondary, lineHeight: 1.5, mb: 1.25 }}>
                          {rloop.pattern_note}
                        </Typography>
                      )}

                      <Stack spacing={0.85}>
                        {[
                          { date: rloop.a_date, eid: rloop.a_entry_id, quote: rloop.a_quote },
                          { date: rloop.b_date, eid: rloop.b_entry_id, quote: rloop.b_quote },
                        ].map((leg, legIdx) => (
                          <Box
                            key={`${leg.eid}-${legIdx}`}
                            sx={{
                              borderLeft: `2.5px solid ${legIdx === 0 ? '#78716C' : TOKENS.accentPrimary}`,
                              bgcolor: '#FAFAF9',
                              borderRadius: '0 8px 8px 0',
                              px: 1.35,
                              py: 0.85,
                            }}
                          >
                            <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 0.25 }}>
                              <Typography
                                sx={{
                                  fontFamily: TOKENS.fontMono,
                                  fontSize: '0.7rem',
                                  color: TOKENS.textMuted,
                                  fontVariantNumeric: 'tabular-nums',
                                }}
                              >
                                {leg.date ?? 'Undated'}
                              </Typography>
                              {isSample ? (
                                <Typography
                                  component="span"
                                  sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.7rem', color: TOKENS.textMuted }}
                                >
                                  #entry_{leg.eid}
                                </Typography>
                              ) : (
                                <Box
                                  component="button"
                                  type="button"
                                  onClick={() => onOpenEntryId(leg.eid)}
                                  sx={{
                                    appearance: 'none',
                                    border: 'none',
                                    bgcolor: 'transparent',
                                    p: 0,
                                    cursor: 'pointer',
                                    fontFamily: TOKENS.fontMono,
                                    fontSize: '0.7rem',
                                    color: TOKENS.accentPrimary,
                                    '&:hover': { textDecoration: 'underline' },
                                  }}
                                >
                                  #entry_{leg.eid} &rarr;
                                </Box>
                              )}
                            </Stack>
                            <Typography
                              sx={{
                                fontFamily: TOKENS.fontSerif,
                                fontSize: '0.86rem',
                                lineHeight: 1.5,
                                color: TOKENS.textPrimary,
                              }}
                            >
                              &ldquo;{leg.quote}&rdquo;
                            </Typography>
                          </Box>
                        ))}
                      </Stack>
                    </Paper>
                  ))}
                </Box>
              </Box>
            )}
          </Stack>
        </Box>
      )}

      {/* 7. Lens 6: Relational & Entity Valence */}
      <Box component="section">
        <SectionHeader
          num="05"
          title="Relational & Entity Valence"
          subtitle="Surrounding sentiment, I-ratio & 48h trailing valence shift across recurring mentions"
        />
        {!dossier.entity_valence || dossier.entity_valence.status === 'insufficient_signal' ? (
          <EmptySectionCard message="Entity valence statistics will appear once pd-profile analyzes repeated mentions." />
        ) : (
          <Stack spacing={1.75}>
            <Box
              sx={{
                px: 1.75,
                py: 1.15,
                borderRadius: '0 8px 8px 0',
                bgcolor: '#FAFAF9',
                border: '1px solid #E7E5E4',
                borderLeft: `3px solid ${TOKENS.borderStrong}`,
              }}
            >
              <Typography sx={{ fontSize: '0.79rem', color: TOKENS.textSecondary, lineHeight: 1.48 }}>
                <strong>Correlation disclaimer:</strong> {dossier.entity_valence.disclaimer}
              </Typography>
            </Box>

            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', lg: 'repeat(2, minmax(0, 1fr))' },
                gap: 2.25,
                alignItems: 'start',
              }}
            >
              <EntityValenceCard
                title="Lower-Valence Mentions"
                subtitle="People or contexts most correlated with lower mood or friction (click to inspect in Archive)"
                tone="draining"
                items={dossier.entity_valence.draining}
                isSample={isSample}
                onJumpToEntity={onJumpToEntity}
              />
              <EntityValenceCard
                title="Higher-Valence Mentions"
                subtitle="People or contexts most correlated with above-baseline mood & energy"
                tone="lifting"
                items={dossier.entity_valence.lifting}
                isSample={isSample}
                onJumpToEntity={onJumpToEntity}
              />
            </Box>
          </Stack>
        )}
      </Box>

      {/* 8. The Mirrors: Hard Truths & Unnoticed Strengths */}
      <Box component="section">
        <SectionHeader
          num="06"
          title="The Mirrors"
          subtitle="Evidence-backed friction points & under-credited strengths (≥ 3 dated receipts per claim)"
        />
        {!dossier.mirrors ? (
          <EmptySectionCard message="Hard Truths and Unnoticed Strengths will appear once pd-profile generates your Mirrors report." />
        ) : (
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', lg: 'repeat(2, minmax(0, 1fr))' },
              gap: 2.25,
              alignItems: 'start',
            }}
          >
            {/* Left Card: Hard Truths (Collapsed by default behind explicit toggle) */}
            <Paper
              variant="outlined"
              sx={{
                p: 2.5,
                bgcolor: '#FAFAF9',
                border: '1px solid #E7E5E4',
                borderTop: '3px solid #9F4A3C',
              }}
            >
              <Stack
                direction="row"
                alignItems="center"
                justifyContent="space-between"
                spacing={1.25}
                flexWrap="wrap"
                useFlexGap
                sx={{ mb: 1 }}
              >
                <Box>
                  <Typography
                    sx={{
                      fontFamily: TOKENS.fontSerif,
                      fontSize: '1.14rem',
                      fontWeight: 600,
                      color: TOKENS.textPrimary,
                    }}
                  >
                    Hard Truths &amp; Friction
                  </Typography>
                  <Typography sx={{ fontSize: '0.77rem', color: TOKENS.textMuted }}>
                    Say–do gaps, draining patterns &amp; avoided conclusions — gated so you choose when to review.
                  </Typography>
                </Box>
                {dossier.mirrors.blind_spots_and_friction.status !== 'insufficient_signal' &&
                  dossier.mirrors.blind_spots_and_friction.items.length > 0 && (
                    <Button
                      size="small"
                      variant={revealHardTruths ? 'outlined' : 'contained'}
                      startIcon={
                        revealHardTruths ? (
                          <VisibilityOffOutlinedIcon sx={{ fontSize: 16 }} />
                        ) : (
                          <VisibilityOutlinedIcon sx={{ fontSize: 16 }} />
                        )
                      }
                      onClick={() => setRevealHardTruths((prev) => !prev)}
                      sx={{
                        borderRadius: '8px',
                        px: 1.5,
                        py: 0.55,
                        fontSize: '0.78rem',
                        fontWeight: 600,
                        ...(revealHardTruths
                          ? {
                              borderColor: '#D9B6AF',
                              color: '#9F4A3C',
                              bgcolor: '#FFFFFF',
                              '&:hover': { borderColor: '#9F4A3C', bgcolor: '#FBECE9' },
                            }
                          : {
                              bgcolor: '#9F4A3C',
                              color: '#FFFFFF',
                              boxShadow: 'none',
                              '&:hover': { bgcolor: '#843B2F', boxShadow: 'none' },
                            }),
                      }}
                    >
                      {revealHardTruths
                        ? 'Hide Hard Truths'
                        : `Reveal Hard Truths (${dossier.mirrors.blind_spots_and_friction.items.length})`}
                    </Button>
                  )}
              </Stack>

              {dossier.mirrors.blind_spots_and_friction.status === 'insufficient_signal' ||
              dossier.mirrors.blind_spots_and_friction.items.length === 0 ? (
                <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textMuted, mt: 1 }}>
                  {dossier.mirrors.blind_spots_and_friction.summary ||
                    'Insufficient corroborated signal meeting the 3-receipt dated threshold.'}
                </Typography>
              ) : (
                <Collapse in={revealHardTruths} unmountOnExit>
                  <Box sx={{ mt: 1.5, pt: 1.5, borderTop: '1px solid #E7E5E4' }}>
                    {dossier.mirrors.blind_spots_and_friction.summary && (
                      <Typography
                        sx={{
                          fontSize: '0.85rem',
                          color: TOKENS.textSecondary,
                          lineHeight: 1.55,
                          mb: 1.75,
                        }}
                      >
                        {dossier.mirrors.blind_spots_and_friction.summary}
                      </Typography>
                    )}
                    <Stack spacing={1.25}>
                      {dossier.mirrors.blind_spots_and_friction.items.map((item, idx) => {
                        const key = `mirror-hard-${idx}`;
                        return (
                          <MirrorReceiptAccordion
                            key={key}
                            itemKey={key}
                            tone="hard"
                            category={item.category}
                            title={item.claim}
                            description={item.the_pattern}
                            receipts={item.the_receipts}
                            counterLabel="Steelman Counter"
                            counterText={item.steelman_counter}
                            expanded={expandedId === key}
                            onToggle={toggleExpand}
                            isSample={isSample}
                            onOpenEntryId={onOpenEntryId}
                          />
                        );
                      })}
                    </Stack>
                  </Box>
                </Collapse>
              )}
            </Paper>

            {/* Right Card: Unnoticed Strengths & Growth (Visible by default) */}
            <Paper
              variant="outlined"
              sx={{
                p: 2.5,
                bgcolor: '#FAFAF9',
                border: '1px solid #E7E5E4',
                borderTop: '3px solid #2F6F4E',
              }}
            >
              <Box sx={{ mb: 1.5 }}>
                <Typography
                  sx={{
                    fontFamily: TOKENS.fontSerif,
                    fontSize: '1.14rem',
                    fontWeight: 600,
                    color: TOKENS.textPrimary,
                  }}
                >
                  Unnoticed Strengths &amp; Growth
                </Typography>
                <Typography sx={{ fontSize: '0.77rem', color: TOKENS.textMuted }}>
                  Quiet competence, values under friction &amp; longitudinal recovery you tend to downplay.
                </Typography>
              </Box>

              {dossier.mirrors.unnoticed_strengths.status === 'insufficient_signal' ||
              dossier.mirrors.unnoticed_strengths.items.length === 0 ? (
                <Typography sx={{ fontSize: '0.84rem', color: TOKENS.textMuted }}>
                  {dossier.mirrors.unnoticed_strengths.summary ||
                    'Insufficient corroborated signal meeting the 3-receipt dated threshold.'}
                </Typography>
              ) : (
                <>
                  {dossier.mirrors.unnoticed_strengths.summary && (
                    <Typography
                      sx={{
                        fontSize: '0.85rem',
                        color: TOKENS.textSecondary,
                        lineHeight: 1.55,
                        mb: 1.75,
                      }}
                    >
                      {dossier.mirrors.unnoticed_strengths.summary}
                    </Typography>
                  )}
                  <Stack spacing={1.25}>
                    {dossier.mirrors.unnoticed_strengths.items.map((item, idx) => {
                      const key = `mirror-strength-${idx}`;
                      return (
                        <MirrorReceiptAccordion
                          key={key}
                          itemKey={key}
                          tone="strength"
                          category={item.category}
                          title={item.headline}
                          description={item.why_it_goes_unnoticed}
                          receipts={item.the_receipts}
                          counterLabel="Reality Check"
                          counterText={item.reality_check}
                          expanded={expandedId === key}
                          onToggle={toggleExpand}
                          isSample={isSample}
                          onOpenEntryId={onOpenEntryId}
                        />
                      );
                    })}
                  </Stack>
                </>
              )}
            </Paper>
          </Box>
        )}
      </Box>

      {/* 9. Actionable Playbook */}
      <Box component="section">
        <SectionHeader
          num="07"
          title="Actionable Playbook"
          subtitle="Operating manual, targeted 14-day experiments & blind-spot prompts"
        />
        {!hasPlaybook ? (
          <EmptySectionCard message="Your Operating Manual, 14-Day Experiments, and Blind-Spot Prompts will populate after running pd-profile." />
        ) : (
          <Stack spacing={3}>
            {/* 3-Column Operating Manual */}
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', md: 'repeat(3, minmax(0, 1fr))' },
                gap: 2,
              }}
            >
              {(
                [
                  {
                    title: 'Energy & Recharge Triggers',
                    accent: TOKENS.positive,
                    items: dossier.operating_manual.energy_recharge_triggers,
                  },
                  {
                    title: 'Early Warning Signs',
                    accent: TOKENS.negative,
                    items: dossier.operating_manual.early_warning_signs,
                  },
                  {
                    title: 'High-Leverage Environments',
                    accent: TOKENS.accentPrimary,
                    items: dossier.operating_manual.high_leverage_environments,
                  },
                ]
              ).map((col) => (
                <Paper
                  key={col.title}
                  variant="outlined"
                  sx={{ p: 2.25, borderTop: `3px solid ${col.accent}` }}
                >
                  <Typography
                    sx={{
                      fontFamily: TOKENS.fontSerif,
                      fontSize: '1.05rem',
                      fontWeight: 600,
                      color: TOKENS.textPrimary,
                      mb: 1.5,
                    }}
                  >
                    {col.title}
                  </Typography>
                  <Stack spacing={1.25}>
                    {col.items.map((bullet) => {
                      const expanded = expandedId === bullet.evidence.evidence_id;
                      return (
                        <Box
                          key={bullet.evidence.evidence_id}
                          onClick={() => toggleExpand(bullet.evidence.evidence_id)}
                          sx={{
                            p: 1.5,
                            borderRadius: '8px',
                            border: `1px solid ${expanded ? col.accent : TOKENS.borderHairline}`,
                            bgcolor: TOKENS.canvasBg,
                            cursor: 'pointer',
                            '&:hover': { borderColor: col.accent },
                          }}
                        >
                          <Typography sx={{ fontSize: '0.86rem', fontWeight: 600, mb: 0.4 }}>
                            {bullet.headline}
                          </Typography>
                          <Typography sx={{ fontSize: '0.79rem', color: TOKENS.textSecondary, lineHeight: 1.48 }}>
                            {bullet.detail}
                          </Typography>
                          <Collapse in={expanded} unmountOnExit>
                            <EvidenceQuoteAccordion
                              bundle={bullet.evidence}
                              isSample={isSample}
                              onOpenEntryId={onOpenEntryId}
                            />
                          </Collapse>
                        </Box>
                      );
                    })}
                  </Stack>
                </Paper>
              ))}
            </Box>

            {/* Targeted 14-Day Experiments */}
            {dossier.experiments.length > 0 && (
              <Stack spacing={1.5}>
                <Typography variant="h6" sx={{ fontSize: '1.15rem' }}>
                  Targeted 14-Day Experiments
                </Typography>
                {dossier.experiments.map((exp, idx) => {
                  const expanded = expandedId === exp.evidence.evidence_id;
                  return (
                    <Paper
                      key={exp.id}
                      variant="outlined"
                      onClick={() => toggleExpand(exp.evidence.evidence_id)}
                      sx={{
                        p: 2.5,
                        cursor: 'pointer',
                        borderColor: expanded ? TOKENS.accentPrimary : TOKENS.borderHairline,
                        '&:hover': { borderColor: TOKENS.accentPrimary },
                      }}
                    >
                      <Stack direction="row" alignItems="center" spacing={1.25} flexWrap="wrap" useFlexGap sx={{ mb: 1.75 }}>
                        <Typography
                          sx={{
                            fontFamily: TOKENS.fontMono,
                            fontSize: '0.74rem',
                            fontWeight: 700,
                            color: TOKENS.accentPrimary,
                          }}
                        >
                          EXP {String(idx + 1).padStart(2, '0')}
                        </Typography>
                        <Typography sx={{ fontFamily: TOKENS.fontSerif, fontSize: '1.12rem', fontWeight: 600 }}>
                          {exp.title}
                        </Typography>
                        <Box
                          component="span"
                          sx={{
                            fontSize: '0.7rem',
                            fontWeight: 600,
                            px: 1.1,
                            py: 0.22,
                            borderRadius: '999px',
                            bgcolor: TOKENS.accentPrimarySoft,
                            color: TOKENS.accentPrimary,
                          }}
                        >
                          {exp.duration_days}-day protocol
                        </Box>
                        <ExpandMoreIcon
                          sx={{
                            ml: 'auto',
                            fontSize: 18,
                            color: TOKENS.textMuted,
                            transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)',
                            transition: 'transform 0.2s ease',
                          }}
                        />
                      </Stack>

                      <Box
                        sx={{
                          display: 'grid',
                          gridTemplateColumns: { xs: '1fr', md: '1fr 1fr 1.15fr 0.95fr' },
                          gap: 1.25,
                        }}
                      >
                        {(
                          [
                            { label: '01 · Pattern', body: exp.observed_pattern, highlight: false },
                            { label: '02 · Hypothesis', body: exp.hypothesis, highlight: false },
                            { label: '03 · Action', body: exp.action_to_try, highlight: true },
                            { label: '04 · Signal to Track', body: exp.signal_to_track, highlight: false },
                          ]
                        ).map((step) => (
                          <Box
                            key={step.label}
                            sx={{
                              p: 1.5,
                              borderRadius: '0 0 8px 8px',
                              border: `1px solid ${TOKENS.borderHairline}`,
                              borderTop: `2.5px solid ${step.highlight ? TOKENS.accentPrimary : TOKENS.borderStrong}`,
                              bgcolor: step.highlight ? TOKENS.accentPrimarySoft : TOKENS.canvasBg,
                            }}
                          >
                            <Typography
                              sx={{
                                fontFamily: TOKENS.fontMono,
                                fontSize: '0.66rem',
                                fontWeight: 700,
                                letterSpacing: '0.06em',
                                textTransform: 'uppercase',
                                color: step.highlight ? TOKENS.accentPrimary : TOKENS.textMuted,
                                mb: 0.5,
                              }}
                            >
                              {step.label}
                            </Typography>
                            <Typography sx={{ fontSize: '0.81rem', color: TOKENS.textPrimary, lineHeight: 1.5 }}>
                              {step.body}
                            </Typography>
                          </Box>
                        ))}
                      </Box>

                      <Collapse in={expanded} unmountOnExit>
                        <EvidenceQuoteAccordion
                          bundle={exp.evidence}
                          isSample={isSample}
                          onOpenEntryId={onOpenEntryId}
                        />
                      </Collapse>
                    </Paper>
                  );
                })}
              </Stack>
            )}

            {/* Blind-Spot Journaling Prompts */}
            {dossier.blind_spot_prompts.length > 0 && (
              <Box>
                <Typography variant="h6" sx={{ fontSize: '1.15rem', mb: 1.5 }}>
                  Blind-Spot Journaling Prompts
                </Typography>
                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', md: 'repeat(2, minmax(0, 1fr))' },
                    gap: 1.75,
                  }}
                >
                  {dossier.blind_spot_prompts.map((prompt) => {
                    const expanded = expandedId === prompt.evidence.evidence_id;
                    return (
                      <Paper
                        key={prompt.id}
                        variant="outlined"
                        onClick={() => toggleExpand(prompt.evidence.evidence_id)}
                        sx={{
                          p: 2.5,
                          cursor: 'pointer',
                          borderColor: expanded ? TOKENS.negative : TOKENS.borderHairline,
                          '&:hover': { borderColor: TOKENS.negative },
                        }}
                      >
                        <Typography
                          sx={{
                            fontSize: '0.72rem',
                            fontWeight: 700,
                            letterSpacing: '0.08em',
                            textTransform: 'uppercase',
                            color: TOKENS.negative,
                            mb: 0.5,
                          }}
                        >
                          {prompt.theme}
                        </Typography>
                        <Typography sx={{ fontSize: '0.8rem', color: TOKENS.textMuted, mb: 1.25 }}>
                          {prompt.blind_spot_signal}
                        </Typography>
                        <Typography
                          sx={{
                            fontFamily: TOKENS.fontSerif,
                            fontStyle: 'italic',
                            fontSize: '1.01rem',
                            lineHeight: 1.58,
                            color: TOKENS.textPrimary,
                          }}
                        >
                          &ldquo;{prompt.journaling_prompt}&rdquo;
                        </Typography>

                        <Collapse in={expanded} unmountOnExit>
                          <EvidenceQuoteAccordion
                            bundle={prompt.evidence}
                            isSample={isSample}
                            onOpenEntryId={onOpenEntryId}
                          />
                        </Collapse>
                      </Paper>
                    );
                  })}
                </Box>
              </Box>
            )}
          </Stack>
        )}
      </Box>
    </Stack>
  );
}
