import React, { useMemo, useState } from 'react';
import {
  Download,
  RefreshCw,
  TerminalSquare,
  CheckCircle2,
  AlertCircle,
  FileText,
} from 'lucide-react';
import { renderSafeMarkdown, splitPlanSections } from '../utils/markdown';
import { sourceLabel } from '../api/client';

const TAG_STYLES = {
  Kullan: 'bg-primary-container text-primary',
  Yap: 'bg-success-container text-success',
  Yapma: 'bg-error-container text-error',
  Doğrula: 'bg-warning-container text-warning',
  Özet: 'bg-surface-container-low text-on-surface-variant',
  Plan: 'bg-primary-container text-primary',
};

export default function PlanPage({
  statusSnap,
  selectedHistoryDetail,
  planViewSource,
  onSavePlan,
  onRevisePlan,
  onOpenHandoff,
  onBackToDiscussion,
}) {
  const [reviseOpen, setReviseOpen] = useState(false);
  const [revisionNote, setRevisionNote] = useState('');
  const [saveMenuOpen, setSaveMenuOpen] = useState(false);

  const activeState = statusSnap?.state?.summary ? statusSnap.state : null;
  const historyState = selectedHistoryDetail?.state?.summary ? selectedHistoryDetail.state : null;
  const useHistory = planViewSource === 'history' && historyState !== null;
  const viewState = useHistory ? historyState : (activeState || historyState);
  const sessionId = useHistory
    ? selectedHistoryDetail.session_id
    : (activeState ? statusSnap.session_id : selectedHistoryDetail?.session_id);
  const summary = viewState?.summary || '';
  const sections = useMemo(() => splitPlanSections(summary), [summary]);

  if (!viewState || !summary) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center p-8 text-center">
        <div className="w-12 h-12 rounded-lg bg-surface-container-low text-on-surface-variant flex items-center justify-center mb-4">
          <FileText className="w-6 h-6" />
        </div>
        <h2 className="text-headline-lg text-on-surface mb-2">Henüz tamamlanmış bir uygulama planı yok</h2>
        <p className="text-body-md text-on-surface-variant max-w-md mb-5">
          Tartışma turları tamamlandıktan sonra <strong>Planı Hazırla</strong> onayını verdiğinizde nihai plan burada görünecektir.
        </p>
        <button
          type="button"
          onClick={onBackToDiscussion}
          className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700"
        >
          Tartışmaya Dön
        </button>
      </div>
    );
  }

  const diag = viewState.plan_review_diagnostics || {};
  const checks = Object.entries(diag.checks || {});
  const matchedChecks = checks.filter(([, v]) => v?.result === 'matched' || v?.status === 'KARSILANDI' || v?.status === 'KARŞILANDI');
  const openChecks = checks.filter(([, v]) => v?.result === 'decision_pending' || v?.status === 'ACIK' || v?.status === 'AÇIK');
  const chair = viewState.chair || { provider: viewState.summary_provider, model: viewState.summary_model };

  const handleReviseSubmit = (e) => {
    e.preventDefault();
    onRevisePlan({ session_id: sessionId, revision_note: revisionNote.trim() });
    setRevisionNote('');
    setReviseOpen(false);
  };

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      {/* Top Plan Header (Stitch 02-plan) */}
      <header className="shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 py-3.5 flex items-center justify-between gap-4 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5 flex-wrap">
            <h1 className="text-headline-md text-on-surface truncate max-w-xl">
              {viewState.project || 'Uygulama Planı'}
            </h1>
            <span className="px-2 py-0.5 rounded bg-surface-container-low border border-outline-variant font-mono text-mono-md text-on-surface-variant">
              Plan v{viewState.plan_version || 1}
            </span>
          </div>
          <div className="flex items-center gap-2 mt-1.5 flex-wrap">
            <span className="px-2 py-0.5 rounded bg-surface-container-low font-mono text-[11px] text-on-surface-variant">
              Başkan · {sourceLabel(chair)} · {chair.model || '—'}
              {chair.reasoning_effort ? ` · ${chair.reasoning_effort}` : ''}
            </span>
            {checks.length > 0 && (
              <span className="px-2.5 py-0.5 rounded-full bg-warning-container text-on-warning-container text-label-md">
                • Plan Kontrolü: {matchedChecks.length}/{checks.length} doğrulandı
                {openChecks.length ? ` · ${openChecks.length} açık karar` : ''}
              </span>
            )}
          </div>
        </div>

        {/* 3 Post-Plan Decision Buttons */}
        <div className="flex items-center gap-2 relative">
          <div className="relative">
            <button
              type="button"
              onClick={() => setSaveMenuOpen((v) => !v)}
              className="h-9 px-3.5 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
            >
              <Download className="w-4 h-4" />
              <span>Planı Kaydet</span>
            </button>
            {saveMenuOpen && (
              <div className="absolute right-0 mt-1.5 w-44 rounded-lg bg-surface-container-lowest border border-outline-variant shadow-lg py-1 z-20">
                {[
                  { fmt: 'md', label: 'Markdown (.md)' },
                  { fmt: 'html', label: 'Okunabilir Rapor (.html)' },
                  { fmt: 'json', label: 'Tam Kayıt (.json)' },
                ].map((opt) => (
                  <button
                    key={opt.fmt}
                    type="button"
                    onClick={() => {
                      setSaveMenuOpen(false);
                      onSavePlan(sessionId, opt.fmt);
                    }}
                    className="w-full text-left px-3 py-2 text-body-sm text-on-surface hover:bg-surface-container-low"
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => setReviseOpen((v) => !v)}
            className="h-9 px-3.5 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
          >
            <RefreshCw className="w-4 h-4" />
            <span>Planı Revize Et</span>
          </button>

          <button
            type="button"
            onClick={() => onOpenHandoff(sessionId, viewState)}
            className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 inline-flex items-center gap-1.5"
          >
            <TerminalSquare className="w-4 h-4" />
            <span>Kodlama Ajanına Devret</span>
          </button>
        </div>
      </header>

      {/* Inline Revision Box */}
      {reviseOpen && (
        <form onSubmit={handleReviseSubmit} className="bg-primary-container/50 border-b border-primary-border px-6 py-3 flex items-center gap-3">
          <input
            type="text"
            value={revisionNote}
            onChange={(e) => setRevisionNote(e.target.value)}
            placeholder="Revizyon notunuzu veya düzeltilmesini istediğiniz maddeleri yazın..."
            className="flex-1 h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-md focus:outline-none focus:border-primary"
            autoFocus
          />
          <button
            type="submit"
            className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700"
          >
            Revizyon Turu Başlat
          </button>
          <button
            type="button"
            onClick={() => setReviseOpen(false)}
            className="h-9 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg"
          >
            İptal
          </button>
        </form>
      )}

      {/* Body: Document Cards + Right Plan Control Card */}
      <div className="flex-1 overflow-y-auto px-6 py-5">
        <div className="max-w-6xl mx-auto grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-6 items-start">
          {/* Document sections */}
          <div className="space-y-4">
            {sections.map((sec, i) => (
              <section
                key={i}
                className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5"
              >
                <div className="flex items-center gap-2.5 mb-3">
                  <span className={`px-2 py-0.5 rounded text-label-md font-semibold ${TAG_STYLES[sec.tag] || TAG_STYLES.Plan}`}>
                    {sec.tag}
                  </span>
                  <h2 className="text-headline-md text-on-surface">{sec.title}</h2>
                </div>
                <div
                  className="boardroom-md text-body-md"
                  dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(sec.body) }}
                />
              </section>
            ))}
          </div>

          {/* Right Card: Plan Kontrolü ve Açık Kararlar */}
          <aside className="rounded-lg bg-surface-container-lowest border border-outline-variant p-4 space-y-4 sticky top-0">
            <h3 className="text-title-sm text-on-surface">Plan Kontrolü ve Açık Kararlar</h3>

            <div>
              <div className="text-label-md text-on-surface-variant mb-2">Karşılanan Müdahaleler</div>
              {matchedChecks.length === 0 ? (
                <div className="text-body-sm text-outline">Doğrulanmış kontrol maddesi bulunmadı.</div>
              ) : (
                <div className="space-y-2">
                  {matchedChecks.map(([code, item]) => (
                    <div key={code} className="rounded bg-surface border border-outline-variant p-3">
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <span className="text-label-lg font-semibold text-on-surface">{code}</span>
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-success-container text-on-success-container text-[11px] font-medium">
                          <CheckCircle2 className="w-3 h-3" />
                          Doğrulandı
                        </span>
                      </div>
                      <p className="text-body-sm text-on-surface-variant">{item.detail || item.location}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div>
              <div className="text-label-md text-on-surface-variant mb-2">Kullanıcı Kararı Bekleyenler</div>
              {openChecks.length === 0 ? (
                <div className="text-body-sm text-outline">Açık kullanıcı kararı yok.</div>
              ) : (
                <div className="space-y-2">
                  {openChecks.map(([code, item]) => (
                    <div key={code} className="rounded bg-warning-container border border-warning-border p-3">
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <span className="text-label-lg font-semibold text-on-warning-container">{code}</span>
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-surface-container-lowest text-on-warning-container text-[11px] font-medium">
                          <AlertCircle className="w-3 h-3" />
                          Açık Karar
                        </span>
                      </div>
                      <p className="text-body-sm text-on-surface">{item.detail}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}
