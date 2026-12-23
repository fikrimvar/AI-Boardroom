import React, { useEffect, useState } from 'react';
import { RefreshCw, Terminal, Copy, Trash2, Check } from 'lucide-react';

const LEVEL_META = {
  command: { label: 'KOMUT', cls: 'bg-primary-container text-on-primary-container' },
  success: { label: 'TAMAM', cls: 'bg-success-container text-on-success-container' },
  warning: { label: 'UYARI', cls: 'bg-warning-container text-on-warning-container' },
  error: { label: 'HATA', cls: 'bg-error-container text-on-error-container' },
  info: { label: 'BİLGİ', cls: 'bg-surface-container-low text-on-surface-variant' },
};

export default function UsagePage({
  statusSnap,
  accountData,
  loadingAccount,
  onRefreshAccount,
  consoleEntries = [],
  onRefreshConsole,
  onClearConsole,
  initialTab = 'calls',
  onTabChange,
}) {
  const [tab, setTab] = useState(initialTab);
  const [accountSource, setAccountSource] = useState('free');
  const [consoleFilter, setConsoleFilter] = useState('all');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  const switchTab = (next) => {
    setTab(next);
    onTabChange?.(next);
  };

  const state = statusSnap?.state || {};
  const apiCalls = state.api_calls || [];
  const agentCalls = state.agent_calls || [];
  const routingEvents = state.routing_events || [];
  const apiErrors = state.api_errors || [];

  const totalApiTokens = apiCalls.reduce((sum, c) => sum + Number(c.total_tokens || 0), 0);
  const codexCount = agentCalls.filter((c) => c.agent === 'codex').length;
  const agyCount = agentCalls.filter((c) => c.agent === 'antigravity').length;
  const failedAgentCount = agentCalls.filter((c) => c.status === 'failed').length;
  const totalErrors = apiErrors.length + failedAgentCount;

  const combinedRows = [
    ...agentCalls.map((c, idx) => ({
      id: `cli-${idx}`,
      time: c.time ? String(c.time).slice(11, 19) : '—',
      role: c.purpose || c.speaker || 'CLI Ajan',
      source: c.agent === 'codex' ? 'Codex CLI' : c.agent === 'antigravity' ? 'Antigravity CLI' : c.agent,
      model: `${c.model || '—'}${c.reasoning_effort ? ` · ${c.reasoning_effort}` : ''}`,
      status: c.status === 'completed' ? 'Başarılı' : c.error_code === 'quota_exceeded' ? 'Kota' : 'Hata',
      metric: 'Abonelik',
    })),
    ...apiCalls.map((c, idx) => ({
      id: `api-${idx}`,
      time: c.time ? String(c.time).slice(11, 19) : '—',
      role: c.purpose || c.speaker || 'API',
      source: c.provider || 'OpenRouter',
      model: c.model || '—',
      status: 'Başarılı',
      metric: `${Number(c.total_tokens || 0).toLocaleString('tr-TR')} tok`,
    })),
  ].reverse();

  const filteredConsole = [...consoleEntries]
    .reverse()
    .filter((entry) => {
      if (consoleFilter === 'commands') return Boolean(entry.command) || entry.level === 'command';
      if (consoleFilter === 'errors') return entry.level === 'error' || entry.level === 'warning';
      return true;
    });

  const handleCopyConsole = async () => {
    const lines = filteredConsole.map((e) => {
      const ts = e.time ? String(e.time).slice(11, 19) : '--:--:--';
      const cmd = e.command ? ` | $ ${e.command}` : '';
      const meta = e.exit_code !== null && e.exit_code !== undefined ? ` [exit=${e.exit_code}]` : '';
      const dur = e.duration_ms != null ? ` (${(e.duration_ms / 1000).toFixed(1)}s)` : '';
      return `[${ts}] [${String(e.level || 'info').toUpperCase()}] [${e.source}] ${e.message}${cmd}${meta}${dur}`;
    });
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      /* ignore clipboard restrictions */
    }
  };

  const creditText = accountData?.credit_remaining
    ? `$${Number(accountData.credit_remaining).toFixed(2)}`
    : accountData?.credits_error
      ? '—'
      : 'Sorgulanmadı';

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      {/* Header (Stitch 05-usage) */}
      <header className="h-14 shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 flex items-center justify-between gap-4">
        <h1 className="text-headline-md text-on-surface">Kullanım ve Günlük</h1>
        <span className="text-body-sm text-on-surface-variant">
          Yerel oturum kayıtları · Gizli anahtarlar ve ajan oturum kimlikleri maskelenmiştir
        </span>
      </header>

      <div className="flex-1 overflow-y-auto px-6 py-5">
        <div className="max-w-5xl mx-auto space-y-5">
          {/* 4 KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-label-md text-on-surface-variant">OpenRouter Hesap Bakiyesi</span>
                <button
                  type="button"
                  onClick={() => onRefreshAccount(accountSource)}
                  disabled={loadingAccount}
                  className="px-2 py-0.5 rounded bg-surface-container-low text-[11px] font-medium text-on-surface hover:bg-surface-container inline-flex items-center gap-1"
                >
                  <RefreshCw className={`w-3 h-3 ${loadingAccount ? 'animate-spin' : ''}`} />
                  Yenile
                </button>
              </div>
              <div className="text-display-lg text-on-surface tabular-nums">{creditText}</div>
              <div className="flex items-center justify-between text-[11px] text-on-surface-variant">
                <span>
                  {accountData?.quota
                    ? `Günlük hak: ${accountData.quota.remaining}/${accountData.quota.limit}`
                    : (accountData?.quota_error || 'Canlı bakiye sorgusu')}
                </span>
                <select
                  value={accountSource}
                  onChange={(e) => setAccountSource(e.target.value)}
                  className="text-[11px] border border-outline-variant rounded px-1 py-0.5 bg-surface"
                >
                  <option value="free">Ücretsiz</option>
                  <option value="paid">Ücretli</option>
                </select>
              </div>
            </div>

            <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-4 space-y-2">
              <div className="text-label-md text-on-surface-variant">Bu Oturum API Çağrıları</div>
              <div className="text-display-lg text-on-surface tabular-nums">{apiCalls.length} çağrı</div>
              <div className="text-body-sm text-on-surface-variant tabular-nums">
                Toplam: {totalApiTokens.toLocaleString('tr-TR')} token
              </div>
            </div>

            <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-4 space-y-2">
              <div className="text-label-md text-on-surface-variant">Yerel CLI Ajan Çağrıları</div>
              <div className="text-display-lg text-on-surface tabular-nums">{agentCalls.length} çağrı</div>
              <div className="text-body-sm text-on-surface-variant tabular-nums">
                Codex CLI: {codexCount} · Antigravity CLI: {agyCount}
              </div>
            </div>

            <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-4 space-y-2">
              <div className="text-label-md text-on-surface-variant">Hata / Yeniden Deneme</div>
              <div className="text-display-lg text-on-surface tabular-nums">{totalErrors}</div>
              <div className="text-body-sm text-on-surface-variant">
                Otomatik model geçişi kapalı
              </div>
            </div>
          </div>

          {/* Tabbed Log & Read-Only Process Console */}
          <section className="rounded-lg bg-surface-container-lowest border border-outline-variant overflow-hidden">
            <div className="p-3.5 border-b border-outline-variant flex items-center justify-between gap-3 flex-wrap">
              <div className="inline-flex rounded bg-surface-container-low p-0.5 flex-wrap">
                <button
                  type="button"
                  onClick={() => switchTab('calls')}
                  className={`px-3.5 py-1.5 rounded-sm text-label-md ${
                    tab === 'calls'
                      ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                      : 'text-on-surface-variant'
                  }`}
                >
                  Model ve Ajan Çağrı Günlüğü
                </button>
                <button
                  type="button"
                  onClick={() => switchTab('routing')}
                  className={`px-3.5 py-1.5 rounded-sm text-label-md ${
                    tab === 'routing'
                      ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                      : 'text-on-surface-variant'
                  }`}
                >
                  Yönlendirme ve Güvenlik Olayları
                </button>
                <button
                  type="button"
                  onClick={() => switchTab('console')}
                  className={`px-3.5 py-1.5 rounded-sm text-label-md inline-flex items-center gap-1.5 ${
                    tab === 'console'
                      ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                      : 'text-on-surface-variant'
                  }`}
                >
                  <Terminal className="w-3.5 h-3.5" />
                  <span>Süreç Konsolu</span>
                  {consoleEntries.length > 0 && (
                    <span className="px-1.5 py-0.2 rounded-full bg-surface-container text-[10px] font-mono tabular-nums">
                      {consoleEntries.length}
                    </span>
                  )}
                </button>
              </div>

              {tab === 'console' && (
                <div className="flex items-center gap-2 flex-wrap">
                  <div className="inline-flex rounded border border-outline-variant bg-surface p-0.5 text-[11px]">
                    {[
                      { id: 'all', label: 'Tümü' },
                      { id: 'commands', label: 'Komutlar' },
                      { id: 'errors', label: 'Uyarı & Hata' },
                    ].map((f) => (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() => setConsoleFilter(f.id)}
                        className={`px-2 py-0.5 rounded-sm ${
                          consoleFilter === f.id
                            ? 'bg-surface-container-lowest text-on-surface font-medium shadow-sm'
                            : 'text-on-surface-variant'
                        }`}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={onRefreshConsole}
                    className="h-7 px-2.5 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1"
                  >
                    <RefreshCw className="w-3 h-3" />
                    <span>Yenile</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleCopyConsole}
                    disabled={filteredConsole.length === 0}
                    className="h-7 px-2.5 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low disabled:opacity-45 inline-flex items-center gap-1"
                  >
                    {copied ? <Check className="w-3 h-3 text-success" /> : <Copy className="w-3 h-3" />}
                    <span>{copied ? 'Kopyalandı' : 'Günlüğü Kopyala'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={onClearConsole}
                    disabled={consoleEntries.length === 0}
                    className="h-7 px-2.5 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface-variant hover:text-error disabled:opacity-45 inline-flex items-center gap-1"
                  >
                    <Trash2 className="w-3 h-3" />
                    <span>Temizle</span>
                  </button>
                </div>
              )}
            </div>

            {tab === 'calls' && (
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-outline-variant text-label-md text-on-surface-variant bg-surface/50">
                      <th className="py-2.5 px-4 font-medium">Saat</th>
                      <th className="py-2.5 px-4 font-medium">Rol / Amaç</th>
                      <th className="py-2.5 px-4 font-medium">Kaynak</th>
                      <th className="py-2.5 px-4 font-medium">Model ve Düşünme</th>
                      <th className="py-2.5 px-4 font-medium">Durum</th>
                      <th className="py-2.5 px-4 font-medium">Token / Kapsam</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-outline-variant text-body-sm">
                    {combinedRows.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="py-10 text-center text-outline">
                          Aktif oturumda henüz model veya CLI ajan çağrısı kaydedilmedi.
                        </td>
                      </tr>
                    ) : (
                      combinedRows.map((row) => (
                        <tr key={row.id} className="hover:bg-surface/60">
                          <td className="py-3 px-4 font-mono text-mono-sm text-outline tabular-nums">{row.time}</td>
                          <td className="py-3 px-4 text-on-surface font-medium">{row.role}</td>
                          <td className="py-3 px-4 text-on-surface">{row.source}</td>
                          <td className="py-3 px-4 font-mono text-mono-sm text-on-surface-variant">{row.model}</td>
                          <td className="py-3 px-4">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                row.status === 'Başarılı'
                                  ? 'bg-success-container text-on-success-container'
                                  : row.status === 'Kota'
                                    ? 'bg-warning-container text-on-warning-container'
                                    : 'bg-error-container text-on-error-container'
                              }`}
                            >
                              {row.status}
                            </span>
                          </td>
                          <td className="py-3 px-4 font-mono text-mono-sm text-on-surface-variant tabular-nums">
                            {row.metric}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            )}

            {tab === 'routing' && (
              <div className="divide-y divide-outline-variant text-body-sm">
                {routingEvents.length === 0 ? (
                  <div className="py-10 text-center text-outline">Yönlendirme veya güvenlik olayı yok.</div>
                ) : (
                  [...routingEvents].reverse().slice(0, 60).map((ev, idx) => (
                    <div key={idx} className="px-4 py-3 flex items-center justify-between gap-3">
                      <div>
                        <span className="font-mono text-[11px] text-primary mr-2">{ev.event}</span>
                        <span className="text-on-surface">{ev.purpose || ev.role_name || ''}</span>
                        {ev.model && <span className="font-mono text-[11px] text-on-surface-variant ml-2">{ev.model}</span>}
                      </div>
                      <span className="font-mono text-[11px] text-outline tabular-nums">
                        {ev.time ? String(ev.time).slice(11, 19) : ''}
                      </span>
                    </div>
                  ))
                )}
              </div>
            )}

            {tab === 'console' && (
              <div className="p-4 space-y-2 bg-surface/60">
                <div className="text-[11px] text-on-surface-variant mb-2">
                  Salt okunur süreç günlüğü — arka planda çalışan CLI komutları, çıkış kodları ve maskelenmiş hata satırları burada canlı izlenir.
                </div>
                {filteredConsole.length === 0 ? (
                  <div className="rounded border border-outline-variant bg-surface-container-lowest py-10 text-center text-body-sm text-outline">
                    Henüz kaydedilmiş süreç konsolu olayı yok.
                  </div>
                ) : (
                  <div className="max-h-[420px] overflow-y-auto rounded-lg border border-outline-variant bg-surface-container-lowest divide-y divide-outline-variant font-mono text-[12px]">
                    {filteredConsole.map((entry) => {
                      const meta = LEVEL_META[entry.level] || LEVEL_META.info;
                      const ts = entry.time ? String(entry.time).slice(11, 19) : '--:--:--';
                      return (
                        <div key={entry.id} className="px-3.5 py-2.5 space-y-1 hover:bg-surface/60">
                          <div className="flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="text-outline tabular-nums">{ts}</span>
                              <span className={`px-1.5 py-0.5 rounded text-[10px] font-semibold font-body ${meta.cls}`}>
                                {meta.label}
                              </span>
                              <span className="text-on-surface-variant">{entry.source}</span>
                            </div>
                            <div className="flex items-center gap-2 text-[11px] text-outline tabular-nums">
                              {entry.exit_code !== null && entry.exit_code !== undefined && (
                                <span className={entry.exit_code === 0 ? 'text-success' : 'text-error'}>
                                  exit={entry.exit_code}
                                </span>
                              )}
                              {entry.duration_ms != null && (
                                <span>{(entry.duration_ms / 1000).toFixed(2)} sn</span>
                              )}
                            </div>
                          </div>
                          <div className="font-body text-body-sm text-on-surface">{entry.message}</div>
                          {entry.command && (
                            <div className="text-[11px] text-on-surface-variant bg-surface-container-low rounded px-2 py-1 break-all">
                              $ {entry.command}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
