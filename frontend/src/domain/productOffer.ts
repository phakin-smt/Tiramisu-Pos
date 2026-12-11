import type { PromotionRule } from '../types/promotions';

export interface ProductOffer {
  /** Short enough for a badge on the menu photo. */
  label: string;
  /** The price of one piece right now, or null when the offer needs a whole set. */
  price: number | null;
}

/** What to say about a menu on the sell grid. Promotions that save nothing say nothing. */
export function productOffer(product: { id: number; price: number }, promotions: readonly PromotionRule[]): ProductOffer | undefined {
  const mine = promotions.filter((promotion) => promotion.productIds.includes(product.id));
  const prices = mine.filter((promotion) => promotion.kind === 'price' && promotion.price < product.price).map((promotion) => promotion.price);
  if (prices.length) return { label: 'ลดราคา', price: Math.min(...prices) };
  const bundle = mine
    .filter((promotion) => promotion.kind === 'bundle' && promotion.price < promotion.quantity * product.price)
    .sort((a, b) => a.price / a.quantity - b.price / b.quantity)[0];
  return bundle && { label: `${bundle.quantity} ชิ้น ${bundle.price.toLocaleString('th-TH')} บาท`, price: null };
}
