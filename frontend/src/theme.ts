import { createTheme } from '@mui/material/styles';
import type { EntrySourceType, HighlightCategory } from './models';

export const TOKENS = {
  canvasBg: '#F4F2EC',
  canvasGradient: 'linear-gradient(180deg, #F4F2EC 0%, #EEF4F8 52%, #F5F3EE 100%)',
  headerGradient: 'linear-gradient(135deg, #0B2545 0%, #0B4A77 60%, #13608A 100%)',
  cardBg: 'rgba(255, 255, 255, 0.90)',
  cardSolidBg: '#FFFFFF',
  cardShadow: '0 6px 24px -8px rgba(11, 37, 69, 0.08)',
  subtleBg: '#F4F2EC',
  borderHairline: '#D6D3CD',
  borderStrong: '#BFB9B0',
  accentPrimary: '#0B4A77',
  accentNavy: '#0B2545',
  accentPrimarySoft: '#E0F2FE',
  textPrimary: '#1C1917',
  textSecondary: '#57534E',
  textMuted: '#78716C',
  textSubtle: '#A8A29E',
  positive: '#2F6F4E',
  positiveSoft: '#E9F3EE',
  negative: '#9F4A3C',
  negativeSoft: '#FBF0EE',
  cardRadius: 16,
  fontSans:
    'ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
  fontSerif:
    '"Iowan Old Style", "Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif',
  fontMono: 'ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace',
} as const;

export const SOURCE_PILL_TOKENS: Record<
  EntrySourceType,
  {
    bg: string;
    fg: string;
    label: string;
    dot: string;
    gradient: string;
    wash: string;
    description: string;
  }
> = {
  journal: {
    bg: '#E0F2FE',
    fg: '#0B4A77',
    label: 'Journal',
    dot: '#0B4A77',
    gradient: 'linear-gradient(90deg, #0B4A77 0%, #38BDF8 100%)',
    wash: 'linear-gradient(135deg, rgba(11, 74, 119, 0.07) 0%, rgba(56, 189, 248, 0.04) 100%)',
    description: 'Daily dated prose, moods, and lived patterns.',
  },
  therapy: {
    bg: '#F3E8FF',
    fg: '#6B21A8',
    label: 'Therapy',
    dot: '#6B21A8',
    gradient: 'linear-gradient(90deg, #6B21A8 0%, #C084FC 100%)',
    wash: 'linear-gradient(135deg, rgba(107, 33, 168, 0.07) 0%, rgba(192, 132, 252, 0.04) 100%)',
    description: 'Session takeaways, homework, and breakthroughs.',
  },
  book: {
    bg: '#FEF3C7',
    fg: '#B45309',
    label: 'Book',
    dot: '#B45309',
    gradient: 'linear-gradient(90deg, #B45309 0%, #FBBF24 100%)',
    wash: 'linear-gradient(135deg, rgba(180, 83, 9, 0.07) 0%, rgba(251, 191, 36, 0.04) 100%)',
    description: 'Highlighted ideas and aspirational principles.',
  },
  reflection: {
    bg: '#DCFCE7',
    fg: '#166534',
    label: 'Reflection',
    dot: '#166534',
    gradient: 'linear-gradient(90deg, #166534 0%, #4ADE80 100%)',
    wash: 'linear-gradient(135deg, rgba(22, 101, 52, 0.07) 0%, rgba(74, 222, 128, 0.04) 100%)',
    description: 'Annual reviews, retreats, and letters to self.',
  },
};

export const CATEGORY_META: Record<
  HighlightCategory,
  { label: string; carouselTitle: string; bg: string; fg: string }
> = {
  insight: {
    label: 'Insight',
    carouselTitle: 'Insights',
    bg: '#E0F2FE',
    fg: '#0B4A77',
  },
  pattern: {
    label: 'Pattern',
    carouselTitle: 'Patterns & Signals',
    bg: '#F3E8FF',
    fg: '#6B21A8',
  },
  goal: {
    label: 'Goal',
    carouselTitle: 'Goals & Commitments',
    bg: '#E9F3EE',
    fg: '#2F6F4E',
  },
  funny: {
    label: 'Funny',
    carouselTitle: 'Humor & Voice',
    bg: '#FEF3C7',
    fg: '#B45309',
  },
  book_idea: {
    label: 'Book idea',
    carouselTitle: 'Book Ideas',
    bg: '#E6F4F1',
    fg: '#1F5F5B',
  },
};

