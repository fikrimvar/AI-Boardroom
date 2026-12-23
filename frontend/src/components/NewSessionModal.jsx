import React, { useEffect, useState } from 'react';
import { Play, ShieldAlert } from 'lucide-react';
import { isCustomProvider, sourceLabel } from '../api/client';
import ModalShell from './ModalShell';

export default function NewSessionModal({
  open,
  onClose,
  settings,
  onStart,
  starting,
}) {
  const [project, setProject] = useState('');
  const [rounds, setRounds] = useState(settings?.rounds || 2);
  const [mode, setMode] = useState(settings?.routing?.mode || 'free');
  const [allowPaid, setAllowPaid] = useState(false);
  const [allowCustomRemote, setAllowCustomRemote] = useState(false);
  const [scale, setScale] = useState(settings?.discussion_options?.scale || 'individual');
  const [codePolicy, setCodePolicy] = useState(settings?.discussion_options?.code || 'plan_only');
  const [planDetail, setPlanDetail] = useState(settings?.discussion_options?.detail || 'auto');

  useEffect(() => {
    if (!open) return;
    setProject('');
    setAllowPaid(false);
    setAllowCustomRemote(false);
    setRounds(settings?.rounds || 2);
    setMode(settings?.routing?.mode || 'free');
    setScale(settings?.discussion_options?.scale || 'individual');
    setCodePolicy(settings?.discussion_options?.code || 'plan_only');
    setPlanDetail(settings?.discussion_options?.detail || 'auto');
  }, [open, settings]);

  const personas = settings?.personas || [];
  const chair = settings?.chair || {};
  const customProviders = settings?.custom_providers || [];
  const customCliAgents = settings?.custom_cli_agents || [];
  const customByProvider = Object.fromEntries(
    customProviders.map((cp) => [cp.provider || `custom:${cp.id}`, cp])
  );
  const activeApiRoles = [
    ...personas.filter((p) => p.kind !== 'cli_agent'),
    ...(chair.kind !== 'cli_agent' ? [chair] : []),
  ];
  const hasBuiltinApiRoles = activeApiRoles.some((r) => !isCustomProvider(r.provider || 'openrouter'));
  const remoteCustomNames = [
    ...new Set(
      activeApiRoles
        .map((r) => r.provider || '')
        .filter((prov) => isCustomProvider(prov))
        .map((prov) => customByProvider[prov])
        .filter((cp) => cp && !cp.is_local)
        .map((cp) => cp.name || cp.id)
    ),
  ];
  const needsRemoteCustomConsent = remoteCustomNames.length > 0;
  const canSubmit =
    project.trim().length > 0 &&
    (!hasBuiltinApiRoles || mode !== 'paid' || allowPaid) &&
    (!needsRemoteCustomConsent || allowCustomRemote) &&
    !starting;

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    onStart({
      project: project.trim(),
      rounds: Number(rounds),
      mode,
      allow_paid: hasBuiltinApiRoles && mode === 'paid' && allowPaid,
      allow_custom_remote: needsRemoteCustomConsent && allowCustomRemote,
      allow_fallback: false,
      discussion_options: {
        scale,
        code: codePolicy,
        detail: planDetail,
        output_limit: Number(settings?.discussion_options?.output_limit || 0),
      },
    });
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Yeni Müzakere Oturumu"
      subtitle="Konuyu yazın; seçili hibrit kurul turlar halinde tartışıp onayınızla uygulama planı üretsin."
      defaultWidth={640}
      onSubmit={handleSubmit}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            className="h-9 px-4 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low"
          >
            Vazgeç
          </button>
          <button
            type="submit"
            disabled={!canSubmit}
            className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium inline-flex items-center gap-1.5 hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{starting ? 'Başlatılıyor…' : 'Tartışmayı Başlat'}</span>
          </button>
        </>
      }
    >
      <div>
        <label className="block text-label-md text-on-surface mb-1.5">
          Tartışma Konusu / Proje Tanımı
        </label>
        <textarea
          value={project}
          onChange={(e) => setProject(e.target.value)}
          rows={4}
          placeholder="Örnek: Birden fazla cihazda çalışan, çevrimdışı destekli yerel not uygulaması mimarisini ve ilk sürüm kapsamını belirleyelim."
          className="w-full rounded border border-outline-variant bg-surface-container-lowest px-3 py-2 text-body-md text-on-surface focus:outline-none focus:border-primary focus:ring-2 focus:ring-primary/15 resize-y"
          autoFocus
        />
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div>
          <label className="block text-label-md text-on-surface-variant mb-1">Tur Sayısı</label>
          <select
            value={rounds}
            onChange={(e) => setRounds(Number(e.target.value))}
            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
          >
            {[1, 2, 3, 4, 5, 6].map((n) => (
              <option key={n} value={n}>{n} Tur</option>
            ))}
          </select>
        </div>
        <div>
          <label className="block text-label-md text-on-surface-variant mb-1">Proje Ölçeği</label>
          <select
            value={scale}
            onChange={(e) => setScale(e.target.value)}
            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
          >
            <option value="individual">Bireysel</option>
            <option value="small_team">Küçük Ekip</option>
            <option value="organization">Kurumsal</option>
          </select>
        </div>
        <div>
          <label className="block text-label-md text-on-surface-variant mb-1">Kod Politikası</label>
          <select
            value={codePolicy}
            onChange={(e) => setCodePolicy(e.target.value)}
            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
          >
            <option value="plan_only">Yalnızca plan</option>
            <option value="short_example">Gerekirse kısa örnek</option>
          </select>
        </div>
        <div>
          <label className="block text-label-md text-on-surface-variant mb-1">Plan Detayı</label>
          <select
            value={planDetail}
            onChange={(e) => setPlanDetail(e.target.value)}
            className="w-full h-9 rounded border border-outline-variant bg-surface-container-lowest px-2.5 text-body-sm"
          >
            <option value="auto">Otomatik</option>
            <option value="short">Kısa</option>
            <option value="balanced">Dengeli</option>
            <option value="detailed">Ayrıntılı</option>
          </select>
        </div>
      </div>

      <div className="rounded bg-surface border border-outline-variant p-3">
        <div className="text-label-md text-on-surface-variant mb-2">Aktif Kurul Bileşimi</div>
        <div className="flex flex-wrap gap-2">
          {personas.map((p, idx) => (
            <span
              key={idx}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-surface-container-lowest border border-outline-variant text-label-md"
            >
              <span className="font-semibold text-on-surface">{p.name}</span>
              <span className="text-on-surface-variant">{sourceLabel(p, customProviders, customCliAgents)}</span>
              <span className="font-mono text-[11px] text-outline">{p.model}</span>
            </span>
          ))}
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-primary-container border border-primary-border text-label-md text-on-primary-container">
            <span className="font-semibold">Başkan</span>
            <span>{sourceLabel(chair, customProviders, customCliAgents)}</span>
            <span className="font-mono text-[11px]">{chair.model}</span>
          </span>
        </div>
      </div>

      {hasBuiltinApiRoles && (
        <div className="rounded bg-surface border border-outline-variant p-3 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-3">
            <span className="text-label-md text-on-surface">API Kullanım Katmanı</span>
            <div className="inline-flex rounded border border-outline-variant bg-surface-container-lowest p-0.5">
              <button
                type="button"
                onClick={() => setMode('free')}
                className={`px-3 py-1 rounded-sm text-label-md ${
                  mode === 'free' ? 'bg-primary text-on-primary' : 'text-on-surface-variant'
                }`}
              >
                Ücretsiz
              </button>
              <button
                type="button"
                onClick={() => setMode('paid')}
                className={`px-3 py-1 rounded-sm text-label-md ${
                  mode === 'paid' ? 'bg-primary text-on-primary' : 'text-on-surface-variant'
                }`}
              >
                Ücretli
              </button>
            </div>
          </div>
          {mode === 'paid' && (
            <label className="flex items-start gap-2 text-body-sm text-on-warning-container bg-warning-container border border-warning-border rounded p-2.5 cursor-pointer">
              <input
                type="checkbox"
                checked={allowPaid}
                onChange={(e) => setAllowPaid(e.target.checked)}
                className="mt-0.5 rounded border-outline text-primary focus:ring-primary"
              />
              <span className="flex items-center gap-1.5">
                <ShieldAlert className="w-4 h-4 shrink-0 text-warning" />
                Bu oturumda OpenRouter ücretli API çağrılarına açık onay veriyorum.
              </span>
            </label>
          )}
        </div>
      )}

      {needsRemoteCustomConsent && (
        <label className="flex items-start gap-2 text-body-sm text-on-warning-container bg-warning-container border border-warning-border rounded p-3 cursor-pointer">
          <input
            type="checkbox"
            checked={allowCustomRemote}
            onChange={(e) => setAllowCustomRemote(e.target.checked)}
            className="mt-0.5 rounded border-outline text-primary focus:ring-primary"
          />
          <span className="flex items-center gap-1.5">
            <ShieldAlert className="w-4 h-4 shrink-0 text-warning" />
            <span>
              Uzak özel sağlayıcı kullanılıyor (<strong>{remoteCustomNames.join(', ')}</strong>) ve ücretlendirme
              politikası bilinmiyor. Bu oturumda uzak sağlayıcı çağrılarına açık onay veriyorum.
            </span>
          </span>
        </label>
      )}
    </ModalShell>
  );
}
