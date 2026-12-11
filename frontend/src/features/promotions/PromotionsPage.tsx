import { useState } from 'react';

import { deletePromotion, getPromotions, setPromotionActive } from '../../api/promotions';
import { EmptyState, ErrorState, LoadingState } from '../../components/AsyncState';
import { MutationFeedback } from '../../components/MutationFeedback';
import { PageHeader } from '../../components/PageHeader';
import { formatCurrency } from '../../domain/format';
import { promotionStatus } from '../../domain/promotionSchedule';
import { describeOffer, describeSchedule, describeStatus } from '../../domain/promotionText';
import type { Promotion } from '../../types/promotions';
import { useAbortableQuery } from '../shared/useAbortableQuery';
import { useSafeMutation } from '../shared/useSafeMutation';
import { useShopClock } from '../shared/useShopClock';
import { useStockSummary } from '../stock/useStockSummary';
import { useStore } from '../stores/StoreContext';
import { PromotionFormModal } from './PromotionFormModal';

export function PromotionsPage() {
  const { storeId, rules } = useStore();
  const clock = useShopClock();
  const promotions = useAbortableQuery(getPromotions, [storeId]);
  const stock = useStockSummary(clock.date, 0);
  const menus = stock.data?.items ?? [];
  const [editing, setEditing] = useState<Promotion | 'new' | null>(null);
  const [notice, setNotice] = useState('');
  const [pendingId, setPendingId] = useState<number | null>(null);
  const mutation = useSafeMutation();

  const items = promotions.data?.promotions ?? [];
  const inUse = items.filter((promotion) => promotionStatus(promotion, clock) === 'live').length;
  const names = new Map(menus.map((menu) => [menu.productId, menu.name]));

  const put = (saved: Promotion) => promotions.setData((current) => ({
    ...current,
    promotions: current.promotions.some((item) => item.id === saved.id)
      ? current.promotions.map((item) => (item.id === saved.id ? saved : item))
      : [saved, ...current.promotions],
  }));
  const open = (target: Promotion | 'new') => { setEditing(target); setNotice(''); mutation.clear(); };
  const toggle = async (promotion: Promotion, active: boolean) => {
    setPendingId(promotion.id);
    const saved = await mutation.run(() => setPromotionActive(promotion.id, active), '');
    setPendingId(null);
    if (!saved) return;
    put(saved);
    setNotice(active ? `เปิดใช้โปร "${saved.name}" แล้ว` : `ปิดโปร "${saved.name}" แล้ว`);
  };
  const remove = async (promotion: Promotion) => {
    if (!window.confirm(`ต้องการลบโปร "${promotion.name}" ใช่หรือไม่? ออเดอร์ที่ขายไปแล้วไม่เปลี่ยน`)) return;
    setPendingId(promotion.id);
    const result = await mutation.run(() => deletePromotion(promotion.id), '');
    setPendingId(null);
    if (!result) return;
    promotions.setData((current) => ({ ...current, promotions: current.promotions.filter((item) => item.id !== promotion.id) }));
    setNotice(`ลบโปร "${promotion.name}" แล้ว`);
  };

  return <section className="data-page promotions-page">
    <PageHeader title="โปรโมชั่น" />
    <div className="page-toolbar">
      <div><h2>โปรของร้าน</h2><span>{promotions.data ? `${items.length} โปร · กำลังใช้ ${inUse} โปร` : 'ตั้งราคาพิเศษเพื่อระบายของ'}</span></div>
      <button type="button" className="primary-button" disabled={!promotions.data || !stock.data} onClick={() => open('new')}>+ สร้างโปรใหม่</button>
    </div>
    <MutationFeedback error={mutation.error} success={notice} />
    {(promotions.loading || stock.loading) && <LoadingState label="กำลังโหลดโปรโมชั่น" />}
    {(promotions.error || stock.error) && <ErrorState message={promotions.error || stock.error} />}
    {promotions.data && items.length === 0 && <EmptyState message="ยังไม่มีโปร กด “สร้างโปรใหม่” เมื่อมีของต้องระบาย" />}
    <div className="promotion-list">
      {items.map((promotion) => {
        const status = promotionStatus(promotion, clock);
        const menuNames = promotion.productIds.map((id) => names.get(id)).filter(Boolean);
        return <article key={promotion.id} className={`promotion-item is-${status}`} aria-label={promotion.name}>
          <div className="promotion-info">
            <div><strong>{promotion.name}</strong><span className="promotion-status">{describeStatus(promotion, status)}</span></div>
            <p>{describeOffer(promotion)} · {!promotion.productIds.length ? 'ไม่มีเมนูในโปรนี้แล้ว' : menuNames.length ? menuNames.join(', ') : `${promotion.productIds.length} เมนู`}</p>
            <small>{describeSchedule(promotion)}</small>
            {promotion.soldQty > 0 && <small>ขายไปแล้ว {promotion.soldQty} ชิ้น · ลดรวม {formatCurrency(promotion.discountTotal)}</small>}
          </div>
          <div className="promotion-actions">
            <button type="button" className={status === 'off' ? 'primary-button' : 'secondary-button'} disabled={pendingId !== null} onClick={() => { void toggle(promotion, status === 'off'); }}>{status === 'off' ? (promotion.oneDay ? 'เปิดใช้วันนี้' : 'เปิดใช้') : 'ปิดโปร'}</button>
            <button type="button" className="secondary-button" disabled={pendingId !== null || !stock.data} onClick={() => open(promotion)}>แก้ไข</button>
            <button type="button" className="danger-text-button" disabled={pendingId !== null} onClick={() => { void remove(promotion); }}>ลบ</button>
          </div>
        </article>;
      })}
    </div>
    <ul className="promotion-notes">
      <li>แต่ละชิ้นใช้ได้โปรเดียว ถ้าเข้าหลายโปร ระบบเลือกแบบที่ลูกค้าจ่ายถูกที่สุด</li>
      {rules.bundle && <li>โปรประจำร้าน: {rules.bundle.unitPrice} บาท ครบ {rules.bundle.quantity} ชิ้น {rules.bundle.price} บาท</li>}
      <li>เครื่องขายอื่นที่เปิดอยู่จะเห็นโปรใหม่ภายใน 3 นาที หรือกด “รีเฟรชสินค้า” เพื่อเห็นทันที</li>
    </ul>
    {editing && <PromotionFormModal
      promotion={editing === 'new' ? null : editing}
      menus={menus}
      onClose={() => setEditing(null)}
      onSaved={(saved, message) => { put(saved); setNotice(message); setEditing(null); }}
    />}
  </section>;
}
