function getToken() {
  const meta = document.querySelector('meta[name="boardroom-token"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

export async function apiRequest(path, { method = 'GET', body } = {}) {
  const headers = { 'X-Boardroom-Token': getToken() };
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const response = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: 'same-origin',
  });
  const text = await response.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { message: text };
  }
  if (!response.ok) {
    const msg = data?.message || data?.detail?.message || `İstek başarısız (${response.status})`;
    const err = new Error(msg);
    err.code = data?.code || data?.detail?.code || 'request_failed';
    err.status = response.status;
    throw err;
  }
  return data;
}

export function subscribeEvents({ onEvent, onSnapshot, onError }) {
  const token = encodeURIComponent(getToken());
  const es = new EventSource(`/api/events?token=${token}`);
  const eventTypes = [
    'message', 'status', 'round_paused', 'chair_requested', 'participant_requested',
    'finished', 'error', 'session_ended', 'state_changed', 'routing', 'worker_finished', 'console',
  ];

  es.addEventListener('snapshot', (e) => {
    try {
      onSnapshot?.(JSON.parse(e.data));
    } catch {
      /* ignore malformed frame */
    }
  });

  es.addEventListener('resync_required', (e) => {
    try {
      onSnapshot?.(JSON.parse(e.data));
    } catch {
      /* ignore */
    }
  });

  for (const type of eventTypes) {
    es.addEventListener(type, (e) => {
      try {
        onEvent?.(type, JSON.parse(e.data));
      } catch {
        /* ignore */
      }
    });
  }

  es.onerror = (err) => {
    onError?.(err);
  };

  return () => es.close();
}

export function downloadText(filename, content, mimeType = 'text/plain; charset=utf-8') {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function isCustomProvider(provider) {
  return typeof provider === 'string' && provider.startsWith('custom:');
}

export function isCustomCliAgent(agent) {
  return typeof agent === 'string' && agent.startsWith('cli:');
}

export function sourceLabel(entry, customProviders = [], customCliAgents = []) {
  if (!entry) return 'OpenRouter API';
  if (entry.kind === 'cli_agent' || entry.kind === 'external') {
    if (entry.agent === 'codex') return 'Codex CLI';
    if (entry.agent === 'antigravity') return 'Antigravity CLI';
    if (isCustomCliAgent(entry.agent)) {
      const slug = entry.agent.slice('cli:'.length);
      const matched = (customCliAgents || []).find(
        (item) => item?.agent === entry.agent || item?.id === slug
      );
      return matched?.name || `${slug} CLI`;
    }
    return entry.agent || 'CLI Ajan';
  }
  const prov = (entry.provider || 'openrouter').toLowerCase();
  if (prov === 'openrouter') return 'OpenRouter API';
  if (prov.startsWith('custom:')) {
    const slug = prov.slice('custom:'.length);
    const matched = (customProviders || []).find(
      (item) => item?.provider === prov || item?.id === slug
    );
    return matched?.name || `${slug} (Özel)`;
  }
  return prov.charAt(0).toUpperCase() + prov.slice(1) + ' API';
}

export function statusBadgeMeta(status) {
  const map = {
    running: { label: 'Yürütülüyor', cls: 'bg-warning-container text-on-warning-container', dot: 'bg-warning' },
    paused: { label: 'Tur Arası Bekliyor', cls: 'bg-primary-container text-on-primary-container', dot: 'bg-primary' },
    round_incomplete: { label: 'Eksik Yanıt Var', cls: 'bg-warning-container text-on-warning-container', dot: 'bg-warning' },
    awaiting_plan: { label: 'Plan Onayı Bekliyor', cls: 'bg-primary-container text-on-primary-container', dot: 'bg-primary' },
    summarizing: { label: 'Plan Hazırlanıyor', cls: 'bg-warning-container text-on-warning-container', dot: 'bg-warning' },
    completed: { label: 'Tamamlandı', cls: 'bg-success-container text-on-success-container', dot: 'bg-success' },
    stopped: { label: 'Durduruldu', cls: 'bg-surface-container-low text-on-surface-variant', dot: 'bg-outline' },
    failed: { label: 'Hata Oluştu', cls: 'bg-error-container text-on-error-container', dot: 'bg-error' },
    summary_failed: { label: 'Plan Oluşturulamadı', cls: 'bg-error-container text-on-error-container', dot: 'bg-error' },
    review_required: { label: 'Ek Tur Gerekli', cls: 'bg-warning-container text-on-warning-container', dot: 'bg-warning' },
  };
  return map[status] || { label: status || 'Hazır', cls: 'bg-surface-container-low text-on-surface-variant', dot: 'bg-outline' };
}
