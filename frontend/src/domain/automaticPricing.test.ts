import { describe, expect, it } from 'vitest';

import type { CustomerType } from '../types/checkout';
import type { PricingLine } from '../types/domain';
import type { PromotionRule } from '../types/promotions';
import { automaticDiscountState, calculateTotals, NO_PRICING_RULES, PROMTTAK_PRICING_RULES, setManualDiscount } from './promotion';

const TIRAMISU = 1;
const MATCHA = 2;
const CAKE = 3;

const line = (productId: number, unitPrice: number, quantity: number, giveawayQuantity = 0): PricingLine =>
  ({ productId, unitPrice, quantity, giveawayQuantity, category: 'Tiramisu' });
const priced = (id: number, price: number, productIds: number[]): PromotionRule =>
  ({ id, name: `p${id}`, kind: 'price', productIds, quantity: 1, price });
const bundled = (id: number, quantity: number, price: number, productIds: number[]): PromotionRule =>
  ({ id, name: `b${id}`, kind: 'bundle', productIds, quantity, price });

const total = (lines: PricingLine[], promotions: PromotionRule[], customer: CustomerType = 'walkin', rules = PROMTTAK_PRICING_RULES) =>
  calculateTotals(lines, automaticDiscountState, customer, rules, promotions);

describe('a promotional price', () => {
  it('sells the chosen menu at that price and leaves the rest alone', () => {
    const totals = total([line(TIRAMISU, 69, 2), line(CAKE, 89, 1)], [priced(7, 49, [TIRAMISU])]);
    expect(totals.subtotal).toBe(227);
    expect(totals.discount).toBe(40);
    expect(totals.grandTotal).toBe(187);
    expect(totals.promotions).toEqual([{ promotionId: 7, quantity: 2, discount: 40 }]);
  });

  it('never makes a menu dearer', () => {
    const totals = total([line(TIRAMISU, 69, 1)], [priced(7, 80, [TIRAMISU]), priced(8, 69, [TIRAMISU])]);
    expect(totals.discount).toBe(0);
    expect(totals.promotions).toEqual([]);
  });

  it('uses the cheapest of two on the same menu, not both', () => {
    const totals = total([line(TIRAMISU, 69, 1)], [priced(7, 59, [TIRAMISU]), priced(8, 49, [TIRAMISU])]);
    expect(totals.promotions).toEqual([{ promotionId: 8, quantity: 1, discount: 20 }]);
  });

  it('does not count giveaways', () => {
    expect(total([line(TIRAMISU, 69, 3, 2)], [priced(7, 49, [TIRAMISU])]).discount).toBe(20);
  });

  it('keeps satang exact', () => {
    const totals = total([line(TIRAMISU, 10.1, 3)], [priced(7, 9.9, [TIRAMISU])], 'walkin', NO_PRICING_RULES);
    expect(totals.discount).toBe(0.6);
  });

  it('ignores a line that does not say which menu it is', () => {
    const anonymous = { unitPrice: 69, quantity: 1, giveawayQuantity: 0, category: 'Tiramisu' };
    expect(total([anonymous], [priced(7, 49, [TIRAMISU])]).discount).toBe(0);
  });
});

describe('a bundle promotion', () => {
  const twoFor100 = bundled(9, 2, 100, [TIRAMISU, MATCHA]);

  it.each([[1, 0], [2, 38], [3, 38], [4, 76]])('on %i pieces takes off %i baht', (quantity, discount) => {
    expect(total([line(TIRAMISU, 69, quantity)], [twoFor100], 'walkin', NO_PRICING_RULES).discount).toBe(discount);
  });

  it('mixes the chosen menus in one set, taking the dearest first', () => {
    const totals = total([line(TIRAMISU, 69, 1), line(MATCHA, 89, 2)], [twoFor100], 'walkin', NO_PRICING_RULES);
    expect(totals.discount).toBe(78);
    expect(totals.promotions).toEqual([{ promotionId: 9, quantity: 2, discount: 78 }]);
  });

  it('is not applied when the pieces already cost less', () => {
    expect(total([line(TIRAMISU, 45, 2)], [twoFor100], 'walkin', NO_PRICING_RULES).discount).toBe(0);
  });
});

