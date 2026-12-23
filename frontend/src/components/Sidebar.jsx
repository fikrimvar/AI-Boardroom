import React from 'react';
import {
  MessageSquare,
  FileText,
  History,
  SlidersHorizontal,
  BarChart3,
  Plus,
  Layers,
  Sun,
  Moon,
  Monitor,
} from 'lucide-react';

const NAV_ITEMS = [
  { id: 'discussion', label: 'Tartışma', icon: MessageSquare },
  { id: 'plan', label: 'Uygulama Planı', icon: FileText },
  { id: 'history', label: 'Geçmiş', icon: History },
  { id: 'settings', label: 'Kurul ve Ayarlar', icon: SlidersHorizontal },
  { id: 'usage', label: 'Kullanım ve Günlük', icon: BarChart3 },
];

const THEME_MODES = [
  { id: 'light', label: 'Açık', icon: Sun },
  { id: 'dark', label: 'Koyu', icon: Moon },
  { id: 'system', label: 'Sistem', icon: Monitor },
];

export default function Sidebar({
  activePage,
  onNavigate,
  onNewSession,
  hasPlan,
  fallbackEnabled,
  cleanupBlocked,
  busy,
  theme,
  onChangeTheme,
}) {
  return (
    <aside className="w-[220px] shrink-0 h-full bg-surface-container-lowest border-r border-outline-variant flex flex-col justify-between p-gutter-md select-none">
      <div className="flex flex-col gap-gutter-lg">
        {/* Brand */}
        <div className="flex items-center gap-2.5 px-1">
          <div className="w-8 h-8 rounded bg-primary text-on-primary flex items-center justify-center shrink-0">
            <Layers className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="text-[15px] font-semibold text-on-surface leading-tight truncate">
              AI-Boardroom
            </div>
            <div className="text-[11px] text-on-surface-variant leading-tight mt-0.5 truncate">
              İnsan denetimli müzakere
            </div>
          </div>
        </div>

        {/* Primary New Session CTA */}
        <button
          type="button"
          onClick={onNewSession}
          disabled={busy || cleanupBlocked}
          className="w-full h-9 px-3 rounded bg-primary text-on-primary text-label-lg font-medium flex items-center justify-center gap-1.5 hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors duration-100"
        >
          <Plus className="w-4 h-4" />
          <span>Yeni Oturum</span>
        </button>

        {/* Navigation */}
        <nav className="flex flex-col gap-1" aria-label="Ana gezinme">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                className={`w-full h-9 px-2.5 rounded text-label-lg flex items-center justify-between transition-colors duration-100 ${
                  active
                    ? 'bg-primary-container text-primary font-semibold'
                    : 'text-on-surface-variant hover:bg-surface-container-low hover:text-on-surface'
                }`}
              >
                <span className="flex items-center gap-2.5 truncate">
                  <Icon className="w-4 h-4 shrink-0" />
                  <span className="truncate">{item.label}</span>
                </span>
                {item.id === 'plan' && hasPlan && (
                  <span className="w-2 h-2 rounded-full bg-success shrink-0" title="Plan hazır" />
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Bottom Controls: Theme Switcher + Readiness Badge */}
      <div className="space-y-2.5">
        <div
          className="grid grid-cols-3 rounded bg-surface-container-low border border-outline-variant p-0.5"
          role="group"
          aria-label="Tema seçimi"
        >
          {THEME_MODES.map((m) => {
            const Icon = m.icon;
            const active = theme === m.id;
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => onChangeTheme(m.id)}
                title={`${m.label} tema`}
                className={`h-7 rounded-sm text-[11px] font-medium flex items-center justify-center gap-1 transition-colors ${
                  active
                    ? 'bg-surface-container-lowest text-on-surface shadow-sm'
                    : 'text-on-surface-variant hover:text-on-surface'
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span>{m.label}</span>
              </button>
            );
          })}
        </div>

        <div
          className={`rounded p-2.5 text-[11px] leading-snug flex items-start gap-2 border ${
            cleanupBlocked
              ? 'bg-error-container text-on-error-container border-error-border'
              : 'bg-success-container text-on-success-container border-success-border'
          }`}
        >
          <span
            className={`w-2 h-2 rounded-full mt-1 shrink-0 ${
              cleanupBlocked ? 'bg-error' : 'bg-success'
            }`}
          />
          <div>
            <div className="font-medium">
              {cleanupBlocked ? 'Temizlik Kilidi Etkin' : 'Hibrit Kurul Hazır ·'}
            </div>
            <div className="opacity-90">
              {cleanupBlocked
                ? 'Uygulamayı yeniden başlatın'
                : fallbackEnabled
                  ? 'Otomatik geçiş açık'
                  : 'Otomatik geçiş kapalı'}
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
