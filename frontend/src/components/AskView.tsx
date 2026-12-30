import * as React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import Collapse from '@mui/material/Collapse';
import FormControl from '@mui/material/FormControl';
import MenuItem from '@mui/material/MenuItem';
import Paper from '@mui/material/Paper';
import Select from '@mui/material/Select';
import Stack from '@mui/material/Stack';
import TextField from '@mui/material/TextField';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import AutoAwesomeOutlinedIcon from '@mui/icons-material/AutoAwesomeOutlined';
import CloudOutlinedIcon from '@mui/icons-material/CloudOutlined';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import LockOutlinedIcon from '@mui/icons-material/LockOutlined';
import RefreshIcon from '@mui/icons-material/Refresh';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import SendRoundedIcon from '@mui/icons-material/SendRounded';
import { getChatModels, postChat } from '../api';
import type {
  ChatMessage,
  ChatModelsResponse,
  ChatProvider,
  ChatRetrievalMode,
  ChatSourceItem,
  DatePreset,
  FeedCategoryFilter,
  MetaResponse,
  SourceType,
} from '../models';
import {
  CATEGORY_META,
  CATEGORY_ORDER,
  SOURCE_ORDER,
  SOURCE_PILL_TOKENS,
  TOKENS,
} from '../theme';
import SourceBadge from './SourceBadge';

interface AskViewProps {
  meta: MetaResponse | null;
  discountSarcasm: boolean;
  onOpenEntryId: (entryId: number) => void;
}

interface AssistantTurnMeta {
  sources: ChatSourceItem[];
  provider: ChatProvider;
  retrieval_mode: ChatRetrievalMode;
  model: string;
  used_dossier_context: boolean;
}

interface ConversationTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  meta?: AssistantTurnMeta;
}

const DATE_PRESETS: Array<{ id: DatePreset; label: string }> = [
  { id: 'all', label: 'All time' },
  { id: 'last_1y', label: 'Last 1Y' },
  { id: '2024', label: '2024' },
  { id: '2025', label: '2025' },
  { id: '2026', label: '2026' },
];

const STARTER_PROMPTS: Array<{ eyebrow: string; question: string }> = [
  {
    eyebrow: 'Recurring Habits',
    question: 'What recurring patterns show up when I talk about slowing down or resting?',
  },
  {
    eyebrow: 'Cross-Source Tension',
    question: 'Where do my daily journal habits diverge from ideas I highlight in books?',
  },
  {
    eyebrow: 'Unresolved Threads',
    question: 'Which unresolved open loops or worries keep coming back across years?',
  },
  {
    eyebrow: 'Therapy & Agency',
    question: 'What shifts show up in therapy notes around boundaries and agency?',
  },
];

const CITATION_BRACKET_RE =
  /\[(?:(?:SOURCE|Entry)\s*)?#\d+(?:\s*[,;/]\s*(?:(?:SOURCE|Entry)\s*)?#?\d+)*\]/gi;

const INLINE_TOKEN_RE = /(\*\*[^*]+\*\*|`[^`]+`)/g;

function computeAskDateRange(
  preset: DatePreset,
  maxDate: string | null | undefined,
): { date_from: string | null; date_to: string | null } {
  if (preset === 'all') {
    return { date_from: null, date_to: null };
  }
  if (preset === '2024' || preset === '2025' || preset === '2026') {
    return { date_from: `${preset}-01`, date_to: `${preset}-12` };
  }
  const anchor =
    maxDate && maxDate.length >= 7 ? maxDate.slice(0, 7) : new Date().toISOString().slice(0, 7);
  const year = Number(anchor.slice(0, 4));
  const month = Number(anchor.slice(5, 7));
  let startYear = year;
  let startMonth = month - 11;
  if (startMonth <= 0) {
    startMonth += 12;
    startYear -= 1;
  }
  return {
    date_from: `${String(startYear).padStart(4, '0')}-${String(startMonth).padStart(2, '0')}`,
    date_to: anchor,
  };
}

function renderStyledSpan(text: string, keyPrefix: string): React.ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE);
  const nodes: React.ReactNode[] = [];
  parts.forEach((part, idx) => {
    if (!part) return;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      nodes.push(
        <Box
          component="strong"
          key={`${keyPrefix}-b-${idx}`}
          sx={{ fontWeight: 600, color: TOKENS.textPrimary }}
        >
          {part.slice(2, -2)}
        </Box>,
      );
    } else if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      nodes.push(
        <Box
          component="code"
          key={`${keyPrefix}-c-${idx}`}
          sx={{
            fontFamily: TOKENS.fontMono,
            fontSize: '0.83em',
            bgcolor: TOKENS.subtleBg,
            px: 0.55,
            py: 0.1,
            borderRadius: '4px',
          }}
        >
          {part.slice(1, -1)}
        </Box>,
      );
    } else {
      nodes.push(<React.Fragment key={`${keyPrefix}-t-${idx}`}>{part}</React.Fragment>);
    }
  });
  return nodes;
}

function renderInlineWithCitations(
  text: string,
  keyPrefix: string,
  sourceMap: Map<number, ChatSourceItem>,
  onOpenEntryId: (entryId: number) => void,
): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let lastIndex = 0;
  const regex = new RegExp(CITATION_BRACKET_RE.source, 'gi');
  let match: RegExpExecArray | null = regex.exec(text);

  while (match !== null) {
    if (match.index > lastIndex) {
      out.push(
        ...renderStyledSpan(text.slice(lastIndex, match.index), `${keyPrefix}-pre-${match.index}`),
      );
    }
    const rawBracket = match[0];
    const idMatches = rawBracket.match(/\d+/g) ?? [];
    const entryIds = Array.from(new Set(idMatches.map((s) => Number(s)).filter((n) => n > 0)));

    entryIds.forEach((eid, cIdx) => {
      const srcInfo = sourceMap.get(eid);
      const tooltipLabel = srcInfo
        ? `${SOURCE_PILL_TOKENS[srcInfo.source].label} · ${srcInfo.date ?? srcInfo.title ?? 'Undated'}${srcInfo.score !== null ? ` · ${srcInfo.score}/5` : ''} — Open entry #${eid}`
        : `Open entry #${eid} in Reader`;

      out.push(
        <Tooltip key={`${keyPrefix}-cit-${match?.index ?? 0}-${eid}-${cIdx}`} title={tooltipLabel}>
          <Box
            component="button"
            type="button"
            onClick={() => onOpenEntryId(eid)}
            sx={{
              appearance: 'none',
              display: 'inline-flex',
              alignItems: 'center',
              mx: 0.25,
              px: 0.75,
              py: 0.1,
              borderRadius: '6px',
              border: '1px solid rgba(11, 74, 119, 0.26)',
              bgcolor: TOKENS.accentPrimarySoft,
              color: TOKENS.accentPrimary,
              fontFamily: TOKENS.fontMono,
              fontSize: '0.76rem',
              fontWeight: 600,
              lineHeight: 1.35,
              cursor: 'pointer',
              verticalAlign: 'baseline',
              transition: 'all 0.14s ease',
              '&:hover': {
                bgcolor: TOKENS.accentPrimary,
                color: '#FFFFFF',
                borderColor: TOKENS.accentPrimary,
              },
            }}
          >
            #{eid}
          </Box>
        </Tooltip>,
      );
    });

    lastIndex = match.index + rawBracket.length;
    match = regex.exec(text);
  }

  if (lastIndex < text.length) {
    out.push(...renderStyledSpan(text.slice(lastIndex), `${keyPrefix}-tail`));
  }

  return out;
}

