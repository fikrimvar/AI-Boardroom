import React, { useEffect, useRef, useState } from 'react';
import {
  RefreshCw,
  ShieldCheck,
  Plus,
  ArrowUp,
  ArrowDown,
  Trash2,
  ChevronDown,
  ChevronUp,
  Save,
  Copy,
  Check,
  Server,
  AlertTriangle,
  Terminal,
  KeyRound,
  CheckCircle2,
  Users,
  Sparkles,
} from 'lucide-react';
import { isCustomCliAgent, isCustomProvider } from '../api/client';

const DIRECT_PROVIDERS = [
  { id: 'anthropic', label: 'Anthropic (Claude API)', placeholder: 'sk-ant-...' },
  { id: 'openai', label: 'OpenAI (GPT API)', placeholder: 'sk-...' },
  { id: 'gemini', label: 'Google (Gemini API)', placeholder: 'AIza...' },
  { id: 'groq', label: 'Groq API', placeholder: 'gsk_...' },
];

const CLI_GUIDES = {
  codex: {
    label: 'Codex CLI (ChatGPT / OpenAI)',
    installCmd: 'npm install -g @openai/codex',
    loginCmd: 'codex login',
    note: 'Kurulum ve oturum açma işlemini terminalde tamamladıktan sonra "CLI Kataloglarını Yenile" düğmesine basın.',
  },
  antigravity: {
    label: 'Antigravity CLI (Google / AGY)',
    installCmd: 'agy --version',
    loginCmd: 'agy login',
    note: 'Antigravity IDE / CLI (agy) Google Pro aboneliğinizi doğrudan destekler; oturum açtıktan sonra kataloğu yenileyin.',
  },
};

