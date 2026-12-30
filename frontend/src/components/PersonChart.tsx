import Box from '@mui/material/Box';
import Chip from '@mui/material/Chip';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import {
  Cell,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from 'recharts';
import type { EntityHistoryPoint, EntitySeries } from '../models';

interface PersonChartProps {
  entries: EntitySeries[];
  activeEntity?: string | null;
  onSelectEntity?: (entity: string) => void;
  onClearEntity?: () => void;
}

interface PlottedPoint extends EntityHistoryPoint {
  bubbleSize: number;
  entityName: string;
  netValence: number;
}

interface EntityTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: PlottedPoint }>;
}

function parseBubbleDomain(entries: EntitySeries[]): [number, number] {
  let maxSize = 1;
  for (const entity of entries) {
    for (const pt of entity.history) {
      if (pt.mentions > 0) {
        const size = Math.max(Math.abs(pt.value ?? 0), pt.mentions * 0.35);
        if (size > maxSize) maxSize = size;
      }
    }
  }
  return [0, maxSize];
}

function EntityTooltip({ active, payload }: EntityTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  if (pt.mentions === 0) return null;

  return (
    <Paper elevation={4} sx={{ p: 1.25, maxWidth: 320 }}>
      <Typography variant="subtitle2" fontWeight={700}>
        {pt.entityName} · {pt.date}
      </Typography>
      <Typography variant="caption" color="text.secondary" display="block">
        Mentions: {pt.mentions} · Month valence:{' '}
        {pt.value !== null ? (pt.value > 0 ? `+${pt.value.toFixed(2)}` : pt.value.toFixed(2)) : '0.00'}{' '}
        (Net: {pt.netValence > 0 ? `+${pt.netValence.toFixed(1)}` : pt.netValence.toFixed(1)})
      </Typography>
      {pt.sample_quote && (
        <Typography variant="caption" display="block" sx={{ fontStyle: 'italic', mt: 0.5 }}>
          &ldquo;{pt.sample_quote.slice(0, 150)}&rdquo;
        </Typography>
      )}
    </Paper>
  );
}

export default function PersonChart({
  entries,
  activeEntity,
  onSelectEntity,
  onClearEntity,
}: PersonChartProps) {
  if (entries.length === 0) {
    return (
      <Paper variant="outlined" sx={{ p: 3, textAlign: 'center' }}>
        <Typography color="text.secondary">
          No entity mentions found in the selected range.
        </Typography>
      </Paper>
    );
  }

  const domain = parseBubbleDomain(entries);

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1.5 }}>
        <Box>
          <Typography variant="subtitle1" fontWeight={600}>
            People, Projects &amp; Places Influence Timeline
          </Typography>
          <Typography variant="caption" color="text.secondary">
            Green bubbles indicate positive valence months; red/purple indicate negative valence. Click a name to filter entries.
          </Typography>
        </Box>
        {activeEntity && onClearEntity && (
          <Chip
            size="small"
            color="secondary"
            label={`Entity: ${activeEntity}`}
            onDelete={onClearEntity}
          />
        )}
      </Stack>

      <Stack spacing={0.5}>
        {entries.map((entity, rowIdx) => {
          const isLast = rowIdx === entries.length - 1;
          const plotted: PlottedPoint[] = entity.history.map((pt) => ({
            ...pt,
            bubbleSize:
              pt.mentions > 0 ? Math.max(Math.abs(pt.value ?? 0), pt.mentions * 0.35, 0.25) : 0,
            entityName: entity.name,
            netValence: entity.net_valence,
          }));

          return (
            <Stack
              key={entity.name}
              direction="row"
              alignItems="center"
              spacing={1}
              sx={{
                py: 0.25,
                borderRadius: 1,
                bgcolor: activeEntity === entity.name ? 'action.selected' : 'transparent',
              }}
            >
              <Box
                onClick={() => onSelectEntity?.(entity.name)}
                sx={{
                  width: 150,
                  flexShrink: 0,
                  pr: 1,
                  textAlign: 'right',
                  cursor: onSelectEntity ? 'pointer' : 'default',
                }}
              >
                <Typography variant="body2" fontWeight={600} noWrap>
                  {entity.name}
                </Typography>
                <Typography variant="caption" color="text.secondary" display="block">
                  {entity.total_mentions}x · net{' '}
                  {entity.net_valence > 0
                    ? `+${entity.net_valence.toFixed(1)}`
                    : entity.net_valence.toFixed(1)}
                </Typography>
              </Box>

              <Box sx={{ flexGrow: 1, height: isLast ? 76 : 52 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <ScatterChart
                    margin={{ top: 8, right: 16, bottom: isLast ? 22 : 4, left: 8 }}
                  >
                    <XAxis
                      type="category"
                      dataKey="date"
                      allowDuplicatedCategory={false}
                      interval="preserveStartEnd"
                      tick={isLast ? { fontSize: 11 } : false}
                      tickLine={isLast}
                      axisLine={{ strokeOpacity: 0.3 }}
                    />
                    <YAxis
                      type="number"
                      dataKey="index"
                      domain={[0, 2]}
                      hide
                    />
                    <ZAxis type="number" dataKey="bubbleSize" domain={domain} range={[0, 340]} />
                    <Tooltip
                      cursor={{ strokeDasharray: '3 3' }}
                      wrapperStyle={{ zIndex: 100 }}
                      content={<EntityTooltip />}
                    />
                    <Scatter
                      data={plotted}
                      cursor={onSelectEntity ? 'pointer' : 'default'}
                      onClick={() => onSelectEntity?.(entity.name)}
                    >
                      {plotted.map((pt, cellIdx) => {
                        let fill = 'transparent';
                        if (pt.mentions > 0) {
                          if ((pt.value ?? 0) > 0) fill = '#2F6F4E';
                          else if ((pt.value ?? 0) < 0) fill = '#9F4A3C';
                          else fill = '#78716C';
                        }
                        return <Cell key={`cell-${cellIdx}`} fill={fill} />;
                      })}
                    </Scatter>
                  </ScatterChart>
                </ResponsiveContainer>
              </Box>
            </Stack>
          );
        })}
      </Stack>
    </Paper>
  );
}
