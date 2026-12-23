import React, { useEffect, useState } from 'react';
import { FolderOpen } from 'lucide-react';
import { apiRequest } from '../api/client';
import ModalShell from './ModalShell';

export default function CodingHandoffModal({
  open,
  onClose,
  handoffPreview,
  cliAgents,
  onLaunch,
  launching,
}) {
  const [agent, setAgent] = useState('codex');
  const [model, setModel] = useState('');
  const [effort, setEffort] = useState('high');
  const [workspacePath, setWorkspacePath] = useState('');
  const [confirmed, setConfirmed] = useState(false);

  const options = cliAgents?.[agent]?.options || [];
  const models = [...new Set(options.map((o) => o.model).filter(Boolean))];
  const efforts = [
    ...new Set(
      options
        .filter((o) => !model || o.model === model)
        .map((o) => o.effort)
        .filter(Boolean)
    ),
  ];

  useEffect(() => {
    if (!open) return;
    setConfirmed(false);
    const firstModel = models[0] || (agent === 'codex' ? 'gpt-6.2-sol' : 'gemini-4-neon-high');
    if (!model || !models.includes(model)) {
      setModel(firstModel);
    }
  }, [open, agent, cliAgents]);

  useEffect(() => {
    if (efforts.length && !efforts.includes(effort)) {
      setEffort(efforts[0]);
    }
  }, [model, agent, cliAgents]);

  const handleBrowse = async () => {
    try {
      const res = await apiRequest('/api/pick-directory', {
        method: 'POST',
        body: { initial: workspacePath },
      });
      if (res?.path) setWorkspacePath(res.path);
    } catch {
      /* user can type path manually */
    }
  };

  const canLaunch = confirmed && model.trim() && effort.trim() && workspacePath.trim() && !launching;

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!canLaunch) return;
    onLaunch({
      target_agent: agent,
      model: model.trim(),
      reasoning_effort: effort.trim(),
      workspace_path: workspacePath.trim(),
      confirmed_by_user: true,
    });
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Planı Kodlama Ajanına Devret (Açık Onay Gerekli)"
      subtitle="Onaylanan uygulama planını seçilen yerel kodlama ajanına aktarır."
      defaultWidth={560}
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
            disabled={!canLaunch}
            className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 disabled:opacity-45 disabled:cursor-not-allowed transition-colors"
          >
            {launching ? 'Başlatılıyor…' : 'Kodlamayı Başlat'}
          </button>
        </>
      }
    >
      <div className="rounded bg-surface border border-outline-variant px-3.5 py-2.5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <span className="px-2 py-0.5 rounded bg-primary-container text-primary font-mono text-mono-md shrink-0">
            Plan v{handoffPreview?.plan_version || 1}
          </span>
          <span className="text-body-sm font-medium text-on-surface truncate">
            {handoffPreview?.project || 'Onaylı Uygulama Planı'}
          </span>
        </div>
        {handoffPreview?.plan_digest && (
          <span className="font-mono text-[11px] text-on-surface-variant shrink-0">
            Doğrulama: sha256:{handoffPreview.plan_digest.slice(0, 8)}…
          </span>
        )}
      </div>

      <div>
        <label className="block text-label-md text-on-surface mb-1.5">Kodlama Ajanı</label>
        <select
          value={agent}
          onChange={(e) => setAgent(e.target.value)}
          className="w-full h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-md text-on-surface focus:outline-none focus:border-primary"
        >
          <option value="codex">Codex CLI</option>
          <option value="antigravity">Antigravity CLI</option>
        </select>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label className="block text-label-md text-on-surface mb-1.5">Model</label>
          {models.length > 0 ? (
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono text-on-surface focus:outline-none focus:border-primary"
            >
              {!models.includes(model) && model && <option value={model}>{model}</option>}
              {models.map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
          ) : (
            <input
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono"
              placeholder="Model kimliği"
            />
          )}
        </div>
        <div>
          <label className="block text-label-md text-on-surface mb-1.5">Düşünme Seviyesi</label>
          {efforts.length > 0 ? (
            <select
              value={effort}
              onChange={(e) => setEffort(e.target.value)}
              className="w-full h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm text-on-surface focus:outline-none focus:border-primary"
            >
              {!efforts.includes(effort) && effort && <option value={effort}>{effort}</option>}
              {efforts.map((ef) => (
                <option key={ef} value={ef}>{ef}</option>
              ))}
            </select>
          ) : (
            <input
              value={effort}
              onChange={(e) => setEffort(e.target.value)}
              className="w-full h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm"
              placeholder="high"
            />
          )}
        </div>
      </div>

      <div>
        <label className="block text-label-md text-on-surface mb-1.5">Hedef Çalışma Klasörü</label>
        <div className="flex gap-2">
          <input
            type="text"
            value={workspacePath}
            onChange={(e) => setWorkspacePath(e.target.value)}
            placeholder="Proje klasör yolunu seçin veya yazın"
            className="flex-1 h-10 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-sm font-mono text-on-surface focus:outline-none focus:border-primary"
          />
          <button
            type="button"
            onClick={handleBrowse}
            className="h-10 px-3.5 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5 shrink-0"
          >
            <FolderOpen className="w-4 h-4" />
            <span>Klasör Seç</span>
          </button>
        </div>
      </div>

      <label className="flex items-start gap-3 rounded bg-warning-container border border-warning-border px-3.5 py-3 cursor-pointer">
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(e) => setConfirmed(e.target.checked)}
          className="mt-0.5 w-4 h-4 rounded-full border-outline text-primary focus:ring-primary"
        />
        <span className="text-body-sm text-on-surface leading-snug">
          Bu planın seçilen çalışma klasöründe dosya yazma/kodlama yetkisiyle başlatılmasını onaylıyorum.
        </span>
      </label>
    </ModalShell>
  );
}
