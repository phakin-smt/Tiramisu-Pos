export const navigationItems = [
  { path: '/sell', label: 'ขายสินค้า', shortLabel: 'ขาย', marker: '฿' },
  { path: '/stock', label: 'จัดการสต็อก', shortLabel: 'สต็อก', marker: '▦' },
  { path: '/orders', label: 'ออเดอร์', shortLabel: 'ออเดอร์', marker: '◫' },
  { path: '/reports', label: 'รายงาน', shortLabel: 'รายงาน', marker: '≡' },
  { path: '/analytics', label: 'วิเคราะห์', shortLabel: 'วิเคราะห์', marker: '↗' },
  { path: '/promotions', label: 'โปรโมชั่น', shortLabel: 'โปร', marker: '%' },
  { path: '/settings', label: 'ตั้งค่า', shortLabel: 'ตั้งค่า', marker: '⚙' },
] as const;
