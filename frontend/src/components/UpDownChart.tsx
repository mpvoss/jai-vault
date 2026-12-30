import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Typography from '@mui/material/Typography';
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { TimelineBucket } from '../models';

interface UpDownChartProps {
  entries: TimelineBucket[];
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: TimelineBucket }>;
}

function TimelineTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0].payload;
  return (
    <Paper elevation={4} sx={{ p: 1.5, maxWidth: 340 }}>
      <Typography variant="subtitle2" fontWeight={700}>
        {item.period}
      </Typography>
      <Typography variant="caption" color="text.secondary" display="block" gutterBottom>
        {item.entry_count} entries · {item.total_words.toLocaleString()} words
        {item.mean_energy !== null ? ` · Energy ${item.mean_energy}/5` : ''}
      </Typography>
      <Typography variant="body2" sx={{ color: '#2F6F4E', mb: 0.5 }}>
        Positive: +{item.positive_score_10.toFixed(1)}
      </Typography>
      <Typography variant="body2" sx={{ color: '#9F4A3C', mb: 0.5 }}>
        Negative: {item.negative_score_10.toFixed(1)}
      </Typography>
      {item.top_positive_quote && (
        <Typography variant="caption" display="block" sx={{ fontStyle: 'italic', mt: 0.5 }}>
          + &ldquo;{item.top_positive_quote.slice(0, 140)}&rdquo;
        </Typography>
      )}
      {item.top_negative_quote && (
        <Typography variant="caption" display="block" sx={{ fontStyle: 'italic', mt: 0.5 }}>
          &minus; &ldquo;{item.top_negative_quote.slice(0, 140)}&rdquo;
        </Typography>
      )}
    </Paper>
  );
}

export default function UpDownChart({ entries }: UpDownChartProps) {
  if (entries.length === 0) {
    return (
      <Paper variant="outlined" sx={{ p: 3, textAlign: 'center' }}>
        <Typography color="text.secondary">
          No dated timeline entries in the selected range.
        </Typography>
      </Paper>
    );
  }

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle1" fontWeight={600} gutterBottom>
        Valence &amp; Energy Timeline
      </Typography>
      <Box sx={{ width: '100%', height: 300 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={entries}
            stackOffset="sign"
            margin={{ top: 10, right: 20, left: 0, bottom: 5 }}
          >
            <CartesianGrid strokeDasharray="3 3" opacity={0.4} />
            <XAxis dataKey="period" tick={{ fontSize: 12 }} />
            <YAxis yAxisId="valence" domain={[-10, 10]} tick={{ fontSize: 12 }} />
            <YAxis
              yAxisId="energy"
              orientation="right"
              domain={[1, 5]}
              tick={{ fontSize: 12 }}
              label={{ value: 'Energy', angle: 90, position: 'insideRight', fontSize: 11 }}
            />
            <Tooltip content={<TimelineTooltip />} />
            <ReferenceLine yAxisId="valence" y={0} stroke="#666" />
            <Bar
              yAxisId="valence"
              dataKey="positive_score_10"
              name="Positive"
              fill="#2F6F4E"
              stackId="valence"
              radius={[3, 3, 0, 0]}
            />
            <Bar
              yAxisId="valence"
              dataKey="negative_score_10"
              name="Negative"
              fill="#9F4A3C"
              stackId="valence"
              radius={[0, 0, 3, 3]}
            />
            <Line
              yAxisId="energy"
              type="monotone"
              dataKey="mean_energy"
              name="Energy"
              stroke="#0B4A77"
              strokeWidth={2}
              dot={{ r: 3 }}
              connectNulls
            />
          </ComposedChart>
        </ResponsiveContainer>
      </Box>
    </Paper>
  );
}
