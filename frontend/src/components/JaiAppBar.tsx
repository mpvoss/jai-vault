import { useEffect, useRef, useState } from 'react';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import ClickAwayListener from '@mui/material/ClickAwayListener';
import IconButton from '@mui/material/IconButton';
import InputAdornment from '@mui/material/InputAdornment';
import Paper from '@mui/material/Paper';
import Popover from '@mui/material/Popover';
import Stack from '@mui/material/Stack';
import Switch from '@mui/material/Switch';
import TextField from '@mui/material/TextField';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import AccountCircleOutlinedIcon from '@mui/icons-material/AccountCircleOutlined';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import ChatBubbleOutlineRoundedIcon from '@mui/icons-material/ChatBubbleOutlineRounded';
import SearchIcon from '@mui/icons-material/Search';
import ShuffleIcon from '@mui/icons-material/Shuffle';
import type { AppView, EntrySourceType } from '../models';
import { TOKENS } from '../theme';
import SourceBadge from './SourceBadge';

interface JaiAppBarProps {
  activeView: AppView;
  onViewChange: (view: AppView) => void;
  onJumpToSource: (source: EntrySourceType) => void;
  searchQuery: string;
  onSearchQueryChange: (value: string) => void;
  discountSarcasm: boolean;
  onDiscountSarcasmChange: (value: boolean) => void;
  onRandomEntry: () => void;
}

const NAV_ITEMS: Array<{ id: AppView; label: string }> = [
  { id: 'home', label: 'Home' },
  { id: 'feed', label: 'Feed' },
  { id: 'archive', label: 'Archive' },
  { id: 'insights', label: 'Insights' },
  { id: 'ask', label: 'Ask' },
];

