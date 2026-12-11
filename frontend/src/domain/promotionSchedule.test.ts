import { describe, expect, it } from 'vitest';

import type { Promotion } from '../types/promotions';
import { livePromotions, promotionStatus, shopClock } from './promotionSchedule';

const promotion = (overrides: Partial<Promotion> = {}): Promotion => ({
  id: 1, name: 'ระบาย', kind: 'price', productIds: [1], quantity: 1, price: 49, oneDay: false, activeOn: null,
  startTime: null, endTime: null, active: true, soldQty: 0, discountTotal: 0, ...overrides,
});
const at = (time: string, date = '2026-12-11') => ({ date, time });

describe('shop clock', () => {
  it('reads Bangkok time whatever the device is set to', () => {
    expect(shopClock(new Date('2026-12-10T17:05:00Z'))).toEqual({ date: '2026-12-11', time: '00:05' });
    expect(shopClock(new Date('2026-12-11T16:59:59Z'))).toEqual({ date: '2026-12-11', time: '23:59' });
  });
});

describe('when a promotion counts', () => {
  it('never while switched off', () => {
    expect(promotionStatus(promotion({ active: false }), at('12:00'))).toBe('off');
  });

  it('all day when it has no hours', () => {
    expect(promotionStatus(promotion(), at('00:00'))).toBe('live');
    expect(promotionStatus(promotion(), at('23:59'))).toBe('live');
  });

  it.each([['16:59', 'waiting'], ['17:00', 'live'], ['19:59', 'live'], ['20:00', 'ended']])('at %s is %s between 17:00 and 20:00', (time, status) => {
    expect(promotionStatus(promotion({ startTime: '17:00', endTime: '20:00' }), at(time))).toBe(status);
  });

  it('a one-day one ends at midnight even if the till never reconnects', () => {
    const today = promotion({ oneDay: true, activeOn: '2026-12-11' });
    expect(promotionStatus(today, at('23:59'))).toBe('live');
    expect(promotionStatus(today, at('00:00', '2026-12-12'))).toBe('off');
  });

  it('keeps only the live ones', () => {
    const live = promotion({ id: 2 });
    expect(livePromotions([promotion({ active: false }), live], at('12:00'))).toEqual([live]);
  });
});
