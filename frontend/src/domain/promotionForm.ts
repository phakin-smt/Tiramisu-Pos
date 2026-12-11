import { formatCurrency } from './format';
import { parseMoneyInput } from './money';
import type { Promotion, PromotionKind, PromotionPayload } from '../types/promotions';

// The limits here mirror promotion_payload() in backend/server.py.
export const PROMOTION_NAME_MAX = 60;
export const PROMOTION_BUNDLE_MAX = 20;
const PROMOTION_PRICE_MAX = 1_000_000;

/** The form as typed: numbers are still text, and a blank time is no limit. */
export interface PromotionDraft {
  name: string;
  kind: PromotionKind;
  productIds: number[];
  quantity: string;
  price: string;
  oneDay: boolean;
  startTime: string;
  endTime: string;
}

export interface PromotionMenu {
  productId: number;
  name: string;
  price: number;
  cost: number;
}

export function emptyPromotionDraft(): PromotionDraft {
  return { name: '', kind: 'price', productIds: [], quantity: '2', price: '', oneDay: true, startTime: '', endTime: '' };
}

export function draftFromPromotion(promotion: Promotion): PromotionDraft {
  return {
    name: promotion.name,
    kind: promotion.kind,
    productIds: promotion.productIds,
    quantity: promotion.kind === 'bundle' ? String(promotion.quantity) : '2',
    price: String(promotion.price),
    oneDay: promotion.oneDay,
    startTime: promotion.startTime ?? '',
    endTime: promotion.endTime ?? '',
  };
}

/** What to call a promotion nobody named. */
export function suggestedName(draft: PromotionDraft): string {
  const price = parseMoneyInput(draft.price);
  if (price === null) return '';
  return draft.kind === 'price'
    ? `ลดเหลือ ${price.toLocaleString('th-TH')} บาท`
    : `${draft.quantity} ชิ้น ${price.toLocaleString('th-TH')} บาท`;
}

export function readPromotionDraft(draft: PromotionDraft): { payload: PromotionPayload } | { problem: string } {
  if (!draft.productIds.length) return { problem: 'เลือกเมนูอย่างน้อย 1 เมนู' };
  const quantity = draft.kind === 'bundle' ? Number(draft.quantity) : 1;
  if (draft.kind === 'bundle' && (!Number.isInteger(quantity) || quantity < 2 || quantity > PROMOTION_BUNDLE_MAX)) {
    return { problem: `จำนวนชิ้นต้องอยู่ระหว่าง 2 ถึง ${PROMOTION_BUNDLE_MAX}` };
  }
  const price = parseMoneyInput(draft.price);
  if (price === null) return { problem: 'กรอกราคาโปร' };
  if (price <= 0) return { problem: 'ราคาโปรต้องมากกว่า 0' };
  if (price > PROMOTION_PRICE_MAX) return { problem: 'ราคาโปรไม่ถูกต้อง' };
  if (draft.startTime && draft.endTime && draft.startTime >= draft.endTime) return { problem: 'เวลาเริ่มต้องมาก่อนเวลาสิ้นสุด' };
  const name = draft.name.trim() || suggestedName(draft);
  if (name.length > PROMOTION_NAME_MAX) return { problem: `ชื่อโปรยาวเกิน ${PROMOTION_NAME_MAX} ตัวอักษร` };
  return {
    payload: {
      name, kind: draft.kind, productIds: draft.productIds, quantity, price,
      oneDay: draft.oneDay, startTime: draft.startTime || null, endTime: draft.endTime || null,
    },
  };
}

function listNames(menus: readonly PromotionMenu[]): string {
  const shown = menus.slice(0, 3).map((menu) => menu.name).join(', ');
  return menus.length > 3 ? `${shown} และอีก ${menus.length - 3} เมนู` : shown;
}

export interface PromotionPreview {
  /** One worked example, so the price can be checked before it is switched on. */
  example: string;
  /** Worth a second look, but allowed: clearing stock below cost can be right. */
  warnings: string[];
}

export function previewPromotion(draft: PromotionDraft, menus: readonly PromotionMenu[]): PromotionPreview | null {
  const read = readPromotionDraft(draft);
  if ('problem' in read) return null;
  const { kind, price, quantity } = read.payload;
  const chosen = menus.filter((menu) => draft.productIds.includes(menu.productId));
  if (!chosen.length) return null;

  const warnings: string[] = [];
  const belowCost = chosen.filter((menu) => price < menu.cost * quantity);
  if (belowCost.length) warnings.push(`ต่ำกว่าต้นทุน ขายแล้วขาดทุน: ${listNames(belowCost)}`);
  const noCheaper = chosen.filter((menu) => price >= menu.price * quantity);
  if (noCheaper.length) warnings.push(`ไม่ถูกกว่าราคาปกติ โปรจะไม่มีผล: ${listNames(noCheaper)}`);

  const sample = chosen.find((menu) => !noCheaper.includes(menu)) ?? chosen[0];
  const normal = sample.price * quantity;
  const example = `${sample.name} ${quantity} ชิ้น จาก ${formatCurrency(normal)} เหลือ ${formatCurrency(Math.min(price, normal))}`;
  return { example, warnings };
}
