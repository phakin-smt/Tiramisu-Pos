import type { CustomerType } from '../types/checkout';
import type { PricingLine } from '../types/domain';
import type { AppliedPromotion, PromotionRule } from '../types/promotions';
import type { PricingRules } from './promotion';

/**
 * Works out every automatic discount on a cart.
 *
 * Offers never stack: each piece is sold under one of them at most -- a
 * promotional price, the shop customer's wholesale rate, or a place in a set --
 * and of all the ways to arrange that, the customer gets the cheapest.
 */
export interface AutomaticPricing {
  /** Sets sold under the store's own standing bundle, and what those saved. */
  bundleSets: number;
  bundleDiscount: number;
  wholesaleDiscount: number;
  promotions: AppliedPromotion[];
}

/** Money is counted in satang here, so no total picks up a rounding error. */
const satang = (baht: number) => Math.round(baht * 100);

interface Piece {
  list: number;
  /** The cheapest this piece can be sold for on its own. */
  price: number;
  wholesale: boolean;
  promotionId: number | null;
}

interface Bundle {
  /** Null is the store's own standing bundle. */
  promotionId: number | null;
  quantity: number;
  price: number;
  accepts(line: PricingLine): boolean;
}

/** Pieces the same bundles would take, dearest first: the order worth bundling them in. */
interface PieceGroup {
  bundles: number[];
  pieces: Piece[];
  /** runningTotal[n] is the price of the first n pieces sold singly. */
  runningTotal: number[];
}

/** One set: which bundle, and how many pieces it takes from each group. */
interface Placement {
  bundle: number;
  taken: number[];
}

/**
 * Trying every arrangement is exact but grows with the cart. A basket anyone
 * would carry is far below this; past it, sets are taken best saving first.
 */
const MAX_ARRANGEMENTS = 5000;

function pricePiece(line: PricingLine, wholesaleOff: number, promotions: readonly PromotionRule[]): Piece {
  const list = satang(line.unitPrice);
  const piece: Piece = { list, price: list, wholesale: false, promotionId: null };
  if (wholesaleOff > 0) {
    piece.price = list - wholesaleOff;
    piece.wholesale = true;
  }
  for (const promotion of promotions) {
    const price = satang(promotion.price);
    if (promotion.kind !== 'price' || price >= piece.price || !acceptsProduct(promotion, line)) continue;
    piece.price = price;
    piece.wholesale = false;
    piece.promotionId = promotion.id;
  }
  return piece;
}

function acceptsProduct(promotion: PromotionRule, line: PricingLine): boolean {
  return line.productId !== undefined && promotion.productIds.includes(line.productId);
}

function listBundles(customerType: CustomerType, rules: PricingRules, promotions: readonly PromotionRule[]): Bundle[] {
  const bundles: Bundle[] = [];
  // Wholesale replaces the store's standing bundle rather than joining it.
  const standing = customerType === 'store' ? null : rules.bundle;
  if (standing && standing.quantity > 0) {
    bundles.push({
      promotionId: null,
      quantity: standing.quantity,
      price: satang(standing.price),
      // Keyed on unit price, not category: any item at the trigger price counts.
      accepts: (line) => line.unitPrice === standing.unitPrice,
    });
  }
  for (const promotion of promotions) {
    if (promotion.kind !== 'bundle' || promotion.quantity < 1) continue;
    bundles.push({
      promotionId: promotion.id,
      quantity: promotion.quantity,
      price: satang(promotion.price),
      accepts: (line) => acceptsProduct(promotion, line),
    });
  }
  return bundles;
}

function groupPieces(
  lines: readonly PricingLine[],
  bundles: readonly Bundle[],
  priced: (line: PricingLine) => Piece,
): PieceGroup[] {
  const groups = new Map<string, PieceGroup>();
  for (const line of lines) {
    const count = Math.max(0, line.quantity - line.giveawayQuantity);
    if (!count) continue;
    const accepted = bundles.flatMap((bundle, index) => (bundle.accepts(line) ? [index] : []));
    const key = accepted.join(',');
    const group = groups.get(key) ?? { bundles: accepted, pieces: [], runningTotal: [] };
    const piece = priced(line);
    for (let index = 0; index < count; index += 1) group.pieces.push(piece);
    groups.set(key, group);
  }
  for (const group of groups.values()) {
    group.pieces.sort((a, b) => b.price - a.price);
    group.runningTotal = [0];
    for (const piece of group.pieces) group.runningTotal.push(group.runningTotal.at(-1)! + piece.price);
  }
  return [...groups.values()];
}

/** Every way one more set of `bundle` can be made up from the pieces not yet in a set. */
function placements(bundle: number, quantity: number, groups: readonly PieceGroup[], used: readonly number[]): Placement[] {
  const found: Placement[] = [];
  const fill = (index: number, missing: number, taken: number[]) => {
    if (index === groups.length) {
      if (missing === 0) found.push({ bundle, taken });
      return;
    }
    const group = groups[index];
    const most = group.bundles.includes(bundle) ? Math.min(missing, group.pieces.length - used[index]) : 0;
    for (let count = most; count >= 0; count -= 1) fill(index + 1, missing - count, [...taken, count]);
  };
  fill(0, quantity, []);
  return found;
}

