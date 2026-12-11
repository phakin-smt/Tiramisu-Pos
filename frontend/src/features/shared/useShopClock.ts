import { useEffect, useState } from 'react';

import { shopClock, type ShopClock } from '../../domain/promotionSchedule';

/** How often to look at the time, so a promotion starts and ends on the minute. */
const CLOCK_MS = 20_000;

/** The shop's date and time to the minute. Holds still while `paused`. */
export function useShopClock(paused = false): ShopClock {
  const [clock, setClock] = useState(() => shopClock());

  useEffect(() => {
    if (paused) return;
    const tick = () => setClock((previous) => {
      const next = shopClock();
      return next.time === previous.time && next.date === previous.date ? previous : next;
    });
    tick();
    const timer = window.setInterval(tick, CLOCK_MS);
    return () => window.clearInterval(timer);
  }, [paused]);

  return clock;
}
