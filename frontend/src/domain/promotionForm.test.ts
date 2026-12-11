import { describe, expect, it } from 'vitest';

import { draftFromPromotion, emptyPromotionDraft, previewPromotion, readPromotionDraft, type PromotionDraft } from './promotionForm';
import { productOffer } from './productOffer';

const draft = (overrides: Partial<PromotionDraft> = {}): PromotionDraft => ({ ...emptyPromotionDraft(), productIds: [1], price: '49', ...overrides });
const menus = [
  { productId: 1, name: 'ทีรามิสุ', price: 69, cost: 30 },
  { productId: 2, name: 'คุกกี้', price: 45, cost: 20 },
];

describe('reading the promotion form', () => {
  it('names a promotion nobody named', () => {
    expect(readPromotionDraft(draft())).toMatchObject({ payload: { name: 'ลดเหลือ 49 บาท', quantity: 1, startTime: null, endTime: null } });
    expect(readPromotionDraft(draft({ kind: 'bundle', quantity: '2', price: '100' }))).toMatchObject({ payload: { name: '2 ชิ้น 100 บาท', quantity: 2 } });
  });

  it.each([
    [{ productIds: [] }, 'เลือกเมนูอย่างน้อย 1 เมนู'],
    [{ price: '' }, 'กรอกราคาโปร'],
    [{ price: '0' }, 'ราคาโปรต้องมากกว่า 0'],
    [{ price: '1000001' }, 'ราคาโปรไม่ถูกต้อง'],
    [{ kind: 'bundle' as const, quantity: '1' }, 'จำนวนชิ้นต้องอยู่ระหว่าง 2 ถึง 20'],
    [{ kind: 'bundle' as const, quantity: '21' }, 'จำนวนชิ้นต้องอยู่ระหว่าง 2 ถึง 20'],
    [{ kind: 'bundle' as const, quantity: '2.5' }, 'จำนวนชิ้นต้องอยู่ระหว่าง 2 ถึง 20'],
    [{ startTime: '18:00', endTime: '18:00' }, 'เวลาเริ่มต้องมาก่อนเวลาสิ้นสุด'],
  ])('refuses %o', (overrides, problem) => {
    expect(readPromotionDraft(draft(overrides))).toEqual({ problem });
  });

  it('a saved promotion reads back the same', () => {
    const saved = { id: 1, name: 'ระบาย', kind: 'bundle' as const, productIds: [1, 2], quantity: 3, price: 150, oneDay: false, activeOn: null, startTime: '17:00', endTime: null, active: true, soldQty: 4, discountTotal: 9 };
    expect(readPromotionDraft(draftFromPromotion(saved))).toEqual({
      payload: { name: 'ระบาย', kind: 'bundle', productIds: [1, 2], quantity: 3, price: 150, oneDay: false, startTime: '17:00', endTime: null },
    });
  });
});

describe('previewing a promotion', () => {
  it('works one example through', () => {
    expect(previewPromotion(draft(), menus)?.example).toBe('ทีรามิสุ 1 ชิ้น จาก ฿69.00 เหลือ ฿49.00');
    expect(previewPromotion(draft({ kind: 'bundle', quantity: '2', price: '100' }), menus)).toEqual({ example: 'ทีรามิสุ 2 ชิ้น จาก ฿138.00 เหลือ ฿100.00', warnings: [] });
  });

  it('warns when it sells below cost', () => {
    expect(previewPromotion(draft({ price: '29' }), menus)?.warnings).toEqual(['ต่ำกว่าต้นทุน ขายแล้วขาดทุน: ทีรามิสุ']);
    expect(previewPromotion(draft({ price: '30' }), menus)?.warnings).toEqual([]);
  });

  it('warns about menus it would not make any cheaper', () => {
    expect(previewPromotion(draft({ productIds: [1, 2] }), menus)?.warnings).toEqual(['ไม่ถูกกว่าราคาปกติ โปรจะไม่มีผล: คุกกี้']);
  });

  it('says nothing until the form makes sense', () => {
    expect(previewPromotion(draft({ price: '' }), menus)).toBeNull();
  });
});

describe('the badge on the sell grid', () => {
  const price = (value: number) => ({ id: 1, name: '', kind: 'price' as const, productIds: [1], quantity: 1, price: value });
  const bundle = { id: 2, name: '', kind: 'bundle' as const, productIds: [1], quantity: 2, price: 100 };

  it('shows the lowest price, ahead of any bundle', () => {
    expect(productOffer({ id: 1, price: 69 }, [price(59), bundle, price(49)])).toEqual({ label: 'ลดราคา', price: 49 });
  });

  it('spells a bundle out', () => {
    expect(productOffer({ id: 1, price: 69 }, [bundle])).toEqual({ label: '2 ชิ้น 100 บาท', price: null });
  });

  it('is absent when nothing is saved or the menu is not included', () => {
    expect(productOffer({ id: 1, price: 49 }, [price(49), bundle])).toBeUndefined();
    expect(productOffer({ id: 3, price: 69 }, [price(49), bundle])).toBeUndefined();
  });
});
