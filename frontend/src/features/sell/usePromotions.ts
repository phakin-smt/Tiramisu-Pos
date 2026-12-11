import { useCallback, useEffect, useMemo, useState } from 'react';

import { getPromotions } from '../../api/promotions';
import { useConnectivity } from '../../connectivity/ConnectivityContext';
import { livePromotions } from '../../domain/promotionSchedule';
import { readPromotions, savePromotions } from '../../offline/promotions';
import type { Promotion } from '../../types/promotions';
import { useShopClock } from '../shared/useShopClock';

/** How often to ask for changes made on another device. */
const REFRESH_MS = 180_000;

/**
 * The promotions in force at this moment.
 *
 * `paying` freezes them: an amount a customer has been quoted, or is scanning,
 * must not change because the clock passed the hour. They catch up as soon as
 * the payment closes.
 */
export function usePromotions(storeId: number | null, paying: boolean) {
  const { isOnline } = useConnectivity();
  const [saved, setSaved] = useState<{ storeId: number; promotions: Promotion[] } | null>(null);
  const clock = useShopClock(paying);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (storeId === null || paying) return;
    const shop = storeId;
    const controller = new AbortController();
    let current = true;

    async function fromDevice() {
      try {
        const promotions = await readPromotions(shop);
        if (current) setSaved({ storeId: shop, promotions });
      } catch {
        // Nothing kept on this device: sell at full price, as before promotions.
      }
    }

    async function load() {
      if (!isOnline) { await fromDevice(); return; }
      try {
        const response = await getPromotions(controller.signal);
        // Answers for another shop when the shop was switched mid-request.
        if (!current || response?.storeId !== shop || !Array.isArray(response.promotions)) return;
        setSaved({ storeId: shop, promotions: response.promotions });
        await savePromotions(shop, response.promotions).catch(() => {});
      } catch {
        if (current) await fromDevice();
      }
    }

    void load();
    return () => { current = false; controller.abort(); };
  }, [isOnline, paying, revision, storeId]);

  const refresh = useCallback(() => setRevision((current) => current + 1), []);
  useEffect(() => {
    if (paying || !isOnline) return;
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [isOnline, paying, refresh]);

  const promotions = useMemo(
    () => (saved && saved.storeId === storeId ? livePromotions(saved.promotions, clock) : []),
    [clock, saved, storeId],
  );
  return { promotions, refresh };
}
