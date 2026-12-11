import { formatCurrency } from '../../domain/format';
import type { PricedTotals, PricingRules } from '../../domain/promotion';
import { acceptMoneyInput } from '../../domain/money';
import type { DiscountState } from '../../types/domain';
import type { PromotionRule } from '../../types/promotions';

interface CartTotalsProps { totals: PricedTotals; discountState: DiscountState; totalQuantity: number; paidQuantity: number; rules: PricingRules; promotions: readonly PromotionRule[]; onDiscountChange(value: string): void; }

export function CartTotals({ totals, discountState, totalQuantity, paidQuantity, rules, promotions, onDiscountChange }: CartTotalsProps) {
  const discountInput = discountState.manual ? discountState.value : totals.autoDiscount;
  return <section className="cart-totals" aria-label="ยอดรวมตะกร้า">
    <div><span>จำนวนทั้งหมด</span><strong>{totalQuantity} ชิ้น</strong></div>
    <div><span>จำนวนชำระ</span><strong>{paidQuantity} ชิ้น</strong></div>
    <div><span>ยอดรวม</span><strong>{formatCurrency(totals.subtotal)}</strong></div>
    <label className="discount-control"><span>ส่วนลด</span><span className="discount-input"><span aria-hidden="true">฿</span><input aria-label="ส่วนลด" type="text" inputMode="numeric" autoComplete="off" value={discountInput} onChange={(event) => onDiscountChange(acceptMoneyInput(event.target.value, String(discountInput), { satang: false }))} /></span></label>
    {totals.promotions.map((applied) => <p key={applied.promotionId} className="promotion-note" role="status">โปร {promotions.find((promotion) => promotion.id === applied.promotionId)?.name} · {applied.quantity} ชิ้น ลด {formatCurrency(applied.discount)}</p>)}
    {totals.bundleSets > 0 && !discountState.manual && rules.bundle && <p className="promotion-note" role="status">โปรฯ {rules.bundle.unitPrice} บาท ครบ {rules.bundle.quantity} ชิ้น ลดให้อัตโนมัติ {formatCurrency(totals.bundleDiscount)}</p>}
    {totals.storeDiscount > 0 && !discountState.manual && rules.wholesale && <p className="promotion-note" role="status">ราคาร้านค้า · {rules.wholesale.category} ลดชิ้นละ {rules.wholesale.discountPerItem} บาท รวม {formatCurrency(totals.storeDiscount)}</p>}
    <div><span>VAT</span><strong>{formatCurrency(totals.vat)}</strong></div>
    <div className="grand-total"><span>ยอดชำระ</span><strong>{formatCurrency(totals.grandTotal)}</strong></div>
  </section>;
}
