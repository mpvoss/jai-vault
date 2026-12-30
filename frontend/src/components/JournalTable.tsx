import React from 'react';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import { Virtuoso } from 'react-virtuoso';
import type { EntryItem } from '../models';
import { TOKENS } from '../theme';
import SourceBadge from './SourceBadge';

interface JournalTableProps {
  entries: EntryItem[];
  total: number;
  searchQuery?: string;
  onSelectEntry: (entry: EntryItem) => void;
  onSelectTag?: (tag: string) => void;
  onSelectEntity?: (entity: string) => void;
  onSearchEntity?: (entity: string) => void;
}

const FTS_OPERATORS = new Set(['AND', 'OR', 'NOT', 'NEAR']);

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function extractSearchTerms(rawQuery: string | undefined): string[] {
  if (!rawQuery) return [];
  const cleaned = rawQuery.trim();
  if (!cleaned) return [];

  const matches = cleaned.match(/"[^"]+"|\S+/g) ?? [];
  const terms: string[] = [];
  const seen = new Set<string>();

  for (const part of matches) {
    if (FTS_OPERATORS.has(part)) continue;
    const stripped = part.replace(/^"+|"+$/g, '').replace(/\*+$/g, '').trim();
    if (!stripped) continue;
    const lower = stripped.toLowerCase();
    if (!seen.has(lower)) {
      seen.add(lower);
      terms.push(stripped);
    }
  }
  return terms.sort((a, b) => b.length - a.length);
}

function getExcerpt(
  entry: EntryItem,
  searchTerms: string[],
): { text: string; isQuote: boolean; isMatchSnippet: boolean } {
  if (searchTerms.length > 0) {
    const cleanContent = entry.content.replace(/\s+/g, ' ').trim();
    if (cleanContent) {
      const pattern = new RegExp(
        searchTerms.map((t) => escapeRegExp(t)).join('|'),
        'i',
      );
      const match = pattern.exec(cleanContent);
      if (match && match.index !== undefined) {
        const maxChars = 220;
        const matchPos = match.index;
        const matchEnd = matchPos + match[0].length;
        if (cleanContent.length <= maxChars) {
          return { text: cleanContent, isQuote: false, isMatchSnippet: true };
        }
        let start = Math.max(0, Math.floor(matchPos - (maxChars - match[0].length) / 2));
        let end = Math.min(cleanContent.length, start + maxChars);
        if (end - start < maxChars) {
          start = Math.max(0, end - maxChars);
        }
        if (start > 0) {
          const sp = cleanContent.indexOf(' ', start);
          if (sp !== -1 && sp < matchPos) {
            start = sp + 1;
          }
        }
        if (end < cleanContent.length) {
          const sp = cleanContent.lastIndexOf(' ', end);
          if (sp !== -1 && sp >= matchEnd) {
            end = sp;
          }
        }
        const prefix = start > 0 ? '…' : '';
        const suffix = end < cleanContent.length ? '…' : '';
        return {
          text: `${prefix}${cleanContent.slice(start, end).trim()}${suffix}`,
          isQuote: false,
          isMatchSnippet: true,
        };
      }
    }
  }

  const activeHl = entry.highlights.find((h) => h.muted === 0 && h.quote.trim().length > 0);
  if (activeHl) {
    return { text: activeHl.quote.trim(), isQuote: true, isMatchSnippet: false };
  }
  const clean = entry.content.replace(/\s+/g, ' ').trim();
  return { text: clean, isQuote: false, isMatchSnippet: false };
}

