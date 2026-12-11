import { expect, test, type Page } from '@playwright/test';

import { expectNoHorizontalOverflow, login, payWithCash, productCard } from '../support/helpers';

const shots = process.env.PROMOTION_SHOTS;
async function shot(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
}

test('a promotion is set up, sells at its price, is counted, and is put away', async ({ page }) => {
  await login(page, '/promotions');
  await expect(page.getByText(/ยังไม่มีโปร/)).toBeVisible();
  await page.getByRole('button', { name: /สร้างโปรใหม่/ }).click();
  const form = page.getByRole('dialog', { name: 'สร้างโปรใหม่' });
  await form.getByRole('checkbox', { name: /E2E Coffee/ }).check();
  await form.getByLabel('ลดเหลือชิ้นละ (บาท)').fill('49');
  await form.getByLabel('ชื่อโปร (ไม่บังคับ)').fill('ระบายกาแฟ');
  await expect(form).toContainText('E2E Coffee 1 ชิ้น จาก ฿69.00 เหลือ ฿49.00');
  await shot(page, 'form');
  await form.getByRole('button', { name: 'เปิดใช้โปร' }).click();
  const item = page.getByRole('article', { name: 'ระบายกาแฟ' });
  await expect(item).toContainText('กำลังใช้');
  await expectNoHorizontalOverflow(page);
  await shot(page, 'list');

  await page.getByRole('link', { name: 'ขายสินค้า' }).click();
  await expect(productCard(page, 'E2E Coffee')).toContainText('฿49.00');
  await expect(productCard(page, 'E2E Original')).not.toContainText('ลดราคา');
  await productCard(page, 'E2E Coffee').click({ clickCount: 2 });
  await expect(page.getByLabel('ส่วนลด')).toHaveValue('40');
  await shot(page, 'sell');
  await payWithCash(page);
  await expect(page.getByText(/บันทึกออเดอร์ #.*฿98\.00/)).toBeVisible();

  await page.getByRole('link', { name: 'โปรโมชั่น' }).click();
  await expect(item).toContainText('ขายไปแล้ว 2 ชิ้น · ลดรวม ฿40.00');
  await item.getByRole('button', { name: 'ปิดโปร' }).click();
  await expect(item).toContainText('ปิดอยู่');
  await page.getByRole('link', { name: 'ขายสินค้า' }).click();
  await expect(productCard(page, 'E2E Coffee')).toContainText('฿69.00');
  await expect(productCard(page, 'E2E Coffee')).not.toContainText('ลดราคา');

  await page.getByRole('link', { name: 'โปรโมชั่น' }).click();
  page.once('dialog', (dialog) => dialog.accept());
  await item.getByRole('button', { name: 'ลบ' }).click();
  await expect(item).toHaveCount(0);
});

test('the promotion form fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, '/promotions');
  await page.getByRole('button', { name: /สร้างโปรใหม่/ }).click();
  const form = page.getByRole('dialog', { name: 'สร้างโปรใหม่' });
  await form.getByText('ซื้อหลายชิ้นราคาพิเศษ').click();
  await form.getByRole('checkbox', { name: /E2E Coffee/ }).check();
  await form.getByLabel('ราคารวม (บาท)').fill('100');
  await expectNoHorizontalOverflow(page);
  await shot(page, 'phone-form');
  await form.getByRole('button', { name: 'ยกเลิก' }).click();
  await shot(page, 'phone-list');
  await expectNoHorizontalOverflow(page);
});
