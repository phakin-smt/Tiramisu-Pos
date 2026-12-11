import { APP_TIME_ZONE, bangkokDateISO } from './date';
import type { Promotion } from '../types/promotions';

export interface ShopClock {
  date: string;
  /** 'HH:MM', 24 hour, so two of them compare as text. */
  time: string;
}

export function shopClock(now = new Date()): ShopClock {
  const time = new Intl.DateTimeFormat('en-GB', {
    timeZone: APP_TIME_ZONE, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(now);
  return { date: bangkokDateISO(now), time };
}

/** `waiting` and `ended` are switched on, but outside their hours right now. */
export type PromotionStatus = 'off' | 'waiting' | 'live' | 'ended';

export function promotionStatus(promotion: Promotion, clock: ShopClock): PromotionStatus {
  if (!promotion.active) return 'off';
  // Checked here as well as on the server: a till left on, or offline, past
  // midnight still holds yesterday's list.
  if (promotion.oneDay && promotion.activeOn !== clock.date) return 'off';
  if (promotion.startTime && clock.time < promotion.startTime) return 'waiting';
  if (promotion.endTime && clock.time >= promotion.endTime) return 'ended';
  return 'live';
}

export function livePromotions(promotions: readonly Promotion[], clock: ShopClock): Promotion[] {
  return promotions.filter((promotion) => promotionStatus(promotion, clock) === 'live');
}
