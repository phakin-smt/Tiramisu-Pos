import { useEffect, useMemo, useState } from 'react';

import { createPromotion, updatePromotion } from '../../api/promotions';
import { MutationFeedback } from '../../components/MutationFeedback';
import { formatCurrency, formatPercent } from '../../domain/format';
import { acceptMoneyInput } from '../../domain/money';
import { draftFromPromotion, emptyPromotionDraft, previewPromotion, PROMOTION_BUNDLE_MAX, PROMOTION_NAME_MAX, readPromotionDraft, suggestedName, type PromotionDraft } from '../../domain/promotionForm';
import type { Promotion } from '../../types/promotions';
import type { StockSummaryItem } from '../../types/stock';
import { useSafeMutation } from '../shared/useSafeMutation';

interface Props {
  /** Null creates a new one. */
  promotion: Promotion | null;
  menus: StockSummaryItem[];
  onClose(): void;
  onSaved(saved: Promotion, message: string): void;
}

/** Most left over first: those are what a clearance is for. */
function byLeftover(a: StockSummaryItem, b: StockSummaryItem): number {
  return b.stockNow - a.stockNow || (a.sellThrough ?? 1) - (b.sellThrough ?? 1) || a.name.localeCompare(b.name, 'th');
}

export function PromotionFormModal({ promotion, menus, onClose, onSaved }: Props) {
  const [draft, setDraft] = useState<PromotionDraft>(() => (promotion ? draftFromPromotion(promotion) : emptyPromotionDraft()));
  const [validation, setValidation] = useState('');
  const mutation = useSafeMutation();
  const choices = useMemo(
    () => menus.filter((menu) => menu.active || menu.stockNow > 0 || promotion?.productIds.includes(menu.productId)).sort(byLeftover),
    [menus, promotion],
  );
  const preview = previewPromotion(draft, choices);
  const allChosen = choices.length > 0 && choices.every((menu) => draft.productIds.includes(menu.productId));

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape' && !mutation.pending) onClose(); };
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [mutation.pending, onClose]);

  const update = (patch: Partial<PromotionDraft>) => { setDraft((current) => ({ ...current, ...patch })); setValidation(''); };
  const toggleMenu = (productId: number) => update({
    productIds: draft.productIds.includes(productId)
      ? draft.productIds.filter((id) => id !== productId)
      : [...draft.productIds, productId],
  });

  const save = async (active: boolean) => {
    const read = readPromotionDraft(draft);
    if ('problem' in read) { setValidation(read.problem); return; }
    const saved = await mutation.run(
      () => (promotion ? updatePromotion(promotion.id, read.payload) : createPromotion({ ...read.payload, active })),
      '',
    );
    if (saved) onSaved(saved, promotion ? `แก้ไขโปร "${saved.name}" แล้ว` : active ? `เปิดใช้โปร "${saved.name}" แล้ว` : `บันทึกโปร "${saved.name}" ไว้แล้ว`);
  };

  return <div className="modal-overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !mutation.pending) onClose(); }}>
    <section className="product-modal promotion-modal" role="dialog" aria-modal="true" aria-labelledby="promotion-form-title">
      <header><h2 id="promotion-form-title">{promotion ? 'แก้ไขโปร' : 'สร้างโปรใหม่'}</h2><button type="button" className="icon-button" aria-label="ปิด" disabled={mutation.pending} onClick={onClose}>×</button></header>
      <form onSubmit={(event) => { event.preventDefault(); void save(true); }}>
        <fieldset className="promotion-choice">
          <legend>ประเภทโปร</legend>
          <label><input type="radio" name="promotion-kind" checked={draft.kind === 'price'} onChange={() => update({ kind: 'price' })} /><span><strong>ลดราคา</strong><small>เช่น 69 เหลือ 49 บาท</small></span></label>
          <label><input type="radio" name="promotion-kind" checked={draft.kind === 'bundle'} onChange={() => update({ kind: 'bundle' })} /><span><strong>ซื้อหลายชิ้นราคาพิเศษ</strong><small>เช่น 2 ชิ้น 100 บาท คละเมนูได้</small></span></label>
        </fieldset>

        <fieldset className="promotion-menus">
          <legend>เมนูที่ร่วมโปร <small>เรียงจากเหลือมากสุด</small></legend>
          <button type="button" className="secondary-button" onClick={() => update({ productIds: allChosen ? [] : choices.map((menu) => menu.productId) })}>{allChosen ? 'ล้างที่เลือก' : 'เลือกทั้งหมด'}</button>
          <div className="promotion-menu-list">
            {choices.map((menu) => <label key={menu.productId}>
              <input type="checkbox" checked={draft.productIds.includes(menu.productId)} onChange={() => toggleMenu(menu.productId)} />
              <span><strong>{menu.name}</strong><small>ราคา {formatCurrency(menu.price)} · ต้นทุน {formatCurrency(menu.cost)}</small></span>
              <span className="promotion-menu-stock">เหลือ {menu.stockNow}{menu.sellThrough !== null && <small>วันนี้ขายไป {formatPercent(menu.sellThrough)}</small>}</span>
            </label>)}
          </div>
        </fieldset>

        <div className="product-form-grid">
          {draft.kind === 'bundle' && <label><span>ซื้อครบ (ชิ้น)</span><input type="number" min="2" max={PROMOTION_BUNDLE_MAX} step="1" inputMode="numeric" value={draft.quantity} onChange={(event) => update({ quantity: event.target.value })} /></label>}
          <label className={draft.kind === 'price' ? 'form-wide' : undefined}><span>{draft.kind === 'price' ? 'ลดเหลือชิ้นละ (บาท)' : 'ราคารวม (บาท)'}</span><input type="text" inputMode="decimal" autoComplete="off" value={draft.price} onChange={(event) => update({ price: acceptMoneyInput(event.target.value, draft.price, { satang: false }) })} /></label>
          <label className="form-wide"><span>ชื่อโปร (ไม่บังคับ)</span><input maxLength={PROMOTION_NAME_MAX} value={draft.name} placeholder={suggestedName(draft) || 'ตั้งให้อัตโนมัติ'} onChange={(event) => update({ name: event.target.value })} /></label>
        </div>

        <fieldset className="promotion-choice">
          <legend>ใช้ถึงเมื่อไร</legend>
          <label><input type="radio" name="promotion-days" checked={draft.oneDay} onChange={() => update({ oneDay: true })} /><span><strong>วันเดียว</strong><small>หมดเองตอนเที่ยงคืน เปิดใช้ซ้ำวันอื่นได้</small></span></label>
          <label><input type="radio" name="promotion-days" checked={!draft.oneDay} onChange={() => update({ oneDay: false })} /><span><strong>จนกว่าจะปิดเอง</strong><small>ใช้ทุกวัน</small></span></label>
        </fieldset>
        <div className="product-form-grid">
          <label><span>เริ่มเวลา (ว่าง = ทั้งวัน)</span><input type="time" value={draft.startTime} onChange={(event) => update({ startTime: event.target.value })} /></label>
          <label><span>ถึงเวลา (ว่าง = หมดวัน)</span><input type="time" value={draft.endTime} onChange={(event) => update({ endTime: event.target.value })} /></label>
        </div>

        {preview && <div className="promotion-preview" role="status">
          <strong>ตัวอย่าง: {preview.example}</strong>
          {preview.warnings.map((warning) => <span key={warning}>⚠ {warning}</span>)}
        </div>}
        {validation && <div className="form-error" role="alert">{validation}</div>}
        <MutationFeedback error={mutation.error} success="" />
        <footer>
          <button type="button" className="secondary-button" disabled={mutation.pending} onClick={onClose}>ยกเลิก</button>
          {!promotion && <button type="button" className="secondary-button" disabled={mutation.pending} onClick={() => { void save(false); }}>บันทึกไว้ก่อน</button>}
          <button type="submit" className="primary-button" disabled={mutation.pending}>{mutation.pending ? 'กำลังบันทึก' : promotion ? 'บันทึก' : 'เปิดใช้โปร'}</button>
        </footer>
      </form>
    </section>
  </div>;
}
