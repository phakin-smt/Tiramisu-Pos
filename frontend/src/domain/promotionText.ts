import type { Promotion } from '../types/promotions';
import { formatCurrency } from './format';
import type { PromotionStatus } from './promotionSchedule';

export function describeOffer(promotion: Promotion): string {
  return promotion.kind === 'price'
    ? `ลดเหลือชิ้นละ ${formatCurrency(promotion.price)}`
    : `ซื้อ ${promotion.quantity} ชิ้น ${formatCurrency(promotion.price)}`;
}

export function describeSchedule(promotion: Promotion): string {
  const { startTime, endTime } = promotion;
  const hours = startTime && endTime ? `${startTime}–${endTime}`
    : startTime ? `ตั้งแต่ ${startTime}`
      : endTime ? `ถึง ${endTime}`
        : 'ทั้งวัน';
  return `${promotion.oneDay ? 'วันเดียวแล้วหมดเอง' : 'ใช้จนกว่าจะปิด'} · ${hours}`;
}

export function describeStatus(promotion: Promotion, status: PromotionStatus): string {
  switch (status) {
    case 'live': return 'กำลังใช้';
    case 'waiting': return `เปิดแล้ว เริ่ม ${promotion.startTime}`;
    case 'ended': return 'หมดเวลาแล้ววันนี้';
    case 'off': return 'ปิดอยู่';
  }
}
