import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Typography from '@mui/material/Typography';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { FactorItem } from '../models';

interface HorChartProps {
  title: string;
  entries: FactorItem[];
  color: string;
  activeName?: string | null;
  onSelect?: (name: string) => void;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: FactorItem }>;
}

function FactorTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0].payload;
  return (
    <Paper elevation={3} sx={{ p: 1 }}>
      <Typography variant="subtitle2" fontWeight={700}>
        {item.name}
      </Typography>
      <Typography variant="caption" display="block">
        Weight: {item.value.toFixed(2)} · Count: {item.count}
      </Typography>
    </Paper>
  );
}

export default function HorChart({
  title,
  entries,
  color,
  activeName,
  onSelect,
}: HorChartProps) {
  const height = Math.max(160, entries.length * 28 + 30);

  return (
    <Box sx={{ mb: 2 }}>
      <Typography variant="subtitle2" color="text.secondary" gutterBottom>
        {title}
      </Typography>
      {entries.length === 0 ? (
        <Typography variant="caption" color="text.secondary">
          No data in range.
        </Typography>
      ) : (
        <Box sx={{ width: '100%', height }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={entries}
              layout="vertical"
              margin={{ top: 4, right: 16, left: 8, bottom: 4 }}
            >
              <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
              <XAxis type="number" tick={{ fontSize: 11 }} />
              <YAxis
                type="category"
                dataKey="name"
                width={90}
                tick={{ fontSize: 11 }}
              />
              <Tooltip content={<FactorTooltip />} />
              <Bar
                dataKey="value"
                fill={color}
                cursor={onSelect ? 'pointer' : 'default'}
                opacity={activeName ? 0.85 : 1}
                onClick={(data) => {
                  const name = (data as unknown as { name?: string })?.name;
                  if (name && onSelect) onSelect(name);
                }}
              />
            </BarChart>
          </ResponsiveContainer>
        </Box>
      )}
    </Box>
  );
}
