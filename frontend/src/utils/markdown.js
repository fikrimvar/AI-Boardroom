import DOMPurify from 'dompurify';
import { marked } from 'marked';

marked.setOptions({ breaks: true, gfm: true });

export function renderSafeMarkdown(text) {
  if (!text) return '';
  const cleaned = String(text).replace(/\n?---(?:META|PLAN-KONTROL)---[\s\S]*$/i, '').trim();
  const rawHtml = marked.parse(cleaned);
  return DOMPurify.sanitize(rawHtml, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form'],
  });
}

export function splitPlanSections(summaryText) {
  const clean = String(summaryText || '').replace(/\n?---PLAN-KONTROL---[\s\S]*$/i, '').trim();
  if (!clean) return [];
  const regex = /^##\s+(Kullan|Yap|Yapma|Doğrula|Dogrula)\b([^\n]*)$/gim;
  const matches = [];
  let m;
  while ((m = regex.exec(clean)) !== null) {
    matches.push({ index: m.index, end: m.index + m[0].length, tag: m[1], rest: m[2].trim() });
  }
  if (!matches.length) {
    return [{ tag: 'Plan', title: 'Uygulama Planı', body: clean }];
  }
  const sections = [];
  if (matches[0].index > 0) {
    const intro = clean.slice(0, matches[0].index).trim();
    if (intro) sections.push({ tag: 'Özet', title: 'Genel Bakış', body: intro });
  }
  const defaultTitles = {
    Kullan: 'Temel Bileşenler ve Veri Katmanı',
    Yap: 'Uygulanacak Adımlar',
    Yapma: 'Sınırlar ve Yasaklar',
    Doğrula: 'Kabul ve Test Kriterleri',
    Dogrula: 'Kabul ve Test Kriterleri',
  };
  for (let i = 0; i < matches.length; i++) {
    const cur = matches[i];
    const nextStart = i + 1 < matches.length ? matches[i + 1].index : clean.length;
    const body = clean.slice(cur.end, nextStart).trim();
    const tag = cur.tag === 'Dogrula' ? 'Doğrula' : cur.tag;
    sections.push({
      tag,
      title: cur.rest || defaultTitles[tag] || tag,
      body,
    });
  }
  return sections;
}
