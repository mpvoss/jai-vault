import * as React from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Divider from '@mui/material/Divider';
import Drawer from '@mui/material/Drawer';
import IconButton from '@mui/material/IconButton';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import CloseIcon from '@mui/icons-material/Close';
import ThumbUpOutlinedIcon from '@mui/icons-material/ThumbUpOutlined';
import VisibilityOffOutlinedIcon from '@mui/icons-material/VisibilityOffOutlined';
import type { EntryItem, HighlightItem } from '../models';
import { TOKENS } from '../theme';
import SourceBadge from './SourceBadge';

interface EntryReaderDrawerProps {
  entry: EntryItem | null;
  onClose: () => void;
  onKeepHighlight: (highlightId: number) => void;
  onMuteHighlight: (highlightId: number) => void;
}

function formatValence(val: number): string {
  return val > 0 ? `+${val.toFixed(2)}` : val.toFixed(2);
}

function renderHighlightedContent(content: string, highlights: HighlightItem[]): React.ReactNode {
  const activeQuotes = highlights
    .filter((h) => h.muted === 0 && h.quote.trim().length > 0)
    .map((h) => h.quote.trim());

  if (activeQuotes.length === 0) {
    return content;
  }

  const lowerContent = content.toLowerCase();
  const spans: Array<{ start: number; end: number }> = [];
  for (const q of activeQuotes) {
    const idx = lowerContent.indexOf(q.toLowerCase());
    if (idx !== -1) {
      spans.push({ start: idx, end: idx + q.length });
    }
  }
  if (spans.length === 0) {
    return content;
  }

  spans.sort((a, b) => a.start - b.start);
  const merged: Array<{ start: number; end: number }> = [];
  for (const sp of spans) {
    const last = merged[merged.length - 1];
    if (!last || sp.start >= last.end) {
      merged.push({ ...sp });
    } else if (sp.end > last.end) {
      last.end = sp.end;
    }
  }

  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  merged.forEach((sp, idx) => {
    if (sp.start > cursor) {
      nodes.push(content.slice(cursor, sp.start));
    }
    nodes.push(
      <Box
        component="mark"
        key={`hl-${idx}`}
        sx={{
          bgcolor: 'rgba(11, 74, 119, 0.09)',
          color: 'inherit',
          px: 0.35,
          borderRadius: '3px',
          borderBottom: `2px solid ${TOKENS.accentPrimary}`,
        }}
      >
        {content.slice(sp.start, sp.end)}
      </Box>,
    );
    cursor = sp.end;
  });
  if (cursor < content.length) {
    nodes.push(content.slice(cursor));
  }
  return nodes;
}

function MetaPill({ children, tone = 'neutral' }: { children: React.ReactNode; tone?: 'neutral' | 'positive' | 'negative' | 'accent' }) {
  const styles =
    tone === 'positive'
      ? { bgcolor: TOKENS.positiveSoft, color: TOKENS.positive }
      : tone === 'negative'
        ? { bgcolor: TOKENS.negativeSoft, color: TOKENS.negative }
        : tone === 'accent'
          ? { bgcolor: TOKENS.accentPrimarySoft, color: TOKENS.accentPrimary }
          : { bgcolor: TOKENS.subtleBg, color: TOKENS.textSecondary };

  return (
    <Box
      component="span"
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        borderRadius: '999px',
        px: 0.95,
        py: 0.2,
        fontSize: '0.72rem',
        fontWeight: 500,
        fontFamily: TOKENS.fontMono,
        fontVariantNumeric: 'tabular-nums',
        ...styles,
      }}
    >
      {children}
    </Box>
  );
}