function saving(placement: Placement, bundles: readonly Bundle[], groups: readonly PieceGroup[], used: readonly number[]): number {
  const singly = groups.reduce(
    (sum, group, index) => sum + group.runningTotal[used[index] + placement.taken[index]] - group.runningTotal[used[index]],
    0,
  );
  return singly - bundles[placement.bundle].price;
}

const afterPlacing = (used: readonly number[], placement: Placement) =>
  used.map((count, index) => count + placement.taken[index]);

/** The cheapest choice of sets, by trying them all. */
function bestSets(bundles: readonly Bundle[], groups: readonly PieceGroup[]): Placement[] {
  const solved = new Map<string, { saved: number; next: Placement | null }>();
  const solve = (used: number[]): number => {
    const key = used.join(',');
    const known = solved.get(key);
    if (known) return known.saved;
    let best: { saved: number; next: Placement | null } = { saved: 0, next: null };
    bundles.forEach((bundle, index) => {
      for (const placement of placements(index, bundle.quantity, groups, used)) {
        const saved = saving(placement, bundles, groups, used) + solve(afterPlacing(used, placement));
        if (saved > best.saved) best = { saved, next: placement };
      }
    });
    solved.set(key, best);
    return best.saved;
  };

  let used = groups.map(() => 0);
  solve(used);
  const chosen: Placement[] = [];
  for (;;) {
    const next = solved.get(used.join(','))?.next;
    if (!next) return chosen;
    chosen.push(next);
    used = afterPlacing(used, next);
  }
}

/** Takes whichever set saves most, again and again. */
function greedySets(bundles: readonly Bundle[], groups: readonly PieceGroup[]): Placement[] {
  let used = groups.map(() => 0);
  const chosen: Placement[] = [];
  for (;;) {
    let best: Placement | null = null;
    let bestSaving = 0;
    bundles.forEach((bundle, index) => {
      for (const placement of placements(index, bundle.quantity, groups, used)) {
        const saved = saving(placement, bundles, groups, used);
        if (saved > bestSaving) { best = placement; bestSaving = saved; }
      }
    });
    if (!best) return chosen;
    chosen.push(best);
    used = afterPlacing(used, best);
  }
}

export function priceAutomatically(
  lines: readonly PricingLine[],
  customerType: CustomerType,
  rules: PricingRules,
  promotions: readonly PromotionRule[],
): AutomaticPricing {
  const wholesale = customerType === 'store' ? rules.wholesale : null;
  const bundles = listBundles(customerType, rules, promotions);
  const groups = groupPieces(lines, bundles, (line) => pricePiece(
    line,
    wholesale && line.category === wholesale.category ? satang(wholesale.discountPerItem) : 0,
    promotions,
  ));

  // Only groups some bundle takes from can end up in a set.
  const bundled = groups.filter((group) => group.bundles.length > 0);
  const arrangements = bundled.reduce((product, group) => product * (group.pieces.length + 1), 1);
  // With one bundle the best saving is always the dearest pieces left, so the
  // quick way is already exact.
  const sets = bundles.length > 1 && arrangements <= MAX_ARRANGEMENTS
    ? bestSets(bundles, bundled)
    : greedySets(bundles, bundled);

  let bundleSets = 0;
  let bundleDiscount = 0;
  let wholesaleDiscount = 0;
  const applied = new Map<number, AppliedPromotion>();
  const credit = (promotionId: number, quantity: number, discount: number) => {
    const entry = applied.get(promotionId) ?? { promotionId, quantity: 0, discount: 0 };
    applied.set(promotionId, { ...entry, quantity: entry.quantity + quantity, discount: entry.discount + discount });
  };

  let used = bundled.map(() => 0);
  for (const placement of sets) {
    const bundle = bundles[placement.bundle];
    const list = bundled.reduce((sum, group, index) => sum + group.pieces
      .slice(used[index], used[index] + placement.taken[index])
      .reduce((subtotal, piece) => subtotal + piece.list, 0), 0);
    if (bundle.promotionId === null) {
      bundleSets += 1;
      bundleDiscount += list - bundle.price;
    } else {
      credit(bundle.promotionId, bundle.quantity, list - bundle.price);
    }
    used = afterPlacing(used, placement);
  }
  for (const group of groups) {
    const index = bundled.indexOf(group);
    for (const piece of group.pieces.slice(index < 0 ? 0 : used[index])) {
      if (piece.promotionId !== null) credit(piece.promotionId, 1, piece.list - piece.price);
      else if (piece.wholesale) wholesaleDiscount += piece.list - piece.price;
    }
  }

  return {
    bundleSets,
    bundleDiscount: bundleDiscount / 100,
    wholesaleDiscount: wholesaleDiscount / 100,
    promotions: [...applied.values()].map((entry) => ({ ...entry, discount: entry.discount / 100 })),
  };
}
