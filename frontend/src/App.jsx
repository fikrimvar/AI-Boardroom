import React, { useCallback, useEffect, useRef, useState } from 'react';
import Sidebar from './components/Sidebar';
import NewSessionModal from './components/NewSessionModal';
import ExtraRoundModal from './components/ExtraRoundModal';
import CodingHandoffModal from './components/CodingHandoffModal';
import DiscussionPage from './pages/DiscussionPage';
import PlanPage from './pages/PlanPage';
import HistoryPage from './pages/HistoryPage';
import SettingsPage from './pages/SettingsPage';
import UsagePage from './pages/UsagePage';
import { apiRequest, downloadText, isCustomProvider, subscribeEvents } from './api/client';

function nowTime() {
  return new Date().toTimeString().slice(0, 8);
}

export default function App() {
  const [activePage, setActivePage] = useState('discussion');
  const [theme, setThemeState] = useState(() => {
    try {
      const meta = document.querySelector('meta[name="boardroom-theme"]')?.getAttribute('content');
      return meta || localStorage.getItem('ai_boardroom_theme') || 'light';
    } catch {
      return 'light';
    }
  });
  const consoleClearedUpToRef = useRef(0);
  const settingsSeqRef = useRef(0);

  const setTheme = useCallback((nextTheme) => {
    setThemeState(nextTheme);
    apiRequest('/api/preferences', { method: 'PUT', body: { theme: nextTheme } }).catch(() => {});
  }, []);
  const [statusSnap, setStatusSnap] = useState(null);
  const [settings, setSettings] = useState(null);
  const [cliAgents, setCliAgents] = useState({});
  const [refreshingAgents, setRefreshingAgents] = useState(false);
  const [openRouterModels, setOpenRouterModels] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [recoveryCandidate, setRecoveryCandidate] = useState(null);
  const [selectedHistoryDetail, setSelectedHistoryDetail] = useState(null);
  const [planViewSource, setPlanViewSource] = useState('active');
  const [activityEvents, setActivityEvents] = useState([]);
  const [consoleEntries, setConsoleEntries] = useState([]);
  const [usageTab, setUsageTab] = useState('calls');
  const [activeAttempt, setActiveAttempt] = useState(null);
  const [accountData, setAccountData] = useState(null);
  const [loadingAccount, setLoadingAccount] = useState(false);

  const [newSessionOpen, setNewSessionOpen] = useState(false);
  const [startingSession, setStartingSession] = useState(false);
  const [extraRoundOpen, setExtraRoundOpen] = useState(false);
  const [handoffModal, setHandoffModal] = useState({ open: false, sessionId: null, preview: null });
  const [launchingHandoff, setLaunchingHandoff] = useState(false);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [toast, setToast] = useState(null);
  const activePageRef = useRef(activePage);
  const settingsDirtyRef = useRef(settingsDirty);

  useEffect(() => {
    activePageRef.current = activePage;
  }, [activePage]);

  useEffect(() => {
    settingsDirtyRef.current = settingsDirty;
  }, [settingsDirty]);

  const guardUnsavedSettings = useCallback(
    (action, { resetDirty = true } = {}) => {
      if (activePage === 'settings' && settingsDirty) {
        if (!window.confirm('Kurul ve Ayarlar sayfasında kaydedilmemiş değişiklikler var. Kaydetmeden devam etmek istiyor musunuz?')) {
          return;
        }
        if (resetDirty) {
          setSettingsDirty(false);
        }
      }
      action();
    },
    [activePage, settingsDirty]
  );

  const notify = useCallback((text, tone = 'info') => {
    setToast({ text, tone });
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem('ai_boardroom_theme', theme);
    } catch {
      /* ignore storage errors */
    }
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const apply = () => {
      const dark = theme === 'dark' || (theme === 'system' && mq.matches);
      document.documentElement.classList.toggle('dark', dark);
    };
    apply();
    if (theme === 'system') {
      mq.addEventListener('change', apply);
      return () => mq.removeEventListener('change', apply);
    }
  }, [theme]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(t);
  }, [toast]);

  const pushActivity = useCallback((text) => {
    setActivityEvents((prev) => [{ time: nowTime(), text }, ...prev].slice(0, 50));
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      const snap = await apiRequest('/api/status');
      setStatusSnap(snap);
    } catch {
      /* ignore transient */
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const res = await apiRequest('/api/sessions');
      setSessions(res.sessions || []);
    } catch {
      /* ignore */
    }
  }, []);

  const refreshModels = useCallback(async () => {
    try {
      const res = await apiRequest('/api/models');
      setOpenRouterModels(res.models || []);
    } catch {
      /* ignore */
    }
  }, []);

  const refreshConsole = useCallback(async () => {
    try {
      const res = await apiRequest('/api/console');
      const incoming = (res.entries || []).filter((e) => (e.id || 0) > consoleClearedUpToRef.current);
      setConsoleEntries(incoming);
    } catch {
      /* ignore */
    }
  }, []);

  const handleClearConsole = useCallback(async () => {
    try {
      const res = await apiRequest('/api/console/clear', { method: 'POST' });
      if (typeof res?.cleared_up_to === 'number') {
        consoleClearedUpToRef.current = Math.max(consoleClearedUpToRef.current, res.cleared_up_to);
      }
      setConsoleEntries([]);
    } catch {
      /* ignore */
    }
  }, []);

  const refreshAgents = useCallback(async (forceRefresh = false) => {
    setRefreshingAgents(true);
    try {
      const res = await apiRequest(`/api/agents?refresh=${forceRefresh ? 'true' : 'false'}`);
      setCliAgents(res.agents || {});
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setRefreshingAgents(false);
    }
  }, [notify]);

  // Initial bootstrap + background CLI discovery
  useEffect(() => {
    let alive = true;
    apiRequest('/api/bootstrap')
      .then((data) => {
        if (!alive) return;
        setStatusSnap(data.status);
        setSettings(data.settings);
        if (data.preferences?.theme) setThemeState(data.preferences.theme);
        setCliAgents(data.cli_agents || {});
        setRecoveryCandidate(data.recovery_candidate || null);
      })
      .catch((err) => notify(err.message, 'error'));

    refreshSessions();
    refreshModels();
    refreshConsole();
    refreshAgents(false);
    return () => {
      alive = false;
    };
  }, [notify, refreshSessions, refreshModels, refreshConsole, refreshAgents]);

  // Real-time SSE subscription
  useEffect(() => {
    const unsubscribe = subscribeEvents({
      onSnapshot: (snap) => {
        setStatusSnap(snap);
        if (!snap?.active) setActiveAttempt(null);
      },
      onError: () => {
        refreshStatus();
      },
      onEvent: (type, ev) => {
        if (type === 'console') {
          if (!ev || (ev.id || 0) <= consoleClearedUpToRef.current) return;
          setConsoleEntries((prev) => {
            if (prev.some((x) => x.id === ev.id)) return prev;
            return [...prev, ev].sort((a, b) => (a.id || 0) - (b.id || 0)).slice(-300);
          });
          return;
        }
        const data = ev?.data || {};
        if (type === 'routing') {
          if (data.event === 'attempt') {
            setActiveAttempt({
              role: data.role_name || data.purpose || 'Model',
              provider: data.provider || '',
              model: data.model || '',
              requestId: data.request_id || null,
              startedAt: Date.now(),
            });
            pushActivity(`${data.purpose || data.role_name || 'Ajan'} yanıt üretmeye başladı (${data.model || ''})`);
          } else if (data.event === 'success') {
            setActiveAttempt(null);
            pushActivity(`${data.purpose || data.role_name || 'Ajan'} görüşünü tamamladı`);
          } else if (data.event === 'failure' || data.event === 'error') {
            setActiveAttempt(null);
            pushActivity(`${data.purpose || data.role_name || 'Ajan'} başarısız oldu`);
          }
        } else if (type === 'message') {
          pushActivity(`${data.speaker || 'Katılımcı'} mesajı akışa eklendi`);
          refreshStatus();
        } else if (type === 'status' && data.message) {
          pushActivity(data.message);
        } else if (type === 'round_paused') {
          setActiveAttempt(null);
          pushActivity(`Tur ${data.round} tamamlandı · kullanıcı onayı bekleniyor`);
          refreshStatus();
        } else if (type === 'finished') {
          setActiveAttempt(null);
          pushActivity('Nihai uygulama planı hazır');
          refreshStatus();
          refreshSessions();
          setPlanViewSource('active');
          if (activePageRef.current === 'settings' && settingsDirtyRef.current) {
            notify('Uygulama planı hazırlandı — ayarlarınızı kaydettikten sonra Plan sekmesinden inceleyebilirsiniz.', 'success');
          } else {
            setActivePage('plan');
            notify('Uygulama planı hazırlandı — inceleyip karar verebilirsiniz.', 'success');
          }
        } else if (type === 'error' && data.message) {
          setActiveAttempt(null);
          pushActivity(`Hata: ${data.message}`);
          notify(data.message, 'error');
          refreshStatus();
        } else if (type === 'state_changed' || type === 'worker_finished' || type === 'session_ended') {
          if (type === 'worker_finished' || type === 'session_ended') {
            setActiveAttempt(null);
            refreshSessions();
          }
          refreshStatus();
        }
      },
    });
    return unsubscribe;
  }, [pushActivity, refreshStatus, refreshSessions, notify]);

  const handleStartSession = async (payload) => {
    setStartingSession(true);
    try {
      const res = await apiRequest('/api/session/start', { method: 'POST', body: payload });
      setStatusSnap(res.status);
      setRecoveryCandidate(null);
      setActivityEvents([]);
      setNewSessionOpen(false);
      setSettingsDirty(false);
      setActivePage('discussion');
      pushActivity('Yeni müzakere oturumu başlatıldı');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setStartingSession(false);
    }
  };

  const handleResumeSession = async (source) => {
    const target = sessions.find((s) => s.session_id === source);
    let allowPaid = false;
    let allowCustomRemote = false;
    const roleList = [
      ...(target?.participants || []),
      ...(target?.chair ? [target.chair] : []),
    ];
    const apiRoles = roleList.filter((r) => r.kind !== 'cli_agent' && r.kind !== 'external');
    const needsPaid =
      settings?.routing?.mode === 'paid' &&
      apiRoles.some((r) => !isCustomProvider(r.provider || 'openrouter'));
    if (needsPaid) {
      if (!window.confirm('Bu oturumu devam ettirmek ücretli OpenRouter API çağrısı yapabilir. Onaylıyor musunuz?')) {
        return;
      }
      allowPaid = true;
    }
    const customByProv = Object.fromEntries(
      (settings?.custom_providers || []).map((cp) => [cp.provider || `custom:${cp.id}`, cp])
    );
    const hasRemoteCustom = apiRoles.some((r) => {
      const cp = customByProv[r.provider || ''];
      return cp && !cp.is_local;
    });
    if (hasRemoteCustom) {
      if (!window.confirm('Bu oturum uzak bir özel sağlayıcı kullanıyor. Uzak çağrıya onay veriyor musunuz?')) {
        return;
      }
      allowCustomRemote = true;
    }
    try {
      const res = await apiRequest('/api/session/resume', {
        method: 'POST',
        body: {
          source,
          allow_paid: allowPaid,
          allow_custom_remote: allowCustomRemote,
          allow_fallback: false,
        },
      });
      setStatusSnap(res.status);
      setRecoveryCandidate(null);
      setPlanViewSource('active');
      setActivePage('discussion');
      pushActivity('Kayıtlı oturum kaldığı yerden açıldı');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleSendMessage = async ({ text, kind }) => {
    try {
      const res = await apiRequest('/api/session/message', { method: 'POST', body: { text, kind } });
      setStatusSnap(res.status);
      pushActivity(`Kullanıcı (${kind}) mesajı iletildi`);
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleCancelDecision = async (decisionId) => {
    try {
      const res = await apiRequest('/api/session/cancel-decision', { method: 'POST', body: { decision_id: decisionId } });
      setStatusSnap(res.status);
      notify(`${decisionId} iptal talimatı kurula iletildi.`, 'info');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleContinueRound = async () => {
    try {
      const res = await apiRequest('/api/session/continue', { method: 'POST', body: {} });
      setStatusSnap(res.status);
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleExtraRound = async ({ participants, instruction }) => {
    try {
      const res = await apiRequest('/api/session/extra-round', {
        method: 'POST',
        body: { participants, instruction },
      });
      setStatusSnap(res.status);
      setExtraRoundOpen(false);
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleApprovePlan = async (hasUnanswered) => {
    let allowUnanswered = false;
    if (hasUnanswered) {
      const ok = window.confirm('Yanıtsız kullanıcı soruları var. Yine de nihai uygulama planını hazırlamak istiyor musunuz?');
      if (!ok) return;
      allowUnanswered = true;
    }
    try {
      const res = await apiRequest('/api/session/approve-plan', {
        method: 'POST',
        body: { format_note: '', allow_unanswered_questions: allowUnanswered },
      });
      setStatusSnap(res.status);
      pushActivity('Plan hazırlama onayı verildi');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleStop = async () => {
    try {
      const res = await apiRequest('/api/session/stop', { method: 'POST' });
      setStatusSnap(res.status);
      setActiveAttempt(null);
      notify('Durdurma istendi; süreçler güvenle kapatılıyor.', 'info');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleSkipModel = async (requestId) => {
    try {
      await apiRequest('/api/session/skip-model', { method: 'POST', body: { request_id: requestId } });
      notify('Aktif model isteği atlanıyor.', 'info');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleSavePlan = async (sessionId, fmt) => {
    try {
      const res = await apiRequest('/api/session/plan-decision', {
        method: 'POST',
        body: { action: 'save', session_id: sessionId, format: fmt },
      });
      downloadText(res.filename || `plan.${fmt}`, res.content || '', res.mime_type);
      notify(`Plan ${fmt.toUpperCase()} olarak indirildi.`, 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleRevisePlan = async ({ session_id, revision_note }) => {
    let allowPaid = false;
    let allowCustomRemote = false;
    const target = sessions.find((s) => s.session_id === session_id);
    const roleList = target
      ? [...(target.participants || []), ...(target.chair ? [target.chair] : [])]
      : [...(settings?.personas || []), ...(settings?.chair ? [settings.chair] : [])];
    const apiRoles = roleList.filter((r) => r.kind !== 'cli_agent' && r.kind !== 'external');
    if (settings?.routing?.mode === 'paid' && apiRoles.some((r) => !isCustomProvider(r.provider || 'openrouter'))) {
      if (!window.confirm('Revizyon turu ücretli OpenRouter API çağrısı yapabilir. Onaylıyor musunuz?')) {
        return;
      }
      allowPaid = true;
    }
    const customByProv = Object.fromEntries(
      (settings?.custom_providers || []).map((cp) => [cp.provider || `custom:${cp.id}`, cp])
    );
    if (apiRoles.some((r) => customByProv[r.provider || ''] && !customByProv[r.provider || ''].is_local)) {
      if (!window.confirm('Revizyon turu uzak bir özel sağlayıcı çağrısı yapabilir. Onaylıyor musunuz?')) {
        return;
      }
      allowCustomRemote = true;
    }
    try {
      const res = await apiRequest('/api/session/plan-decision', {
        method: 'POST',
        body: {
          action: 'revise',
          session_id,
          revision_note,
          allow_paid: allowPaid,
          allow_custom_remote: allowCustomRemote,
        },
      });
      setStatusSnap(res.status);
      setPlanViewSource('active');
      setActivePage('discussion');
      notify('Revizyon oturumu başlatıldı.', 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleOpenHandoff = async (sessionId, viewState) => {
    try {
      const res = await apiRequest('/api/session/plan-decision', {
        method: 'POST',
        body: { action: 'handoff', session_id: sessionId, confirmed_by_user: false },
      });
      setHandoffModal({
        open: true,
        sessionId,
        preview: { ...(res.result || {}), project: viewState?.project || '' },
      });
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleLaunchHandoff = async (selection) => {
    setLaunchingHandoff(true);
    try {
      const res = await apiRequest('/api/session/plan-decision', {
        method: 'POST',
        body: {
          action: 'handoff',
          session_id: handoffModal.sessionId,
          ...selection,
        },
      });
      setHandoffModal({ open: false, sessionId: null, preview: null });
      notify(
        `Plan açık onayınızla ${res.launch?.agent || selection.target_agent} kodlama ajanına devredildi.`,
        'success'
      );
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setLaunchingHandoff(false);
    }
  };

  const handleExportSession = async (sessionId, fmt) => {
    try {
      const res = await apiRequest('/api/session/plan-decision', {
        method: 'POST',
        body: { action: 'save', session_id: sessionId, format: fmt },
      });
      downloadText(res.filename || `${sessionId}.${fmt}`, res.content || '', res.mime_type);
    } catch {
      const token = document.querySelector('meta[name="boardroom-token"]')?.getAttribute('content') || '';
      const r = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/export?format=${fmt}`, {
        headers: { 'X-Boardroom-Token': token },
      });
      if (r.ok) {
        downloadText(`${sessionId}.${fmt}`, await r.text());
      } else {
        notify('Dışa aktarım başarısız.', 'error');
      }
    }
  };

  const handleDeleteSession = async (sessionId) => {
    try {
      await apiRequest(`/api/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
      notify('Oturum kaydı silindi.', 'info');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleSaveSettings = async (payload) => {
    settingsSeqRef.current += 1;
    try {
      const updated = await apiRequest('/api/settings', { method: 'PUT', body: payload });
      settingsSeqRef.current += 1;
      setSettings(updated);
      notify('Ayarlar kalıcı olarak kaydedildi.', 'success');
      return updated;
    } catch (err) {
      notify(err.message, 'error');
      throw err;
    }
  };

  const handleVerifyCustomCliAgent = async (payload) => {
    const startSeq = settingsSeqRef.current;
    try {
      const res = await apiRequest('/api/custom-cli-agents/verify', { method: 'POST', body: payload });
      if (res?.settings && settingsSeqRef.current === startSeq) {
        setSettings((prev) =>
          prev ? { ...prev, custom_cli_agents: res.settings.custom_cli_agents } : res.settings
        );
      }
      refreshAgents(false);
      notify('Özel CLI ajanı salt okunur kanarya ve bağlantı testinden geçti.', 'success');
      return res;
    } catch (err) {
      notify(err.message, 'error');
      throw err;
    }
  };

  const handleScanCustomProviderModels = async (payload) => {
    return apiRequest('/api/custom-providers/models', { method: 'POST', body: payload });
  };

  const handleRefreshOpenRouterModels = async () => {
    try {
      const res = await apiRequest('/api/models/refresh', { method: 'POST' });
      setOpenRouterModels(res.models || []);
      notify(`OpenRouter kataloğu güncellendi (${(res.models || []).length} model).`, 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleRefreshAccount = async (source) => {
    setLoadingAccount(true);
    try {
      const res = await apiRequest('/api/account', { method: 'POST', body: { source } });
      setAccountData(res);
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setLoadingAccount(false);
    }
  };

  const busy = Boolean(statusSnap?.active);
  const hasPlan = Boolean(statusSnap?.state?.summary || selectedHistoryDetail?.state?.summary);

  return (
    <div className="h-screen w-screen flex bg-surface text-on-surface overflow-hidden">
      <Sidebar
        activePage={activePage}
        onNavigate={(page) => {
          if (page === activePage) return;
          guardUnsavedSettings(() => setActivePage(page));
        }}
        onNewSession={() => guardUnsavedSettings(() => setNewSessionOpen(true), { resetDirty: false })}
        hasPlan={hasPlan}
        fallbackEnabled={Boolean(settings?.routing?.automatic_fallback)}
        cleanupBlocked={Boolean(statusSnap?.cleanup_blocked)}
        busy={busy}
        theme={theme}
        onChangeTheme={setTheme}
      />

      <main className="flex-1 flex flex-col min-w-0 h-full overflow-hidden relative">
        {activePage === 'discussion' && (
          <DiscussionPage
            statusSnap={statusSnap}
            activityEvents={activityEvents}
            activeAttempt={activeAttempt}
            recoveryCandidate={recoveryCandidate}
            onDismissRecovery={() => setRecoveryCandidate(null)}
            onResumeSession={handleResumeSession}
            onOpenNewSession={() => setNewSessionOpen(true)}
            onSendMessage={handleSendMessage}
            onContinueRound={handleContinueRound}
            onOpenExtraRound={() => setExtraRoundOpen(true)}
            onApprovePlan={handleApprovePlan}
            onStop={handleStop}
            onSkipModel={handleSkipModel}
            onCancelDecision={handleCancelDecision}
            onOpenPlan={() => {
              setPlanViewSource('active');
              setActivePage('plan');
            }}
          />
        )}

        {activePage === 'plan' && (
          <PlanPage
            statusSnap={statusSnap}
            selectedHistoryDetail={selectedHistoryDetail}
            planViewSource={planViewSource}
            onSavePlan={handleSavePlan}
            onRevisePlan={handleRevisePlan}
            onOpenHandoff={handleOpenHandoff}
            onBackToDiscussion={() => setActivePage('discussion')}
          />
        )}

        {activePage === 'history' && (
          <HistoryPage
            sessions={sessions}
            onRefreshSessions={refreshSessions}
            onResumeSession={handleResumeSession}
            onOpenPlanFromHistory={(detail) => {
              setSelectedHistoryDetail(detail);
              setPlanViewSource('history');
              setActivePage('plan');
            }}
            onExportSession={handleExportSession}
            onDeleteSession={handleDeleteSession}
            busy={busy}
          />
        )}

        {activePage === 'settings' && (
          <SettingsPage
            settings={settings}
            cliAgents={cliAgents}
            refreshingAgents={refreshingAgents}
            onRefreshAgents={() => refreshAgents(true)}
            openRouterModels={openRouterModels}
            onRefreshOpenRouterModels={handleRefreshOpenRouterModels}
            onScanCustomProviderModels={handleScanCustomProviderModels}
            onVerifyCustomCliAgent={handleVerifyCustomCliAgent}
            onSaveSettings={handleSaveSettings}
            onDirtyChange={setSettingsDirty}
            busy={busy}
          />
        )}

        {activePage === 'usage' && (
          <UsagePage
            statusSnap={statusSnap}
            accountData={accountData}
            loadingAccount={loadingAccount}
            onRefreshAccount={handleRefreshAccount}
            consoleEntries={consoleEntries}
            onRefreshConsole={refreshConsole}
            onClearConsole={handleClearConsole}
            initialTab={usageTab}
            onTabChange={setUsageTab}
          />
        )}

        {/* Toast Notification */}
        {toast && (
          <div
            className={`fixed bottom-5 right-5 z-50 max-w-md px-4 py-3 rounded-lg shadow-lg border text-body-sm font-medium flex items-center gap-3 ${
              toast.tone === 'error'
                ? 'bg-error-container text-on-error-container border-error-border'
                : toast.tone === 'success'
                  ? 'bg-success-container text-on-success-container border-success-border'
                  : 'bg-surface-container-lowest text-on-surface border-outline-variant'
            }`}
          >
            <span className="flex-1">{toast.text}</span>
            {toast.tone === 'error' && (
              <button
                type="button"
                onClick={() =>
                  guardUnsavedSettings(() => {
                    setUsageTab('console');
                    setActivePage('usage');
                    setToast(null);
                  })
                }
                className="shrink-0 underline text-[12px] font-semibold"
              >
                Konsolu Aç
              </button>
            )}
          </div>
        )}
      </main>

      <NewSessionModal
        open={newSessionOpen}
        onClose={() => setNewSessionOpen(false)}
        settings={settings}
        onStart={handleStartSession}
        starting={startingSession}
      />

      <ExtraRoundModal
        open={extraRoundOpen}
        onClose={() => setExtraRoundOpen(false)}
        participants={statusSnap?.state?.participants || []}
        onSubmit={handleExtraRound}
        busy={false}
      />

      <CodingHandoffModal
        open={handoffModal.open}
        onClose={() => setHandoffModal({ open: false, sessionId: null, preview: null })}
        handoffPreview={handoffModal.preview}
        cliAgents={cliAgents}
        onLaunch={handleLaunchHandoff}
        launching={launchingHandoff}
      />
    </div>
  );
}