export default function EntryReaderDrawer({
  entry,
  onClose,
  onKeepHighlight,
  onMuteHighlight,
}: EntryReaderDrawerProps) {
  return (
    <Drawer
      anchor="right"
      open={Boolean(entry)}
      onClose={onClose}
      slotProps={{
        backdrop: {
          sx: {
            bgcolor: 'rgba(28, 25, 23, 0.22)',
            backdropFilter: 'blur(2px)',
          },
        },
      }}
      PaperProps={{
        sx: {
          width: { xs: '100vw', sm: 560, md: 640 },
          borderRadius: 0,
          borderLeft: `1px solid ${TOKENS.borderHairline}`,
          boxShadow: '-12px 0 36px rgba(28, 25, 23, 0.08)',
          display: 'flex',
          flexDirection: 'column',
          bgcolor: TOKENS.cardBg,
        },
      }}
    >
      {entry && (
        <>
          {/* Sticky Drawer Header */}
          <Box
            sx={{
              px: { xs: 2.5, sm: 3.5 },
              pt: 2.5,
              pb: 2,
              borderBottom: `1px solid ${TOKENS.borderHairline}`,
            }}
          >
            <Stack direction="row" alignItems="center" justifyContent="space-between" spacing={1}>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <SourceBadge source={entry.source_type} />
                <Box
                  component="span"
                  sx={{
                    fontFamily: TOKENS.fontMono,
                    fontSize: '0.74rem',
                    color: TOKENS.textMuted,
                    bgcolor: TOKENS.subtleBg,
                    px: 0.85,
                    py: 0.2,
                    borderRadius: '6px',
                  }}
                >
                  #entry_{entry.id}
                </Box>
              </Stack>
              <IconButton size="small" onClick={onClose} aria-label="Close reader drawer">
                <CloseIcon sx={{ fontSize: 20, color: TOKENS.textSecondary }} />
              </IconButton>
            </Stack>

            <Typography
              variant="h5"
              sx={{
                mt: 1.25,
                fontFamily: TOKENS.fontSerif,
                fontSize: '1.38rem',
                lineHeight: 1.25,
                color: TOKENS.textPrimary,
              }}
            >
              {entry.entry_date ?? entry.title ?? `Entry #${entry.id}`}
            </Typography>
            {entry.entry_date && entry.title && (
              <Typography sx={{ fontSize: '0.9rem', color: TOKENS.textSecondary, mt: 0.25 }}>
                {entry.title}
              </Typography>
            )}

            <Stack
              direction="row"
              spacing={0.75}
              alignItems="center"
              flexWrap="wrap"
              useFlexGap
              sx={{ mt: 1.25 }}
            >
              <Typography
                sx={{
                  fontSize: '0.74rem',
                  color: TOKENS.textMuted,
                  fontFamily: TOKENS.fontMono,
                  mr: 0.5,
                }}
              >
                {entry.source_file}
              </Typography>
              {entry.word_count !== null && <MetaPill>{entry.word_count}w</MetaPill>}
              {entry.temporal_focus && <MetaPill>{entry.temporal_focus}</MetaPill>}
              {entry.pronoun_i_ratio !== null && (
                <MetaPill>I {(entry.pronoun_i_ratio * 100).toFixed(1)}%</MetaPill>
              )}
              {entry.hedge_density !== null && (
                <MetaPill>hedge {(entry.hedge_density * 100).toFixed(1)}%</MetaPill>
              )}
              {entry.entry_tags &&
                entry.entry_tags.map((tag) => <MetaPill key={`etag-${tag}`}>#{tag}</MetaPill>)}
            </Stack>
          </Box>

          {/* Scrollable Body */}
          <Box sx={{ flex: 1, overflowY: 'auto', px: { xs: 2.5, sm: 3.5 }, py: 3 }}>
            <Typography
              component="div"
              sx={{
                whiteSpace: 'pre-wrap',
                overflowWrap: 'break-word',
                fontFamily: TOKENS.fontSerif,
                fontSize: '1.03rem',
                lineHeight: 1.74,
                color: TOKENS.textPrimary,
              }}
            >
              {renderHighlightedContent(entry.content, entry.highlights)}
            </Typography>

            {entry.highlights.length > 0 && (
              <>
                <Divider sx={{ my: 3.5, borderColor: TOKENS.borderHairline }} />
                <Typography
                  sx={{
                    fontSize: '0.72rem',
                    fontWeight: 600,
                    letterSpacing: '0.09em',
                    textTransform: 'uppercase',
                    color: TOKENS.textMuted,
                    mb: 1.5,
                  }}
                >
                  Extracted Highlights ({entry.highlights.length})
                </Typography>

                <Stack spacing={1.5}>
                  {entry.highlights.map((hl) => {
                    const valTone =
                      hl.valence === null
                        ? 'neutral'
                        : hl.valence > 0
                          ? 'positive'
                          : hl.valence < 0
                            ? 'negative'
                            : 'neutral';
                    return (
                      <Paper
                        key={hl.id}
                        variant="outlined"
                        sx={{
                          p: 2,
                          bgcolor: TOKENS.canvasBg,
                          opacity: hl.muted ? 0.55 : 1,
                        }}
                      >
                        <Typography
                          sx={{
                            fontFamily: TOKENS.fontSerif,
                            fontSize: '0.96rem',
                            lineHeight: 1.55,
                            color: TOKENS.textPrimary,
                            mb: hl.why_notable ? 0.75 : 1.25,
                          }}
                        >
                          &ldquo;{hl.quote}&rdquo;
                        </Typography>
                        {hl.why_notable && (
                          <Typography
                            sx={{ fontSize: '0.8rem', color: TOKENS.textSecondary, mb: 1.25 }}
                          >
                            {hl.why_notable}
                          </Typography>
                        )}
                        <Stack
                          direction="row"
                          spacing={0.6}
                          flexWrap="wrap"
                          useFlexGap
                          sx={{ mb: 1.5 }}
                        >
                          <MetaPill tone="accent">{hl.category}</MetaPill>
                          <MetaPill>score {hl.score}/5</MetaPill>
                          {hl.valence !== null && (
                            <MetaPill tone={valTone}>val {formatValence(hl.valence)}</MetaPill>
                          )}
                          {hl.energy !== null && <MetaPill>energy {hl.energy}/5</MetaPill>}
                          {hl.sarcasm_flag === 1 && <MetaPill tone="negative">sarcasm</MetaPill>}
                          {hl.is_open_loop === 1 && <MetaPill tone="accent">open loop</MetaPill>}
                          {hl.tags.map((t) => (
                            <MetaPill key={t}>#{t}</MetaPill>
                          ))}
                          {hl.entities.map((ent) => (
                            <MetaPill key={ent}>{ent}</MetaPill>
                          ))}
                        </Stack>

                        <Stack direction="row" spacing={1}>
                          <Button
                            size="small"
                            variant={hl.boost_count > 0 ? 'contained' : 'outlined'}
                            startIcon={<ThumbUpOutlinedIcon sx={{ fontSize: 15 }} />}
                            onClick={() => onKeepHighlight(hl.id)}
                            sx={{
                              fontSize: '0.78rem',
                              py: 0.35,
                              px: 1.25,
                              ...(hl.boost_count > 0
                                ? {
                                    bgcolor: TOKENS.positive,
                                    '&:hover': { bgcolor: '#265B40' },
                                  }
                                : {}),
                            }}
                          >
                            Like{hl.boost_count > 0 ? ` (${hl.boost_count})` : ''}
                          </Button>
                          <Button
                            size="small"
                            variant="outlined"
                            startIcon={<VisibilityOffOutlinedIcon sx={{ fontSize: 15 }} />}
                            onClick={() => onMuteHighlight(hl.id)}
                            sx={{ fontSize: '0.78rem', py: 0.35, px: 1.25 }}
                          >
                            {hl.muted ? 'Skipped' : 'Skip'}
                          </Button>
                        </Stack>
                      </Paper>
                    );
                  })}
                </Stack>
              </>
            )}
          </Box>
        </>
      )}
    </Drawer>
  );
}
