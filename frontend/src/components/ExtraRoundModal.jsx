import React, { useEffect, useState } from 'react';
import { PlusCircle } from 'lucide-react';
import ModalShell from './ModalShell';

export default function ExtraRoundModal({ open, onClose, participants = [], onSubmit, busy }) {
  const [selected, setSelected] = useState(() => participants.map((p) => p.name));
  const [instruction, setInstruction] = useState('');

  useEffect(() => {
    if (!open) return;
    setSelected(participants.map((p) => p.name));
    setInstruction('');
  }, [open, participants]);

  const toggle = (name) => {
    setSelected((prev) => (prev.includes(name) ? prev.filter((x) => x !== name) : [...prev, name]));
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!selected.length) return;
    onSubmit({ participants: selected, instruction: instruction.trim() });
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Ek Tur Aç"
      subtitle="Plan öncesinde seçili katılımcılardan ek değerlendirme isteyin."
      defaultWidth={520}
      onSubmit={handleSubmit}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            className="h-9 px-4 rounded border border-outline-variant text-label-lg text-on-surface hover:bg-surface-container-low"
          >
            Vazgeç
          </button>
          <button
            type="submit"
            disabled={!selected.length || busy}
            className="h-9 px-4 rounded bg-primary text-on-primary text-label-lg font-medium inline-flex items-center gap-1.5 hover:bg-blue-700 disabled:opacity-50"
          >
            <PlusCircle className="w-4 h-4" />
            <span>Ek Turu Başlat</span>
          </button>
        </>
      }
    >
      <div>
        <div className="text-label-md text-on-surface mb-2">Katılacak Roller</div>
        <div className="flex flex-wrap gap-2">
          {participants.map((p) => {
            const active = selected.includes(p.name);
            return (
              <button
                key={p.name}
                type="button"
                onClick={() => toggle(p.name)}
                className={`px-3 py-1.5 rounded text-label-lg border transition-colors ${
                  active
                    ? 'bg-primary-container border-primary text-primary font-medium'
                    : 'bg-surface-container-lowest border-outline-variant text-on-surface-variant'
                }`}
              >
                {p.name}
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <label className="block text-label-md text-on-surface mb-1.5">Odak Talimatı (İsteğe Bağlı)</label>
        <textarea
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          rows={3}
          placeholder="Örnek: Açık kalan platform kararını netleştirin ve güvenlik risklerini özetleyin."
          className="w-full rounded border border-outline-variant bg-surface-container-lowest px-3 py-2 text-body-md focus:outline-none focus:border-primary resize-y"
        />
      </div>
    </ModalShell>
  );
}