function splitTokens(raw) {
  return (raw || '')
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function splitCommaList(raw) {
  return (raw || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function arraysEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function customCliDigestFieldsMatch(row, match) {
  if (!match) return false;
  const rowId = (row.id || '').trim().toLowerCase();
  const matchId = (match.id || '').trim().toLowerCase();
  if (!rowId || rowId !== matchId) return false;
  if ((row.command || '').trim() !== (match.command || '').trim()) return false;
  const rowArgs = splitTokens(row.argsText);
  const rowHelpArgs = splitTokens(row.helpArgsText || '--help');
  const normRowHelpArgs = rowHelpArgs.length ? rowHelpArgs : ['--help'];
  const rowTokens = splitCommaList(row.tokensText);
  const rawModels = [...new Set(splitCommaList(row.modelsText))];
  const defModel = (row.default_model || '').trim();
  const rowModels = defModel && !rawModels.includes(defModel) ? [defModel, ...rawModels] : rawModels;
  const rowEfforts = [...new Set(splitCommaList(row.effortsText))];
  return (
    arraysEqual(rowArgs, match.args || []) &&
    arraysEqual(normRowHelpArgs, match.help_args?.length ? match.help_args : ['--help']) &&
    arraysEqual(rowTokens, match.required_help_tokens || []) &&
    (row.prompt_mode || 'stdin') === (match.prompt_mode || 'stdin') &&
    (row.model_flag || '').trim() === (match.model_flag || '').trim() &&
    (row.effort_flag || '').trim() === (match.effort_flag || '').trim() &&
    (row.output_mode || 'text') === (match.output_mode || 'text') &&
    arraysEqual(rowModels, match.models || []) &&
    arraysEqual(rowEfforts, match.efforts || [])
  );
}

function classifyCliState(info, agentKey) {
  const label = CLI_GUIDES[agentKey]?.label || agentKey;
  if (!info) {
    return {
      code: 'unscanned',
      label,
      badge: `${label}: Henüz taranmadı`,
      detail: 'Yerel CLI durumunu kontrol etmek için "CLI Kataloglarını Yenile" düğmesine basın.',
      tone: 'neutral',
    };
  }
  if (!info.available) {
    return {
      code: 'not_found',
      label,
      badge: `${label}: CLI bulunamadı`,
      detail: info.error || 'Komut sistem PATH yolunda bulunamadı.',
      tone: 'warning',
    };
  }
  if (!info.authenticated) {
    return {
      code: 'auth_required',
      label,
      badge: `${label}: Oturum açılması gerekiyor`,
      detail: info.error || 'CLI kurulu ancak aktif kullanıcı oturumu bulunamadı.',
      tone: 'warning',
    };
  }
  if (!info.readonly_supported) {
    return {
      code: 'readonly_unverified',
      label,
      badge: `${label}: Salt okunur doğrulanamadı`,
      detail: info.readonly_reason || info.error || 'Salt okunur sandbox bayrakları doğrulanamadı.',
      tone: 'error',
    };
  }
  return {
    code: 'ready',
    label,
    badge: `${label}: Hazır (${(info.options || []).length} seçenek)`,
    detail: 'Salt okunur müzakere sınırları doğrulandı.',
    tone: 'success',
  };
}

function isLocalUrlClient(rawUrl) {
  try {
    const parsed = new URL((rawUrl || '').trim());
    const host = (parsed.hostname || '').toLowerCase();
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
  } catch {
    return false;
  }
}

function nextUniqueSlug(existing, baseSlug) {
  const used = new Set(existing.map((c) => (c.id || '').trim().toLowerCase()));
  if (!used.has(baseSlug)) return baseSlug;
  let n = 2;
  while (used.has(`${baseSlug}-${n}`)) n += 1;
  return `${baseSlug}-${n}`;
}

function nextUniqueRoleName(existing, baseName) {
  const used = new Set(existing.map((p) => (p.name || '').trim().toLowerCase()));
  if (!used.has(baseName.toLowerCase())) return baseName;
  let n = 2;
  while (used.has(`${baseName} ${n}`.toLowerCase())) n += 1;
  return `${baseName} ${n}`;
}

function agentOptions(cliAgents, agent, customCliByAgent = null) {
  const fromCatalog = cliAgents?.[agent]?.options;
  if (fromCatalog && fromCatalog.length > 0) return fromCatalog;
  return customCliByAgent?.[agent]?.verified_options || [];
}

function uniqueModels(options, currentModel) {
  const list = [...new Set(options.map((o) => o.model).filter(Boolean))];
  if (currentModel && !list.includes(currentModel)) {
    return [currentModel, ...list];
  }
  return list;
}

function uniqueEfforts(options, model, currentEffort) {
  const filtered = options
    .filter((o) => !model || o.model === model)
    .map((o) => o.effort)
    .filter(Boolean);
  const base = filtered.length ? filtered : options.map((o) => o.effort).filter(Boolean);
  const list = [...new Set(base)];
  if (currentEffort && !list.includes(currentEffort)) {
    return [currentEffort, ...list];
  }
  return list;
}

export default function SettingsPage({
  settings,
  cliAgents,
  refreshingAgents,
  onRefreshAgents,
  openRouterModels,
  onRefreshOpenRouterModels,
  onScanCustomProviderModels,
  onVerifyCustomCliAgent,
  onSaveSettings,
  onDirtyChange,
  busy,
}) {
  const [activeTab, setActiveTab] = useState('board');
  const [dirty, setDirty] = useState(false);

  const [personas, setPersonas] = useState([]);
  const [chair, setChair] = useState({ kind: 'api', provider: 'openrouter', model: '' });
  const [rounds, setRounds] = useState(2);
  const [routing, setRouting] = useState({
    mode: 'free',
    paid_enabled: false,
    paid_plan_only: false,
    automatic_fallback: false,
    free_catalog_fallback: false,
  });
  const [discussionOptions, setDiscussionOptions] = useState({
    scale: 'individual',
    code: 'plan_only',
    detail: 'auto',
    output_limit: 0,
  });

  const [customProviders, setCustomProviders] = useState([]);
  const [customCliAgents, setCustomCliAgents] = useState([]);
  const [openCliGuide, setOpenCliGuide] = useState(false);
  const [openDirectKeys, setOpenDirectKeys] = useState(false);
  const [directPaidKeys, setDirectPaidKeys] = useState({ anthropic: '', openai: '', gemini: '', groq: '' });
  const [clearDirectPaidKeys, setClearDirectPaidKeys] = useState({
    anthropic: false,
    openai: false,
    gemini: false,
    groq: false,
  });
  const [copiedCmd, setCopiedCmd] = useState('');
  const [newFreeOpenRouterKey, setNewFreeOpenRouterKey] = useState('');
  const [newPaidOpenRouterKey, setNewPaidOpenRouterKey] = useState('');
  const [modelSearch, setModelSearch] = useState('');
  const [saving, setSaving] = useState(false);
  const dirtyRef = useRef(false);
  const editVersionRef = useRef(0);

  const markDirty = () => {
    editVersionRef.current += 1;
    dirtyRef.current = true;
    setDirty(true);
    onDirtyChange?.(true);
  };

  useEffect(() => {
    return () => onDirtyChange?.(false);
  }, [onDirtyChange]);

  const hydrateFromSettings = (src) => {
    if (!src) return;
    dirtyRef.current = false;
    setPersonas(
      (src.personas || []).map((p) => ({
        name: p.name || '',
        role: p.role || '',
        kind: p.kind === 'cli_agent' ? 'cli_agent' : 'api',
        agent: p.agent || 'codex',
        provider: p.provider || 'openrouter',
        model: p.model || '',
        reasoning_effort: p.reasoning_effort || (isCustomCliAgent(p.agent) ? 'default' : 'high'),
      }))
    );
    setChair(
      src.chair?.kind === 'cli_agent'
        ? {
            kind: 'cli_agent',
            agent: src.chair.agent || 'antigravity',
            model: src.chair.model || '',
            reasoning_effort: src.chair.reasoning_effort || (isCustomCliAgent(src.chair.agent) ? 'default' : 'high'),
          }
        : {
            kind: 'api',
            provider: src.chair?.provider || src.summary_provider || 'openrouter',
            model: src.chair?.model || src.summary_model || '',
            reasoning_effort: 'high',
          }
    );
    setRounds(src.rounds || 2);
    setRouting({
      mode: 'free',
      paid_enabled: false,
      paid_plan_only: false,
      automatic_fallback: false,
      free_catalog_fallback: false,
      ...(src.routing || {}),
    });
    const opts = src.discussion_options || {};
    setDiscussionOptions({
      scale: opts.scale || 'individual',
      code: opts.code || 'plan_only',
      detail: opts.detail || 'auto',
      output_limit: Number(opts.output_limit || 0),
    });
    setCustomProviders(
      (src.custom_providers || []).map((cp) => ({
        id: cp.id || '',
        name: cp.name || cp.id || '',
        base_url: cp.base_url || '',
        default_model: cp.default_model || '',
        api_key: '',
        clear_api_key: false,
        has_key: Boolean(cp.has_key),
        masked: cp.masked || '',
        scanned_models: [],
        scanning: false,
        scan_error: '',
      }))
    );
    setCustomCliAgents(
      (src.custom_cli_agents || []).map((ca) => ({
        id: ca.id || '',
        name: ca.name || ca.id || '',
        command: ca.command || '',
        argsText: (ca.args || []).join(' '),
        helpArgsText: (ca.help_args || ['--help']).join(' '),
        tokensText: (ca.required_help_tokens || []).join(', '),
        prompt_mode: ca.prompt_mode || 'stdin',
        model_flag: ca.model_flag || '',
        effort_flag: ca.effort_flag || '',
        output_mode: ca.output_mode || 'text',
        modelsText: (ca.models || []).join(', '),
        effortsText: (ca.efforts || []).join(', '),
        default_model: ca.default_model || '',
        install_hint: ca.install_hint || '',
        login_hint: ca.login_hint || '',
        installed: Boolean(ca.installed),
        verified: Boolean(ca.verified),
        needs_verification: Boolean(ca.needs_verification),
        readonly_reason: ca.readonly_reason || '',
        verified_at: ca.verified_at || '',
        verified_options: ca.verified_options || [],
        test_model: ca.default_model || (ca.models || [])[0] || '',
        test_effort: (ca.efforts || [])[0] || 'default',
        confirmed: false,
        verifying: false,
        verify_error: '',
      }))
    );
    setDirty(false);
    onDirtyChange?.(false);
  };

  useEffect(() => {
    if (!settings) return;
    if (dirtyRef.current) {
      // Preserve all unsaved form edits if settings refreshed in the background (e.g., CLI verify returned);
      // only merge latest verification metadata onto custom CLI rows whose digest-relevant fields still match.
      const serverCliById = Object.fromEntries(
        (settings.custom_cli_agents || []).map((ca) => [(ca.id || '').trim().toLowerCase(), ca])
      );
      setCustomCliAgents((prev) =>
        prev.map((row) => {
          const match = serverCliById[(row.id || '').trim().toLowerCase()];
          if (!customCliDigestFieldsMatch(row, match)) return { ...row, verifying: false };
          return {
            ...row,
            installed: Boolean(match.installed),
            verified: Boolean(match.verified),
            needs_verification: Boolean(match.needs_verification),
            readonly_reason: match.readonly_reason || '',
            verified_at: match.verified_at || '',
            verified_options: match.verified_options || [],
            verifying: false,
            verify_error: '',
          };
        })
      );
      return;
    }
    hydrateFromSettings(settings);
  }, [settings, onDirtyChange]);

  const copyCommand = async (cmd) => {
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedCmd(cmd);
      setTimeout(() => setCopiedCmd((prev) => (prev === cmd ? '' : prev)), 2000);
    } catch {
      /* ignore clipboard error */
    }
  };

  // --- Team & Role Presets ---
  const applyTeamPreset = (preset) => {
    setPersonas(
      (preset.personas || []).map((p) => ({
        name: p.name || '',
        role: p.role || '',
        kind: 'api',
        agent: 'codex',
        provider: p.provider || 'openrouter',
        model: p.model || '',
        reasoning_effort: 'high',
      }))
    );
    setChair({
      kind: 'api',
      provider: preset.chair?.provider || 'openrouter',
      model: preset.chair?.model || '',
      reasoning_effort: 'high',
    });
    if (preset.rounds) setRounds(preset.rounds);
    if (preset.routing_patch) {
      setRouting((r) => ({ ...r, ...preset.routing_patch }));
    }
    if (preset.discussion_patch) {
      setDiscussionOptions((o) => ({ ...o, ...preset.discussion_patch }));
    }
    markDirty();
  };

  const addPersonaFromTemplate = (tpl = null) => {
    setPersonas((prev) => {
      const baseName = tpl?.name || `Uzman ${prev.length + 1}`;
      const uniqueName = nextUniqueRoleName(prev, baseName);
      const isPaidMode = routing.mode === 'paid';
      const isPlanOnly = Boolean(routing.paid_plan_only);
      const paidPlanList = settings?.paid_plan_models || [];
      const paidPlanSet = new Set(paidPlanList);
      const presetPaidModel =
        (settings?.team_presets || []).find((p) => p.tier === 'paid')?.personas?.[0]?.model || '';
      const isAllowedPaid = (modelId) => {
        const cleaned = String(modelId || '').trim();
        if (!cleaned || cleaned.endsWith(':free')) return false;
        if (isPlanOnly && paidPlanSet.size > 0) return paidPlanSet.has(cleaned);
        return true;
      };
      const existingPaidModel = prev.find(
        (p) =>
          p.kind !== 'cli_agent' &&
          (p.provider || 'openrouter') === 'openrouter' &&
          isAllowedPaid(p.model)
      )?.model;
      const chairPaidModel =
        chair.kind !== 'cli_agent' &&
        (chair.provider || 'openrouter') === 'openrouter' &&
        isAllowedPaid(chair.model)
          ? chair.model
          : '';
      const catalogPaidModel = openRouterModels.find((m) => isAllowedPaid(m.id))?.id;
      const catalogFreeModel = openRouterModels.find(
        (m) => m.tier === 'free' || String(m.id || '').endsWith(':free')
      )?.id;
      const fallbackModel = isPaidMode
        ? existingPaidModel ||
          chairPaidModel ||
          (isPlanOnly ? presetPaidModel || paidPlanList[0] : catalogPaidModel || presetPaidModel || paidPlanList[0]) ||
          settings?.default_models?.openrouter ||
          ''
        : catalogFreeModel || settings?.default_models?.openrouter || openRouterModels[0]?.id || '';
      return [
        ...prev,
        {
          name: uniqueName,
          role: tpl?.role || 'Kapsam, risk ve sade çözüm açısından değerlendirir.',
          kind: 'api',
          agent: 'codex',
          provider: 'openrouter',
          model: fallbackModel,
          reasoning_effort: 'high',
        },
      ];
    });
    markDirty();
  };

  const updatePersona = (index, patch) => {
    setPersonas((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    markDirty();
  };

  const movePersona = (index, delta) => {
    setPersonas((prev) => {
      const target = index + delta;
      if (target < 0 || target >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(target, 0, item);
      return copy;
    });
    markDirty();
  };

  const removePersona = (index) => {
    setPersonas((prev) => (prev.length <= 1 ? prev : prev.filter((_, i) => i !== index)));
    markDirty();
  };

  // --- Custom OpenAI-Compatible Providers ---
  const addCustomProviderPreset = (preset) => {
    setCustomProviders((prev) => {
      const slug = nextUniqueSlug(prev, preset.id);
      return [
        ...prev,
        {
          id: slug,
          name: slug === preset.id ? preset.name : `${preset.name} (${slug})`,
          base_url: preset.base_url,
          default_model: preset.default_model || '',
          api_key: '',
          clear_api_key: false,
          has_key: false,
          masked: '',
          scanned_models: [],
          scanning: false,
          scan_error: '',
        },
      ];
    });
    markDirty();
  };

  const updateCustomProvider = (index, patch, affectsSaved = true) => {
    setCustomProviders((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    if (affectsSaved) markDirty();
  };

  const removeCustomProvider = (index) => {
    setCustomProviders((prev) => prev.filter((_, i) => i !== index));
    markDirty();
  };

  const scanCustomProvider = async (index) => {
    const item = customProviders[index];
    if (!item || !onScanCustomProviderModels) return;
    updateCustomProvider(index, { scanning: true, scan_error: '' }, false);
    try {
      const res = await onScanCustomProviderModels({
        provider_id: item.id,
        base_url: item.base_url,
        api_key: item.api_key,
        clear_api_key: item.clear_api_key,
      });
      const models = res?.models || [];
      updateCustomProvider(
        index,
        {
          scanning: false,
          scanned_models: models,
          scan_error: models.length ? '' : 'Sunucudan hiç model dönmedi; model adını elle yazabilirsiniz.',
          default_model: item.default_model || models[0]?.id || '',
        },
        Boolean(!item.default_model && models[0]?.id)
      );
    } catch (err) {
      updateCustomProvider(
        index,
        { scanning: false, scan_error: err?.message || 'Model listesi alınamadı.' },
        false
      );
    }
  };

  // --- Custom Subscription CLI Agents ---
  const addCustomCliPreset = (preset) => {
    setCustomCliAgents((prev) => {
      const slug = nextUniqueSlug(prev, preset.id || 'custom-cli');
      return [
        ...prev,
        {
          id: slug,
          name: slug === preset.id ? preset.name : `${preset.name} (${slug})`,
          command: preset.command || '',
          argsText: (preset.args || []).join(' '),
          helpArgsText: (preset.help_args || ['--help']).join(' '),
          tokensText: (preset.required_help_tokens || []).join(', '),
          prompt_mode: preset.prompt_mode || 'stdin',
          model_flag: preset.model_flag || '',
          effort_flag: preset.effort_flag || '',
          output_mode: preset.output_mode || 'text',
          modelsText: (preset.models || []).join(', '),
          effortsText: (preset.efforts || []).join(', '),
          default_model: preset.default_model || '',
          install_hint: preset.install_hint || '',
          login_hint: preset.login_hint || '',
          installed: false,
          verified: false,
          needs_verification: true,
          readonly_reason: preset.template_notice || 'Henüz doğrulanmadı.',
          verified_at: '',
          verified_options: [],
          test_model: preset.default_model || (preset.models || [])[0] || '',
          test_effort: (preset.efforts || [])[0] || 'default',
          confirmed: false,
          verifying: false,
          verify_error: '',
        },
      ];
    });
    markDirty();
  };

  const updateCustomCli = (index, patch, affectsSaved = true) => {
    setCustomCliAgents((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    if (affectsSaved) markDirty();
  };

  const removeCustomCli = (index) => {
    setCustomCliAgents((prev) => prev.filter((_, i) => i !== index));
    markDirty();
  };

  const serializeCustomClis = () =>
    customCliAgents.map((ca) => {
      const models = splitCommaList(ca.modelsText);
      const efforts = splitCommaList(ca.effortsText);
      return {
        id: (ca.id || '').trim().toLowerCase(),
        name: (ca.name || '').trim() || (ca.id || '').trim(),
        command: (ca.command || '').trim(),
        args: splitTokens(ca.argsText),
        help_args: splitTokens(ca.helpArgsText || '--help'),
        required_help_tokens: splitCommaList(ca.tokensText),
        prompt_mode: ca.prompt_mode || 'stdin',
        model_flag: (ca.model_flag || '').trim(),
        effort_flag: (ca.effort_flag || '').trim(),
        output_mode: ca.output_mode || 'text',
        models,
        efforts,
        default_model: (ca.default_model || '').trim() || models[0] || '',
        install_hint: (ca.install_hint || '').trim(),
        login_hint: (ca.login_hint || '').trim(),
      };
    });

  const buildFullSettingsPayload = () => {
    const normalizedPersonas = personas.map((p) =>
      p.kind === 'cli_agent'
        ? {
            name: p.name.trim(),
            role: p.role.trim(),
            kind: 'cli_agent',
            agent: p.agent,
            model: p.model.trim(),
            reasoning_effort: p.reasoning_effort.trim(),
          }
        : {
            name: p.name.trim(),
            role: p.role.trim(),
            provider: p.provider || 'openrouter',
            model: p.model.trim(),
          }
    );
    const normalizedChair =
      chair.kind === 'cli_agent'
        ? {
            kind: 'cli_agent',
            agent: chair.agent,
            model: chair.model.trim(),
            reasoning_effort: chair.reasoning_effort.trim(),
          }
        : {
            kind: 'api',
            provider: chair.provider || 'openrouter',
            model: chair.model.trim(),
          };
    const normalizedCustomProviders = customProviders.map((cp) => {
      const entry = {
        id: (cp.id || '').trim().toLowerCase(),
        name: (cp.name || '').trim() || (cp.id || '').trim(),
        base_url: (cp.base_url || '').trim(),
        default_model: (cp.default_model || '').trim(),
        clear_api_key: Boolean(cp.clear_api_key),
      };
      if (cp.api_key && cp.api_key.trim()) {
        entry.api_key = cp.api_key.trim();
      }
      return entry;
    });
    const payload = {
      rounds: Number(rounds),
      personas: normalizedPersonas,
      chair: normalizedChair,
      routing,
      discussion_options: {
        scale: discussionOptions.scale || 'individual',
        code: discussionOptions.code || 'plan_only',
        detail: discussionOptions.detail || 'auto',
        output_limit: Number(discussionOptions.output_limit || 0),
      },
      custom_providers: normalizedCustomProviders,
      custom_cli_agents: serializeCustomClis(),
    };
    if (newFreeOpenRouterKey.trim()) {
      payload.api_keys_update = { openrouter: newFreeOpenRouterKey.trim() };
    }
    const paidUpdates = {};
    if (newPaidOpenRouterKey.trim()) {
      paidUpdates.openrouter = newPaidOpenRouterKey.trim();
    }
    const clearPaid = [];
    for (const prov of DIRECT_PROVIDERS) {
      if (clearDirectPaidKeys[prov.id]) {
        clearPaid.push(prov.id);
      } else if (directPaidKeys[prov.id]?.trim()) {
        paidUpdates[prov.id] = directPaidKeys[prov.id].trim();
      }
    }
    if (Object.keys(paidUpdates).length > 0) {
      payload.paid_api_keys_update = paidUpdates;
    }
    if (clearPaid.length > 0) {
      payload.clear_paid_api_keys = clearPaid;
    }
    return payload;
  };

  const handleSave = async () => {
    setSaving(true);
    const saveVersion = editVersionRef.current;
    try {
      const saved = await onSaveSettings(buildFullSettingsPayload());
      if (editVersionRef.current === saveVersion) {
        setNewFreeOpenRouterKey('');
        setNewPaidOpenRouterKey('');
        setDirectPaidKeys({ anthropic: '', openai: '', gemini: '', groq: '' });
        setClearDirectPaidKeys({ anthropic: false, openai: false, gemini: false, groq: false });
        hydrateFromSettings(saved || settings);
      }
    } catch {
      /* toast handled by App; keep unsaved inputs intact */
    } finally {
      setSaving(false);
    }
  };

  const handleVerifyCustomCli = async (index) => {
    const item = customCliAgents[index];
    if (!item || !onVerifyCustomCliAgent || !item.confirmed) return;
    if (dirty) {
      updateCustomCli(
        index,
        {
          verify_error: 'Önce sağ üstteki "Ayarları Kaydet" düğmesiyle değişikliklerinizi kaydedin, ardından test edin.',
        },
        false
      );
      return;
    }
    updateCustomCli(index, { verifying: true, verify_error: '' }, false);
    try {
      const models = splitCommaList(item.modelsText);
      const efforts = splitCommaList(item.effortsText);
      await onVerifyCustomCliAgent({
        id: (item.id || '').trim().toLowerCase(),
        model: (item.test_model || '').trim() || (item.default_model || '').trim() || models[0] || 'default',
        effort: (item.test_effort || '').trim() || efforts[0] || 'default',
        confirmed_by_user: true,
      });
    } catch (err) {
      updateCustomCli(index, { verifying: false, verify_error: err?.message || 'Doğrulama başarısız.' }, false);
    }
  };

  const codexState = classifyCliState(cliAgents?.codex, 'codex');
  const agyState = classifyCliState(cliAgents?.antigravity, 'antigravity');
  const anyCliNeedsSetup = codexState.code !== 'ready' || agyState.code !== 'ready';
  const validCustomProviders = customProviders.filter((cp) => (cp.id || '').trim().length > 0);
  const customByProv = Object.fromEntries(
    validCustomProviders.map((cp) => [`custom:${cp.id.trim().toLowerCase()}`, cp])
  );
  const validCustomClis = customCliAgents.filter((ca) => (ca.id || '').trim().length > 0);
  const customCliByAgent = Object.fromEntries(
    validCustomClis.map((ca) => [`cli:${ca.id.trim().toLowerCase()}`, ca])
  );
  const cliPresets = settings?.custom_cli_presets || [];
  const teamPresets = settings?.team_presets || [];
  const roleTemplates = settings?.role_templates || [];
  const filteredCatalog = openRouterModels
    .filter((m) => !modelSearch.trim() || `${m.id} ${m.name}`.toLowerCase().includes(modelSearch.trim().toLowerCase()))
    .slice(0, 30);

  const badgeClassForTone = (tone) => {
    if (tone === 'success') return 'bg-success-container text-on-success-container';
    if (tone === 'error') return 'bg-error-container text-on-error-container';
    if (tone === 'warning') return 'bg-warning-container text-on-warning-container';
    return 'bg-surface-container-low text-on-surface-variant';
  };
  const dotClassForTone = (tone) => {
    if (tone === 'success') return 'bg-success';
    if (tone === 'error') return 'bg-error';
    if (tone === 'warning') return 'bg-warning';
    return 'bg-outline';
  };

  const tabs = [
    { id: 'board', label: 'Kurul Kadrosu', icon: Users, count: personas.length },
    { id: 'cli', label: 'Abonelik CLI Ajanları', icon: Terminal, count: 2 + validCustomClis.length },
    { id: 'api', label: 'API ve Yerel Modeller', icon: Server, count: validCustomProviders.length },
  ];

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      {/* Header */}
      <header className="h-14 shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 min-w-0">
          <h1 className="text-headline-md text-on-surface truncate">Kurul ve Ayarlar</h1>
          {dirty && (
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-warning-container text-on-warning-container shrink-0">
              Kaydedilmemiş değişiklik
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={handleSave}
          disabled={saving || busy}
          className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 disabled:opacity-50 inline-flex items-center gap-1.5 shrink-0"
        >
          <Save className="w-4 h-4" />
          <span>{saving ? 'Kaydediliyor…' : 'Ayarları Kaydet'}</span>
        </button>
      </header>

      {/* 3-Tab Navigation Bar */}
      <nav className="shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 flex items-center gap-1 overflow-x-auto">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`h-11 px-4 text-label-lg font-medium inline-flex items-center gap-2 border-b-2 transition-colors whitespace-nowrap ${
                active
                  ? 'border-primary text-primary'
                  : 'border-transparent text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
              }`}
            >
              <Icon className="w-4 h-4" />
              <span>{tab.label}</span>
              {tab.count > 0 && (
                <span
                  className={`px-1.5 py-0.2 rounded-full text-[11px] ${
                    active ? 'bg-primary-container text-on-primary-container' : 'bg-surface-container-low text-on-surface-variant'
                  }`}
                >
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Tab Content */}
      <div className="flex-1 overflow-y-auto px-6 py-5">
        <div className="max-w-5xl mx-auto space-y-5">
          {/* ===================== SEKME 1: KURUL KADROSU ===================== */}
          {activeTab === 'board' && (
            <>
              {/* Compact Readiness Strip */}
              <div className="rounded-lg bg-surface-container-lowest border border-outline-variant px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center gap-2 flex-wrap">
                  {[codexState, agyState].map((st) => (
                    <span
                      key={st.label}
                      className={`px-2.5 py-1 rounded-full text-[12px] inline-flex items-center gap-1.5 ${badgeClassForTone(st.tone)}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${dotClassForTone(st.tone)}`} />
                      {st.badge}
                    </span>
                  ))}
                  {validCustomProviders.length > 0 && (
                    <span className="px-2.5 py-1 rounded-full text-[12px] bg-surface-container-low text-on-surface-variant">
                      {validCustomProviders.length} yerel/özel sağlayıcı
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setActiveTab('cli')}
                    className="h-7 px-2.5 rounded border border-outline-variant text-[12px] text-on-surface hover:bg-surface-container-low"
                  >
                    CLI Ayarları
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab('api')}
                    className="h-7 px-2.5 rounded border border-outline-variant text-[12px] text-on-surface hover:bg-surface-container-low"
                  >
                    API / Yerel Ekle
                  </button>
                </div>
              </div>

              {/* Hazır Kadro Şablonları */}
              {teamPresets.length > 0 && (
                <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-3">
                  <div>
                    <h2 className="text-headline-md text-on-surface inline-flex items-center gap-2">
                      <Sparkles className="w-4 h-4 text-primary" />
                      <span>Hazır Kadro Şablonları</span>
                    </h2>
                    <p className="text-body-sm text-on-surface-variant mt-0.5">
                      Tek tıkla rol kadrosunu ve Başkanı doldurun; ardından dilediğiniz rolü CLI veya yerel modele çevirebilirsiniz. Ücretli şablonlar açık ücretli çağrı iznini kendiliğinden açmaz.
                    </p>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    {teamPresets.map((preset) => (
                      <button
                        key={preset.key}
                        type="button"
                        onClick={() => applyTeamPreset(preset)}
                        className="text-left rounded-lg border border-outline-variant bg-surface/50 hover:bg-surface-container-low hover:border-primary/50 p-3 transition-colors space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-title-sm text-on-surface">{preset.label}</span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-medium shrink-0 ${
                              preset.tier === 'free'
                                ? 'bg-success-container text-on-success-container'
                                : 'bg-warning-container text-on-warning-container'
                            }`}
                          >
                            {preset.tier === 'free' ? 'Ücretsiz' : 'Ücretli'}
                          </span>
                        </div>
                        <p className="text-[11px] text-on-surface-variant leading-snug">{preset.description}</p>
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {/* Tartışma Katılımcıları */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div>
                    <h2 className="text-headline-md text-on-surface">Tartışma Katılımcıları</h2>
                    <p className="text-body-sm text-on-surface-variant mt-0.5">
                      Aşağıdaki hazır rollerden tek tıkla ekleyin veya kendi özel rolünüzü oluşturun.
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    {roleTemplates.map((tpl) => (
                      <button
                        key={tpl.name}
                        type="button"
                        onClick={() => addPersonaFromTemplate(tpl)}
                        className="h-8 px-2.5 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                      >
                        <Plus className="w-3 h-3" />
                        <span>{tpl.name}</span>
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => addPersonaFromTemplate(null)}
                      className="h-8 px-2.5 rounded border border-primary/40 bg-primary-container/50 text-label-md text-on-primary-container hover:bg-primary-container inline-flex items-center gap-1"
                    >
                      <Plus className="w-3 h-3" />
                      <span>Özel Rol</span>
                    </button>
                  </div>
                </div>

                <div className="space-y-3">
                  {personas.map((p, idx) => {
                    const isCli = p.kind === 'cli_agent';
                    const isCustom = !isCli && isCustomProvider(p.provider);
                    const customEntry = isCustom ? customByProv[p.provider] : null;
                    const opts = isCli ? agentOptions(cliAgents, p.agent, customCliByAgent) : [];
                    const cliModels = isCli ? uniqueModels(opts, p.model) : [];
                    const cliEfforts = isCli ? uniqueEfforts(opts, p.model, p.reasoning_effort) : [];
                    const sourceValue = isCli ? p.agent : isCustom ? p.provider : 'api';

                    return (
                      <div key={idx} className="rounded-lg border border-outline-variant bg-surface/50 p-4 space-y-3">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => movePersona(idx, -1)}
                              disabled={idx === 0}
                              className="w-7 h-7 rounded border border-outline-variant bg-surface-container-lowest flex items-center justify-center text-on-surface-variant disabled:opacity-40"
                              title="Yukarı taşı"
                            >
                              <ArrowUp className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => movePersona(idx, 1)}
                              disabled={idx === personas.length - 1}
                              className="w-7 h-7 rounded border border-outline-variant bg-surface-container-lowest flex items-center justify-center text-on-surface-variant disabled:opacity-40"
                              title="Aşağı taşı"
                            >
                              <ArrowDown className="w-3.5 h-3.5" />
                            </button>
                            <span className="font-mono text-mono-md text-outline ml-1">#{idx + 1}</span>
                          </div>
                          <button
                            type="button"
                            onClick={() => removePersona(idx)}
                            disabled={personas.length <= 1}
                            className="p-1.5 rounded text-error hover:bg-error-container disabled:opacity-35"
                            title="Katılımcıyı sil"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Rol Adı</label>
                            <input
                              value={p.name}
                              onChange={(e) => updatePersona(idx, { name: e.target.value })}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Kısa Görev Açıklaması</label>
                            <input
                              value={p.role}
                              onChange={(e) => updatePersona(idx, { role: e.target.value })}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Kaynak</label>
                            <select
                              value={sourceValue}
                              onChange={(e) => {
                                const val = e.target.value;
                                if (val === 'api') {
                                  updatePersona(idx, {
                                    kind: 'api',
                                    provider: isCustomProvider(p.provider) ? 'openrouter' : p.provider || 'openrouter',
                                  });
                                } else if (isCustomProvider(val)) {
                                  const target = customByProv[val];
                                  updatePersona(idx, {
                                    kind: 'api',
                                    provider: val,
                                    model: target?.default_model || (isCustomProvider(p.provider) ? p.model : ''),
                                  });
                                } else {
                                  const firstOpt =
                                    agentOptions(cliAgents, val, customCliByAgent)[0] ||
                                    customCliByAgent[val]?.verified_options?.[0];
                                  const defaultEffort = isCustomCliAgent(val)
                                    ? firstOpt?.effort || 'default'
                                    : firstOpt?.effort || p.reasoning_effort || 'high';
                                  updatePersona(idx, {
                                    kind: 'cli_agent',
                                    agent: val,
                                    model:
                                      firstOpt?.model ||
                                      (isCustomCliAgent(val) ? customCliByAgent[val]?.default_model || '' : p.model),
                                    reasoning_effort: defaultEffort,
                                  });
                                }
                              }}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            >
                              <option value="api">OpenRouter / Yerleşik API</option>
                              <option value="codex">Codex CLI</option>
                              <option value="antigravity">Antigravity CLI</option>
                              {validCustomClis.length > 0 && (
                                <optgroup label="Ek Abonelik CLI Ajanları">
                                  {validCustomClis.map((ca) => (
                                    <option key={ca.id} value={`cli:${ca.id}`}>
                                      {ca.name || ca.id}
                                      {ca.verified ? '' : ' (Doğrulanmadı)'}
                                    </option>
                                  ))}
                                </optgroup>
                              )}
                              {validCustomProviders.length > 0 && (
                                <optgroup label="OpenRouter Benzeri ve Yerel Sağlayıcılar">
                                  {validCustomProviders.map((cp) => (
                                    <option key={cp.id} value={`custom:${cp.id}`}>
                                      {cp.name || cp.id}
                                    </option>
                                  ))}
                                </optgroup>
                              )}
                            </select>
                          </div>

                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Model</label>
                            {isCli && cliModels.length > 0 ? (
                              <select
                                value={p.model}
                                onChange={(e) => updatePersona(idx, { model: e.target.value })}
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                              >
                                {cliModels.map((m) => (
                                  <option key={m} value={m}>
                                    {m}
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                value={p.model}
                                onChange={(e) => updatePersona(idx, { model: e.target.value })}
                                list={
                                  isCustom
                                    ? `custom-models-${p.provider.slice('custom:'.length)}`
                                    : 'openrouter-models-list'
                                }
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                                placeholder={isCustom ? 'ör. qwen2.5:14b' : 'sağlayıcı/model-kimliği'}
                              />
                            )}
                          </div>

                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">
                              {isCli ? 'Düşünme Seviyesi' : isCustom ? 'Özel Sağlayıcı Durumu' : 'API Sağlayıcısı'}
                            </label>
                            {isCli ? (
                              cliEfforts.length > 0 ? (
                                <select
                                  value={p.reasoning_effort}
                                  onChange={(e) => updatePersona(idx, { reasoning_effort: e.target.value })}
                                  className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                                >
                                  {cliEfforts.map((ef) => (
                                    <option key={ef} value={ef}>
                                      {ef === 'default' ? 'Varsayılan (seviye yok)' : ef}
                                    </option>
                                  ))}
                                </select>
                              ) : (
                                <input
                                  value={p.reasoning_effort}
                                  onChange={(e) => updatePersona(idx, { reasoning_effort: e.target.value })}
                                  className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                                />
                              )
                            ) : isCustom ? (
                              <div className="h-9 rounded border border-outline-variant bg-surface-container-low/60 px-3 flex items-center text-[12px] text-on-surface-variant truncate">
                                {customEntry
                                  ? isLocalUrlClient(customEntry.base_url)
                                    ? `Yerel · ${customEntry.base_url}`
                                    : 'Uzak · Onay Gerekli'
                                  : 'Sağlayıcı tanımsız'}
                              </div>
                            ) : (
                              <select
                                value={p.provider || 'openrouter'}
                                onChange={(e) => updatePersona(idx, { provider: e.target.value })}
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                              >
                                {(settings?.providers || ['openrouter']).map((prov) => (
                                  <option key={prov} value={prov}>
                                    {prov}
                                  </option>
                                ))}
                              </select>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* Başkan (Plan Yazarı) */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-3">
                <div>
                  <h2 className="text-headline-md text-on-surface">Başkan (Plan Yazarı)</h2>
                  <p className="text-body-sm text-on-surface-variant mt-0.5">
                    Başkan yalnızca Planı Hazırla onayından sonra nihai uygulama planını yazar.
                  </p>
                </div>
                {(() => {
                  const isCli = chair.kind === 'cli_agent';
                  const isCustom = !isCli && isCustomProvider(chair.provider);
                  const customEntry = isCustom ? customByProv[chair.provider] : null;
                  const opts = isCli ? agentOptions(cliAgents, chair.agent, customCliByAgent) : [];
                  const cliModels = isCli ? uniqueModels(opts, chair.model) : [];
                  const cliEfforts = isCli ? uniqueEfforts(opts, chair.model, chair.reasoning_effort) : [];
                  const chairSourceVal = isCli ? chair.agent : isCustom ? chair.provider : 'api';
                  return (
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                      <div>
                        <label className="block text-label-md text-on-surface-variant mb-1">Kaynak</label>
                        <select
                          value={chairSourceVal}
                          onChange={(e) => {
                            const val = e.target.value;
                            if (val === 'api') {
                              setChair((c) => ({
                                ...c,
                                kind: 'api',
                                provider: isCustomProvider(c.provider) ? 'openrouter' : c.provider || 'openrouter',
                              }));
                            } else if (isCustomProvider(val)) {
                              const target = customByProv[val];
                              setChair((c) => ({
                                ...c,
                                kind: 'api',
                                provider: val,
                                model: target?.default_model || (isCustomProvider(c.provider) ? c.model : ''),
                              }));
                            } else {
                              const firstOpt =
                                agentOptions(cliAgents, val, customCliByAgent)[0] ||
                                customCliByAgent[val]?.verified_options?.[0];
                              const defaultEffort = isCustomCliAgent(val)
                                ? firstOpt?.effort || 'default'
                                : firstOpt?.effort || chair.reasoning_effort || 'high';
                              setChair({
                                kind: 'cli_agent',
                                agent: val,
                                model:
                                  firstOpt?.model ||
                                  (isCustomCliAgent(val) ? customCliByAgent[val]?.default_model || '' : chair.model),
                                reasoning_effort: defaultEffort,
                              });
                            }
                            markDirty();
                          }}
                          className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                        >
                          <option value="api">OpenRouter / Yerleşik API</option>
                          <option value="codex">Codex CLI</option>
                          <option value="antigravity">Antigravity CLI</option>
                          {validCustomClis.length > 0 && (
                            <optgroup label="Ek Abonelik CLI Ajanları">
                              {validCustomClis.map((ca) => (
                                <option key={ca.id} value={`cli:${ca.id}`}>
                                  {ca.name || ca.id}
                                  {ca.verified ? '' : ' (Doğrulanmadı)'}
                                </option>
                              ))}
                            </optgroup>
                          )}
                          {validCustomProviders.length > 0 && (
                            <optgroup label="OpenRouter Benzeri ve Yerel Sağlayıcılar">
                              {validCustomProviders.map((cp) => (
                                <option key={cp.id} value={`custom:${cp.id}`}>
                                  {cp.name || cp.id}
                                </option>
                              ))}
                            </optgroup>
                          )}
                        </select>
                      </div>
                      <div>
                        <label className="block text-label-md text-on-surface-variant mb-1">Model</label>
                        {isCli && cliModels.length > 0 ? (
                          <select
                            value={chair.model}
                            onChange={(e) => {
                              setChair((c) => ({ ...c, model: e.target.value }));
                              markDirty();
                            }}
                            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                          >
                            {cliModels.map((m) => (
                              <option key={m} value={m}>
                                {m}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            value={chair.model}
                            onChange={(e) => {
                              setChair((c) => ({ ...c, model: e.target.value }));
                              markDirty();
                            }}
                            list={
                              isCustom
                                ? `custom-models-${chair.provider.slice('custom:'.length)}`
                                : 'openrouter-models-list'
                            }
                            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            placeholder={isCustom ? 'ör. qwen2.5:14b' : 'sağlayıcı/model-kimliği'}
                          />
                        )}
                      </div>
                      <div>
                        <label className="block text-label-md text-on-surface-variant mb-1">
                          {isCli ? 'Düşünme Seviyesi' : isCustom ? 'Özel Sağlayıcı Durumu' : 'API Sağlayıcısı'}
                        </label>
                        {isCli ? (
                          cliEfforts.length > 0 ? (
                            <select
                              value={chair.reasoning_effort}
                              onChange={(e) => {
                                setChair((c) => ({ ...c, reasoning_effort: e.target.value }));
                                markDirty();
                              }}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            >
                              {cliEfforts.map((ef) => (
                                <option key={ef} value={ef}>
                                  {ef === 'default' ? 'Varsayılan (seviye yok)' : ef}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <input
                              value={chair.reasoning_effort}
                              onChange={(e) => {
                                setChair((c) => ({ ...c, reasoning_effort: e.target.value }));
                                markDirty();
                              }}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            />
                          )
                        ) : isCustom ? (
                          <div className="h-9 rounded border border-outline-variant bg-surface-container-low/60 px-3 flex items-center text-[12px] text-on-surface-variant truncate">
                            {customEntry
                              ? isLocalUrlClient(customEntry.base_url)
                                ? `Yerel · ${customEntry.base_url}`
                                : 'Uzak · Onay Gerekli'
                              : 'Sağlayıcı tanımsız'}
                          </div>
                        ) : (
                          <select
                            value={chair.provider || 'openrouter'}
                            onChange={(e) => {
                              setChair((c) => ({ ...c, provider: e.target.value }));
                              markDirty();
                            }}
                            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                          >
                            {(settings?.providers || ['openrouter']).map((prov) => (
                              <option key={prov} value={prov}>
                                {prov}
                              </option>
                            ))}
                          </select>
                        )}
                      </div>
                    </div>
                  );
                })()}
              </section>

              {/* Oturum Ayarları */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <h2 className="text-headline-md text-on-surface">Oturum Ayarları</h2>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">Varsayılan Tur Sayısı</label>
                    <select
                      value={rounds}
                      onChange={(e) => {
                        setRounds(Number(e.target.value));
                        markDirty();
                      }}
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                    >
                      {[1, 2, 3, 4, 5, 6].map((n) => (
                        <option key={n} value={n}>
                          {n} Tur
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">Proje Ölçeği</label>
                    <select
                      value={discussionOptions.scale || 'individual'}
                      onChange={(e) => {
                        setDiscussionOptions((o) => ({ ...o, scale: e.target.value }));
                        markDirty();
                      }}
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                    >
                      <option value="individual">Bireysel</option>
                      <option value="small_team">Küçük Ekip (2–5 kişi)</option>
                      <option value="organization">Kurumsal</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">Kod Politikası</label>
                    <select
                      value={discussionOptions.code || 'plan_only'}
                      onChange={(e) => {
                        setDiscussionOptions((o) => ({ ...o, code: e.target.value }));
                        markDirty();
                      }}
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                    >
                      <option value="plan_only">Yalnızca plan</option>
                      <option value="short_example">Gerekirse kısa örnek</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">Plan Detayı</label>
                    <select
                      value={discussionOptions.detail || 'auto'}
                      onChange={(e) => {
                        setDiscussionOptions((o) => ({ ...o, detail: e.target.value }));
                        markDirty();
                      }}
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                    >
                      <option value="auto">Otomatik</option>
                      <option value="short">Kısa</option>
                      <option value="balanced">Dengeli</option>
                      <option value="detailed">Ayrıntılı</option>
                    </select>
                  </div>
                </div>
              </section>
            </>
          )}

          {/* ===================== SEKME 2: ABONELİK CLI AJANLARI ===================== */}
          {activeTab === 'cli' && (
            <>
              {/* Yerleşik CLI 4-Durumlu Durum & Kurulum Yardımcısı */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div>
                    <h2 className="text-headline-md text-on-surface">Yerleşik Abonelik CLI Ajanları</h2>
                    <p className="text-body-sm text-on-surface-variant mt-0.5">
                      OpenAI / ChatGPT aboneliğiniz için <strong>Codex CLI</strong>, Google Pro / Antigravity aboneliğiniz için <strong>Antigravity CLI (`agy`)</strong> doğrudan yerleşiktir.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setOpenCliGuide((v) => !v)}
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
                    >
                      <Terminal className="w-3.5 h-3.5" />
                      <span>
                        {openCliGuide ? 'Rehberi Gizle' : anyCliNeedsSetup ? 'CLI Kurulum Yardımcısı' : 'Kurulum Rehberi'}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={onRefreshAgents}
                      disabled={refreshingAgents}
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${refreshingAgents ? 'animate-spin' : ''}`} />
                      <span>{refreshingAgents ? 'Taranıyor…' : 'CLI Kataloglarını Yenile'}</span>
                    </button>
                  </div>
                </div>

                <div className="flex items-center gap-2 flex-wrap">
                  {[codexState, agyState].map((st) => (
                    <span
                      key={st.label}
                      className={`px-3 py-1 rounded-full text-label-md inline-flex items-center gap-1.5 ${badgeClassForTone(st.tone)}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${dotClassForTone(st.tone)}`} />
                      {st.badge}
                    </span>
                  ))}
                </div>

                {openCliGuide && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                    {['codex', 'antigravity'].map((key) => {
                      const st = key === 'codex' ? codexState : agyState;
                      const guide = CLI_GUIDES[key];
                      const suggestedCmd = st.code === 'auth_required' ? guide.loginCmd : guide.installCmd;
                      const cmdTitle = st.code === 'auth_required' ? 'Oturum açma komutu' : 'Resmî kurulum / sürüm komutu';
                      return (
                        <div key={key} className="rounded-lg border border-outline-variant bg-surface/60 p-3 space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-title-sm text-on-surface">{guide.label}</span>
                            <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${badgeClassForTone(st.tone)}`}>
                              {st.code === 'ready'
                                ? 'Kullanıma hazır'
                                : st.code === 'not_found'
                                  ? 'CLI bulunamadı'
                                  : st.code === 'auth_required'
                                    ? 'Oturum gerekli'
                                    : st.code === 'readonly_unverified'
                                      ? 'Salt okunur doğrulanamadı'
                                      : 'Taranmadı'}
                            </span>
                          </div>
                          <p className="text-body-sm text-on-surface-variant">{st.detail}</p>
                          {st.code !== 'ready' && (
                            <div className="space-y-1.5">
                              <div className="text-[11px] text-on-surface-variant">{cmdTitle}:</div>
                              <div className="flex items-center gap-2 rounded bg-surface-container-lowest border border-outline-variant px-2.5 py-1.5">
                                <code className="font-mono text-[12px] text-on-surface flex-1 truncate">{suggestedCmd}</code>
                                <button
                                  type="button"
                                  onClick={() => copyCommand(suggestedCmd)}
                                  className="p-1 rounded hover:bg-surface-container-low text-on-surface-variant"
                                  title="Komutu kopyala"
                                >
                                  {copiedCmd === suggestedCmd ? (
                                    <Check className="w-3.5 h-3.5 text-success" />
                                  ) : (
                                    <Copy className="w-3.5 h-3.5" />
                                  )}
                                </button>
                              </div>
                              {st.code === 'not_found' && (
                                <div className="text-[11px] text-on-surface-variant">
                                  Kurulum sonrası oturum açın: <code className="font-mono">{guide.loginCmd}</code>
                                </div>
                              )}
                            </div>
                          )}
                          <p className="text-[11px] text-outline">{guide.note}</p>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="rounded bg-primary-container/60 border border-primary-border px-3 py-2 text-label-md text-on-primary-container flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 shrink-0 text-primary" />
                  <span>
                    Otomatik model/sağlayıcı geçişi kapalı. Kullanıcı onayı olmadan model değiştirilmez; arka planda sessiz kurulum yapılmaz.
                  </span>
                </div>
              </section>

              {/* Ek Abonelik CLI Ajanları (Kod Yazmadan Ekle & Doğrula) */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div>
                    <h2 className="text-headline-md text-on-surface inline-flex items-center gap-2">
                      <Terminal className="w-4 h-4 text-primary" />
                      <span>Ek Abonelik CLI Ajanları (Kod Yazmadan Ekle ve Doğrula)</span>
                    </h2>
                    <p className="text-body-sm text-on-surface-variant mt-0.5">
                      Anthropic Claude Pro/Max (<strong>Claude Code CLI</strong>) veya başka herhangi bir abonelikli CLI aracını kod yazmadan ekleyin. Komut varlığı, salt okunur <code>--help</code> kanıtı ve aktif yazma kanarya testi geçmeden kurula alınmaz.
                    </p>
                  </div>
                  <div className="flex items-center gap-2 flex-wrap">
                    {cliPresets.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => addCustomCliPreset(preset)}
                        className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        <span>{preset.name}</span>
                      </button>
                    ))}
                  </div>
                </div>

                {customCliAgents.length === 0 ? (
                  <div className="rounded border border-dashed border-outline-variant bg-surface/40 px-4 py-3 text-body-sm text-on-surface-variant">
                    Henüz ek abonelik CLI ajanı eklenmedi. Claude Code veya başka bir CLI aboneliğiniz varsa yukarıdaki düğmelerle ekleyip kendi makinenizde test ederek etkinleştirebilirsiniz.
                  </div>
                ) : (
                  <div className="space-y-3">
                    {customCliAgents.map((ca, idx) => (
                      <div key={idx} className="rounded-lg border border-outline-variant bg-surface/50 p-4 space-y-3">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-mono text-mono-md text-on-surface font-semibold">
                              cli:{ca.id || 'yeni'}
                            </span>
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                ca.installed
                                  ? 'bg-success-container text-on-success-container'
                                  : 'bg-warning-container text-on-warning-container'
                              }`}
                            >
                              {ca.installed ? '1. Komut Bulundu' : '1. Komut Bulunamadı'}
                            </span>
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                ca.verified
                                  ? 'bg-success-container text-on-success-container'
                                  : 'bg-warning-container text-on-warning-container'
                              }`}
                            >
                              {ca.verified
                                ? `2. Doğrulandı (${(ca.verified_options || []).length} seçenek · kanarya geçti)`
                                : '2. Doğrulama Gerekli'}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => removeCustomCli(idx)}
                            className="p-1.5 rounded text-error hover:bg-error-container"
                            title="CLI ajanını sil"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>

                        {(!ca.installed || ca.install_hint || ca.login_hint) && (
                          <div className="rounded bg-surface-container-lowest border border-outline-variant px-3 py-2 text-[12px] text-on-surface-variant flex flex-wrap items-center gap-x-4 gap-y-1">
                            {ca.install_hint && (
                              <span className="inline-flex items-center gap-1.5">
                                <span>Kurulum rehberi:</span>
                                <code className="font-mono text-on-surface">{ca.install_hint}</code>
                                <button
                                  type="button"
                                  onClick={() => copyCommand(ca.install_hint)}
                                  className="p-0.5 rounded hover:bg-surface-container-low"
                                  title="Kopyala"
                                >
                                  {copiedCmd === ca.install_hint ? (
                                    <Check className="w-3 h-3 text-success" />
                                  ) : (
                                    <Copy className="w-3 h-3" />
                                  )}
                                </button>
                              </span>
                            )}
                            {ca.login_hint && (
                              <span className="inline-flex items-center gap-1.5">
                                <span>Oturum açma:</span>
                                <code className="font-mono text-on-surface">{ca.login_hint}</code>
                                <button
                                  type="button"
                                  onClick={() => copyCommand(ca.login_hint)}
                                  className="p-0.5 rounded hover:bg-surface-container-low"
                                  title="Kopyala"
                                >
                                  {copiedCmd === ca.login_hint ? (
                                    <Check className="w-3 h-3 text-success" />
                                  ) : (
                                    <Copy className="w-3 h-3" />
                                  )}
                                </button>
                              </span>
                            )}
                          </div>
                        )}

                        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Kimlik (slug)</label>
                            <input
                              value={ca.id}
                              onChange={(e) =>
                                updateCustomCli(idx, {
                                  id: e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ''),
                                  verified: false,
                                })
                              }
                              placeholder="claude"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Görünen Ad</label>
                            <input
                              value={ca.name}
                              onChange={(e) => updateCustomCli(idx, { name: e.target.value })}
                              placeholder="Claude Code CLI"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Komut / Çalıştırılabilir</label>
                            <input
                              value={ca.command}
                              onChange={(e) => updateCustomCli(idx, { command: e.target.value, verified: false })}
                              placeholder="claude"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">
                              Salt Okunur Argümanlar (boşlukla ayrılmış)
                            </label>
                            <input
                              value={ca.argsText}
                              onChange={(e) => updateCustomCli(idx, { argsText: e.target.value, verified: false })}
                              placeholder="-p --permission-mode plan"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">
                              --help Doğrulama Belirteçleri (virgülle)
                            </label>
                            <input
                              value={ca.tokensText}
                              onChange={(e) => updateCustomCli(idx, { tokensText: e.target.value, verified: false })}
                              placeholder="--permission-mode, plan"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Prompt Aktarımı</label>
                            <select
                              value={ca.prompt_mode}
                              onChange={(e) => updateCustomCli(idx, { prompt_mode: e.target.value, verified: false })}
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                            >
                              <option value="stdin">stdin (Önerilen)</option>
                              <option value="arg">Tek argüman ({'{prompt}'})</option>
                            </select>
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Model Bayrağı</label>
                            <input
                              value={ca.model_flag}
                              onChange={(e) => updateCustomCli(idx, { model_flag: e.target.value, verified: false })}
                              placeholder="--model"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Model Listesi (virgülle)</label>
                            <input
                              value={ca.modelsText}
                              onChange={(e) => {
                                const list = splitCommaList(e.target.value);
                                updateCustomCli(idx, {
                                  modelsText: e.target.value,
                                  default_model: list[0] || '',
                                  test_model: list.includes(ca.test_model) ? ca.test_model : list[0] || '',
                                  verified: false,
                                });
                              }}
                              placeholder="sonnet, opus"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Seviye Bayrağı</label>
                            <input
                              value={ca.effort_flag}
                              onChange={(e) => updateCustomCli(idx, { effort_flag: e.target.value, verified: false })}
                              placeholder="--effort"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                          <div>
                            <label className="block text-label-md text-on-surface-variant mb-1">Seviyeler (isteğe bağlı)</label>
                            <input
                              value={ca.effortsText}
                              onChange={(e) => {
                                const list = splitCommaList(e.target.value);
                                updateCustomCli(idx, {
                                  effortsText: e.target.value,
                                  test_effort: list.includes(ca.test_effort) ? ca.test_effort : list[0] || 'default',
                                  verified: false,
                                });
                              }}
                              placeholder="boş = yok"
                              className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                            />
                          </div>
                        </div>

                        <div className="pt-2 border-t border-outline-variant flex items-center justify-between gap-3 flex-wrap">
                          <label className="flex items-center gap-2 text-[12px] text-on-surface cursor-pointer">
                            <input
                              type="checkbox"
                              checked={Boolean(ca.confirmed)}
                              onChange={(e) => updateCustomCli(idx, { confirmed: e.target.checked }, false)}
                              className="rounded border-outline text-primary focus:ring-primary"
                            />
                            <span>
                              Bu üçüncü taraf CLI’nin salt okunur bayraklarını ve makinemde izole kanarya testi çalıştırılmasını onaylıyorum.
                            </span>
                          </label>
                          <div className="flex items-center gap-2 flex-wrap">
                            {splitCommaList(ca.modelsText).length > 1 && (
                              <select
                                value={ca.test_model || splitCommaList(ca.modelsText)[0] || ''}
                                onChange={(e) => updateCustomCli(idx, { test_model: e.target.value }, false)}
                                className="h-8 rounded border border-outline-variant bg-surface-container-lowest px-2 text-[12px] font-mono"
                                title="Test edilecek model"
                              >
                                {splitCommaList(ca.modelsText).map((m) => (
                                  <option key={m} value={m}>
                                    {m}
                                  </option>
                                ))}
                              </select>
                            )}
                            {splitCommaList(ca.effortsText).length > 1 && (
                              <select
                                value={ca.test_effort || splitCommaList(ca.effortsText)[0] || 'default'}
                                onChange={(e) => updateCustomCli(idx, { test_effort: e.target.value }, false)}
                                className="h-8 rounded border border-outline-variant bg-surface-container-lowest px-2 text-[12px]"
                                title="Test edilecek düşünme seviyesi"
                              >
                                {splitCommaList(ca.effortsText).map((ef) => (
                                  <option key={ef} value={ef}>
                                    {ef}
                                  </option>
                                ))}
                              </select>
                            )}
                            <button
                              type="button"
                              onClick={() => handleVerifyCustomCli(idx)}
                              disabled={!ca.confirmed || ca.verifying || busy || !ca.command.trim()}
                              className="h-8 px-3 rounded bg-primary text-on-primary text-label-md font-medium hover:bg-blue-700 disabled:opacity-45 inline-flex items-center gap-1.5"
                            >
                              <CheckCircle2 className={`w-3.5 h-3.5 ${ca.verifying ? 'animate-spin' : ''}`} />
                              <span>{ca.verifying ? 'Test Ediliyor…' : 'Test Et ve Doğrula'}</span>
                            </button>
                          </div>
                        </div>

                        {(ca.verify_error || ca.readonly_reason) && (
                          <div
                            className={`text-[12px] ${
                              ca.verify_error ? 'text-error' : ca.verified ? 'text-success' : 'text-on-surface-variant'
                            }`}
                          >
                            {ca.verify_error || ca.readonly_reason}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </>
          )}

          {/* ===================== SEKME 3: API VE YEREL MODELLER ===================== */}
          {activeTab === 'api' && (
            <>
              {/* OpenRouter API & Model Kütüphanesi */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <div>
                  <h2 className="text-headline-md text-on-surface">OpenRouter API Anahtarı ve Model Kütüphanesi</h2>
                  <p className="text-body-sm text-on-surface-variant mt-0.5">
                    Tek bir OpenRouter hesabıyla ücretsiz ve ücretli modelleri kullanın. Yalnızca CLI veya yerel model kullanacaksanız anahtar girmeniz gerekmez.
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">
                      OpenRouter API Anahtarı — Ücretsiz Katman
                      {settings?.api_keys_status?.openrouter?.has_key && (
                        <span className="ml-2 font-mono text-success">
                          ({settings.api_keys_status.openrouter.masked})
                        </span>
                      )}
                    </label>
                    <input
                      type="password"
                      value={newFreeOpenRouterKey}
                      onChange={(e) => {
                        setNewFreeOpenRouterKey(e.target.value);
                        markDirty();
                      }}
                      placeholder="Değiştirmek için yeni anahtar girin (boşsa mevcut korunur)"
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">
                      OpenRouter API Anahtarı — Ücretli Katman
                      {settings?.paid_api_keys_status?.openrouter?.has_key && (
                        <span className="ml-2 font-mono text-success">
                          ({settings.paid_api_keys_status.openrouter.masked})
                        </span>
                      )}
                    </label>
                    <input
                      type="password"
                      value={newPaidOpenRouterKey}
                      onChange={(e) => {
                        setNewPaidOpenRouterKey(e.target.value);
                        markDirty();
                      }}
                      placeholder="Ücretli katman anahtarı (boşsa mevcut korunur)"
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 items-center">
                  <div>
                    <label className="block text-label-md text-on-surface-variant mb-1">Katman Seçimi</label>
                    <select
                      value={routing.mode || 'free'}
                      onChange={(e) => {
                        setRouting((r) => ({ ...r, mode: e.target.value }));
                        markDirty();
                      }}
                      className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                    >
                      <option value="free">Ücretsiz Katman</option>
                      <option value="paid">Ücretli Katman</option>
                    </select>
                  </div>
                  <label className="flex items-center gap-2 text-body-sm text-on-surface mt-5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(routing.paid_enabled)}
                      onChange={(e) => {
                        setRouting((r) => ({ ...r, paid_enabled: e.target.checked }));
                        markDirty();
                      }}
                      className="rounded border-outline text-primary focus:ring-primary"
                    />
                    <span>Ücretli model çağrılarına açık izin ver</span>
                  </label>
                </div>

                {routing.mode === 'paid' && (
                  <label className="flex items-start gap-2 text-[12px] text-on-surface-variant bg-surface/60 border border-outline-variant rounded p-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(routing.paid_plan_only)}
                      onChange={(e) => {
                        setRouting((r) => ({ ...r, paid_plan_only: e.target.checked }));
                        markDirty();
                      }}
                      className="mt-0.5 rounded border-outline text-primary focus:ring-primary"
                    />
                    <span>
                      <strong>Yalnızca Onaylı OpenRouter Plan Şablonu (`paid_plan_only`):</strong> Açıkken yalnızca onaylı OpenRouter plan modelleri çalışır. Doğrudan <strong>Anthropic / OpenAI / Gemini / Groq</strong> API anahtarlarını kullanmak için bu kutuyu kapalı tutun.
                    </span>
                  </label>
                )}

                {/* OpenRouter Model Kütüphanesi */}
                <div className="pt-3 border-t border-outline-variant space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="text-label-lg text-on-surface">
                      OpenRouter Model Kütüphanesi ({openRouterModels.length} kayıt)
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={modelSearch}
                        onChange={(e) => setModelSearch(e.target.value)}
                        placeholder="Model ara..."
                        className="h-8 w-48 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
                      />
                      <button
                        type="button"
                        onClick={onRefreshOpenRouterModels}
                        className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md hover:bg-surface-container-low"
                      >
                        Kataloğu Yenile
                      </button>
                    </div>
                  </div>
                  {filteredCatalog.length > 0 && (
                    <div className="max-h-44 overflow-y-auto rounded border border-outline-variant bg-surface-container-lowest divide-y divide-outline-variant">
                      {filteredCatalog.map((m) => (
                        <div
                          key={`${m.provider}:${m.id}`}
                          className="px-3 py-1.5 flex items-center justify-between gap-2 text-body-sm"
                        >
                          <span className="font-mono text-[12px] text-on-surface truncate">{m.id}</span>
                          <span className="text-[11px] text-on-surface-variant shrink-0">{m.price_label || m.tier}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </section>

              {/* OpenRouter Benzeri ve Yerel Sağlayıcılar (Base URL · OpenAI-Uyumlu) */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5 space-y-4">
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div>
                    <h2 className="text-headline-md text-on-surface inline-flex items-center gap-2">
                      <Server className="w-4 h-4 text-primary" />
                      <span>OpenRouter Benzeri ve Yerel Sağlayıcılar (Base URL · OpenAI-Uyumlu)</span>
                    </h2>
                    <p className="text-body-sm text-on-surface-variant mt-0.5">
                      OpenRouter benzeri tüm servisleri (<strong>Together AI, DeepSeek, Fireworks, Groq, Mistral, 2. OpenRouter hesabı</strong>) veya yerel sunucularınızı (<strong>Ollama, LM Studio, vLLM</strong>) yalnızca Base URL + anahtar ile buradan ekleyin.
                    </p>
                  </div>
                  <div className="flex items-center gap-2 flex-wrap">
                    <button
                      type="button"
                      onClick={() =>
                        addCustomProviderPreset({
                          id: 'ollama',
                          name: 'Ollama (Yerel)',
                          base_url: 'http://127.0.0.1:11434/v1',
                          default_model: '',
                        })
                      }
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>Ollama (Yerel)</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        addCustomProviderPreset({
                          id: 'lmstudio',
                          name: 'LM Studio (Yerel)',
                          base_url: 'http://127.0.0.1:1234/v1',
                          default_model: '',
                        })
                      }
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>LM Studio (Yerel)</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        addCustomProviderPreset({
                          id: 'groq',
                          name: 'Groq API',
                          base_url: 'https://api.groq.com/openai/v1',
                          default_model: 'llama-3.3-70b-versatile',
                        })
                      }
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>Groq API</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        addCustomProviderPreset({
                          id: 'custom',
                          name: 'OpenRouter Benzeri / Özel',
                          base_url: 'https://',
                          default_model: '',
                        })
                      }
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>OpenRouter Benzeri / Özel</span>
                    </button>
                  </div>
                </div>

                {customProviders.length === 0 ? (
                  <div className="rounded border border-dashed border-outline-variant bg-surface/40 px-4 py-3 text-body-sm text-on-surface-variant">
                    Henüz harici veya yerel özel sağlayıcı eklenmedi. Yukarıdan Ollama, LM Studio, Groq veya herhangi bir OpenAI-uyumlu servis (Together, DeepSeek, Fireworks, 2. OpenRouter vb.) ekleyebilirsiniz.
                  </div>
                ) : (
                  <div className="space-y-3">
                    {customProviders.map((cp, idx) => {
                      const local = isLocalUrlClient(cp.base_url);
                      const insecureRemoteHttp = !local && (cp.base_url || '').trim().toLowerCase().startsWith('http://');
                      const datalistId = `custom-models-${cp.id || idx}`;
                      return (
                        <div key={idx} className="rounded-lg border border-outline-variant bg-surface/50 p-4 space-y-3">
                          <div className="flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="font-mono text-mono-md text-on-surface font-semibold">
                                custom:{cp.id || 'yeni'}
                              </span>
                              <span
                                className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                  local
                                    ? 'bg-success-container text-on-success-container'
                                    : 'bg-warning-container text-on-warning-container'
                                }`}
                              >
                                {local ? 'Yerel (Loopback)' : 'Uzak Sunucu · Başlatırken Onay Gerekir'}
                              </span>
                            </div>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => scanCustomProvider(idx)}
                                disabled={cp.scanning || !(cp.base_url || '').trim()}
                                className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5 disabled:opacity-50"
                              >
                                <RefreshCw className={`w-3.5 h-3.5 ${cp.scanning ? 'animate-spin' : ''}`} />
                                <span>{cp.scanning ? 'Taranıyor…' : 'Modelleri Tara'}</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => removeCustomProvider(idx)}
                                className="p-1.5 rounded text-error hover:bg-error-container"
                                title="Sağlayıcıyı sil"
                              >
                                <Trash2 className="w-4 h-4" />
                              </button>
                            </div>
                          </div>

                          {insecureRemoteHttp && (
                            <div className="rounded bg-warning-container border border-warning-border px-3 py-2 text-body-sm text-on-warning-container flex items-center gap-2">
                              <AlertTriangle className="w-4 h-4 shrink-0 text-warning" />
                              <span>
                                Uzak sunucuda şifresiz HTTP bağlantısı kullanılıyor; API anahtarınız düz metin iletilebilir. Mümkünse HTTPS tercih edin.
                              </span>
                            </div>
                          )}

                          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                            <div>
                              <label className="block text-label-md text-on-surface-variant mb-1">Kimlik (slug)</label>
                              <input
                                value={cp.id}
                                onChange={(e) =>
                                  updateCustomProvider(idx, {
                                    id: e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ''),
                                  })
                                }
                                placeholder="ollama"
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-label-md text-on-surface-variant mb-1">Görünen Ad</label>
                              <input
                                value={cp.name}
                                onChange={(e) => updateCustomProvider(idx, { name: e.target.value })}
                                placeholder="Ollama (Yerel)"
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
                              />
                            </div>
                            <div>
                              <label className="block text-label-md text-on-surface-variant mb-1">Varsayılan Model</label>
                              <input
                                value={cp.default_model}
                                onChange={(e) => updateCustomProvider(idx, { default_model: e.target.value })}
                                list={datalistId}
                                placeholder="qwen2.5:14b"
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                              />
                            </div>
                          </div>

                          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                            <div>
                              <label className="block text-label-md text-on-surface-variant mb-1">
                                OpenAI-Uyumlu Base URL
                              </label>
                              <input
                                value={cp.base_url}
                                onChange={(e) => updateCustomProvider(idx, { base_url: e.target.value })}
                                placeholder="https://api.together.xyz/v1 veya http://127.0.0.1:11434/v1"
                                className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                              />
                            </div>
                            <div>
                              <label className="block text-label-md text-on-surface-variant mb-1">
                                API Anahtarı (yerel sunucuda isteğe bağlı)
                                {cp.has_key && !cp.clear_api_key && (
                                  <span className="ml-2 font-mono text-success">({cp.masked})</span>
                                )}
                              </label>
                              <div className="flex items-center gap-2">
                                <input
                                  type="password"
                                  value={cp.api_key}
                                  onChange={(e) =>
                                    updateCustomProvider(idx, { api_key: e.target.value, clear_api_key: false })
                                  }
                                  placeholder={cp.has_key ? 'Değiştirmek için girin (boşsa korunur)' : 'İsteğe bağlı'}
                                  className="flex-1 h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
                                />
                                {cp.has_key && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      updateCustomProvider(idx, { clear_api_key: !cp.clear_api_key, api_key: '' })
                                    }
                                    className={`h-9 px-2.5 rounded border text-label-md ${
                                      cp.clear_api_key
                                        ? 'border-error bg-error-container text-on-error-container'
                                        : 'border-outline-variant bg-surface-container-lowest text-on-surface-variant'
                                    }`}
                                  >
                                    {cp.clear_api_key ? 'Silinecek' : 'Temizle'}
                                  </button>
                                )}
                              </div>
                            </div>
                          </div>

                          {(cp.scanned_models?.length > 0 || cp.scan_error) && (
                            <div className="text-[12px]">
                              {cp.scan_error ? (
                                <span className="text-error">{cp.scan_error}</span>
                              ) : (
                                <span className="text-success">
                                  {cp.scanned_models.length} model bulundu:{' '}
                                  {cp.scanned_models
                                    .slice(0, 5)
                                    .map((m) => m.id)
                                    .join(', ')}
                                  {cp.scanned_models.length > 5 ? ' …' : ''}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              {/* Doğrudan API Anahtarları (Anthropic · OpenAI · Google Gemini · Groq) */}
              <section className="rounded-lg bg-surface-container-lowest border border-outline-variant overflow-hidden">
                <button
                  type="button"
                  onClick={() => setOpenDirectKeys((v) => !v)}
                  className="w-full px-5 py-4 flex items-center justify-between text-headline-md text-on-surface hover:bg-surface-container-low/60"
                >
                  <span className="inline-flex items-center gap-2">
                    <KeyRound className="w-4 h-4 text-primary" />
                    <span>Doğrudan API Anahtarları (Anthropic Claude · OpenAI · Gemini · Groq)</span>
                  </span>
                  {openDirectKeys ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
                </button>
                {openDirectKeys && (
                  <div className="p-5 pt-2 border-t border-outline-variant space-y-3">
                    <p className="text-[12px] text-on-surface-variant">
                      Doğrudan sağlayıcı anahtarları <strong>Ücretli Katman</strong> + açık ücretli çağrı izni ile (<code>paid_plan_only</code> kapalıyken) çalışır. Anahtar kaydetmek ücretli çağrı iznini kendiliğinden açmaz; boş bırakılan alan mevcut anahtarı korur.
                    </p>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {DIRECT_PROVIDERS.map((prov) => {
                        const status = settings?.paid_api_keys_status?.[prov.id];
                        const markedClear = Boolean(clearDirectPaidKeys[prov.id]);
                        return (
                          <div key={prov.id}>
                            <label className="block text-label-md text-on-surface-variant mb-1">
                              {prov.label}
                              {status?.has_key && !markedClear && (
                                <span className="ml-2 font-mono text-success">({status.masked})</span>
                              )}
                            </label>
                            <div className="flex items-center gap-2">
                              <input
                                type="password"
                                value={directPaidKeys[prov.id] || ''}
                                onChange={(e) => {
                                  setDirectPaidKeys((prev) => ({ ...prev, [prov.id]: e.target.value }));
                                  setClearDirectPaidKeys((prev) => ({ ...prev, [prov.id]: false }));
                                  markDirty();
                                }}
                                placeholder={status?.has_key ? 'Değiştirmek için girin (boşsa korunur)' : prov.placeholder}
                                className="flex-1 h-9 rounded border border-outline-variant bg-surface px-3 text-body-sm font-mono"
                              />
                              {status?.has_key && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setClearDirectPaidKeys((prev) => ({ ...prev, [prov.id]: !prev[prov.id] }));
                                    setDirectPaidKeys((prev) => ({ ...prev, [prov.id]: '' }));
                                    markDirty();
                                  }}
                                  className={`h-9 px-2.5 rounded border text-label-md ${
                                    markedClear
                                      ? 'border-error bg-error-container text-on-error-container'
                                      : 'border-outline-variant bg-surface text-on-surface-variant'
                                  }`}
                                >
                                  {markedClear ? 'Silinecek' : 'Temizle'}
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </section>
            </>
          )}

          <datalist id="openrouter-models-list">
            {openRouterModels.slice(0, 120).map((m) => (
              <option key={m.id} value={m.id} />
            ))}
          </datalist>
          {customProviders.map((cp, idx) => (
            <datalist key={`datalist-${cp.id || idx}`} id={`custom-models-${cp.id || idx}`}>
              {(cp.scanned_models || []).map((m) => (
                <option key={m.id} value={m.id} />
              ))}
            </datalist>
          ))}
        </div>
      </div>
    </div>
  );
}
