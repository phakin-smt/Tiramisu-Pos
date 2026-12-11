import { describe, expect, it } from 'vitest';

import type { Promotion } from '../types/promotions';
import { clearPromotions, readPromotions, savePromotions } from './promotions';

const promotion: Promotion = {
  id: 1, name: 'ระบาย', kind: 'price', productIds: [1], quantity: 1, price: 49, oneDay: true, activeOn: '2026-12-11',
  startTime: null, endTime: null, active: true, soldQty: 0, discountTotal: 0,
};

describe('promotions kept on the device', () => {
  it('come back for the shop they were saved for', async () => {
    await savePromotions(1, [promotion]);
    expect(await readPromotions(1)).toEqual([promotion]);
  });

  it('are never used for another shop', async () => {
    await savePromotions(1, [promotion]);
    expect(await readPromotions(2)).toEqual([]);
  });

  it('are gone after signing out', async () => {
    await savePromotions(1, [promotion]);
    await clearPromotions();
    expect(await readPromotions(1)).toEqual([]);
  });
});
