import Box from '@mui/material/Box';
import type { EntrySourceType } from '../models';
import { SOURCE_PILL_TOKENS } from '../theme';

interface SourceBadgeProps {
  source: EntrySourceType;
  label?: string;
  size?: 'sm' | 'md';
}

export default function SourceBadge({ source, label, size = 'sm' }: SourceBadgeProps) {
  const token = SOURCE_PILL_TOKENS[source];
  const isSm = size === 'sm';

  return (
    <Box
      component="span"
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 0.6,
        borderRadius: '999px',
        bgcolor: token.bg,
        color: token.fg,
        fontWeight: 600,
        fontSize: isSm ? '0.72rem' : '0.78rem',
        lineHeight: 1.3,
        px: isSm ? 1.05 : 1.25,
        py: isSm ? 0.28 : 0.38,
        whiteSpace: 'nowrap',
      }}
    >
      {label ?? token.label}
    </Box>
  );
}
