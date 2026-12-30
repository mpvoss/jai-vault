import { useEffect, useMemo, useState } from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import MenuItem from '@mui/material/MenuItem';
import Paper from '@mui/material/Paper';
import Select from '@mui/material/Select';
import Stack from '@mui/material/Stack';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import { getHeatmap } from '../api';
import type { HeatmapDay, SourceType } from '../models';
import { TOKENS } from '../theme';

type HeatmapMetric = 'word_count' | 'valence' | 'energy';
type SelectedYear = 'all' | number;

interface CalendarHeatmapProps {
  sourceType: SourceType;
  preferredYear?: number | null;
  searchQuery?: string;
  activeTag?: string | null;
  activeCategory?: string | null;
  activeEntity?: string | null;
  selectedDate?: string | null;
  onToggleDate?: (isoDate: string) => void;
}

interface DayCell {
  isoDate: string;
  inYear: boolean;
  dayOfWeek: number;
  weekIndex: number;
  data?: HeatmapDay;
}

const MONTH_LABELS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function formatIso(d: Date): string {
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, '0');
  const day = String(d.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function getCellColor(day: HeatmapDay | undefined, metric: HeatmapMetric, maxWords: number): string {
  if (!day || day.entry_count === 0) return '#F1F0EC';

  if (metric === 'word_count') {
    const ratio = Math.min(1, day.word_count / Math.max(maxWords, 200));
    if (ratio < 0.25) return '#CFE2D8';
    if (ratio < 0.5) return '#95BFA8';
    if (ratio < 0.75) return '#589373';
    return TOKENS.positive;
  }

  if (metric === 'valence') {
    if (day.mean_valence === null) return '#D6D3D1';
    if (day.mean_valence >= 0.4) return TOKENS.positive;
    if (day.mean_valence > 0.05) return '#8BB8A0';
    if (day.mean_valence >= -0.05) return '#D6D3D1';
    if (day.mean_valence > -0.4) return '#CC948A';
    return TOKENS.negative;
  }

  // energy (1..5)
  if (day.mean_energy === null) return '#D6D3D1';
  if (day.mean_energy >= 4.2) return TOKENS.accentPrimary;
  if (day.mean_energy >= 3.2) return '#3D7EA8';
  if (day.mean_energy >= 2.2) return '#8EB7D2';
  return '#CFE2EE';
}

function getMatchCellColor(
  day: HeatmapDay,
  metric: HeatmapMetric,
  maxMatchWords: number,
): string {
  if (metric === 'word_count') {
    const wc = day.match_word_count ?? day.word_count;
    const ratio = Math.min(1, wc / Math.max(maxMatchWords, 200));
    if (ratio < 0.25) return '#FCD34D';
    if (ratio < 0.5) return '#F59E0B';
    if (ratio < 0.75) return '#D97706';
    return '#B45309';
  }
  return getCellColor(day, metric, maxMatchWords);
}

function computeLongestStreak(days: HeatmapDay[]): number {
  const dates = Array.from(new Set(days.filter((d) => d.entry_count > 0).map((d) => d.date))).sort();
  if (dates.length === 0) return 0;
  let longest = 1;
  let current = 1;
  for (let i = 1; i < dates.length; i += 1) {
    const prev = Date.parse(`${dates[i - 1]}T00:00:00Z`);
    const cur = Date.parse(`${dates[i]}T00:00:00Z`);
    if (Math.round((cur - prev) / 86400000) === 1) {
      current += 1;
      if (current > longest) longest = current;
    } else {
      current = 1;
    }
  }
  return longest;
}

function buildYearGrid(
  year: number,
  dayMap: Map<string, HeatmapDay>,
): {
  year: number;
  cells: DayCell[];
  weekCount: number;
  monthPositions: Array<{ label: string; week: number }>;
  entryCount: number;
  activeDays: number;
  wordCount: number;
  matchEntries: number;
  matchDays: number;
} {
  const jan1 = new Date(Date.UTC(year, 0, 1));
  const dec31 = new Date(Date.UTC(year, 11, 31));
  const startOffset = jan1.getUTCDay();
  const gridStart = new Date(Date.UTC(year, 0, 1 - startOffset));

  const out: DayCell[] = [];
  const monthsSeen = new Set<number>();
  const mPositions: Array<{ label: string; week: number }> = [];

  let entryCount = 0;
  let activeDays = 0;
  let wordCount = 0;
  let matchEntries = 0;
  let matchDays = 0;

  const cur = new Date(gridStart);
  let idx = 0;
  while (cur <= dec31 || cur.getUTCDay() !== 0) {
    const iso = formatIso(cur);
    const inYear = cur.getUTCFullYear() === year;
    const weekIndex = Math.floor(idx / 7);
    const dow = cur.getUTCDay();
    if (inYear && cur.getUTCDate() <= 7 && !monthsSeen.has(cur.getUTCMonth())) {
      monthsSeen.add(cur.getUTCMonth());
      mPositions.push({ label: MONTH_LABELS[cur.getUTCMonth()], week: weekIndex });
    }
    const d = inYear ? dayMap.get(iso) : undefined;
    if (d) {
      entryCount += d.entry_count;
      wordCount += d.word_count;
      if (d.entry_count > 0) activeDays += 1;
      const mc = d.match_entry_count ?? 0;
      if (mc > 0) {
        matchEntries += mc;
        matchDays += 1;
      }
    }
    out.push({
      isoDate: iso,
      inYear,
      dayOfWeek: dow,
      weekIndex,
      data: d,
    });
    cur.setUTCDate(cur.getUTCDate() + 1);
    idx += 1;
    if (idx > 385) break;
  }

  return {
    year,
    cells: out,
    weekCount: Math.max(53, Math.ceil(out.length / 7)),
    monthPositions: mPositions,
    entryCount,
    activeDays,
    wordCount,
    matchEntries,
    matchDays,
  };
}

export default function CalendarHeatmap({
  sourceType,
  preferredYear = null,
  searchQuery = '',
  activeTag = null,
  activeCategory = null,
  activeEntity = null,
  selectedDate = null,
  onToggleDate,
}: CalendarHeatmapProps) {
  const currentYear = new Date().getFullYear();
  const [years, setYears] = useState<number[]>([]);
  const [selectedYear, setSelectedYear] = useState<SelectedYear>(
    preferredYear !== null ? preferredYear : currentYear,
  );
  const [days, setDays] = useState<HeatmapDay[]>([]);
  const [metric, setMetric] = useState<HeatmapMetric>('word_count');
  const [matchesOnly, setMatchesOnly] = useState<boolean>(false);
  const [matchingEntries, setMatchingEntries] = useState<number>(0);
  const [matchingDays, setMatchingDays] = useState<number>(0);
  const [matchingYearCounts, setMatchingYearCounts] = useState<Record<string, number>>({});

  const filterActive = Boolean(
    searchQuery.trim() || activeTag || activeCategory || activeEntity,
  );

  // Sync heatmap year mode when the Archive date preset changes
  useEffect(() => {
    setSelectedYear(preferredYear !== null ? preferredYear : currentYear);
  }, [preferredYear, currentYear]);

  useEffect(() => {
    let cancelled = false;
    getHeatmap({
      year: selectedYear === 'all' ? null : selectedYear,
      source_type: sourceType,
      q: searchQuery.trim() || null,
      tag: activeTag,
      category: activeCategory,
      entity: activeEntity,
    })
      .then((res) => {
        if (cancelled) return;
        setYears(res.years);
        setMatchingYearCounts(res.matching_year_counts ?? {});
        if (selectedYear !== 'all' && res.years.length > 0 && !res.years.includes(selectedYear)) {
          setSelectedYear(res.years[res.years.length - 1]);
          return;
        }
        setDays(res.days);
        setMatchingEntries(res.matching_entries ?? 0);
        setMatchingDays(res.matching_days ?? 0);
      })
      .catch((err) => console.error(err));
    return () => {
      cancelled = true;
    };
  }, [sourceType, selectedYear, searchQuery, activeTag, activeCategory, activeEntity]);

  const {
    yearGrids,
    sharedWeekCount,
    maxWords,
    maxMatchWords,
    activeDays,
    totalWords,
    longestStreak,
  } = useMemo(() => {
    const dayMap = new Map<string, HeatmapDay>();
    let peakWords = 200;
    let peakMatchWords = 200;
    let sumWords = 0;
    let active = 0;
    const yearsWithData = new Set<number>();

    for (const d of days) {
      dayMap.set(d.date, d);
      if (d.word_count > peakWords) peakWords = d.word_count;
      const mwc = d.match_word_count ?? 0;
      if (mwc > peakMatchWords) peakMatchWords = mwc;
      sumWords += d.word_count;
      if (d.entry_count > 0) {
        active += 1;
        const yr = Number(d.date.slice(0, 4));
        if (!Number.isNaN(yr)) yearsWithData.add(yr);
      }
    }

    let targetYears: number[];
    if (selectedYear === 'all') {
      const sortedDesc = Array.from(yearsWithData).sort((a, b) => b - a);
      targetYears = filterActive
        ? sortedDesc.filter((yr) => (matchingYearCounts[String(yr)] ?? 0) > 0)
        : sortedDesc;
    } else {
      targetYears = [selectedYear];
    }

    const grids = targetYears.map((yr) => buildYearGrid(yr, dayMap));
    const maxWeeks = grids.reduce((acc, g) => Math.max(acc, g.weekCount), 53);

    return {
      yearGrids: grids,
      sharedWeekCount: maxWeeks,
      maxWords: peakWords,
      maxMatchWords: peakMatchWords,
      activeDays: active,
      totalWords: sumWords,
      longestStreak: computeLongestStreak(days),
    };
  }, [selectedYear, days, filterActive, matchingYearCounts]);

  const totalMatchingAllYears = useMemo(
    () => Object.values(matchingYearCounts).reduce((acc, n) => acc + n, 0),
    [matchingYearCounts],
  );

  const sortedYearsDesc = useMemo(() => [...years].sort((a, b) => b - a), [years]);

  const cellStep = 14;
  const cellSize = 11;
  const svgWidth = sharedWeekCount * cellStep + 34;

  const summaryText = useMemo(() => {
    if (years.length === 0) return null;
    if (selectedYear === 'all') {
      const yrCount = yearGrids.length;
      const yrLabel = `${yrCount} ${yrCount === 1 ? 'year' : 'years'}`;
      if (filterActive) {
        return `${matchingEntries.toLocaleString()} matching ${
          matchingEntries === 1 ? 'entry' : 'entries'
        } · ${matchingDays.toLocaleString()} ${matchingDays === 1 ? 'day' : 'days'} across ${yrLabel}`;
      }
      return `${activeDays.toLocaleString()} active days · ${totalWords.toLocaleString()}w · ${longestStreak}d streak across ${yrLabel}`;
    }
    if (filterActive) {
      return `${matchingEntries.toLocaleString()} matching ${
        matchingEntries === 1 ? 'entry' : 'entries'
      } · ${matchingDays} ${matchingDays === 1 ? 'day' : 'days'} in ${selectedYear}`;
    }
    return `${activeDays} active days · ${totalWords.toLocaleString()}w · ${longestStreak}d streak`;
  }, [
    years.length,
    selectedYear,
    yearGrids.length,
    filterActive,
    matchingEntries,
    matchingDays,
    activeDays,
    totalWords,
    longestStreak,
  ]);

  return (
    <Paper variant="outlined" sx={{ px: 2.5, py: 2 }}>
      <Stack
        direction="row"
        alignItems="center"
        justifyContent="space-between"
        flexWrap="wrap"
        spacing={1.5}
        sx={{ mb: 1.5 }}
      >
        <Stack direction="row" spacing={1.5} alignItems="baseline" flexWrap="wrap" useFlexGap>
          <Typography sx={{ fontSize: '0.88rem', fontWeight: 600, color: TOKENS.textPrimary }}>
            Writing Activity
          </Typography>
          {summaryText && (
            <Typography
              sx={{
                fontSize: '0.77rem',
                color: filterActive ? '#92400E' : TOKENS.textMuted,
                fontWeight: filterActive ? 500 : 400,
                fontFamily: TOKENS.fontMono,
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              {summaryText}
            </Typography>
          )}
        </Stack>

        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Box
            sx={{
              display: 'inline-flex',
              bgcolor: TOKENS.subtleBg,
              border: `1px solid ${TOKENS.borderHairline}`,
              borderRadius: '8px',
              p: '2px',
            }}
          >
            {(
              [
                { id: 'word_count', label: 'Words' },
                { id: 'valence', label: 'Valence' },
                { id: 'energy', label: 'Energy' },
              ] as Array<{ id: HeatmapMetric; label: string }>
            ).map((opt) => {
              const active = metric === opt.id;
              return (
                <Button
                  key={opt.id}
                  size="small"
                  onClick={() => setMetric(opt.id)}
                  sx={{
                    minWidth: 0,
                    px: 1.1,
                    py: 0.25,
                    fontSize: '0.74rem',
                    borderRadius: '6px',
                    bgcolor: active ? TOKENS.cardBg : 'transparent',
                    color: active ? TOKENS.accentPrimary : TOKENS.textSecondary,
                    border: active ? `1px solid ${TOKENS.borderHairline}` : '1px solid transparent',
                    '&:hover': { bgcolor: active ? TOKENS.cardBg : 'rgba(255,255,255,0.5)' },
                  }}
                >
                  {opt.label}
                </Button>
              );
            })}
          </Box>

          <Button
            size="small"
            disabled={!filterActive}
            aria-pressed={filterActive && matchesOnly}
            onClick={() => setMatchesOnly((prev) => !prev)}
            sx={{
              minWidth: 0,
              px: 1.1,
              py: 0.3,
              fontSize: '0.74rem',
              borderRadius: '8px',
              bgcolor: filterActive && matchesOnly ? '#FEF3C7' : TOKENS.subtleBg,
              color: filterActive && matchesOnly ? '#92400E' : TOKENS.textSecondary,
              border: `1px solid ${
                filterActive && matchesOnly ? '#F59E0B' : TOKENS.borderHairline
              }`,
              opacity: filterActive ? 1 : 0.45,
              '&:hover': {
                bgcolor: filterActive && matchesOnly ? '#FDE68A' : TOKENS.borderHairline,
              },
            }}
          >
            Matches only
          </Button>

          {years.length > 0 && (
            <Select
              size="small"
              value={String(selectedYear)}
              onChange={(e) => {
                const raw = e.target.value;
                setSelectedYear(raw === 'all' ? 'all' : Number(raw));
              }}
              sx={{
                height: 30,
                fontSize: '0.78rem',
                fontFamily: TOKENS.fontMono,
                borderRadius: '8px',
                minWidth: filterActive ? 128 : 108,
              }}
            >
              <MenuItem value="all" sx={{ fontSize: '0.8rem', fontFamily: TOKENS.fontMono }}>
                {filterActive ? `All years (${totalMatchingAllYears})` : 'All years'}
              </MenuItem>
              {sortedYearsDesc.map((yr) => {
                const yrMatches = matchingYearCounts[String(yr)] ?? 0;
                return (
                  <MenuItem
                    key={yr}
                    value={String(yr)}
                    sx={{ fontSize: '0.8rem', fontFamily: TOKENS.fontMono }}
                  >
                    {filterActive ? `${yr} (${yrMatches})` : yr}
                  </MenuItem>
                );
              })}
            </Select>
          )}
        </Stack>
      </Stack>

      {years.length === 0 ? (
        <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted, py: 1.5, textAlign: 'center' }}>
          No dated entries available for the writing-streak strip.
        </Typography>
      ) : yearGrids.length === 0 ? (
        <Typography sx={{ fontSize: '0.82rem', color: TOKENS.textMuted, py: 1.5, textAlign: 'center' }}>
          No matching dated entries across any year.
        </Typography>
      ) : (
        <Box sx={{ overflowX: 'auto', pb: 0.25 }}>
          <Stack spacing={1.75} sx={{ minWidth: svgWidth }}>
            {selectedYear === 'all' && (
              <svg
                width={svgWidth}
                height={14}
                aria-hidden="true"
                style={{ display: 'block', marginBottom: -8 }}
              >
                {yearGrids[0].monthPositions.map((m) => (
                  <text
                    key={m.label}
                    x={30 + m.week * cellStep}
                    y={10}
                    fontSize={10}
                    fill={TOKENS.textMuted}
                  >
                    {m.label}
                  </text>
                ))}
              </svg>
            )}

            {yearGrids.map((grid) => {
              const showTopMonths = selectedYear !== 'all';
              const topOffset = showTopMonths ? 16 : 2;
              const svgHeight = 7 * cellStep + topOffset + 2;

              return (
                <Box key={grid.year}>
                  {selectedYear === 'all' && (
                    <Stack
                      direction="row"
                      spacing={1}
                      alignItems="baseline"
                      sx={{ mb: 0.35, pl: '30px' }}
                    >
                      <Typography
                        sx={{
                          fontSize: '0.79rem',
                          fontWeight: 600,
                          color: TOKENS.textPrimary,
                          fontFamily: TOKENS.fontMono,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        {grid.year}
                      </Typography>
                      <Typography
                        sx={{
                          fontSize: '0.72rem',
                          color: filterActive ? '#92400E' : TOKENS.textMuted,
                          fontFamily: TOKENS.fontMono,
                          fontVariantNumeric: 'tabular-nums',
                        }}
                      >
                        —{' '}
                        {filterActive
                          ? `${grid.matchEntries.toLocaleString()} ${
                              grid.matchEntries === 1 ? 'entry' : 'entries'
                            } · ${grid.matchDays} ${grid.matchDays === 1 ? 'day' : 'days'}`
                          : `${grid.entryCount.toLocaleString()} ${
                              grid.entryCount === 1 ? 'entry' : 'entries'
                            } · ${grid.activeDays} ${
                              grid.activeDays === 1 ? 'day' : 'days'
                            } · ${grid.wordCount.toLocaleString()}w`}
                      </Typography>
                    </Stack>
                  )}

                  <svg
                    width={svgWidth}
                    height={svgHeight}
                    role="img"
                    aria-label={`Writing activity heatmap for ${grid.year}`}
                    style={{ display: 'block' }}
                  >
                    {showTopMonths &&
                      grid.monthPositions.map((m) => (
                        <text
                          key={m.label}
                          x={30 + m.week * cellStep}
                          y={10}
                          fontSize={10}
                          fill={TOKENS.textMuted}
                        >
                          {m.label}
                        </text>
                      ))}
                    {['Mon', 'Wed', 'Fri'].map((lbl, idx) => (
                      <text
                        key={lbl}
                        x={0}
                        y={topOffset + 10 + (idx * 2 + 1) * cellStep}
                        fontSize={9}
                        fill={TOKENS.textSubtle}
                      >
                        {lbl}
                      </text>
                    ))}
                    {grid.cells.map((cell) => {
                      if (!cell.inYear) return null;
                      const d = cell.data;
                      const matchCount = d?.match_entry_count ?? 0;
                      const isMatch = filterActive && matchCount > 0;
                      const isSelected = selectedDate === cell.isoDate;

                      let fill: string;
                      let stroke = 'none';
                      let strokeWidth = 0;

                      if (filterActive) {
                        if (isMatch && d) {
                          fill = getMatchCellColor(d, metric, maxMatchWords);
                          stroke = isSelected ? TOKENS.accentNavy : 'none';
                          strokeWidth = isSelected ? 1.8 : 0;
                        } else if (matchesOnly) {
                          fill = 'transparent';
                          stroke = isSelected ? TOKENS.accentNavy : 'transparent';
                          strokeWidth = isSelected ? 1.8 : 0;
                        } else {
                          fill = d && d.entry_count > 0 ? '#F5F4F0' : '#F8F7F4';
                          stroke = isSelected
                            ? TOKENS.accentNavy
                            : d && d.entry_count > 0
                              ? '#E7E5E4'
                              : 'none';
                          strokeWidth = isSelected ? 1.8 : 0.75;
                        }
                      } else {
                        fill = getCellColor(d, metric, maxWords);
                        if (isSelected) {
                          stroke = TOKENS.accentNavy;
                          strokeWidth = 1.8;
                        }
                      }

                      const title = filterActive
                        ? isMatch && d
                          ? `${cell.isoDate}: ${matchCount} matching ${
                              matchCount === 1 ? 'entry' : 'entries'
                            } · ${d.match_word_count ?? d.word_count}w · ${
                              d.highlight_count
                            } highlights · click to ${isSelected ? 'clear' : 'filter'}`
                          : d && d.entry_count > 0
                            ? `${cell.isoDate}: no matches (${d.entry_count} ${
                                d.entry_count === 1 ? 'entry' : 'entries'
                              })`
                            : `${cell.isoDate}: no entries`
                        : d
                          ? `${cell.isoDate}: ${d.word_count}w · ${d.highlight_count} highlights${
                              d.mean_valence !== null ? ` · val ${d.mean_valence}` : ''
                            }${d.mean_energy !== null ? ` · energy ${d.mean_energy}` : ''} · click to ${
                              isSelected ? 'clear' : 'filter'
                            }`
                          : `${cell.isoDate}: no entries`;

                      const clickable = Boolean(
                        onToggleDate && (isSelected || (d && d.entry_count > 0)),
                      );

                      return (
                        <Tooltip key={cell.isoDate} title={title} arrow>
                          <rect
                            x={30 + cell.weekIndex * cellStep}
                            y={topOffset + cell.dayOfWeek * cellStep}
                            width={cellSize}
                            height={cellSize}
                            rx={2.5}
                            fill={fill}
                            stroke={stroke}
                            strokeWidth={strokeWidth}
                            role={clickable ? 'button' : undefined}
                            tabIndex={clickable ? 0 : undefined}
                            aria-label={title}
                            aria-pressed={clickable ? isSelected : undefined}
                            style={{ cursor: clickable ? 'pointer' : 'default' }}
                            onClick={clickable ? () => onToggleDate?.(cell.isoDate) : undefined}
                            onKeyDown={
                              clickable
                                ? (e) => {
                                    if (e.key === 'Enter' || e.key === ' ') {
                                      e.preventDefault();
                                      onToggleDate?.(cell.isoDate);
                                    }
                                  }
                                : undefined
                            }
                          />
                        </Tooltip>
                      );
                    })}
                  </svg>
                </Box>
              );
            })}
          </Stack>
        </Box>
      )}
    </Paper>
  );
}
