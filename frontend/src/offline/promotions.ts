import type { Promotion } from '../types/promotions';
import { PROMOTIONS_KEY, openPromttakPosDatabase } from './database';

/**
 * Keeps a shop's promotions on the device, so a sale made with no network is
 * priced the same as one made with it. Their dates and hours are stored too,
 * which is what lets one end on time on a till that never reconnects.
 */
export async function savePromotions(
  storeId: number,
  promotions: Promotion[],
  savedAt = new Date().toISOString(),
): Promise<void> {
  const database = await openPromttakPosDatabase();
  try {
    await database.put('metadata', { key: PROMOTIONS_KEY, storeId, promotions, savedAt });
  } finally {
    database.close();
  }
}

/** Another shop's promotions count as none. */
export async function readPromotions(storeId: number): Promise<Promotion[]> {
  const database = await openPromttakPosDatabase();
  try {
    const value = await database.get('metadata', PROMOTIONS_KEY);
    return value?.key === PROMOTIONS_KEY && value.storeId === storeId ? value.promotions : [];
  } finally {
    database.close();
  }
}

/** Signing out must not leave the next person selling under this shop's promotions. */
export async function clearPromotions(): Promise<void> {
  const database = await openPromttakPosDatabase();
  try {
    await database.delete('metadata', PROMOTIONS_KEY);
  } finally {
    database.close();
  }
}