describe('offers never stack, and the customer gets the cheapest', () => {
  it('a discounted piece does not also count towards three for 200', () => {
    const totals = total([line(TIRAMISU, 69, 3)], [priced(7, 49, [TIRAMISU])]);
    expect(totals.grandTotal).toBe(147);
    expect(totals.bundleSets).toBe(0);
  });

  it('three for 200 wins when the promotional price saves less', () => {
    const totals = total([line(TIRAMISU, 69, 4)], [priced(7, 68, [TIRAMISU])]);
    expect(totals.grandTotal).toBe(268);
    expect(totals.bundleSets).toBe(1);
    expect(totals.bundleDiscount).toBe(7);
    expect(totals.promotions).toEqual([{ promotionId: 7, quantity: 1, discount: 1 }]);
  });

  it('keeps full-price pieces in three for 200 beside discounted ones', () => {
    const totals = total([line(TIRAMISU, 69, 2), line(MATCHA, 69, 3)], [priced(7, 49, [TIRAMISU])]);
    expect(totals.grandTotal).toBe(98 + 200);
  });

  it('finds the split a piece-by-piece choice would miss', () => {
    // Two for 130 saves more on the first set than three for 200 does, but five
    // pieces are cheapest as one of each, and six as three twos.
    const offer = bundled(9, 2, 130, [TIRAMISU]);
    expect(total([line(TIRAMISU, 69, 3)], [offer]).grandTotal).toBe(199);
    expect(total([line(TIRAMISU, 69, 5)], [offer]).grandTotal).toBe(329);
    expect(total([line(TIRAMISU, 69, 6)], [offer]).grandTotal).toBe(390);
    // Four for 250 saves 26 but strands two pieces; two threes save 30.
    expect(total([line(TIRAMISU, 69, 6)], [bundled(9, 4, 250, [TIRAMISU]), bundled(8, 3, 192, [TIRAMISU])], 'walkin', NO_PRICING_RULES).grandTotal).toBe(384);
  });

  it('gives a shop customer wholesale or the promotion, whichever is cheaper', () => {
    const cheap = total([line(TIRAMISU, 69, 1)], [priced(7, 49, [TIRAMISU])], 'store');
    expect([cheap.grandTotal, cheap.storeDiscount]).toEqual([49, 0]);
    const dear = total([line(TIRAMISU, 69, 1)], [priced(7, 65, [TIRAMISU])], 'store');
    expect([dear.grandTotal, dear.storeDiscount]).toEqual([60, 9]);
    expect(dear.promotions).toEqual([]);
  });

  it('is replaced entirely by a discount typed by hand', () => {
    const totals = calculateTotals([line(TIRAMISU, 69, 2)], setManualDiscount(5), 'walkin', PROMTTAK_PRICING_RULES, [priced(7, 49, [TIRAMISU])]);
    expect(totals.discount).toBe(5);
    expect(totals.promotions).toEqual([]);
  });

  it('accounts for the whole discount between the offers that gave it', () => {
    const totals = total(
      [line(TIRAMISU, 69, 5), line(MATCHA, 69, 3), line(CAKE, 89, 3)],
      [priced(7, 59, [CAKE]), bundled(9, 2, 100, [TIRAMISU])],
    );
    const shared = totals.promotions.reduce((sum, promotion) => sum + promotion.discount, 0);
    expect(shared + totals.bundleDiscount + totals.storeDiscount).toBe(totals.discount);
  });

  it('stays quick and within the subtotal on an enormous cart', () => {
    const lines = [line(TIRAMISU, 69, 300), line(MATCHA, 69, 300), line(CAKE, 89, 300)];
    const started = performance.now();
    const totals = total(lines, [bundled(9, 20, 1000, [TIRAMISU, CAKE]), bundled(8, 2, 130, [MATCHA, CAKE])]);
    expect(performance.now() - started).toBeLessThan(1500);
    expect(totals.discount).toBeGreaterThan(0);
    expect(totals.grandTotal).toBeGreaterThan(0);
  });
});

describe('against every possible arrangement', () => {
  /** The plain definition: try each piece alone, then in every set it could join. */
  function cheapest(pieces: { id: number; price: number }[], promotions: PromotionRule[]): number {
    if (!pieces.length) return 0;
    const [first, ...rest] = pieces;
    const singles = promotions.filter((rule) => rule.kind === 'price' && rule.productIds.includes(first.id)).map((rule) => rule.price);
    let best = Math.min(first.price, ...singles) + cheapest(rest, promotions);
    for (const rule of promotions.filter((item) => item.kind === 'bundle' && item.productIds.includes(first.id))) {
      const pick = (from: number, chosen: number[]) => {
        if (chosen.length === rule.quantity - 1) {
          best = Math.min(best, rule.price + cheapest(rest.filter((_, index) => !chosen.includes(index)), promotions));
          return;
        }
        for (let index = from; index < rest.length; index += 1) {
          if (rule.productIds.includes(rest[index].id)) pick(index + 1, [...chosen, index]);
        }
      };
      pick(0, []);
    }
    return best;
  }

  it('matches on many small random carts', () => {
    let seed = 20261211;
    const random = (limit: number) => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor((seed / 2147483648) * limit); };
    for (let round = 0; round < 150; round += 1) {
      const lines = [TIRAMISU, MATCHA, CAKE].map((id) => line(id, 40 + random(5) * 10, random(3)));
      const some = () => { const ids = [TIRAMISU, MATCHA, CAKE].filter(() => random(2)); return ids.length ? ids : [TIRAMISU]; };
      const promotions = [
        priced(1, 35 + random(5) * 10, some()),
        bundled(2, 2, 70 + random(6) * 10, some()),
        bundled(3, 3, 100 + random(8) * 10, some()),
      ];
      const pieces = lines.flatMap((item) => Array.from({ length: item.quantity }, () => ({ id: item.productId!, price: item.unitPrice })));
      expect(total(lines, promotions, 'walkin', NO_PRICING_RULES).grandTotal, JSON.stringify({ lines, promotions })).toBe(cheapest(pieces, promotions));
    }
  });
});
