/** `price` sells each chosen menu at one price; `bundle` sells any `quantity` of them for `price` together. */
export type PromotionKind = 'price' | 'bundle';

/** What pricing a cart needs to know about a promotion. */
export interface PromotionRule {
  id: number;
  name: string;
  kind: PromotionKind;
  productIds: number[];
  /** Pieces in a set. Always 1 for `price`. */
  quantity: number;
  price: number;
}

export interface Promotion extends PromotionRule {
  /** Ends by itself at the end of the day it was switched on. */
  oneDay: boolean;
  /** The only date a one-day promotion counts on, or null when there is no such limit. */
  activeOn: string | null;
  /** 'HH:MM' shop time, or null for no limit at that end. */
  startTime: string | null;
  endTime: string | null;
  active: boolean;
  soldQty: number;
  discountTotal: number;
}

export interface PromotionsResponse {
  storeId: number;
  promotions: Promotion[];
}

export interface PromotionPayload {
  name: string;
  kind: PromotionKind;
  productIds: number[];
  quantity: number;
  price: number;
  oneDay: boolean;
  startTime: string | null;
  endTime: string | null;
  /** Only read when creating; an existing one is switched through its own call. */
  active?: boolean;
}

/** One promotion's share of a sale's discount, sent with the order for the report. */
export interface AppliedPromotion {
  promotionId: number;
  quantity: number;
  discount: number;
}