function FormattedAssistantReply({
  content,
  sources,
  onOpenEntryId,
}: {
  content: string;
  sources: ChatSourceItem[];
  onOpenEntryId: (entryId: number) => void;
}) {
  const sourceMap = useMemo(() => {
    const map = new Map<number, ChatSourceItem>();
    for (const s of sources) {
      map.set(s.entry_id, s);
    }
    return map;
  }, [sources]);

  const lines = content.split('\n');
  const blocks: React.ReactNode[] = [];
  let paragraphBuffer: string[] = [];
  let listItems: Array<{ marker: string; body: string }> = [];

  const flushParagraph = (keyIdx: number) => {
    if (paragraphBuffer.length === 0) return;
    const joined = paragraphBuffer.join(' ');
    paragraphBuffer = [];
    blocks.push(
      <Typography
        key={`p-${keyIdx}`}
        component="div"
        sx={{
          fontSize: '0.95rem',
          lineHeight: 1.7,
          color: TOKENS.textPrimary,
        }}
      >
        {renderInlineWithCitations(joined, `p-${keyIdx}`, sourceMap, onOpenEntryId)}
      </Typography>,
    );
  };

  const flushList = (keyIdx: number) => {
    if (listItems.length === 0) return;
    const current = listItems;
    listItems = [];
    blocks.push(
      <Stack key={`ul-${keyIdx}`} spacing={0.75} sx={{ pl: 0.5 }}>
        {current.map((it, itemIdx) => (
          <Stack key={`li-${keyIdx}-${itemIdx}`} direction="row" spacing={1.1} alignItems="flex-start">
            <Typography
              component="span"
              sx={{
                fontFamily: TOKENS.fontMono,
                fontSize: '0.8rem',
                fontWeight: 600,
                color: TOKENS.accentPrimary,
                minWidth: it.marker === '•' ? 12 : 20,
                pt: '2px',
                flexShrink: 0,
              }}
            >
              {it.marker}
            </Typography>
            <Typography
              component="div"
              sx={{
                fontSize: '0.94rem',
                lineHeight: 1.66,
                color: TOKENS.textPrimary,
                flex: 1,
              }}
            >
              {renderInlineWithCitations(
                it.body,
                `li-${keyIdx}-${itemIdx}`,
                sourceMap,
                onOpenEntryId,
              )}
            </Typography>
          </Stack>
        ))}
      </Stack>,
    );
  };

  lines.forEach((rawLine, idx) => {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushParagraph(idx);
      flushList(idx);
      return;
    }

    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushParagraph(idx);
      flushList(idx);
      blocks.push(
        <Typography
          key={`h-${idx}`}
          sx={{
            fontFamily: TOKENS.fontSerif,
            fontWeight: 600,
            fontSize: '1.05rem',
            color: TOKENS.textPrimary,
            pt: blocks.length > 0 ? 0.5 : 0,
          }}
        >
          {renderInlineWithCitations(headingMatch[2], `h-${idx}`, sourceMap, onOpenEntryId)}
        </Typography>,
      );
      return;
    }

    const bulletMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (bulletMatch) {
      flushParagraph(idx);
      listItems.push({ marker: '•', body: bulletMatch[1] });
      return;
    }

    const numberedMatch = /^(\d+[.)])\s+(.+)$/.exec(trimmed);
    if (numberedMatch) {
      flushParagraph(idx);
      listItems.push({ marker: numberedMatch[1], body: numberedMatch[2] });
      return;
    }

    flushList(idx);
    paragraphBuffer.push(trimmed);
  });

  flushParagraph(lines.length + 1);
  flushList(lines.length + 2);

  return <Stack spacing={1.35}>{blocks}</Stack>;
}

