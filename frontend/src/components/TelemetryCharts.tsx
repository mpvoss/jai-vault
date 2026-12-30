import { useState } from 'react';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import Typography from '@mui/material/Typography';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { PsychologyResponse, TimelineBucket } from '../models';

interface TelemetryChartsProps {
  timeline: TimelineBucket[];
  psychology: PsychologyResponse;
}

const EMOTION_COLORS = [
  '#0B4A77',
  '#2F6F4E',
  '#9F4A3C',
  '#6B21A8',
  '#92400E',
  '#236B62',
  '#A8A29E',
];

export default function TelemetryCharts({ timeline, psychology }: TelemetryChartsProps) {
  const [temporalMode, setTemporalMode] = useState<'count' | 'pct'>('count');

  const telemetryData = timeline.map((b) => {
    const past = b.temporal_focus.past;
    const present = b.temporal_focus.present;
    const future = b.temporal_focus.future;
    const mixed = b.temporal_focus.mixed;
    const total = past + present + future + mixed;
    const pct = (v: number) => (total > 0 ? Number(((v / total) * 100).toFixed(1)) : 0);

    return {
      period: b.period,
      iRatioPct:
        b.mean_pronoun_i_ratio !== null
          ? Number((b.mean_pronoun_i_ratio * 100).toFixed(2))
          : null,
      hedgePct:
        b.mean_hedge_density !== null
          ? Number((b.mean_hedge_density * 100).toFixed(2))
          : null,
      past,
      present,
      future,
      mixed,
      pastPct: pct(past),
      presentPct: pct(present),
      futurePct: pct(future),
      mixedPct: pct(mixed),
      tfTotal: total,
    };
  });

  const emotionKeys = [...psychology.top_emotions, 'other'];

  return (
    <Stack spacing={2.5}>
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' },
          gap: 2.5,
        }}
      >
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="subtitle1" fontWeight={600} gutterBottom>
            Quarterly Locus of Control
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
            Distribution of internal agency vs external forces across highlights.
          </Typography>
          {psychology.locus_series.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
              No locus-of-control metadata in range.
            </Typography>
          ) : (
            <Box sx={{ width: '100%', height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={psychology.locus_series}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.35} />
                  <XAxis dataKey="period" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Legend />
                  <Area
                    type="monotone"
                    dataKey="internal"
                    stackId="locus"
                    stroke="#2F6F4E"
                    fill="#2F6F4E"
                    fillOpacity={0.65}
                  />
                  <Area
                    type="monotone"
                    dataKey="mixed"
                    stackId="locus"
                    stroke="#92400E"
                    fill="#92400E"
                    fillOpacity={0.5}
                  />
                  <Area
                    type="monotone"
                    dataKey="external"
                    stackId="locus"
                    stroke="#9F4A3C"
                    fill="#9F4A3C"
                    fillOpacity={0.6}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </Box>
          )}
        </Paper>

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="subtitle1" fontWeight={600} gutterBottom>
            Quarterly Emotion Mix
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
            Top 6 extracted emotions plus other across highlights.
          </Typography>
          {psychology.emotion_series.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
              No emotion classifications in range.
            </Typography>
          ) : (
            <Box sx={{ width: '100%', height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={psychology.emotion_series}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.35} />
                  <XAxis dataKey="period" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Legend />
                  {emotionKeys.map((emo, idx) => (
                    <Area
                      key={emo}
                      type="monotone"
                      dataKey={emo}
                      stackId="emotions"
                      stroke={EMOTION_COLORS[idx % EMOTION_COLORS.length]}
                      fill={EMOTION_COLORS[idx % EMOTION_COLORS.length]}
                      fillOpacity={0.65}
                    />
                  ))}
                </AreaChart>
              </ResponsiveContainer>
            </Box>
          )}
        </Paper>
      </Box>

      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' },
          gap: 2.5,
        }}
      >
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="subtitle1" fontWeight={600} gutterBottom>
            Zero-LLM Linguistic Telemetry (% of Words)
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
            First-person singular focus (I/me/my) and cognitive hedging density over time.
          </Typography>
          {telemetryData.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
              No linguistic telemetry in range.
            </Typography>
          ) : (
            <Box sx={{ width: '100%', height: 250 }}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={telemetryData} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.35} />
                  <XAxis dataKey="period" tick={{ fontSize: 12 }} />
                  <YAxis
                    yAxisId="left"
                    domain={[0, 12]}
                    tick={{ fontSize: 12, fill: '#0B4A77' }}
                    unit="%"
                  />
                  <YAxis
                    yAxisId="right"
                    orientation="right"
                    domain={[0, 'auto']}
                    tick={{ fontSize: 12, fill: '#9F4A3C' }}
                    unit="%"
                  />
                  <Tooltip
                    formatter={(value: unknown) =>
                      typeof value === 'number' ? `${value.toFixed(2)}%` : String(value ?? '—')
                    }
                  />
                  <Legend />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="iRatioPct"
                    name="First-Person I-Ratio (%)"
                    stroke="#0B4A77"
                    strokeWidth={2}
                    dot={{ r: 3 }}
                    connectNulls
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="hedgePct"
                    name="Hedge Density (%)"
                    stroke="#9F4A3C"
                    strokeWidth={2}
                    dot={{ r: 3 }}
                    connectNulls
                  />
                </LineChart>
              </ResponsiveContainer>
            </Box>
          )}
        </Paper>

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack
            direction="row"
            alignItems="flex-start"
            justifyContent="space-between"
            spacing={1}
            sx={{ mb: 1 }}
          >
            <Box>
              <Typography variant="subtitle1" fontWeight={600} gutterBottom>
                Temporal Focus Orientation
              </Typography>
              <Typography variant="caption" color="text.secondary" display="block">
                Entry-level past, present, future, and mixed tense orientation by month.
              </Typography>
            </Box>
            <ToggleButtonGroup
              size="small"
              exclusive
              value={temporalMode}
              onChange={(_e, val: 'count' | 'pct' | null) => {
                if (val !== null) setTemporalMode(val);
              }}
              sx={{ flexShrink: 0 }}
            >
              <ToggleButton value="count" sx={{ px: 1.1, py: 0.25, fontSize: '0.74rem' }}>
                Count
              </ToggleButton>
              <ToggleButton value="pct" sx={{ px: 1.1, py: 0.25, fontSize: '0.74rem' }}>
                %
              </ToggleButton>
            </ToggleButtonGroup>
          </Stack>
          {telemetryData.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
              No temporal focus telemetry in range.
            </Typography>
          ) : (
            <Box sx={{ width: '100%', height: 250 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={telemetryData}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.35} />
                  <XAxis dataKey="period" tick={{ fontSize: 12 }} />
                  <YAxis
                    tick={{ fontSize: 12 }}
                    domain={temporalMode === 'pct' ? [0, 100] : [0, 'auto']}
                    unit={temporalMode === 'pct' ? '%' : undefined}
                    allowDataOverflow={temporalMode === 'pct'}
                  />
                  <Tooltip
                    formatter={(value: unknown, name: unknown, item: { dataKey?: unknown; payload?: Record<string, unknown> }) => {
                      if (temporalMode === 'pct' && typeof value === 'number') {
                        const rawKey = String(item?.dataKey ?? '').replace(/Pct$/, '');
                        const rawCount = item?.payload?.[rawKey];
                        return [
                          typeof rawCount === 'number'
                            ? `${value.toFixed(1)}% (${rawCount})`
                            : `${value.toFixed(1)}%`,
                          String(name ?? rawKey),
                        ];
                      }
                      return [String(value ?? 0), String(name ?? '')];
                    }}
                  />
                  <Legend />
                  <Bar
                    dataKey={temporalMode === 'pct' ? 'pastPct' : 'past'}
                    name="past"
                    stackId="tf"
                    fill="#A8A29E"
                  />
                  <Bar
                    dataKey={temporalMode === 'pct' ? 'presentPct' : 'present'}
                    name="present"
                    stackId="tf"
                    fill="#2F6F4E"
                  />
                  <Bar
                    dataKey={temporalMode === 'pct' ? 'futurePct' : 'future'}
                    name="future"
                    stackId="tf"
                    fill="#0B4A77"
                  />
                  <Bar
                    dataKey={temporalMode === 'pct' ? 'mixedPct' : 'mixed'}
                    name="mixed"
                    stackId="tf"
                    fill="#D97706"
                  />
                </BarChart>
              </ResponsiveContainer>
            </Box>
          )}
        </Paper>
      </Box>
    </Stack>
  );
}
