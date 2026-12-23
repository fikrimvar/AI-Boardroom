import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  PanelRight,
  Send,
  HelpCircle,
  AlertTriangle,
  MessageSquare,
  Play,
  Square,
  RotateCcw,
  Sparkles,
  CheckCircle2,
  XCircle,
} from 'lucide-react';
import { renderSafeMarkdown } from '../utils/markdown';
import { sourceLabel, statusBadgeMeta } from '../api/client';

const ROLE_BORDER_COLORS = [
  'border-l-role-architect',
  'border-l-role-critic',
  'border-l-role-security',
  'border-l-primary',
];

function formatElapsed(sec) {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export default function DiscussionPage({
  statusSnap,
  activityEvents,
  activeAttempt,
  recoveryCandidate,
  onDismissRecovery,
  onResumeSession,
  onOpenNewSession,
  onSendMessage,
  onContinueRound,
  onOpenExtraRound,
  onApprovePlan,
  onStop,
  onSkipModel,
  onCancelDecision,
  onOpenPlan,
}) {
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [drawerWidth, setDrawerWidth] = useState(() => {
    try {
      const saved = Number(localStorage.getItem('ai_boardroom_drawer_width'));
      return saved >= 250 && saved <= 520 ? saved : 320;
    } catch {
      return 320;
    }
  });
  const [drawerTab, setDrawerTab] = useState('activity');
  const [msgKind, setMsgKind] = useState('message');
  const [msgText, setMsgText] = useState('');
  const [sending, setSending] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const feedEndRef = useRef(null);

  const state = statusSnap?.state || null;
  const transcript = state?.transcript || [];
  const participants = state?.participants || [];
  const sessionStatus = state?.status || '';
  const isPaused = Boolean(statusSnap?.is_paused);
  const isActive = Boolean(statusSnap?.active);
  const isStopping = Boolean(statusSnap?.is_stopping);
  const badge = statusBadgeMeta(sessionStatus);

  const participantMap = useMemo(() => {
    const map = {};
    participants.forEach((p, idx) => {
      map[p.name] = { ...p, colorIdx: idx % ROLE_BORDER_COLORS.length };
    });
    return map;
  }, [participants]);

  useEffect(() => {
    feedEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [transcript.length]);

  useEffect(() => {
    if (!activeAttempt?.startedAt) {
      setElapsed(0);
      return;
    }
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - activeAttempt.startedAt) / 1000)));
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [activeAttempt]);

  const canSend = Boolean(
    isActive && !isStopping && state && (sessionStatus === 'running' || isPaused) && sessionStatus !== 'summarizing'
  );
  const canContinue = Boolean(isActive && isPaused && (sessionStatus === 'paused' || sessionStatus === 'round_incomplete'));
  const canApprovePlan = Boolean(isActive && isPaused && sessionStatus === 'awaiting_plan');
  const canExtraRound = Boolean(isActive && isPaused && sessionStatus === 'awaiting_plan');
  const canStop = Boolean(isActive && !isStopping);

  const handleSend = async (e) => {
    e.preventDefault();
    if (!msgText.trim() || !canSend || sending) return;
    setSending(true);
    try {
      await onSendMessage({ text: msgText.trim(), kind: msgKind });
      setMsgText('');
    } finally {
      setSending(false);
    }
  };

  const questions = state?.questions || [];
  const decisions = state?.decisions || [];
  const objections = state?.objections || [];

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
      {/* Top Context Header (Stitch 01-discussion) */}
      <header className="h-14 shrink-0 bg-surface-container-lowest border-b border-outline-variant px-6 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 min-w-0">
          <h1 className="text-headline-md text-on-surface truncate">
            {state?.project || 'Müzakere Oturumu'}
          </h1>
          {state && (
            <>
              <span className="px-2 py-0.5 rounded bg-surface-container-low border border-outline-variant font-mono text-mono-md text-on-surface-variant shrink-0 tabular-nums">
                Tur {Math.min((state.completed_rounds || 0) + (isActive && !isPaused ? 1 : 0), state.rounds || 1) || 1} / {state.rounds || 1}
              </span>
              <span className={`px-2.5 py-0.5 rounded-full text-label-md inline-flex items-center gap-1.5 shrink-0 ${badge.cls}`}>
                <span className={`w-1.5 h-1.5 rounded-full ${badge.dot}`} />
                {badge.label}
              </span>
            </>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {sessionStatus === 'completed' && state?.summary && (
            <button
              type="button"
              onClick={onOpenPlan}
              className="h-8 px-3 rounded bg-primary-container text-primary text-label-lg font-medium hover:opacity-90"
            >
              Uygulama Planını Aç
            </button>
          )}
          <button
            type="button"
            onClick={() => setDrawerOpen((v) => !v)}
            className={`h-8 px-3 rounded border text-label-lg inline-flex items-center gap-1.5 transition-colors ${
              drawerOpen
                ? 'bg-surface-container-low border-outline-variant text-on-surface'
                : 'bg-surface-container-lowest border-outline-variant text-on-surface-variant hover:text-on-surface'
            }`}
          >
            <PanelRight className="w-4 h-4" />
            <span>Canlı Aktivite</span>
          </button>
        </div>
      </header>

      {/* Startup Recovery Banner */}
      {!state && recoveryCandidate && (
        <div className="bg-primary-container/70 border-b border-primary-border px-6 py-3 flex items-center justify-between gap-4">
          <div className="min-w-0">
            <div className="text-title-sm text-on-primary-container">
              Yarım kalan oturum · {recoveryCandidate.completed_rounds}/{recoveryCandidate.rounds} tur tamamlandı
            </div>
            <div className="text-body-sm text-on-surface-variant truncate">{recoveryCandidate.topic}</div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => onResumeSession(recoveryCandidate.session_id)}
              className="h-8 px-3 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700"
            >
              Kaldığı Yerden Devam Et
            </button>
            <button
              type="button"
              onClick={onDismissRecovery}
              className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface"
            >
              Gizle
            </button>
          </div>
        </div>
      )}

      {/* Body: Center Feed + Collapsible Right Drawer */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* Center Column */}
        <div className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
          <div className="flex-1 overflow-y-auto px-6 py-5">
            {!state ? (
              <div className="h-full flex flex-col items-center justify-center text-center max-w-md mx-auto">
                <div className="w-12 h-12 rounded-lg bg-primary-container text-primary flex items-center justify-center mb-4">
                  <MessageSquare className="w-6 h-6" />
                </div>
                <h2 className="text-headline-lg text-on-surface mb-2">Yeni bir müzakere başlatın</h2>
                <p className="text-body-md text-on-surface-variant mb-5">
                  OpenRouter API modelleri, Codex CLI ve Antigravity CLI ajanlarını aynı kurulda bir araya getirerek fikrinizden onaylı uygulama planına ulaşın.
                </p>
                <button
                  type="button"
                  onClick={onOpenNewSession}
                  className="h-10 px-5 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 inline-flex items-center gap-2"
                >
                  <Play className="w-4 h-4" />
                  <span>Yeni Oturum Başlat</span>
                </button>
              </div>
            ) : (
              <div className="max-w-4xl mx-auto space-y-4">
                {transcript.map((entry, idx) => {
                  const isUser = entry.speaker === 'Sen';
                  if (isUser) {
                    const kindText = entry.user_question_id
                      ? 'Kullanıcı · Soru'
                      : entry.user_objection_id
                        ? 'Kullanıcı · İtiraz'
                        : 'Kullanıcı · Mesaj';
                    return (
                      <div
                        key={entry.message_id || idx}
                        className="rounded-lg bg-primary-container/60 border border-primary-border px-5 py-4"
                      >
                        <div className="flex items-center justify-between gap-2 mb-1.5">
                          <span className="inline-flex items-center gap-1.5 text-label-lg font-semibold text-primary">
                            {entry.user_question_id ? (
                              <HelpCircle className="w-4 h-4" />
                            ) : entry.user_objection_id ? (
                              <AlertTriangle className="w-4 h-4 text-warning" />
                            ) : (
                              <MessageSquare className="w-4 h-4" />
                            )}
                            <span>{kindText}</span>
                          </span>
                          <span className="font-mono text-[11px] text-on-primary-container/70">
                            {entry.user_question_id || entry.user_objection_id || `Tur ${entry.round}`}
                          </span>
                        </div>
                        <p className="text-body-md text-on-surface whitespace-pre-wrap">{entry.text}</p>
                      </div>
                    );
                  }

                  const pInfo = participantMap[entry.speaker];
                  const borderCls = ROLE_BORDER_COLORS[pInfo?.colorIdx ?? (idx % ROLE_BORDER_COLORS.length)];
                  const src = sourceLabel(pInfo);
                  const modelTag = pInfo?.model
                    ? `${pInfo.model}${pInfo.reasoning_effort ? ` · ${pInfo.reasoning_effort}` : ''}`
                    : entry.model || '';
                  return (
                    <article
                      key={entry.message_id || idx}
                      className={`rounded-lg bg-surface-container-lowest border border-outline-variant border-l-[3px] ${borderCls} px-5 py-4`}
                    >
                      <div className="flex items-center justify-between gap-2 mb-2.5 flex-wrap">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-title-sm text-on-surface">{entry.speaker}</span>
                          <span className="px-2 py-0.5 rounded bg-surface-container-low border border-outline-variant font-mono text-[11px] text-on-surface-variant">
                            {src}
                          </span>
                          {modelTag && (
                            <span className="font-mono text-mono-sm text-outline">{modelTag}</span>
                          )}
                        </div>
                        <span className="font-mono text-mono-sm text-outline tabular-nums">
                          Tur {entry.round}
                        </span>
                      </div>
                      <div
                        className="boardroom-md text-body-md"
                        dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(entry.text) }}
                      />
                    </article>
                  );
                })}
                {transcript.length === 0 && (
                  <div className="rounded-lg bg-surface-container-lowest border border-outline-variant p-6 text-center text-body-md text-on-surface-variant">
                    Kurul ilk tur yanıtlarını hazırlıyor… Sağdaki Canlı Aktivite panelinden ilerlemeyi izleyebilirsiniz.
                  </div>
                )}
                <div ref={feedEndRef} />
              </div>
            )}
          </div>

          {/* Bottom Sticky Composer & Action Bar */}
          {state && (
            <div className="shrink-0 bg-surface-container-lowest border-t border-outline-variant px-6 py-3">
              <div className="max-w-4xl mx-auto space-y-2.5">
                <form onSubmit={handleSend} className="flex items-center gap-2">
                  <div className="inline-flex rounded border border-outline-variant bg-surface-container-low p-0.5 shrink-0">
                    {[
                      { id: 'message', label: 'Mesaj' },
                      { id: 'question', label: 'Soru' },
                      { id: 'objection', label: 'İtiraz' },
                    ].map((tab) => (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => setMsgKind(tab.id)}
                        className={`px-2.5 py-1 rounded-sm text-label-md transition-colors ${
                          msgKind === tab.id
                            ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                            : 'text-on-surface-variant hover:text-on-surface'
                        }`}
                      >
                        {tab.label}
                      </button>
                    ))}
                  </div>
                  <input
                    type="text"
                    value={msgText}
                    onChange={(e) => setMsgText(e.target.value)}
                    disabled={!canSend}
                    placeholder={
                      canSend
                        ? 'Kurula bir mesaj, soru veya itiraz yazın...'
                        : 'Müdahale için aktif bir müzakere oturumu gerekir.'
                    }
                    className="flex-1 h-9 rounded border border-outline-variant bg-surface-container-lowest px-3 text-body-md text-on-surface focus:outline-none focus:border-primary disabled:bg-surface-container-low disabled:text-outline"
                  />
                  <button
                    type="submit"
                    disabled={!canSend || !msgText.trim() || sending}
                    className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium inline-flex items-center gap-1.5 hover:bg-blue-700 disabled:opacity-45 disabled:cursor-not-allowed"
                  >
                    <Send className="w-3.5 h-3.5" />
                    <span>Gönder</span>
                  </button>
                </form>

                <div className="flex items-center justify-between gap-3 flex-wrap">
                  <span className="text-body-sm text-on-surface-variant">
                    İnsan denetimi etkin · Tur geçişi manuel onay gerektirir
                  </span>
                  <div className="flex items-center gap-2 flex-wrap">
                    {canContinue && (
                      <button
                        type="button"
                        onClick={onContinueRound}
                        className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low inline-flex items-center gap-1.5"
                      >
                        {sessionStatus === 'round_incomplete' ? (
                          <>
                            <RotateCcw className="w-3.5 h-3.5" />
                            <span>Eksik Yanıtları Dene</span>
                          </>
                        ) : (
                          <span>Sonraki Tura Geç</span>
                        )}
                      </button>
                    )}
                    {canExtraRound && (
                      <button
                        type="button"
                        onClick={onOpenExtraRound}
                        className="h-8 px-3 rounded border border-outline-variant bg-surface-container-lowest text-label-lg text-on-surface hover:bg-surface-container-low"
                      >
                        Ek Tur Aç
                      </button>
                    )}
                    {canApprovePlan && (
                      <button
                        type="button"
                        onClick={() => onApprovePlan(Boolean((statusSnap?.unanswered_questions || []).length))}
                        className="h-8 px-3.5 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700 inline-flex items-center gap-1.5"
                      >
                        <Sparkles className="w-3.5 h-3.5" />
                        <span>Planı Hazırla</span>
                      </button>
                    )}
                    {canStop && (
                      <button
                        type="button"
                        onClick={onStop}
                        className="h-8 px-3 rounded bg-error-container text-on-error-container text-label-lg font-medium hover:opacity-90 inline-flex items-center gap-1"
                      >
                        <Square className="w-3 h-3" />
                        <span>Durdur</span>
                      </button>
                    )}
                    {!isActive && (sessionStatus === 'summary_failed' || sessionStatus === 'stopped' || sessionStatus === 'failed') && statusSnap?.session_id && (
                      <button
                        type="button"
                        onClick={() => onResumeSession(statusSnap.session_id)}
                        className="h-8 px-3.5 rounded bg-primary text-on-primary text-label-lg font-medium hover:bg-blue-700"
                      >
                        Kaldığı Yerden Devam Et
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Right Collapsible & Resizable Drawer: Canlı Aktivite & Müzakere Takibi */}
        {drawerOpen && (
          <div className="flex shrink-0 h-full">
            <div
              title="Panel genişliğini ayarlamak için sürükleyin"
              onMouseDown={(e) => {
                if (e.button !== 0) return;
                e.preventDefault();
                const startX = e.clientX;
                const startW = drawerWidth;
                let latest = startW;
                const onMove = (ev) => {
                  latest = Math.max(250, Math.min(520, startW + (startX - ev.clientX)));
                  setDrawerWidth(latest);
                };
                const onUp = () => {
                  try {
                    localStorage.setItem('ai_boardroom_drawer_width', String(Math.round(latest)));
                  } catch {
                    /* ignore */
                  }
                  window.removeEventListener('mousemove', onMove);
                  window.removeEventListener('mouseup', onUp);
                };
                window.addEventListener('mousemove', onMove);
                window.addEventListener('mouseup', onUp);
              }}
              className="w-1.5 cursor-col-resize bg-transparent hover:bg-primary/30 transition-colors shrink-0"
            />
            <aside
              style={{ width: `${drawerWidth}px` }}
              className="shrink-0 h-full bg-surface-container-lowest border-l border-outline-variant flex flex-col"
            >
            <div className="p-3 border-b border-outline-variant">
              <div className="grid grid-cols-2 rounded bg-surface-container-low p-0.5">
                <button
                  type="button"
                  onClick={() => setDrawerTab('activity')}
                  className={`py-1.5 rounded-sm text-label-md transition-colors ${
                    drawerTab === 'activity'
                      ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                      : 'text-on-surface-variant'
                  }`}
                >
                  Canlı Aktivite
                </button>
                <button
                  type="button"
                  onClick={() => setDrawerTab('tracking')}
                  className={`py-1.5 rounded-sm text-label-md transition-colors ${
                    drawerTab === 'tracking'
                      ? 'bg-surface-container-lowest text-on-surface font-semibold shadow-sm'
                      : 'text-on-surface-variant'
                  }`}
                >
                  Müzakere Takibi
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
              {drawerTab === 'activity' ? (
                <>
                  {activeAttempt ? (
                    <div className="rounded-lg bg-surface border border-primary-border p-3.5 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-2 text-title-sm text-on-surface">
                          <span className="w-2 h-2 rounded-full bg-primary animate-pulse" />
                          <span>{activeAttempt.role || 'Yanıt bekleniyor'}</span>
                        </span>
                        <span className="font-mono text-mono-md text-primary tabular-nums">
                          {formatElapsed(elapsed)}
                        </span>
                      </div>
                      <div className="font-mono text-[11px] text-on-surface-variant break-all">
                        {activeAttempt.provider} · {activeAttempt.model}
                      </div>
                      <div className="flex items-center gap-2 pt-1">
                        {activeAttempt.requestId && (
                          <button
                            type="button"
                            onClick={() => onSkipModel(activeAttempt.requestId)}
                            className="h-7 px-2.5 rounded border border-outline-variant bg-surface-container-lowest text-label-md text-on-surface hover:bg-surface-container-low"
                          >
                            Modeli Atla
                          </button>
                        )}
                        {canStop && (
                          <button
                            type="button"
                            onClick={onStop}
                            className="h-7 px-2.5 rounded bg-error-container text-on-error-container text-label-md font-medium"
                          >
                            Durdur
                          </button>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="rounded-lg bg-surface border border-outline-variant p-3.5 text-body-sm text-on-surface-variant">
                      {isActive
                        ? 'Sıradaki kullanıcı onayı veya adım bekleniyor.'
                        : 'Şu anda çalışan aktif bir model isteği yok.'}
                    </div>
                  )}

                  <div>
                    <div className="text-label-md text-on-surface-variant mb-2">Son Olaylar</div>
                    <div className="space-y-2.5">
                      {activityEvents.length === 0 ? (
                        <div className="text-body-sm text-outline">Henüz canlı olay kaydı yok.</div>
                      ) : (
                        activityEvents.slice(0, 20).map((ev, i) => (
                          <div key={i} className="text-body-sm border-l-2 border-outline-variant pl-2.5 py-0.5">
                            <div className="font-mono text-[11px] text-outline tabular-nums">{ev.time}</div>
                            <div className="text-on-surface leading-snug">{ev.text}</div>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </>
              ) : (
                <div className="space-y-4">
                  <div>
                    <div className="text-label-md text-on-surface-variant mb-1.5">
                      Aktif Kararlar ({decisions.filter((d) => d.durum === 'AKTİF').length})
                    </div>
                    {decisions.length === 0 ? (
                      <div className="text-body-sm text-outline">Henüz kayıtlı karar yok.</div>
                    ) : (
                      <div className="space-y-2">
                        {decisions.map((d) => (
                          <div key={d.id} className="rounded bg-surface border border-outline-variant p-2.5 text-body-sm">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-mono text-[11px] font-semibold text-primary">{d.id}</span>
                              <span className="text-[11px] text-on-surface-variant">{d.durum}</span>
                            </div>
                            <div className="text-on-surface mt-1">{d.ozet}</div>
                            {d.durum === 'AKTİF' && canSend && (
                              <button
                                type="button"
                                onClick={() => onCancelDecision(d.id)}
                                className="mt-1.5 text-[11px] text-error hover:underline inline-flex items-center gap-1"
                              >
                                <XCircle className="w-3 h-3" />
                                Öneriyi iptal et
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div>
                    <div className="text-label-md text-on-surface-variant mb-1.5">
                      Açık Sorular ({questions.length})
                    </div>
                    {questions.length === 0 ? (
                      <div className="text-body-sm text-outline">Kayıtlı soru yok.</div>
                    ) : (
                      <div className="space-y-1.5">
                        {questions.map((q) => (
                          <div key={q.id} className="rounded bg-surface border border-outline-variant p-2.5 text-body-sm">
                            <span className="font-mono text-[11px] font-semibold text-warning mr-1.5">{q.id}</span>
                            <span className="text-on-surface">{q.metin || q.soru || q.text}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div>
                    <div className="text-label-md text-on-surface-variant mb-1.5">
                      İtirazlar ({objections.length})
                    </div>
                    {objections.length === 0 ? (
                      <div className="text-body-sm text-outline">Açık itiraz yok.</div>
                    ) : (
                      <div className="space-y-1.5">
                        {objections.map((o) => (
                          <div key={o.id} className="rounded bg-warning-container border border-warning-border p-2.5 text-body-sm">
                            <span className="font-mono text-[11px] font-semibold text-on-warning-container mr-1.5">{o.id}</span>
                            <span className="text-on-surface">{o.gerekce || o.metin || o.text}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>

            <div className="p-3 border-t border-outline-variant text-[11px] text-on-surface-variant leading-snug bg-surface/60">
              Kural: Sessizlik onay sayılmaz · Tüm kararlar açık onay gerektirir.
            </div>
            </aside>
          </div>
        )}
      </div>
    </div>
  );
}
