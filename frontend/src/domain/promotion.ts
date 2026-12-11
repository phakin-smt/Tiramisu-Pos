import { priceAutomatically } from './automaticPricing';
import { clamp } from './money';
import type { CartTotals, DiscountState, PricingLine } from '../types/domain';
import type { CustomerType } from '../types/checkout';
import type { AppliedPromotion, PromotionRule } from '../types/promotions';

/** Buy `quantity` items priced at `unitPrice`, pay `price` for the set. */
export interface BundleRule {
  unitPrice: number;
  quantity: number;
  price: number;
}

/** Wholesale rate for shop customers, applied per paid piece in one category. */
export interface WholesaleRule {
  category: string;
  discountPerItem: number;
}

export interface PricingRules {
  bundle: BundleRule | null;
  wholesale: WholesaleRule | null;
}

/**
 * What a store applies before its own rules are known, and what a store with no
 * promotions applies for good: nothing automatic. Manual discounts still work.
 */
export const NO_PRICING_RULES: PricingRules = { bundle: null, wholesale: null };

/**
 * The rules the dessert shop has always used, kept here as the default for the
 * pure pricing function so its unit tests read as arithmetic rather than setup.
 * Anything serving a real till takes the rules from the server instead -- see
 * calculateCartTotals, which has no default for exactly that reason.
 */
export const PROMTTAK_PRICING_RULES: PricingRules = {
  bundle: { unitPrice: 69, quantity: 3, price: 200 },
  wholesale: { category: 'Tiramisu', discountPerItem: 9 },
};

export const BUNDLE_UNIT_PRICE = PROMTTAK_PRICING_RULES.bundle!.unitPrice;
export const BUNDLE_QUANTITY = PROMTTAK_PRICING_RULES.bundle!.quantity;
export const BUNDLE_PRICE = PROMTTAK_PRICING_RULES.bundle!.price;
export const BUNDLE_DISCOUNT = BUNDLE_UNIT_PRICE * BUNDLE_QUANTITY - BUNDLE_PRICE;
export const STORE_TIRAMISU_CATEGORY = PROMTTAK_PRICING_RULES.wholesale!.category;
export const STORE_TIRAMISU_DISCOUNT = PROMTTAK_PRICING_RULES.wholesale!.discountPerItem;

export const automaticDiscountState: DiscountState = { manual: false, value: 0 };

export function setManualDiscount(value: number): DiscountState {
  return { manual: true, value };
}

export function resetManualDiscount(): DiscountState {
  return { ...automaticDiscountState };
}

export function paidQuantity(line: PricingLine): number {
  return line.quantity - line.giveawayQuantity;
}

export interface PricedTotals extends CartTotals {
  /** What the store's own standing bundle took off, apart from any promotion. */
  bundleDiscount: number;
  /** The promotions that made up the discount; none once it is typed by hand. */
  promotions: AppliedPromotion[];
}

export function calculateTotals(
  lines: readonly PricingLine[],
  discountState: DiscountState = automaticDiscountState,
  customerType: CustomerType = 'walkin',
  rules: PricingRules = PROMTTAK_PRICING_RULES,
  promotions: readonly PromotionRule[] = [],
): PricedTotals {
  const subtotal = lines.reduce(
    (sum, line) => sum + line.unitPrice * paidQuantity(line),
    0,
  );
  const automatic = priceAutomatically(lines, customerType, rules, promotions);
  const { bundleSets, bundleDiscount } = automatic;
  const storeDiscount = automatic.wholesaleDiscount;
  const autoDiscount = roundBaht(automatic.promotions.reduce(
    (sum, promotion) => sum + promotion.discount,
    bundleDiscount + storeDiscount,
  ));
  const requestedDiscount = discountState.manual ? discountState.value : autoDiscount;
  const normalizedDiscount = requestedDiscount || 0;
  const discount = clamp(normalizedDiscount, 0, subtotal);
  const vat = 0;
  const grandTotal = subtotal - discount + vat;

  return {
    subtotal, bundleSets, bundleDiscount, storeDiscount, autoDiscount, discount, vat, grandTotal,
    promotions: discountState.manual ? [] : automatic.promotions,
  };
}

function roundBaht(value: number): number {
  return Math.round(value * 100) / 100;
}