function renderHighlightedText(text: string, terms: string[]): React.ReactNode {
  if (terms.length === 0 || !text) return text;
  const regex = new RegExp(`(${terms.map((t) => escapeRegExp(t)).join('|')})`, 'gi');
  const parts = text.split(regex);
  if (parts.length <= 1) return text;
  return parts.map((part, idx) => {
    if (idx % 2 === 1) {
      return (
        <Box
          key={idx}
          component="mark"
          sx={{
            bgcolor: '#FDE68A',
            color: '#78350F',
            borderRadius: '3px',
            px: '2px',
          }}
        >
          {part}
        </Box>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function TelemetryPill({ children }: { children: React.ReactNode }) {
  return (
    <Box
      component="span"
      sx={{
        fontFamily: TOKENS.fontMono,
        fontSize: '0.72rem',
        color: TOKENS.textMuted,
        bgcolor: TOKENS.subtleBg,
        px: 0.85,
        py: 0.18,
        borderRadius: '999px',
        fontVariantNumeric: 'tabular-nums',
      }}
    >
      {children}
    </Box>
  );
}

export default function JournalTable({
  entries,
  total,
  searchQuery,
  onSelectEntry,
  onSelectTag,
  onSelectEntity,
  onSearchEntity,
}: JournalTableProps) {
  const searchTerms = extractSearchTerms(searchQuery);

  return (
    <Paper variant="outlined" sx={{ width: '100%', overflow: 'hidden' }}>
      <Stack
        direction="row"
        alignItems="baseline"
        justifyContent="space-between"
        sx={{
          px: 2.5,
          py: 1.75,
          borderBottom: `1px solid ${TOKENS.borderHairline}`,
        }}
      >
        <Typography sx={{ fontSize: '0.95rem', fontWeight: 600, color: TOKENS.textPrimary }}>
          Archive Explorer
        </Typography>
        <Typography
          sx={{
            fontFamily: TOKENS.fontMono,
            fontSize: '0.75rem',
            color: TOKENS.textMuted,
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          {entries.length.toLocaleString()} of {total.toLocaleString()}
        </Typography>
      </Stack>

      {entries.length === 0 ? (
        <Box sx={{ px: 3, py: 7, textAlign: 'center' }}>
          <Typography sx={{ fontSize: '0.92rem', color: TOKENS.textSecondary, mb: 0.5 }}>
            No entries match the current filters.
          </Typography>
          <Typography sx={{ fontSize: '0.8rem', color: TOKENS.textMuted }}>
            Try clearing a tag, switching date presets, or broadening your search query.
          </Typography>
        </Box>
      ) : (
        <Box sx={{ height: 640, width: '100%' }}>
          <Virtuoso
            data={entries}
            itemContent={(_index, row) => {
              const excerpt = getExcerpt(row, searchTerms);
              const visibleHighlights = row.highlights.filter((h) => h.muted === 0);
              const topTags = Array.from(
                new Set(visibleHighlights.flatMap((h) => h.tags)),
              ).slice(0, 3);
              const topEntities = Array.from(
                new Set(visibleHighlights.flatMap((h) => h.entities)),
              ).slice(0, 2);

              const telemetryParts: string[] = [];
              if (row.word_count !== null) telemetryParts.push(`${row.word_count}w`);
              if (row.temporal_focus) telemetryParts.push(row.temporal_focus);
              if (row.pronoun_i_ratio !== null) {
                telemetryParts.push(`I ${(row.pronoun_i_ratio * 100).toFixed(1)}%`);
              }

              return (
                <Box
                  onClick={() => onSelectEntry(row)}
                  sx={{
                    px: 2.5,
                    py: 1.85,
                    borderBottom: `1px solid ${TOKENS.borderHairline}`,
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    gap: { xs: 1.5, sm: 2.25 },
                    transition: 'background-color 0.12s ease',
                    '&:hover': { bgcolor: TOKENS.canvasBg },
                    '&:hover .row-chevron': {
                      color: TOKENS.accentPrimary,
                      opacity: 1,
                      transform: 'translateX(3px)',
                    },
                  }}
                >
                  {/* Left: Source pill + date/title */}
                  <Box sx={{ width: { xs: 108, sm: 138 }, flexShrink: 0 }}>
                    <SourceBadge source={row.source_type} />
                    <Typography
                      sx={{
                        mt: 0.65,
                        fontSize: '0.82rem',
                        fontWeight: 600,
                        color: TOKENS.textPrimary,
                        fontVariantNumeric: 'tabular-nums',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {row.entry_date ?? row.title ?? `#${row.id}`}
                    </Typography>
                    {row.entry_date && row.title && (
                      <Typography
                        sx={{
                          fontSize: '0.72rem',
                          color: TOKENS.textMuted,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {renderHighlightedText(row.title, searchTerms)}
                      </Typography>
                    )}
                  </Box>

                  {/* Center: 2-line excerpt + inline telemetry pills */}
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Typography
                      sx={{
                        fontFamily: excerpt.isQuote ? TOKENS.fontSerif : TOKENS.fontSans,
                        fontSize: excerpt.isQuote ? '0.94rem' : '0.87rem',
                        lineHeight: 1.48,
                        color: TOKENS.textPrimary,
                        display: '-webkit-box',
                        WebkitLineClamp: excerpt.isMatchSnippet ? 3 : 2,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                        mb: 0.85,
                      }}
                    >
                      {excerpt.isQuote
                        ? `\u201c${excerpt.text}\u201d`
                        : renderHighlightedText(excerpt.text, searchTerms)}
                    </Typography>

                    <Stack direction="row" spacing={0.65} flexWrap="wrap" useFlexGap alignItems="center">
                      {telemetryParts.length > 0 && (
                        <TelemetryPill>{telemetryParts.join(' · ')}</TelemetryPill>
                      )}
                      {visibleHighlights.length > 0 && (
                        <Box
                          component="span"
                          sx={{
                            fontSize: '0.71rem',
                            fontWeight: 500,
                            color: TOKENS.accentPrimary,
                            bgcolor: TOKENS.accentPrimarySoft,
                            px: 0.85,
                            py: 0.16,
                            borderRadius: '999px',
                            fontVariantNumeric: 'tabular-nums',
                          }}
                        >
                          {visibleHighlights.length}{' '}
                          {visibleHighlights.length === 1 ? 'highlight' : 'highlights'}
                        </Box>
                      )}
                      {topTags.map((t) => (
                        <Box
                          key={t}
                          component="button"
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectTag?.(t);
                          }}
                          sx={{
                            appearance: 'none',
                            border: `1px solid ${TOKENS.borderHairline}`,
                            bgcolor: TOKENS.cardBg,
                            color: TOKENS.textSecondary,
                            fontSize: '0.71rem',
                            borderRadius: '999px',
                            px: 0.85,
                            py: 0.12,
                            cursor: 'pointer',
                            '&:hover': {
                              borderColor: TOKENS.accentPrimary,
                              color: TOKENS.accentPrimary,
                            },
                          }}
                        >
                          #{t}
                        </Box>
                      ))}
                      {topEntities.map((ent) => (
                        <Tooltip key={ent} title={`Search archive for "${ent}"`} arrow>
                          <Box
                            component="button"
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              if (onSearchEntity) {
                                onSearchEntity(ent);
                              } else {
                                onSelectEntity?.(ent);
                              }
                            }}
                            sx={{
                              appearance: 'none',
                              border: 'none',
                              bgcolor: '#F3E8FF',
                              color: '#6B21A8',
                              fontSize: '0.71rem',
                              fontWeight: 500,
                              borderRadius: '999px',
                              px: 0.85,
                              py: 0.16,
                              cursor: 'pointer',
                              '&:hover': {
                                bgcolor: '#E9D5FF',
                              },
                            }}
                          >
                            {ent}
                          </Box>
                        </Tooltip>
                      ))}
                    </Stack>
                  </Box>

                  {/* Right: Quiet hover chevron */}
                  <ArrowForwardIcon
                    className="row-chevron"
                    sx={{
                      fontSize: 17,
                      color: TOKENS.textSubtle,
                      opacity: 0.55,
                      flexShrink: 0,
                      transition: 'color 0.14s ease, opacity 0.14s ease, transform 0.14s ease',
                    }}
                  />
                </Box>
              );
            }}
          />
        </Box>
      )}
    </Paper>
  );
}