export default function JaiAppBar({
  activeView,
  onViewChange,
  onJumpToSource,
  searchQuery,
  onSearchQueryChange,
  discountSarcasm,
  onDiscountSarcasmChange,
  onRandomEntry,
}: JaiAppBarProps) {
  const [commandOpen, setCommandOpen] = useState(false);
  const [settingsAnchor, setSettingsAnchor] = useState<HTMLButtonElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inInput =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
        setCommandOpen(true);
        return;
      }
      if (!inInput && e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        inputRef.current?.focus();
        setCommandOpen(true);
        return;
      }
      if (e.key === 'Escape' && commandOpen) {
        setCommandOpen(false);
        inputRef.current?.blur();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [commandOpen]);

  const handleQuickJump = (source: EntrySourceType) => {
    setCommandOpen(false);
    inputRef.current?.blur();
    onJumpToSource(source);
  };

  return (
    <Box
      component="header"
      sx={{
        position: 'sticky',
        top: 0,
        zIndex: 30,
        background: TOKENS.headerGradient,
        color: '#FFFFFF',
        boxShadow: '0 4px 20px -4px rgba(11, 37, 69, 0.25)',
      }}
    >
      <Box
        sx={{
          maxWidth: 1240,
          mx: 'auto',
          px: { xs: 1.75, md: 3 },
          py: 1.1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: { xs: 1, md: 2 },
          flexWrap: { xs: 'wrap', lg: 'nowrap' },
        }}
      >
        {/* Left: Brand Mark (shrink-0) */}
        <Box
          component="button"
          type="button"
          onClick={() => onViewChange('home')}
          sx={{
            appearance: 'none',
            border: 'none',
            bgcolor: 'transparent',
            p: 0,
            cursor: 'pointer',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 1,
            flexShrink: 0,
            color: '#FFFFFF',
          }}
        >
          <Box
            sx={{
              width: 10,
              height: 10,
              borderRadius: '3px',
              background: 'linear-gradient(135deg, #38BDF8 0%, #BAE6FD 100%)',
              boxShadow: '0 0 10px rgba(56, 189, 248, 0.5)',
            }}
          />
          <Typography
            component="span"
            sx={{
              fontFamily: TOKENS.fontSerif,
              fontWeight: 600,
              fontSize: '1.14rem',
              letterSpacing: '-0.02em',
              color: '#FFFFFF',
              whiteSpace: 'nowrap',
            }}
          >
            JAI Vault
          </Typography>
        </Box>

        {/* Center-Left: Unified 4-View + Icon-Only Random Pill Group (shrink-0) */}
        <Box
          component="nav"
          aria-label="Primary views"
          sx={{
            display: 'inline-flex',
            alignItems: 'center',
            flexShrink: 0,
            bgcolor: 'rgba(255, 255, 255, 0.11)',
            border: '1px solid rgba(255, 255, 255, 0.18)',
            borderRadius: '999px',
            p: '3px',
            gap: '2px',
          }}
        >
          {NAV_ITEMS.map((item) => {
            const active = activeView === item.id;
            return (
              <Button
                key={item.id}
                size="small"
                startIcon={
                  item.id === 'ask' ? (
                    <ChatBubbleOutlineRoundedIcon sx={{ fontSize: '14px !important' }} />
                  ) : undefined
                }
                onClick={() => onViewChange(item.id)}
                sx={{
                  px: 1.45,
                  py: 0.4,
                  minWidth: 0,
                  fontSize: '0.81rem',
                  fontWeight: active ? 600 : 500,
                  borderRadius: '999px',
                  whiteSpace: 'nowrap',
                  '& .MuiButton-startIcon': {
                    mr: 0.5,
                    ml: 0,
                  },
                  bgcolor: active ? '#FFFFFF' : 'transparent',
                  color: active ? TOKENS.accentNavy : 'rgba(255, 255, 255, 0.88)',
                  '&:hover': {
                    bgcolor: active ? '#FFFFFF' : 'rgba(255, 255, 255, 0.14)',
                    color: active ? TOKENS.accentNavy : '#FFFFFF',
                  },
                }}
              >
                {item.label}
              </Button>
            );
          })}

          {/* Vertical Divider */}
          <Box
            aria-hidden="true"
            sx={{
              width: '1px',
              height: 16,
              bgcolor: 'rgba(255, 255, 255, 0.22)',
              mx: 0.5,
              flexShrink: 0,
            }}
          />

          {/* Icon-only Random Button */}
          <Tooltip title="Random entry (Space)">
            <IconButton
              size="small"
              aria-label="Random entry"
              onClick={onRandomEntry}
              sx={{
                width: 28,
                height: 28,
                color: 'rgba(255, 255, 255, 0.9)',
                '&:hover': {
                  bgcolor: 'rgba(255, 255, 255, 0.16)',
                  color: '#FFFFFF',
                },
              }}
            >
              <ShuffleIcon sx={{ fontSize: 16 }} />
            </IconButton>
          </Tooltip>
        </Box>

        {/* Center-Right: Compact Command-Style Search Bar */}
        <ClickAwayListener onClickAway={() => setCommandOpen(false)}>
          <Box
            sx={{
              position: 'relative',
              flex: { xs: '1 1 100%', lg: '1 1 220px' },
              maxWidth: { xs: '100%', lg: 340 },
              minWidth: 170,
              ml: { lg: 'auto' },
            }}
          >
            <TextField
              inputRef={inputRef}
              size="small"
              fullWidth
              placeholder="Search archive or jump to…"
              value={searchQuery}
              onFocus={() => setCommandOpen(true)}
              onChange={(e) => onSearchQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  setCommandOpen(false);
                  if (activeView !== 'archive') {
                    onViewChange('archive');
                  }
                }
              }}
              slotProps={{
                input: {
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 16, color: 'rgba(255, 255, 255, 0.75)' }} />
                    </InputAdornment>
                  ),
                  endAdornment: (
                    <InputAdornment position="end">
                      <Box
                        component="kbd"
                        sx={{
                          fontFamily: TOKENS.fontMono,
                          fontSize: '0.67rem',
                          color: 'rgba(255, 255, 255, 0.8)',
                          bgcolor: 'rgba(255, 255, 255, 0.12)',
                          border: '1px solid rgba(255, 255, 255, 0.2)',
                          borderRadius: '4px',
                          px: 0.55,
                          py: 0.12,
                          lineHeight: 1.2,
                        }}
                      >
                        ⌘K
                      </Box>
                    </InputAdornment>
                  ),
                  sx: {
                    fontSize: '0.82rem',
                    color: '#FFFFFF',
                    bgcolor: 'rgba(255, 255, 255, 0.13)',
                    borderRadius: '999px',
                    height: 34,
                    '& .MuiOutlinedInput-notchedOutline': {
                      borderColor: 'rgba(255, 255, 255, 0.22)',
                    },
                    '&:hover .MuiOutlinedInput-notchedOutline': {
                      borderColor: 'rgba(255, 255, 255, 0.4)',
                    },
                    '&.Mui-focused .MuiOutlinedInput-notchedOutline': {
                      borderColor: 'rgba(255, 255, 255, 0.75)',
                      borderWidth: '1px',
                    },
                    '& input::placeholder': {
                      color: 'rgba(255, 255, 255, 0.72)',
                      opacity: 1,
                    },
                  },
                },
              }}
            />

            {commandOpen && (
              <Paper
                variant="outlined"
                sx={{
                  position: 'absolute',
                  top: 'calc(100% + 8px)',
                  left: 0,
                  right: 0,
                  zIndex: 50,
                  p: 1,
                  bgcolor: '#FFFFFF',
                  color: TOKENS.textPrimary,
                  borderRadius: '14px',
                  boxShadow: '0 12px 32px -6px rgba(11, 37, 69, 0.18)',
                }}
              >
                <Typography
                  sx={{
                    fontSize: '0.68rem',
                    fontWeight: 600,
                    letterSpacing: '0.07em',
                    textTransform: 'uppercase',
                    color: TOKENS.textMuted,
                    px: 1,
                    pt: 0.5,
                    pb: 0.75,
                  }}
                >
                  Quick Jumps
                </Typography>
                <Stack spacing={0.25}>
                  {(
                    [
                      { src: 'journal', text: 'View all Journals' },
                      { src: 'therapy', text: 'View all Therapy notes' },
                      { src: 'book', text: 'View all Books' },
                      { src: 'reflection', text: 'View all Reflections' },
                    ] as Array<{ src: EntrySourceType; text: string }>
                  ).map((item) => (
                    <Box
                      key={item.src}
                      component="button"
                      type="button"
                      onClick={() => handleQuickJump(item.src)}
                      sx={{
                        appearance: 'none',
                        border: 'none',
                        bgcolor: 'transparent',
                        width: '100%',
                        px: 1,
                        py: 0.7,
                        borderRadius: '8px',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        color: TOKENS.textPrimary,
                        fontSize: '0.82rem',
                        '&:hover': { bgcolor: TOKENS.subtleBg },
                      }}
                    >
                      <Stack direction="row" spacing={1} alignItems="center">
                        <SourceBadge source={item.src} />
                        <span>{item.text}</span>
                      </Stack>
                      <ArrowForwardIcon sx={{ fontSize: 14, color: TOKENS.textSubtle }} />
                    </Box>
                  ))}

                  <Box sx={{ borderTop: `1px solid ${TOKENS.borderHairline}`, my: 0.5 }} />

                  <Box
                    component="button"
                    type="button"
                    onClick={() => {
                      setCommandOpen(false);
                      onViewChange('feed');
                    }}
                    sx={{
                      appearance: 'none',
                      border: 'none',
                      bgcolor: 'transparent',
                      width: '100%',
                      px: 1,
                      py: 0.7,
                      borderRadius: '8px',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      color: TOKENS.textPrimary,
                      fontSize: '0.82rem',
                      '&:hover': { bgcolor: TOKENS.subtleBg },
                    }}
                  >
                    <span>Open Endless Feed</span>
                    <ArrowForwardIcon sx={{ fontSize: 14, color: TOKENS.textSubtle }} />
                  </Box>

                  <Box
                    component="button"
                    type="button"
                    onClick={() => {
                      setCommandOpen(false);
                      onViewChange('ask');
                    }}
                    sx={{
                      appearance: 'none',
                      border: 'none',
                      bgcolor: 'transparent',
                      width: '100%',
                      px: 1,
                      py: 0.7,
                      borderRadius: '8px',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      color: TOKENS.textPrimary,
                      fontSize: '0.82rem',
                      '&:hover': { bgcolor: TOKENS.subtleBg },
                    }}
                  >
                    <Stack direction="row" spacing={0.8} alignItems="center">
                      <ChatBubbleOutlineRoundedIcon
                        sx={{ fontSize: 15, color: TOKENS.accentPrimary }}
                      />
                      <span>Ask the Vault (Grounded Chat)</span>
                    </Stack>
                    <ArrowForwardIcon sx={{ fontSize: 14, color: TOKENS.textSubtle }} />
                  </Box>
                </Stack>
              </Paper>
            )}
          </Box>
        </ClickAwayListener>

        {/* Far Right: Avatar / Settings Menu Button with Active Green Dot (shrink-0) */}
        <Box sx={{ position: 'relative', flexShrink: 0 }}>
          <Tooltip
            title={
              discountSarcasm
                ? 'Reading settings (Discount sarcasm: ON)'
                : 'Reading settings (Discount sarcasm: OFF)'
            }
          >
            <IconButton
              size="small"
              aria-label="User and reading settings"
              onClick={(e) => setSettingsAnchor(e.currentTarget)}
              sx={{
                width: 34,
                height: 34,
                color: '#FFFFFF',
                bgcolor: 'rgba(255, 255, 255, 0.12)',
                border: '1px solid rgba(255, 255, 255, 0.22)',
                '&:hover': {
                  bgcolor: 'rgba(255, 255, 255, 0.2)',
                },
              }}
            >
              <AccountCircleOutlinedIcon sx={{ fontSize: 20 }} />
            </IconButton>
          </Tooltip>
          {discountSarcasm && (
            <Box
              aria-label="Discount sarcasm active"
              sx={{
                position: 'absolute',
                top: 1,
                right: 1,
                width: 9,
                height: 9,
                borderRadius: '50%',
                bgcolor: '#4ADE80',
                border: '1.5px solid #0B385F',
                pointerEvents: 'none',
              }}
            />
          )}

          <Popover
            open={Boolean(settingsAnchor)}
            anchorEl={settingsAnchor}
            onClose={() => setSettingsAnchor(null)}
            anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
            transformOrigin={{ vertical: 'top', horizontal: 'right' }}
            slotProps={{
              paper: {
                sx: {
                  mt: 1,
                  p: 2,
                  width: 280,
                  bgcolor: '#FFFFFF',
                  border: `1px solid ${TOKENS.borderHairline}`,
                  borderRadius: '14px',
                  boxShadow: '0 12px 32px -6px rgba(11, 37, 69, 0.16)',
                },
              },
            }}
          >
            <Typography
              sx={{
                fontSize: '0.7rem',
                fontWeight: 600,
                letterSpacing: '0.08em',
                textTransform: 'uppercase',
                color: TOKENS.textMuted,
                mb: 1,
              }}
            >
              Feed &amp; Mood Preferences
            </Typography>
            <Stack
              direction="row"
              alignItems="center"
              justifyContent="space-between"
              spacing={1.5}
            >
              <Box>
                <Typography sx={{ fontSize: '0.86rem', fontWeight: 600, color: TOKENS.textPrimary }}>
                  Discount sarcasm
                </Typography>
                <Typography sx={{ fontSize: '0.75rem', color: TOKENS.textMuted, lineHeight: 1.4 }}>
                  Excludes sarcastic / dark-humor quotes from negative valence &amp; feed streams.
                </Typography>
              </Box>
              <Switch
                size="small"
                checked={discountSarcasm}
                onChange={(e) => onDiscountSarcasmChange(e.target.checked)}
              />
            </Stack>
            <Box sx={{ borderTop: `1px solid ${TOKENS.borderHairline}`, my: 1.5 }} />
            <Button
              fullWidth
              size="small"
              variant="outlined"
              endIcon={<ArrowForwardIcon sx={{ fontSize: 15 }} />}
              onClick={() => {
                setSettingsAnchor(null);
                onViewChange('setup');
              }}
              sx={{
                justifyContent: 'space-between',
                borderRadius: '10px',
                fontSize: '0.82rem',
                fontWeight: 600,
                color: TOKENS.textPrimary,
                borderColor: TOKENS.borderHairline,
                '&:hover': {
                  bgcolor: TOKENS.subtleBg,
                  borderColor: TOKENS.accentPrimary,
                },
              }}
            >
              Setup &amp; Import…
            </Button>
          </Popover>
        </Box>
      </Box>
    </Box>
  );
}