export default function AskView({ meta, discountSarcasm, onOpenEntryId }: AskViewProps) {
  const [modelsStatus, setModelsStatus] = useState<ChatModelsResponse | null>(null);
  const [provider, setProvider] = useState<ChatProvider>('ollama');
  const [ollamaModel, setOllamaModel] = useState<string>('');
  const [bedrockModel, setBedrockModel] = useState<string>('');
  const [retrievalMode, setRetrievalMode] = useState<ChatRetrievalMode>('fts');

  // Filter controls
  const [sourceFilter, setSourceFilter] = useState<SourceType>('all');
  const [categoryFilter, setCategoryFilter] = useState<FeedCategoryFilter>('all');
  const [datePreset, setDatePreset] = useState<DatePreset>('all');
  const [highScoreOnly, setHighScoreOnly] = useState<boolean>(false);
  const [openLoopsOnly, setOpenLoopsOnly] = useState<boolean>(false);
  const [localDiscountSarcasm, setLocalDiscountSarcasm] = useState<boolean>(discountSarcasm);

  // Conversation state
  const [turns, setTurns] = useState<ConversationTurn[]>([]);
  const [expandedSources, setExpandedSources] = useState<Record<string, boolean>>({});
  const [inputValue, setInputValue] = useState<string>('');
  const [sending, setSending] = useState<boolean>(false);
  const [chatError, setChatError] = useState<string | null>(null);

  const bottomEndRef = useRef<HTMLDivElement | null>(null);

  // Keep local sarcasm filter synced when user toggles global navbar popover
  useEffect(() => {
    setLocalDiscountSarcasm(discountSarcasm);
  }, [discountSarcasm]);

  // Load available models & provider capability metadata on mount
  useEffect(() => {
    let cancelled = false;
    getChatModels()
      .then((res) => {
        if (cancelled) return;
        setModelsStatus(res);
        if (res.ollama.default_model) {
          setOllamaModel(res.ollama.default_model);
        } else if (res.ollama.models[0]) {
          setOllamaModel(res.ollama.models[0]);
        }
        if (res.bedrock.default_model) {
          setBedrockModel(res.bedrock.default_model);
        } else if (res.bedrock.models[0]) {
          setBedrockModel(res.bedrock.models[0]);
        }
      })
      .catch((err) => {
        console.error(err);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Scroll newest turn into view smoothly
  useEffect(() => {
    if (turns.length > 0) {
      bottomEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [turns.length, sending]);

  const ollamaModels = useMemo(() => {
    const list = modelsStatus?.ollama.models ?? [];
    if (list.length > 0) return list;
    return ollamaModel ? [ollamaModel] : [];
  }, [modelsStatus, ollamaModel]);

  const bedrockModels = useMemo(() => {
    const list = modelsStatus?.bedrock.models ?? [];
    if (list.length > 0) return list;
    return bedrockModel ? [bedrockModel] : [];
  }, [modelsStatus, bedrockModel]);

  const activeModel = provider === 'ollama' ? ollamaModel : bedrockModel;
  const hybridAvailable = modelsStatus?.hybrid.available ?? false;
  const hybridUsesBedrock = modelsStatus?.hybrid.requires_bedrock_embed ?? false;
  const ollamaOnline = modelsStatus?.ollama.available === true;

  const { date_from: dateFrom, date_to: dateTo } = useMemo(
    () => computeAskDateRange(datePreset, meta?.max_date),
    [datePreset, meta?.max_date],
  );

  const executeChatRequest = useCallback(
    (conversationForRequest: ConversationTurn[]) => {
      setSending(true);
      setChatError(null);

      const messagesPayload: ChatMessage[] = conversationForRequest.map((t) => ({
        role: t.role,
        content: t.content,
      }));

      postChat({
        messages: messagesPayload,
        filters: {
          source: sourceFilter,
          category: categoryFilter,
          min_score: highScoreOnly ? 4 : 3,
          discount_sarcasm: localDiscountSarcasm,
          open_loops_only: openLoopsOnly,
          date_from: dateFrom,
          date_to: dateTo,
          top_k: 8,
        },
        provider,
        model: activeModel || null,
        mode: retrievalMode,
        include_dossier_context: true,
      })
        .then((res) => {
          const assistantId = `asst-${Date.now()}`;
          const nextTurn: ConversationTurn = {
            id: assistantId,
            role: 'assistant',
            content: res.reply,
            meta: {
              sources: res.sources,
              provider: res.provider,
              retrieval_mode: res.retrieval_mode,
              model: res.model,
              used_dossier_context: res.used_dossier_context,
            },
          };
          setTurns((prev) => [...prev, nextTurn]);
          setExpandedSources((prev) => ({
            ...prev,
            [assistantId]: res.sources.length > 0 && res.sources.length <= 3,
          }));
        })
        .catch((err: unknown) => {
          const msg = err instanceof Error ? err.message : 'Chat request failed.';
          setChatError(msg);
        })
        .finally(() => {
          setSending(false);
        });
    },
    [
      sourceFilter,
      categoryFilter,
      highScoreOnly,
      localDiscountSarcasm,
      openLoopsOnly,
      dateFrom,
      dateTo,
      provider,
      activeModel,
      retrievalMode,
    ],
  );

  const handleSendText = useCallback(
    (rawText: string) => {
      const trimmed = rawText.trim();
      if (!trimmed || sending) return;
      const userTurn: ConversationTurn = {
        id: `usr-${Date.now()}`,
        role: 'user',
        content: trimmed,
      };
      const nextConversation = [...turns, userTurn];
      setTurns(nextConversation);
      setInputValue('');
      executeChatRequest(nextConversation);
    },
    [sending, turns, executeChatRequest],
  );

  const handleRetryLast = useCallback(() => {
    if (sending || turns.length === 0) return;
    const last = turns[turns.length - 1];
    if (last.role !== 'user') return;
    executeChatRequest(turns);
  }, [sending, turns, executeChatRequest]);

  const handleNewChat = () => {
    if (sending) return;
    setTurns([]);
    setExpandedSources({});
    setChatError(null);
  };

  const toggleSources = (turnId: string) => {
    setExpandedSources((prev) => ({
      ...prev,
      [turnId]: !prev[turnId],
    }));
  };

  return (
    <Box sx={{ maxWidth: 920, mx: 'auto' }}>
      <Stack spacing={2.5}>
        {/* Top Control & Privacy Boundary Card */}
        <Paper variant="outlined" sx={{ p: { xs: 1.75, sm: 2.25 } }}>
          <Stack spacing={1.5}>
            {/* Row 1: Provider Boundary, Model Dropdown, Retrieval Toggle, New Chat */}
            <Stack
              direction="row"
              alignItems="center"
              justifyContent="space-between"
              flexWrap="wrap"
              useFlexGap
              spacing={1.25}
            >
              <Stack direction="row" spacing={1.25} alignItems="center" flexWrap="wrap" useFlexGap>
                {/* Dual Provider Segmented Toggle */}
                <Box
                  role="group"
                  aria-label="Chat generation provider"
                  sx={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    p: '3px',
                    borderRadius: '999px',
                    bgcolor: TOKENS.subtleBg,
                    border: `1px solid ${TOKENS.borderHairline}`,
                    gap: '3px',
                  }}
                >
                  <Tooltip
                    title={
                      modelsStatus
                        ? ollamaOnline
                          ? `Connected to local Ollama (${modelsStatus.ollama.base_url})`
                          : `Ollama not detected at ${modelsStatus.ollama.base_url}${modelsStatus.ollama.error ? ` — ${modelsStatus.ollama.error}` : ''}`
                        : 'Local / Tailscale Ollama server'
                    }
                  >
                    <Button
                      size="small"
                      onClick={() => setProvider('ollama')}
                      startIcon={<LockOutlinedIcon sx={{ fontSize: '14px !important' }} />}
                      sx={{
                        borderRadius: '999px',
                        px: 1.4,
                        py: 0.4,
                        fontSize: '0.78rem',
                        fontWeight: provider === 'ollama' ? 600 : 500,
                        bgcolor: provider === 'ollama' ? TOKENS.positiveSoft : 'transparent',
                        color: provider === 'ollama' ? TOKENS.positive : TOKENS.textSecondary,
                        border:
                          provider === 'ollama'
                            ? '1px solid rgba(47, 111, 78, 0.35)'
                            : '1px solid transparent',
                        '&:hover': {
                          bgcolor:
                            provider === 'ollama' ? TOKENS.positiveSoft : 'rgba(255,255,255,0.65)',
                        },
                      }}
                    >
                      <Box
                        component="span"
                        sx={{
                          width: 7,
                          height: 7,
                          borderRadius: '50%',
                          bgcolor: ollamaOnline ? '#22C55E' : TOKENS.textSubtle,
                          mr: 0.75,
                          display: 'inline-block',
                        }}
                      />
                      Local Only (Ollama)
                    </Button>
                  </Tooltip>

                  <Tooltip title="Uses your configured AWS Bedrock Runtime Converse client (ZDR IAM boundary)">
                    <Button
                      size="small"
                      onClick={() => setProvider('bedrock')}
                      startIcon={<CloudOutlinedIcon sx={{ fontSize: '14px !important' }} />}
                      sx={{
                        borderRadius: '999px',
                        px: 1.4,
                        py: 0.4,
                        fontSize: '0.78rem',
                        fontWeight: provider === 'bedrock' ? 600 : 500,
                        bgcolor: provider === 'bedrock' ? '#FEF3C7' : 'transparent',
                        color: provider === 'bedrock' ? '#92400E' : TOKENS.textSecondary,
                        border:
                          provider === 'bedrock'
                            ? '1px solid rgba(180, 83, 9, 0.34)'
                            : '1px solid transparent',
                        '&:hover': {
                          bgcolor: provider === 'bedrock' ? '#FEF3C7' : 'rgba(255,255,255,0.65)',
                        },
                      }}
                    >
                      AWS Bedrock
                    </Button>
                  </Tooltip>
                </Box>

                {/* Model Selector */}
                <FormControl size="small" sx={{ minWidth: 190, maxWidth: 270 }}>
                  <Select
                    aria-label="Chat model"
                    displayEmpty
                    value={activeModel}
                    onChange={(e) => {
                      const val = String(e.target.value);
                      if (provider === 'ollama') {
                        setOllamaModel(val);
                      } else {
                        setBedrockModel(val);
                      }
                    }}
                    sx={{
                      height: 32,
                      fontSize: '0.78rem',
                      fontFamily: TOKENS.fontMono,
                      borderRadius: '999px',
                      bgcolor: '#FFFFFF',
                    }}
                  >
                    {(provider === 'ollama' ? ollamaModels : bedrockModels).length === 0 && (
                      <MenuItem value="" sx={{ fontSize: '0.78rem', fontFamily: TOKENS.fontMono }}>
                        Server default
                      </MenuItem>
                    )}
                    {(provider === 'ollama' ? ollamaModels : bedrockModels).map((m) => (
                      <MenuItem
                        key={m}
                        value={m}
                        sx={{ fontSize: '0.78rem', fontFamily: TOKENS.fontMono }}
                      >
                        {m}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>

                {/* Retrieval Toggle: Built-in FTS5 vs Hybrid */}
                <Box
                  role="group"
                  aria-label="Retrieval mode"
                  sx={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    p: '3px',
                    borderRadius: '999px',
                    bgcolor: TOKENS.subtleBg,
                    border: `1px solid ${TOKENS.borderHairline}`,
                    gap: '2px',
                  }}
                >
                  <Tooltip title="100% local SQLite FTS5 BM25 + highlight metadata ranking (0ms external calls)">
                    <Button
                      size="small"
                      onClick={() => setRetrievalMode('fts')}
                      sx={{
                        borderRadius: '999px',
                        px: 1.2,
                        py: 0.35,
                        fontSize: '0.76rem',
                        fontWeight: retrievalMode === 'fts' ? 600 : 500,
                        bgcolor: retrievalMode === 'fts' ? '#FFFFFF' : 'transparent',
                        color:
                          retrievalMode === 'fts' ? TOKENS.accentPrimary : TOKENS.textSecondary,
                      }}
                    >
                      Built-in FTS5
                    </Button>
                  </Tooltip>

                  <Tooltip
                    title={
                      !hybridAvailable
                        ? 'No vectors found in vault.db — run uv run pd-embed to enable Hybrid'
                        : hybridUsesBedrock
                          ? 'Fuses FTS5 with vault.db cosine similarity (embeds short query string via Bedrock Titan v2)'
                          : 'Fuses FTS5 with local vector cosine similarity'
                    }
                  >
                    <span>
                      <Button
                        size="small"
                        disabled={!hybridAvailable}
                        onClick={() => setRetrievalMode('hybrid')}
                        sx={{
                          borderRadius: '999px',
                          px: 1.2,
                          py: 0.35,
                          fontSize: '0.76rem',
                          fontWeight: retrievalMode === 'hybrid' ? 600 : 500,
                          bgcolor: retrievalMode === 'hybrid' ? '#FFFFFF' : 'transparent',
                          color:
                            retrievalMode === 'hybrid'
                              ? TOKENS.accentPrimary
                              : TOKENS.textSecondary,
                        }}
                      >
                        Hybrid
                        {hybridAvailable && hybridUsesBedrock && (
                          <CloudOutlinedIcon
                            sx={{ fontSize: 13, ml: 0.5, color: '#B45309', opacity: 0.85 }}
                          />
                        )}
                      </Button>
                    </span>
                  </Tooltip>
                </Box>
              </Stack>

              {/* New Chat Reset */}
              {turns.length > 0 && (
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={<RestartAltIcon sx={{ fontSize: 15 }} />}
                  onClick={handleNewChat}
                  disabled={sending}
                  sx={{ borderRadius: '999px', fontSize: '0.76rem', px: 1.35, py: 0.35 }}
                >
                  New chat
                </Button>
              )}
            </Stack>

            {/* Privacy Boundary Micro-Banner */}
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 0.85,
                px: 1.35,
                py: 0.65,
                borderRadius: '10px',
                bgcolor:
                  provider === 'ollama' && (retrievalMode === 'fts' || !hybridUsesBedrock)
                    ? 'rgba(47, 111, 78, 0.07)'
                    : 'rgba(180, 83, 9, 0.08)',
                border:
                  provider === 'ollama' && (retrievalMode === 'fts' || !hybridUsesBedrock)
                    ? '1px solid rgba(47, 111, 78, 0.18)'
                    : '1px solid rgba(180, 83, 9, 0.22)',
              }}
            >
              {provider === 'ollama' && (retrievalMode === 'fts' || !hybridUsesBedrock) ? (
                <LockOutlinedIcon sx={{ fontSize: 14, color: TOKENS.positive, flexShrink: 0 }} />
              ) : (
                <CloudOutlinedIcon sx={{ fontSize: 14, color: '#92400E', flexShrink: 0 }} />
              )}
              <Typography
                sx={{
                  fontSize: '0.75rem',
                  color:
                    provider === 'ollama' && (retrievalMode === 'fts' || !hybridUsesBedrock)
                      ? TOKENS.positive
                      : '#92400E',
                  fontWeight: 500,
                }}
              >
                {provider === 'ollama' && retrievalMode === 'fts' && (
                  <>
                    100% Local · Zero external network calls (SQLite FTS5 + Tailscale Ollama)
                    {!ollamaOnline && modelsStatus
                      ? ` · Ollama currently offline at ${modelsStatus.ollama.base_url}`
                      : ''}
                  </>
                )}
                {provider === 'ollama' && retrievalMode === 'hybrid' && !hybridUsesBedrock && (
                  <>100% Local Hybrid · SQLite FTS5 + local Ollama embeddings &amp; chat</>
                )}
                {provider === 'ollama' && retrievalMode === 'hybrid' && hybridUsesBedrock && (
                  <>
                    Hybrid embeds only your short query via Bedrock Titan v2; retrieved archive
                    excerpts stay on local Tailscale Ollama.
                  </>
                )}
                {provider === 'bedrock' && (
                  <>
                    Active provider: AWS Bedrock ({modelsStatus?.bedrock.region ?? 'us-east-1'}) —
                    retrieved excerpts for this turn are sent under your Zero-Data-Retention IAM
                    boundary.
                  </>
                )}
              </Typography>
            </Box>

            {/* Row 2: Metadata Filter Strip (Source, Category, Date Preset, Quick Toggles) */}
            <Box
              sx={{
                pt: 1.25,
                borderTop: `1px solid ${TOKENS.borderHairline}`,
                display: 'flex',
                flexDirection: 'column',
                gap: 1,
              }}
            >
              {/* Source + Date Row */}
              <Stack
                direction="row"
                alignItems="center"
                justifyContent="space-between"
                flexWrap="wrap"
                useFlexGap
                spacing={1}
              >
                <Stack direction="row" spacing={0.6} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography
                    sx={{
                      fontSize: '0.7rem',
                      fontWeight: 600,
                      textTransform: 'uppercase',
                      letterSpacing: '0.06em',
                      color: TOKENS.textMuted,
                      mr: 0.4,
                    }}
                  >
                    Source
                  </Typography>
                  <Button
                    size="small"
                    onClick={() => setSourceFilter('all')}
                    sx={{
                      borderRadius: '999px',
                      px: 1.15,
                      py: 0.22,
                      minWidth: 0,
                      fontSize: '0.74rem',
                      fontWeight: 600,
                      bgcolor: sourceFilter === 'all' ? TOKENS.accentPrimary : TOKENS.subtleBg,
                      color: sourceFilter === 'all' ? '#FFFFFF' : TOKENS.textSecondary,
                      '&:hover': {
                        bgcolor: sourceFilter === 'all' ? TOKENS.accentNavy : '#EAE6DF',
                      },
                    }}
                  >
                    All
                  </Button>
                  {SOURCE_ORDER.map((src) => {
                    const tok = SOURCE_PILL_TOKENS[src];
                    const active = sourceFilter === src;
                    return (
                      <Button
                        key={src}
                        size="small"
                        onClick={() => setSourceFilter(src)}
                        sx={{
                          borderRadius: '999px',
                          px: 1.15,
                          py: 0.22,
                          minWidth: 0,
                          fontSize: '0.74rem',
                          fontWeight: 600,
                          bgcolor: active ? tok.bg : TOKENS.subtleBg,
                          color: active ? tok.fg : TOKENS.textSecondary,
                          border: active ? `1px solid ${tok.fg}` : '1px solid transparent',
                          '&:hover': {
                            bgcolor: tok.bg,
                            color: tok.fg,
                          },
                        }}
                      >
                        {tok.label}
                      </Button>
                    );
                  })}
                </Stack>

                {/* Date Preset Dropdown */}
                <FormControl size="small" sx={{ minWidth: 118 }}>
                  <Select
                    aria-label="Date range preset"
                    value={datePreset}
                    onChange={(e) => setDatePreset(e.target.value as DatePreset)}
                    sx={{
                      height: 28,
                      fontSize: '0.75rem',
                      borderRadius: '999px',
                      bgcolor: '#FFFFFF',
                    }}
                  >
                    {DATE_PRESETS.map((p) => (
                      <MenuItem key={p.id} value={p.id} sx={{ fontSize: '0.76rem' }}>
                        {p.label}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              </Stack>

              {/* Category + Quick Toggles Row */}
              <Stack
                direction="row"
                alignItems="center"
                justifyContent="space-between"
                flexWrap="wrap"
                useFlexGap
                spacing={1}
              >
                <Stack direction="row" spacing={0.6} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography
                    sx={{
                      fontSize: '0.7rem',
                      fontWeight: 600,
                      textTransform: 'uppercase',
                      letterSpacing: '0.06em',
                      color: TOKENS.textMuted,
                      mr: 0.4,
                    }}
                  >
                    Category
                  </Typography>
                  <Button
                    size="small"
                    onClick={() => setCategoryFilter('all')}
                    sx={{
                      borderRadius: '999px',
                      px: 1.15,
                      py: 0.22,
                      minWidth: 0,
                      fontSize: '0.74rem',
                      fontWeight: 600,
                      bgcolor: categoryFilter === 'all' ? TOKENS.accentPrimary : TOKENS.subtleBg,
                      color: categoryFilter === 'all' ? '#FFFFFF' : TOKENS.textSecondary,
                      '&:hover': {
                        bgcolor: categoryFilter === 'all' ? TOKENS.accentNavy : '#EAE6DF',
                      },
                    }}
                  >
                    All
                  </Button>
                  {CATEGORY_ORDER.map((cat) => {
                    const metaCat = CATEGORY_META[cat];
                    const active = categoryFilter === cat;
                    return (
                      <Button
                        key={cat}
                        size="small"
                        onClick={() => setCategoryFilter(cat)}
                        sx={{
                          borderRadius: '999px',
                          px: 1.15,
                          py: 0.22,
                          minWidth: 0,
                          fontSize: '0.74rem',
                          fontWeight: 600,
                          bgcolor: active ? metaCat.bg : TOKENS.subtleBg,
                          color: active ? metaCat.fg : TOKENS.textSecondary,
                          border: active ? `1px solid ${metaCat.fg}` : '1px solid transparent',
                          '&:hover': {
                            bgcolor: metaCat.bg,
                            color: metaCat.fg,
                          },
                        }}
                      >
                        {metaCat.label}
                      </Button>
                    );
                  })}
                </Stack>

                {/* Quick Signal Toggles */}
                <Stack direction="row" spacing={0.6} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Button
                    size="small"
                    onClick={() => setHighScoreOnly((prev) => !prev)}
                    sx={{
                      borderRadius: '999px',
                      px: 1.1,
                      py: 0.22,
                      minWidth: 0,
                      fontSize: '0.73rem',
                      fontWeight: highScoreOnly ? 600 : 500,
                      bgcolor: highScoreOnly ? TOKENS.accentPrimarySoft : TOKENS.subtleBg,
                      color: highScoreOnly ? TOKENS.accentPrimary : TOKENS.textSecondary,
                      border: highScoreOnly
                        ? `1px solid ${TOKENS.accentPrimary}`
                        : `1px solid ${TOKENS.borderHairline}`,
                    }}
                  >
                    Score ≥ 4
                  </Button>

                  <Button
                    size="small"
                    onClick={() => setOpenLoopsOnly((prev) => !prev)}
                    sx={{
                      borderRadius: '999px',
                      px: 1.1,
                      py: 0.22,
                      minWidth: 0,
                      fontSize: '0.73rem',
                      fontWeight: openLoopsOnly ? 600 : 500,
                      bgcolor: openLoopsOnly ? '#F3E8FF' : TOKENS.subtleBg,
                      color: openLoopsOnly ? '#6B21A8' : TOKENS.textSecondary,
                      border: openLoopsOnly
                        ? '1px solid #6B21A8'
                        : `1px solid ${TOKENS.borderHairline}`,
                    }}
                  >
                    Open loops only
                  </Button>

                  <Button
                    size="small"
                    onClick={() => setLocalDiscountSarcasm((prev) => !prev)}
                    sx={{
                      borderRadius: '999px',
                      px: 1.1,
                      py: 0.22,
                      minWidth: 0,
                      fontSize: '0.73rem',
                      fontWeight: localDiscountSarcasm ? 600 : 500,
                      bgcolor: localDiscountSarcasm ? TOKENS.positiveSoft : TOKENS.subtleBg,
                      color: localDiscountSarcasm ? TOKENS.positive : TOKENS.textSecondary,
                      border: localDiscountSarcasm
                        ? `1px solid ${TOKENS.positive}`
                        : `1px solid ${TOKENS.borderHairline}`,
                    }}
                  >
                    Discount sarcasm
                  </Button>
                </Stack>
              </Stack>
            </Box>
          </Stack>
        </Paper>

        {/* Empty State Starter Prompts */}
        {turns.length === 0 && !sending && (
          <Paper variant="outlined" sx={{ p: { xs: 2.5, sm: 3.5 } }}>
            <Stack spacing={2.5}>
              <Box>
                <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.75 }}>
                  <AutoAwesomeOutlinedIcon sx={{ fontSize: 18, color: TOKENS.accentPrimary }} />
                  <Typography
                    sx={{
                      fontSize: '0.72rem',
                      fontWeight: 600,
                      letterSpacing: '0.09em',
                      textTransform: 'uppercase',
                      color: TOKENS.accentPrimary,
                    }}
                  >
                    Grounded Archive Dialogue
                  </Typography>
                </Stack>
                <Typography
                  variant="h5"
                  sx={{ fontFamily: TOKENS.fontSerif, fontSize: '1.5rem', mb: 0.6 }}
                >
                  Ask your archive
                </Typography>
                <Typography sx={{ fontSize: '0.9rem', color: TOKENS.textSecondary, maxWidth: 680 }}>
                  Explore patterns across journals, therapy sessions, books, and reflections using
                  metadata-aware retrieval. Every claim links directly to its original{' '}
                  <Box
                    component="span"
                    sx={{ fontFamily: TOKENS.fontMono, fontSize: '0.84rem', color: TOKENS.accentPrimary }}
                  >
                    [#entry_id]
                  </Box>{' '}
                  in the Reader Drawer.
                </Typography>
              </Box>

              <Box
                sx={{
                  display: 'grid',
                  gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)' },
                  gap: 1.5,
                }}
              >
                {STARTER_PROMPTS.map((item) => (
                  <Box
                    key={item.question}
                    component="button"
                    type="button"
                    onClick={() => handleSendText(item.question)}
                    sx={{
                      appearance: 'none',
                      textAlign: 'left',
                      p: 2,
                      borderRadius: '14px',
                      border: `1px solid ${TOKENS.borderHairline}`,
                      bgcolor: '#FFFFFF',
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                      gap: 1,
                      transition: 'all 0.15s ease',
                      '&:hover': {
                        borderColor: TOKENS.accentPrimary,
                        boxShadow: '0 6px 18px -8px rgba(11, 74, 119, 0.18)',
                        transform: 'translateY(-1px)',
                      },
                    }}
                  >
                    <Typography
                      sx={{
                        fontSize: '0.69rem',
                        fontWeight: 600,
                        letterSpacing: '0.07em',
                        textTransform: 'uppercase',
                        color: TOKENS.textMuted,
                      }}
                    >
                      {item.eyebrow}
                    </Typography>
                    <Stack
                      direction="row"
                      spacing={1}
                      alignItems="flex-end"
                      justifyContent="space-between"
                      sx={{ width: '100%' }}
                    >
                      <Typography
                        sx={{
                          fontFamily: TOKENS.fontSerif,
                          fontSize: '0.96rem',
                          lineHeight: 1.45,
                          color: TOKENS.textPrimary,
                        }}
                      >
                        &ldquo;{item.question}&rdquo;
                      </Typography>
                      <ArrowForwardIcon
                        sx={{ fontSize: 16, color: TOKENS.accentPrimary, flexShrink: 0 }}
                      />
                    </Stack>
                  </Box>
                ))}
              </Box>
            </Stack>
          </Paper>
        )}

        {/* Conversation Message Stream */}
        {turns.length > 0 && (
          <Stack spacing={2}>
            {turns.map((turn) => {
              if (turn.role === 'user') {
                return (
                  <Box key={turn.id} sx={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <Box
                      sx={{
                        maxWidth: { xs: '92%', sm: '78%' },
                        px: 2.25,
                        py: 1.4,
                        background: TOKENS.headerGradient,
                        color: '#FFFFFF',
                        borderRadius: '16px 16px 4px 16px',
                        boxShadow: '0 6px 18px -8px rgba(11, 37, 69, 0.25)',
                      }}
                    >
                      <Typography
                        sx={{
                          fontSize: '0.93rem',
                          lineHeight: 1.55,
                          whiteSpace: 'pre-wrap',
                          color: '#FFFFFF',
                        }}
                      >
                        {turn.content}
                      </Typography>
                    </Box>
                  </Box>
                );
              }

              const turnMeta = turn.meta;
              const sources = turnMeta?.sources ?? [];
              const isOpen = Boolean(expandedSources[turn.id]);
              const isLocalTurn = turnMeta?.provider !== 'bedrock';

              return (
                <Paper key={turn.id} variant="outlined" sx={{ p: { xs: 2, sm: 2.5 } }}>
                  <Stack spacing={1.75}>
                    <FormattedAssistantReply
                      content={turn.content}
                      sources={sources}
                      onOpenEntryId={onOpenEntryId}
                    />

                    {/* Provenance + Collapsible Sources Strip */}
                    {turnMeta && (
                      <Box
                        sx={{
                          pt: 1.25,
                          borderTop: `1px solid ${TOKENS.borderHairline}`,
                        }}
                      >
                        <Stack
                          direction="row"
                          alignItems="center"
                          justifyContent="space-between"
                          flexWrap="wrap"
                          useFlexGap
                          spacing={1}
                        >
                          {sources.length > 0 ? (
                            <Button
                              size="small"
                              onClick={() => toggleSources(turn.id)}
                              endIcon={
                                <ExpandMoreIcon
                                  sx={{
                                    fontSize: 17,
                                    transform: isOpen ? 'rotate(180deg)' : 'rotate(0deg)',
                                    transition: 'transform 0.18s ease',
                                  }}
                                />
                              }
                              sx={{
                                borderRadius: '999px',
                                px: 1.25,
                                py: 0.25,
                                fontSize: '0.76rem',
                                fontWeight: 600,
                                bgcolor: TOKENS.subtleBg,
                                color: TOKENS.textPrimary,
                                '&:hover': { bgcolor: '#EAE6DF' },
                              }}
                            >
                              Sources ({sources.length})
                            </Button>
                          ) : (
                            <Typography sx={{ fontSize: '0.75rem', color: TOKENS.textMuted }}>
                              0 matching archive sources
                            </Typography>
                          )}

                          {/* Provider & Mode Tag */}
                          <Stack direction="row" spacing={0.75} alignItems="center">
                            <Box
                              component="span"
                              sx={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: 0.55,
                                px: 1,
                                py: 0.22,
                                borderRadius: '999px',
                                fontSize: '0.71rem',
                                fontFamily: TOKENS.fontMono,
                                fontWeight: 500,
                                bgcolor: isLocalTurn ? TOKENS.positiveSoft : '#FEF3C7',
                                color: isLocalTurn ? TOKENS.positive : '#92400E',
                              }}
                            >
                              {isLocalTurn ? (
                                <LockOutlinedIcon sx={{ fontSize: 12 }} />
                              ) : (
                                <CloudOutlinedIcon sx={{ fontSize: 12 }} />
                              )}
                              {isLocalTurn ? 'Local · Ollama' : 'Bedrock'} · {turnMeta.model} ·{' '}
                              {turnMeta.retrieval_mode === 'hybrid' ? 'Hybrid' : 'FTS5'}
                            </Box>
                          </Stack>
                        </Stack>

                        {/* Collapsible Retrieved Sources List */}
                        {sources.length > 0 && (
                          <Collapse in={isOpen} timeout="auto" unmountOnExit>
                            <Stack spacing={1} sx={{ mt: 1.35 }}>
                              {sources.map((src) => {
                                const catToken = src.category ? CATEGORY_META[src.category] : null;
                                return (
                                  <Box
                                    key={`${turn.id}-src-${src.entry_id}`}
                                    component="button"
                                    type="button"
                                    onClick={() => onOpenEntryId(src.entry_id)}
                                    sx={{
                                      appearance: 'none',
                                      width: '100%',
                                      textAlign: 'left',
                                      p: 1.35,
                                      borderRadius: '12px',
                                      border: `1px solid ${TOKENS.borderHairline}`,
                                      bgcolor: '#FFFFFF',
                                      cursor: 'pointer',
                                      transition: 'border-color 0.14s ease, background 0.14s ease',
                                      '&:hover': {
                                        borderColor: TOKENS.accentPrimary,
                                        bgcolor: '#FAFAF8',
                                      },
                                    }}
                                  >
                                    <Stack
                                      direction="row"
                                      alignItems="center"
                                      justifyContent="space-between"
                                      flexWrap="wrap"
                                      useFlexGap
                                      spacing={0.75}
                                      sx={{ mb: 0.6 }}
                                    >
                                      <Stack
                                        direction="row"
                                        spacing={0.75}
                                        alignItems="center"
                                        flexWrap="wrap"
                                        useFlexGap
                                      >
                                        <Box
                                          component="span"
                                          sx={{
                                            fontFamily: TOKENS.fontMono,
                                            fontSize: '0.73rem',
                                            fontWeight: 600,
                                            color: TOKENS.accentPrimary,
                                            bgcolor: TOKENS.accentPrimarySoft,
                                            px: 0.7,
                                            py: 0.12,
                                            borderRadius: '5px',
                                          }}
                                        >
                                          #{src.entry_id}
                                        </Box>
                                        <SourceBadge source={src.source} />
                                        <Typography
                                          component="span"
                                          sx={{
                                            fontFamily: TOKENS.fontMono,
                                            fontSize: '0.74rem',
                                            color: TOKENS.textSecondary,
                                          }}
                                        >
                                          {src.date ?? 'Undated'}
                                        </Typography>
                                        {src.title && (
                                          <Typography
                                            component="span"
                                            sx={{
                                              fontSize: '0.78rem',
                                              fontWeight: 600,
                                              color: TOKENS.textPrimary,
                                            }}
                                          >
                                            {src.title}
                                          </Typography>
                                        )}
                                      </Stack>

                                      <Stack
                                        direction="row"
                                        spacing={0.55}
                                        alignItems="center"
                                        flexWrap="wrap"
                                        useFlexGap
                                      >
                                        {catToken && (
                                          <Box
                                            component="span"
                                            sx={{
                                              px: 0.85,
                                              py: 0.15,
                                              borderRadius: '999px',
                                              fontSize: '0.7rem',
                                              fontWeight: 600,
                                              bgcolor: catToken.bg,
                                              color: catToken.fg,
                                            }}
                                          >
                                            {catToken.label}
                                          </Box>
                                        )}
                                        {src.score !== null && (
                                          <Box
                                            component="span"
                                            sx={{
                                              px: 0.75,
                                              py: 0.15,
                                              borderRadius: '999px',
                                              fontSize: '0.7rem',
                                              fontFamily: TOKENS.fontMono,
                                              bgcolor: TOKENS.subtleBg,
                                              color: TOKENS.textSecondary,
                                            }}
                                          >
                                            {src.score}/5
                                          </Box>
                                        )}
                                        {src.sarcasm_flag && (
                                          <Box
                                            component="span"
                                            sx={{
                                              px: 0.75,
                                              py: 0.15,
                                              borderRadius: '999px',
                                              fontSize: '0.69rem',
                                              fontFamily: TOKENS.fontMono,
                                              bgcolor: TOKENS.negativeSoft,
                                              color: TOKENS.negative,
                                            }}
                                          >
                                            sarcasm
                                          </Box>
                                        )}
                                        {src.is_open_loop && (
                                          <Box
                                            component="span"
                                            sx={{
                                              px: 0.75,
                                              py: 0.15,
                                              borderRadius: '999px',
                                              fontSize: '0.69rem',
                                              fontFamily: TOKENS.fontMono,
                                              bgcolor: '#F3E8FF',
                                              color: '#6B21A8',
                                            }}
                                          >
                                            open loop
                                          </Box>
                                        )}
                                        <Typography
                                          component="span"
                                          sx={{
                                            fontSize: '0.74rem',
                                            fontWeight: 600,
                                            color: TOKENS.accentPrimary,
                                            ml: 0.35,
                                          }}
                                        >
                                          Read →
                                        </Typography>
                                      </Stack>
                                    </Stack>

                                    <Typography
                                      sx={{
                                        fontFamily: src.quote ? TOKENS.fontSerif : TOKENS.fontSans,
                                        fontSize: '0.86rem',
                                        lineHeight: 1.5,
                                        color: TOKENS.textSecondary,
                                        display: '-webkit-box',
                                        WebkitLineClamp: 2,
                                        WebkitBoxOrient: 'vertical',
                                        overflow: 'hidden',
                                      }}
                                    >
                                      {src.quote ? `“${src.quote}”` : src.snippet}
                                    </Typography>
                                  </Box>
                                );
                              })}
                            </Stack>
                          </Collapse>
                        )}
                      </Box>
                    )}
                  </Stack>
                </Paper>
              );
            })}

            {/* Pending / Thinking Indicator */}
            {sending && (
              <Paper variant="outlined" sx={{ p: 2.25 }}>
                <Stack direction="row" spacing={1.5} alignItems="center">
                  <CircularProgress size={17} thickness={5} />
                  <Typography sx={{ fontSize: '0.86rem', color: TOKENS.textSecondary }}>
                    Retrieving excerpts ({retrievalMode === 'hybrid' ? 'FTS5 + Hybrid' : 'FTS5'})
                    and generating grounded response via{' '}
                    <strong>
                      {provider === 'ollama'
                        ? `Local Ollama (${activeModel})`
                        : `AWS Bedrock (${activeModel})`}
                    </strong>
                    …
                  </Typography>
                </Stack>
              </Paper>
            )}

            {/* Actionable Provider Error Alert (Never Auto-Sends Across Boundary) */}
            {chatError && !sending && (
              <Alert
                severity="warning"
                variant="outlined"
                sx={{
                  borderRadius: '14px',
                  bgcolor: '#FFFBEB',
                  borderColor: '#FDE68A',
                  alignItems: 'center',
                }}
                action={
                  <Stack direction="row" spacing={1} alignItems="center">
                    {provider === 'ollama' && (
                      <Button
                        size="small"
                        variant="outlined"
                        onClick={() => setProvider('bedrock')}
                        sx={{ fontSize: '0.76rem', whiteSpace: 'nowrap' }}
                      >
                        Switch provider to Bedrock
                      </Button>
                    )}
                    <Button
                      size="small"
                      variant="contained"
                      startIcon={<RefreshIcon sx={{ fontSize: 15 }} />}
                      onClick={handleRetryLast}
                      sx={{
                        fontSize: '0.76rem',
                        bgcolor: TOKENS.accentPrimary,
                        '&:hover': { bgcolor: TOKENS.accentNavy },
                      }}
                    >
                      Retry
                    </Button>
                  </Stack>
                }
              >
                <Typography sx={{ fontSize: '0.84rem', fontWeight: 600, mb: 0.2 }}>
                  Could not complete chat request ({provider === 'ollama' ? 'Local Ollama' : 'Bedrock'})
                </Typography>
                <Typography sx={{ fontSize: '0.79rem', color: TOKENS.textSecondary }}>
                  {chatError}
                </Typography>
              </Alert>
            )}
          </Stack>
        )}

        {/* Bottom Composer Card */}
        <Paper
          variant="outlined"
          sx={{
            p: 1.5,
            position: 'sticky',
            bottom: 16,
            zIndex: 10,
            bgcolor: 'rgba(255, 255, 255, 0.96)',
            backdropFilter: 'blur(10px)',
          }}
        >
          <Stack spacing={1}>
            <TextField
              multiline
              minRows={1}
              maxRows={5}
              fullWidth
              disabled={sending}
              placeholder="Ask a question across your journals, therapy notes, books, and reflections… (Enter to send, Shift+Enter for newline)"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  handleSendText(inputValue);
                }
              }}
              sx={{
                '& .MuiOutlinedInput-root': {
                  fontSize: '0.92rem',
                  lineHeight: 1.55,
                  borderRadius: '12px',
                },
              }}
            />

            <Stack
              direction="row"
              alignItems="center"
              justifyContent="space-between"
              spacing={1.5}
              sx={{ px: 0.5 }}
            >
              <Stack direction="row" spacing={0.75} alignItems="center">
                <Box
                  component="span"
                  sx={{
                    width: 7,
                    height: 7,
                    borderRadius: '50%',
                    bgcolor: provider === 'ollama' ? '#22C55E' : '#F59E0B',
                  }}
                />
                <Typography
                  sx={{
                    fontSize: '0.74rem',
                    color: TOKENS.textMuted,
                    fontFamily: TOKENS.fontMono,
                  }}
                >
                  {provider === 'ollama' ? 'Local Only (Ollama)' : 'AWS Bedrock'} ·{' '}
                  {retrievalMode === 'hybrid' ? 'Hybrid' : 'FTS5'}
                </Typography>
              </Stack>

              <Button
                variant="contained"
                size="small"
                disabled={sending || !inputValue.trim()}
                endIcon={<SendRoundedIcon sx={{ fontSize: 15 }} />}
                onClick={() => handleSendText(inputValue)}
                sx={{
                  borderRadius: '999px',
                  px: 2.1,
                  py: 0.65,
                  fontWeight: 600,
                  bgcolor: TOKENS.accentPrimary,
                  '&:hover': { bgcolor: TOKENS.accentNavy },
                }}
              >
                Ask
              </Button>
            </Stack>
          </Stack>
        </Paper>

        <div ref={bottomEndRef} />
      </Stack>
    </Box>
  );
}
