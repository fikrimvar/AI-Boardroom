import React, { useEffect, useRef, useState } from 'react';
import { X, GripHorizontal } from 'lucide-react';

/**
 * Viewport-safe, draggable, resizable modal dialog.
 * - Always constrained to viewport (max-h / max-w) so footer buttons are NEVER clipped.
 * - Fixed header (drag handle to reposition) + scrollable body + pinned footer.
 * - Bottom-right resize grip + Escape key close.
 */
export default function ModalShell({
  open,
  onClose,
  title,
  subtitle,
  defaultWidth = 620,
  minWidth = 360,
  minHeight = 280,
  footer,
  onSubmit,
  children,
}) {
  const [size, setSize] = useState({ width: defaultWidth, height: null });
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const dialogRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    setSize({ width: defaultWidth, height: null });
    setOffset({ x: 0, y: 0 });
  }, [open, defaultWidth]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const startDrag = (e) => {
    if (e.button !== 0 || e.target.closest('button')) return;
    e.preventDefault();
    const startX = e.clientX;
    const startY = e.clientY;
    const initX = offset.x;
    const initY = offset.y;
    const rect = dialogRef.current?.getBoundingClientRect();
    const maxDx = Math.max(0, (window.innerWidth - (rect?.width || defaultWidth)) / 2 - 8);
    const maxDy = Math.max(0, (window.innerHeight - (rect?.height || 400)) / 2 - 8);

    const onMove = (ev) => {
      const nx = Math.max(-maxDx, Math.min(maxDx, initX + (ev.clientX - startX)));
      const ny = Math.max(-maxDy, Math.min(maxDy, initY + (ev.clientY - startY)));
      setOffset({ x: nx, y: ny });
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const startResize = (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = dialogRef.current?.getBoundingClientRect();
    if (!rect) return;
    const startX = e.clientX;
    const startY = e.clientY;
    const initW = rect.width;
    const initH = rect.height;

    const onMove = (ev) => {
      const maxW = Math.max(minWidth, window.innerWidth - 24);
      const maxH = Math.max(minHeight, window.innerHeight - 24);
      const nw = Math.round(Math.max(minWidth, Math.min(maxW, initW + (ev.clientX - startX) * 1.5)));
      const nh = Math.round(Math.max(minHeight, Math.min(maxH, initH + (ev.clientY - startY) * 1.5)));
      setSize({ width: nw, height: nh });
      const maxDx = Math.max(0, (window.innerWidth - nw) / 2 - 8);
      const maxDy = Math.max(0, (window.innerHeight - nh) / 2 - 8);
      setOffset((prev) => ({
        x: Math.max(-maxDx, Math.min(maxDx, prev.x)),
        y: Math.max(-maxDy, Math.min(maxDy, prev.y)),
      }));
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const ContainerTag = onSubmit ? 'form' : 'div';
  const containerProps = onSubmit ? { onSubmit } : {};

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-950/45 flex items-center justify-center p-3 overflow-hidden"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <ContainerTag
        ref={dialogRef}
        {...containerProps}
        style={{
          width: `${size.width}px`,
          height: size.height ? `${size.height}px` : undefined,
          maxWidth: 'calc(100vw - 24px)',
          maxHeight: 'calc(100vh - 24px)',
          transform: `translate(${offset.x}px, ${offset.y}px)`,
        }}
        className="relative flex flex-col bg-surface-container-lowest border border-outline-variant rounded-lg shadow-2xl overflow-hidden"
      >
        {/* Pinned Draggable Header */}
        <div
          onMouseDown={startDrag}
          title="Pencereyi taşımak için sürükleyin"
          className="shrink-0 flex items-start justify-between gap-3 px-5 py-4 border-b border-outline-variant cursor-move select-none bg-surface-container-lowest"
        >
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <GripHorizontal className="w-4 h-4 text-outline shrink-0" />
              <h2 className="text-headline-md text-on-surface truncate">{title}</h2>
            </div>
            {subtitle && (
              <p className="text-body-sm text-on-surface-variant mt-0.5 pl-6">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded text-on-surface-variant hover:bg-surface-container-low shrink-0 cursor-pointer"
            aria-label="Kapat"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          {children}
        </div>

        {/* Pinned Footer (always visible even on small windows) */}
        {footer && (
          <div className="shrink-0 flex items-center justify-end gap-2 px-5 py-3.5 border-t border-outline-variant bg-surface-container-lowest">
            {footer}
          </div>
        )}

        {/* Bottom-right Resize Handle */}
        <div
          onMouseDown={startResize}
          title="Boyutlandırmak için sürükleyin"
          className="absolute right-0 bottom-0 w-4 h-4 cursor-nwse-resize flex items-end justify-end p-0.5 opacity-60 hover:opacity-100"
        >
          <svg width="10" height="10" viewBox="0 0 10 10" className="text-outline">
            <path d="M9 1L1 9M9 5L5 9" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
          </svg>
        </div>
      </ContainerTag>
    </div>
  );
}