export const CATEGORY_ORDER: HighlightCategory[] = [
  'insight',
  'pattern',
  'goal',
  'funny',
  'book_idea',
];

export const SOURCE_ORDER: EntrySourceType[] = ['journal', 'therapy', 'book', 'reflection'];

export const jaiTheme = createTheme({
  palette: {
    mode: 'light',
    primary: {
      main: TOKENS.accentPrimary,
      light: '#E0F2FE',
      dark: TOKENS.accentNavy,
    },
    secondary: {
      main: '#6B21A8',
    },
    success: {
      main: TOKENS.positive,
    },
    error: {
      main: TOKENS.negative,
    },
    background: {
      default: TOKENS.canvasBg,
      paper: TOKENS.cardSolidBg,
    },
    text: {
      primary: TOKENS.textPrimary,
      secondary: TOKENS.textSecondary,
    },
    divider: TOKENS.borderHairline,
  },
  shape: {
    borderRadius: TOKENS.cardRadius,
  },
  typography: {
    fontFamily: TOKENS.fontSans,
    h4: {
      fontFamily: TOKENS.fontSerif,
      fontWeight: 600,
      letterSpacing: '-0.015em',
      color: TOKENS.textPrimary,
    },
    h5: {
      fontFamily: TOKENS.fontSerif,
      fontWeight: 600,
      letterSpacing: '-0.012em',
      color: TOKENS.textPrimary,
    },
    h6: {
      fontFamily: TOKENS.fontSerif,
      fontWeight: 600,
      letterSpacing: '-0.01em',
      color: TOKENS.textPrimary,
    },
    button: {
      textTransform: 'none',
      fontWeight: 500,
    },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: {
        body: {
          background: TOKENS.canvasGradient,
          backgroundAttachment: 'fixed',
          color: TOKENS.textPrimary,
          fontVariantNumeric: 'tabular-nums',
          WebkitFontSmoothing: 'antialiased',
        },
      },
    },
    MuiPaper: {
      defaultProps: {
        elevation: 0,
      },
      styleOverrides: {
        root: {
          backgroundImage: 'none',
          borderRadius: `${TOKENS.cardRadius}px`,
          borderColor: TOKENS.borderHairline,
        },
        outlined: {
          backgroundColor: TOKENS.cardBg,
          backdropFilter: 'blur(6px)',
          WebkitBackdropFilter: 'blur(6px)',
          border: `1px solid ${TOKENS.borderHairline}`,
          boxShadow: TOKENS.cardShadow,
        },
      },
    },
    MuiButton: {
      defaultProps: {
        disableElevation: true,
      },
      styleOverrides: {
        root: {
          textTransform: 'none',
          borderRadius: '10px',
          fontWeight: 500,
        },
        outlined: {
          borderColor: TOKENS.borderHairline,
          color: TOKENS.textSecondary,
          '&:hover': {
            borderColor: TOKENS.borderStrong,
            backgroundColor: 'rgba(255, 255, 255, 0.85)',
            color: TOKENS.textPrimary,
          },
        },
      },
    },
    MuiToggleButton: {
      styleOverrides: {
        root: {
          textTransform: 'none',
          fontWeight: 500,
          fontSize: '0.82rem',
          borderColor: TOKENS.borderHairline,
          color: TOKENS.textSecondary,
          '&.Mui-selected': {
            backgroundColor: TOKENS.cardSolidBg,
            color: TOKENS.accentPrimary,
            fontWeight: 600,
            '&:hover': {
              backgroundColor: TOKENS.cardSolidBg,
            },
          },
        },
      },
    },
    MuiTab: {
      styleOverrides: {
        root: {
          textTransform: 'none',
          fontWeight: 500,
        },
      },
    },
    MuiChip: {
      styleOverrides: {
        root: {
          fontWeight: 500,
        },
      },
    },
    MuiOutlinedInput: {
      styleOverrides: {
        root: {
          borderRadius: '10px',
          backgroundColor: TOKENS.cardSolidBg,
          '& .MuiOutlinedInput-notchedOutline': {
            borderColor: TOKENS.borderHairline,
          },
          '&:hover .MuiOutlinedInput-notchedOutline': {
            borderColor: TOKENS.borderStrong,
          },
        },
      },
    },
  },
});
