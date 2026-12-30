import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import type { FactorDimension, FactorItem, FactorsResponse } from '../models';
import { TOKENS } from '../theme';

interface FactorPanelProps {
  dimension: FactorDimension;
  onDimensionChange: (dim: FactorDimension) => void;
  factors: FactorsResponse;
  activeFilter: string | null;
  onSelectFactor: (name: string) => void;
  onClearFilter: () => void;
}

interface BarListProps {
  title: string;
  entries: FactorItem[];
  color: string;
  activeBg: string;
  activeName: string | null;
  onSelect: (name: string) => void;
  emptyText: string;
}

function FactorBarList({
  title,
  entries,
  color,
  activeBg,
  activeName,
  onSelect,
  emptyText,
}: BarListProps) {
  if (entries.length === 0) {
    return (
      <Typography sx={{ fontSize: '0.77rem', color: TOKENS.textSubtle, fontStyle: 'italic' }}>
        {emptyText}
      </Typography>
    );
  }

  const maxVal = Math.max(...entries.map((e) => e.value), 0.01);

  return (
    <Box>
      <Typography
        sx={{
          fontSize: '0.7rem',
          fontWeight: 600,
          letterSpacing: '0.07em',
          textTransform: 'uppercase',
          color: TOKENS.textMuted,
          mb: 1,
        }}
      >
        {title}
      </Typography>
      <Stack spacing={0.85}>
        {entries.map((item) => {
          const pct = Math.max(6, Math.min(100, (item.value / maxVal) * 100));
          const isActive = activeName === item.name;
          return (
            <Box
              key={item.name}
              component="button"
              type="button"
              onClick={() => onSelect(item.name)}
              sx={{
                appearance: 'none',
                border: `1px solid ${isActive ? color : 'transparent'}`,
                bgcolor: isActive ? activeBg : 'transparent',
                borderRadius: '8px',
                px: 1,
                py: 0.7,
                cursor: 'pointer',
                width: '100%',
                textAlign: 'left',
                transition: 'background-color 0.12s ease',
                '&:hover': { bgcolor: isActive ? activeBg : TOKENS.subtleBg },
              }}
            >
              <Stack direction="row" justifyContent="space-between" alignItems="baseline" sx={{ mb: 0.45 }}>
                <Typography
                  sx={{
                    fontSize: '0.82rem',
                    fontWeight: isActive ? 600 : 500,
                    color: TOKENS.textPrimary,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    pr: 1,
                  }}
                >
                  {item.name}
                </Typography>
                <Typography
                  sx={{
                    fontFamily: TOKENS.fontMono,
                    fontSize: '0.71rem',
                    color: TOKENS.textMuted,
                    fontVariantNumeric: 'tabular-nums',
                    flexShrink: 0,
                  }}
                >
                  {item.count}
                </Typography>
              </Stack>
              <Box
                sx={{
                  width: '100%',
                  height: 7,
                  borderRadius: '999px',
                  bgcolor: TOKENS.subtleBg,
                  overflow: 'hidden',
                }}
              >
                <Box
                  sx={{
                    width: `${pct}%`,
                    height: '100%',
                    borderRadius: '999px',
                    bgcolor: color,
                    transition: 'width 0.25s ease',
                  }}
                />
              </Box>
            </Box>
          );
        })}
      </Stack>
    </Box>
  );
}

export default function FactorPanel({
  dimension,
  onDimensionChange,
  factors,
  activeFilter,
  onSelectFactor,
  onClearFilter,
}: FactorPanelProps) {
  return (
    <Paper variant="outlined" sx={{ p: 2.25 }}>
      <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1.5 }}>
        <Typography sx={{ fontSize: '0.95rem', fontWeight: 600, color: TOKENS.textPrimary }}>
          Drivers
        </Typography>
        {activeFilter && (
          <Chip
            size="small"
            label={activeFilter}
            onDelete={onClearFilter}
            sx={{
              height: 22,
              fontSize: '0.72rem',
              bgcolor: TOKENS.accentPrimarySoft,
              color: TOKENS.accentPrimary,
            }}
          />
        )}
      </Stack>

      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: 'repeat(3, 1fr)',
          bgcolor: TOKENS.subtleBg,
          border: `1px solid ${TOKENS.borderHairline}`,
          borderRadius: '8px',
          p: '2px',
          mb: 2.25,
        }}
      >
        {(
          [
            { id: 'tag', label: 'Tags' },
            { id: 'category', label: 'Categories' },
            { id: 'emotion', label: 'Emotions' },
          ] as Array<{ id: FactorDimension; label: string }>
        ).map((tab) => {
          const active = dimension === tab.id;
          return (
            <Button
              key={tab.id}
              size="small"
              onClick={() => onDimensionChange(tab.id)}
              sx={{
                minWidth: 0,
                px: 0.5,
                py: 0.35,
                fontSize: '0.75rem',
                borderRadius: '6px',
                bgcolor: active ? TOKENS.cardBg : 'transparent',
                color: active ? TOKENS.accentPrimary : TOKENS.textSecondary,
                border: active ? `1px solid ${TOKENS.borderHairline}` : '1px solid transparent',
                '&:hover': { bgcolor: active ? TOKENS.cardBg : 'rgba(255,255,255,0.5)' },
              }}
            >
              {tab.label}
            </Button>
          );
        })}
      </Box>

      <Stack spacing={2.5}>
        <FactorBarList
          title="Positive"
          entries={factors.positive}
          color={TOKENS.positive}
          activeBg={TOKENS.positiveSoft}
          activeName={activeFilter}
          onSelect={onSelectFactor}
          emptyText="No positive drivers in window"
        />

        <Box sx={{ borderTop: `1px solid ${TOKENS.borderHairline}`, pt: 2 }}>
          <FactorBarList
            title="Negative"
            entries={factors.negative}
            color={TOKENS.negative}
            activeBg={TOKENS.negativeSoft}
            activeName={activeFilter}
            onSelect={onSelectFactor}
            emptyText="No negative drivers in window"
          />
        </Box>
      </Stack>
    </Paper>
  );
}
