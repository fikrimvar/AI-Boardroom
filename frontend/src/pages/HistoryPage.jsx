import React, { useEffect, useState } from 'react';
import { Search, Play, FileText, Download, Trash2 } from 'lucide-react';
import { apiRequest, sourceLabel, statusBadgeMeta } from '../api/client';
import { renderSafeMarkdown } from '../utils/markdown';

export default function HistoryPage({
  sessions,
  onRefreshSessions,
  onResumeSession,
  onOpenPlanFromHistory,
  onExportSession,
  onDeleteSession,
  busy,
}) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const filtered = sessions.filter((s) => {
    const q = query.trim().toLowerCase();
    if (q && !String(s.topic || '').toLowerCase().includes(q) && !s.session_id.toLowerCase().includes(q)) {
      return false;
    }
    if (filter === 'completed') return s.status === 'completed';
    if (filter === 'incomplete') return s.status !== 'completed';
    if (filter === 'revision') return Boolean(s.revised_from);
    return true;
  });

  useEffect(() => {
    if (!selectedId && filtered.length > 0) {
      setSelectedId(filtered[0].session_id);
    }
  }, [sessions]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let alive = true;
    setLoadingDetail(true);
    apiRequest(`/api/sessions/${encodeURIComponent(selectedId)}`)
      .then((data) => {
        if (alive) setDetail(data);
      })
      .catch(() => {
        if (alive) setDetail(null);
      })
      .finally(() => {
        if (alive) setLoadingDetail(false);
      });
    return () => {
      alive = false;
    };
  }, [selectedId]);

  const handleDelete = async (sid) => {
    if (!window.confirm('Bu oturum kaydını kalıcı olarak silmek istediğinize emin misiniz?')) return;
    await onDeleteSession(sid);
    if (selectedId === sid) {
      setSelectedId(null);
      setDetail(null);
    }
    onRefreshSessions();
  };

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      {/* Header with search and segmented filters (Stitch 04-history) */}
      <header className="min-h-[56px] shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 py-2.5 flex items-center justify-between gap-3 flex-wrap">
        <h1 className="text-headline-md text-on-surface">Oturum Geçmişi</h1>
        <div className="flex items-center gap-3 flex-wrap">
          <div className="relative">
            <Search className="w-4 h-4 text-outline absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Oturum veya karar ara..."
              className="h-9 w-56 sm:w-64 rounded border border-outline-variant bg-surface-container-lowest pl-9 pr-3 text-body-sm focus:outline-none focus:border-primary"
            />
          </div>
          <div className="inline-flex rounded border border-outline-variant bg-surface-container-low p-0.5 flex-wrap">
            {[
              { id: 'all', label: 'Tümü' },
              { id: 'completed', label: 'Tamamlandı' },
              { id: 'incomplete', label: 'Yarım Kaldı' },
              { id: 'revision', label: 'Revizyon' },
            ].map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setFilter(tab.id)}
                className={`px-3 py-1 rounded-sm text-label-md ${
                  filter === tab.id
                    ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                    : 'text-on-surface-variant'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* Master-detail split */}
      <div className="flex-1 flex flex-col lg:flex-row min-h-0 overflow-hidden">
        {/* Left List */}
        <div className="w-full lg:w-[380px] max-h-[38vh] lg:max-h-none shrink-0 border-b lg:border-b-0 lg:border-r border-outline-variant overflow-y-auto p-4 space-y-2.5 bg-surface">
          {filtered.length === 0 ? (
            <div className="text-body-sm text-outline text-center py-10">Eşleşen oturum kaydı bulunamadı.</div>
          ) : (
            filtered.map((item) => {
              const active = item.session_id === selectedId;
              const badge = statusBadgeMeta(item.status);
              return (
                <div
                  key={item.session_id}
                  onClick={() => setSelectedId(item.session_id)}
                  className={`rounded-lg p-3.5 cursor-pointer border transition-colors bg-surface-container-lowest ${
                    active ? 'border-primary ring-1 ring-primary/20' : 'border-outline-variant hover:border-outline'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2 mb-2">
                    <div className="text-title-sm text-on-surface line-clamp-2">{item.topic || item.session_id}</div>
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium shrink-0 ${badge.cls}`}>
                      {badge.label}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-mono text-[11px] text-outline flex-wrap">
                      <span>{item.completed_rounds}/{item.rounds} tur</span>
                      <span className="px-1.5 py-0.5 rounded bg-surface-container-low text-on-surface-variant">
                        v{item.plan_version || 1}{item.revised_from ? ' · Revizyon' : ''}
                      </span>
                    </div>
                    {item.resumable && !busy && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onResumeSession(item.session_id);
                        }}
                        className="h-7 px-2.5 rounded bg-primary text-on-primary text-label-md font-medium hover:bg-blue-700"
                      >
                        Devam Et
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Right Detail Pane */}
        <div className="flex-1 overflow-y-auto p-6">
          {!selectedId || !detail ? (
            <div className="text-body-md text-outline py-16 text-center">
              {loadingDetail ? 'Oturum kaydı yükleniyor…' : 'İncelemek için soldan bir oturum seçin.'}
            </div>
          ) : (
            <div className="max-w-3xl space-y-4">
              <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5">
                <h2 className="text-headline-md text-on-surface">{detail.state?.project || selectedId}</h2>
                <div className="text-body-sm text-on-surface-variant mt-1">
                  Plan v{detail.state?.plan_version || 1} · {detail.state?.completed_rounds || 0}/{detail.state?.rounds || 0} tur tamamlandı
                </div>
                <div className="flex items-center gap-2 mt-4 flex-wrap">
                  {detail.resumable && !busy && (
                    <button
                      type="button"
                      onClick={() => onResumeSession(selectedId)}
                      className="h-8 px-3.5 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 inline-flex items-center gap-1.5"
                    >
                      <Play className="w-3.5 h-3.5" />
                      <span>Kaldığı Yerden Devam Et</span>
                    </button>
                  )}
                  {detail.state?.summary && (
                    <button
                      type="button"
                      onClick={() => onOpenPlanFromHistory(detail)}
                      className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
                    >
                      <FileText className="w-3.5 h-3.5" />
                      <span>Planı Aç</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onExportSession(selectedId, 'md')}
                    className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>Markdown Dışa Aktar</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onExportSession(selectedId, 'html')}
                    className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low"
                  >
                    HTML Rapor
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(selectedId)}
                    className="h-8 px-3 rounded bg-error-container text-on-error-container text-label-lg hover:opacity-90 inline-flex items-center gap-1"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>Sil</span>
                  </button>
                </div>
              </div>

              <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5">
                <div className="text-title-sm text-on-surface mb-3">Kurul Bileşimi</div>
                <div className="flex flex-wrap gap-2">
                  {(detail.state?.participants || []).map((p, idx) => (
                    <span
                      key={idx}
                      className="px-2.5 py-1 rounded bg-surface border border-outline-variant text-label-md inline-flex items-center gap-1.5"
                    >
                      <span className="font-semibold text-on-surface">{p.name}</span>
                      <span className="font-mono text-[11px] text-on-surface-variant">{sourceLabel(p)}</span>
                    </span>
                  ))}
                  {detail.state?.chair && (
                    <span className="px-2.5 py-1 rounded bg-primary-container border border-primary-border text-label-md text-on-primary-container inline-flex items-center gap-1.5">
                      <span className="font-semibold">Başkan</span>
                      <span className="font-mono text-[11px]">{sourceLabel(detail.state.chair)}</span>
                    </span>
                  )}
                </div>
              </div>

              <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-5">
                <div className="text-title-sm text-on-surface mb-3">Oturum Özeti ve Plan Önizlemesi</div>
                {detail.state?.summary ? (
                  <div
                    className="boardroom-md text-body-md"
                    dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(detail.state.summary.slice(0, 3000)) }}
                  />
                ) : (
                  <p className="text-body-sm text-on-surface-variant">
                    Bu oturumda henüz nihai plan üretilmedi ({(detail.state?.transcript || []).length} kayıtlı mesaj var).
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
